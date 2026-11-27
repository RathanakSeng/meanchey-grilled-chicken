"""The attendance dashboard (`GET /attendance/dashboard`): one source of truth with My
attendance, what counts as expected (holidays, own schedules, start dates, untracked periods,
the absent cutoff), the business time zone, scope, filters, the sections' math and range
validation."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import update

from app.attendance import scheduler
from app.main import app
from app.models import (
    AttendanceEmployeeOverride,
    AttendanceHoliday,
    AttendanceUntrackedPeriod,
    AuditLog,
    Role,
    User,
)
from app.services.attendance_dashboard_service import bucket_of
from tests.conftest import assert_error, at, auth, position
from tests.test_attendance_summary import _record

URL = "/attendance/dashboard"


async def _dash(client, user, **params) -> dict:
    query = {("from" if k == "from_" else k): v for k, v in params.items()}
    r = await client.get(URL, params=query, headers=auth(user))
    assert r.status_code == 200, r.text
    return r.json()


async def _named(session, make_user, role: Role, name: str, **kw) -> User:
    user = await make_user(role, **kw)
    await session.execute(
        update(User)
        .where(User.id == user.id)
        .values(full_name=name, created_at=at("05:00", "2026-09-01"))
    )
    await session.commit()
    return user


def _row(body: dict, user: User) -> dict:
    return next(e for e in body["employees"] if e["user"]["id"] == str(user.id))


async def _gm(session, make_user) -> User:
    return await _named(session, make_user, Role.GENERAL_MANAGER, "Manager")


# --- One source of truth ------------------------------------------------------------------------


@pytest.fixture
async def team(session, workplace, make_user):
    """Three employees with mixed October and September records (the clock: 2026-10-13)."""
    a = await _named(session, make_user, Role.STAFF, "Arun")
    b = await _named(session, make_user, Role.STAFF, "Bopha")
    s = await _named(session, make_user, Role.SUPERVISOR, "Sok")
    r = _record
    session.add_all(
        [
            r(a, workplace, "2026-10-01", "morning", "present", check_in="06:40",
              check_out="12:25", early_minutes=20, overtime_minutes=25),
            r(a, workplace, "2026-10-01", "afternoon", "late", check_in="13:10",
              late_minutes=10, checkout="forgot_checkout"),
            r(a, workplace, "2026-10-02", "morning", "absent"),
            r(a, workplace, "2026-09-30", "morning", "present", check_out="12:00"),
            r(b, workplace, "2026-10-05", "morning", "late", check_in="07:15",
              check_out="12:10", late_minutes=15, overtime_minutes=10, corrected=True,
              correction_reason="No GPS", source="correction"),
            r(b, workplace, "2026-10-05", "afternoon", "absent"),
            r(b, workplace, "2026-10-12", "morning", "late", check_in="07:40",
              late_minutes=40, check_out="12:00"),
            r(s, workplace, "2026-10-06", "morning", "present", check_out="12:00"),
            r(s, workplace, "2026-10-06", "afternoon", "absent"),
        ]
    )  # fmt: skip
    await session.commit()
    return a, b, s


PERIODS = {
    "oct": ("2026-10-01", "2026-10-31", "year=2026&month=10"),
    "sep": ("2026-09-01", "2026-09-30", "year=2026&month=9"),
    "year": ("2026-01-01", "2026-12-31", "year=2026"),
}


@pytest.mark.parametrize("key", list(PERIODS), ids=list(PERIODS))
async def test_rows_equal_my_attendance(client, session, clock, team, make_user, key) -> None:
    clock("16:00")
    gm = await _gm(session, make_user)
    start, end, query = PERIODS[key]
    body = await _dash(client, gm, from_=start, to=end)
    for user in team:
        k = await client.get(f"/attendance/users/{user.id}/summary?{query}", headers=auth(gm))
        k = k.json()["kpis"]
        row = _row(body, user)
        assert row["attended"] == k["present"]["total_shifts"]
        assert row["expected"] == k["present"]["total_shifts"] + k["absent"]["total_shifts"]
        assert row["absent"] == k["absent"]["total_shifts"]
        assert (row["late_count"], row["late_minutes"]) == (
            k["late"]["count"],
            k["late"]["minutes"],
        )
        assert row["forgot"] == k["forgot_checkout"]
        assert row["extra_minutes"] == k["extra_minutes"]
        assert row["missing_minutes"] == k["missing_minutes"]
        assert row["balance_minutes"] == k["balance_minutes"]
    # The employee's own My attendance gives the same figures.
    a = team[0]
    mine = (await client.get(f"/attendance/me/summary?{query}", headers=auth(a))).json()["kpis"]
    assert _row(body, a)["balance_minutes"] == mine["balance_minutes"]


async def test_kpis_and_sections(client, session, clock, team, make_user) -> None:
    clock("16:00")
    gm = await _gm(session, make_user)
    body = await _dash(client, gm, from_="2026-10-01", to="2026-10-31")
    k = body["kpis"]
    # Arun 2 + 1 absent, Bopha 2 + 1 absent, Sok 1 + 1 absent.
    assert (k["expected"], k["attended"], k["absent"]) == (8, 5, 3)
    assert k["attendance_rate"] == 62.5
    assert (k["late"], k["late_minutes"], k["avg_late_minutes"]) == (3, 65, 21.7)
    assert k["lateness_rate"] == 60.0
    assert (k["forgot"], k["forgot_checkout_rate"]) == (1, 20.0)
    # Absent: morning 300 + afternoon 120 × 2; scheduled: 5 mornings + 3 afternoons.
    assert (k["absent_minutes"], k["scheduled_minutes"]) == (540, 5 * 300 + 3 * 120)
    assert k["absence_rate"] == round(540 * 100 / 1860, 1)
    assert k["balance_minutes"] == k["extra_minutes"] - k["missing_minutes"]
    assert body["period"] == {
        "start": "2026-10-01",
        "end": "2026-10-31",
        "days": 31,
        "bucket": "day",
        "today": "2026-10-13",
    }
    # Daily buckets up to today; 1 Oct: 2 expected, 2 attended, 1 late.
    trend = {p["start"]: p for p in body["trend"]}
    assert len(trend) == 13
    assert (trend["2026-10-01"]["attendance_rate"], trend["2026-10-01"]["lateness_rate"]) == (
        100.0,
        50.0,
    )
    assert trend["2026-10-03"]["attendance_rate"] is None
    heat = {(c["weekday"], c["shift_code"]): c for c in body["heatmap"]}
    assert len(heat) == 14
    # Mondays (5 and 12 Oct), morning: 2 late.
    assert heat[(1, "morning")] == {
        "weekday": 1,
        "shift_code": "morning",
        "expected": 2,
        "late": 2,
        "absent": 0,
        "rate": 100.0,
    }
    buckets = {b["key"]: b["count"] for b in body["lateness_buckets"]}
    assert buckets == {"1-5": 0, "6-15": 2, "16-30": 0, "31-44": 1, "45+": 0}
    roles = {g["role"]: g for g in body["by_role"]}
    assert (roles["staff"]["expected"], roles["supervisor"]["expected"]) == (6, 2)
    assert [w["name"] for w in body["by_workplace"]] == ["Mean Chey"]
    assert body["data_quality"]["corrections"] == 1
    assert [e["user"]["full_name"] for e in body["employees"]] == ["Sok", "Arun", "Bopha"]


async def test_weekly_trend(client, session, clock, team, make_user) -> None:
    clock("16:00")
    gm = await _gm(session, make_user)
    body = await _dash(client, gm, from_="2026-08-01", to="2026-10-31")
    assert body["period"]["bucket"] == "week"
    starts = [p["start"] for p in body["trend"]]
    # Clipped to `from` (a Saturday), then Mondays up to this week.
    assert starts[0] == "2026-08-01" and starts[1] == "2026-08-03"
    assert starts[-1] == "2026-10-12" and body["trend"][-1]["end"] == "2026-10-13"


# --- What counts as expected ---------------------------------------------------------------------


async def _tick(now):
    return await scheduler.run_tick(now, app.state.telegram)


async def test_expected_excludes_days_off(client, session, clock, workplace, make_user) -> None:
    """The scheduler over Mon 5 – Fri 9 Oct; a holiday on Wed 7 Oct. Each employee's expected
    shifts are what My attendance counts."""
    x = await _named(session, make_user, Role.STAFF, "Xay")  # every day
    y = await _named(session, make_user, Role.STAFF, "Yen")  # own weekdays Mon–Tue
    z = await _named(session, make_user, Role.STAFF, "Zin")  # starts Thu 8 Oct
    w = await _named(session, make_user, Role.SUPERVISOR, "Wat")  # untracked Tue 6 – Thu 8
    await session.execute(
        update(User).where(User.id == z.id).values(attendance_start_date=date(2026, 10, 8))
    )
    session.add_all(
        [
            AttendanceHoliday(
                name_km="ថ្ងៃឈប់", name_en="Day off", start_date=date(2026, 10, 7),
                end_date=date(2026, 10, 7), scope="all",
            ),
            AttendanceEmployeeOverride(
                user_id=y.id, effective_from=date(2026, 10, 1), weekdays=[1, 2]
            ),
            AttendanceUntrackedPeriod(
                user_id=w.id, from_date=date(2026, 10, 6), to_date=date(2026, 10, 8)
            ),
            # Kept corrected records on a holiday / inside the untracked period don't count.
            _record(x, workplace, "2026-10-07", "morning", "present", check_out="12:00",
                    corrected=True, correction_reason="Came anyway", source="correction"),
            _record(w, workplace, "2026-10-07", "morning", "present", check_out="12:00",
                    corrected=True, correction_reason="Came anyway", source="correction"),
        ]
    )  # fmt: skip
    await session.commit()
    for day in range(5, 10):
        clock(at("16:30", f"2026-10-{day:02d}"))
        await _tick(at("16:30", f"2026-10-{day:02d}"))
    clock(at("16:00", "2026-10-13"))
    gm = await _gm(session, make_user)
    body = await _dash(client, gm, from_="2026-10-05", to="2026-10-09")
    expected = {e["user"]["full_name"]: e["expected"] for e in body["employees"]}
    assert expected == {"Wat": 4, "Xay": 8, "Yen": 4, "Zin": 4}
    assert body["kpis"]["attended"] == 0
    month = (await _dash(client, gm, from_="2026-10-01", to="2026-10-31"))["employees"]
    for user in (x, y, z, w):
        k = (
            await client.get(
                f"/attendance/users/{user.id}/summary?year=2026&month=10", headers=auth(gm)
            )
        ).json()["kpis"]
        row = next(e for e in month if e["user"]["id"] == str(user.id))
        assert row["expected"] == k["present"]["total_shifts"] + k["absent"]["total_shifts"]


async def test_absent_cutoff(client, session, clock, workplace, make_user) -> None:
    staff = await _named(session, make_user, Role.STAFF, "Dara")
    gm = await _gm(session, make_user)
    clock("07:30")  # before the morning cutoff (07:45)
    await _tick(at("07:30"))
    body = await _dash(client, gm, from_="2026-10-13", to="2026-10-13")
    assert body["kpis"]["expected"] == 0 and _row(body, staff)["expected"] == 0
    morning = body["today"]["shifts"][0]
    assert (morning["code"], morning["status"]) == ("morning", "open")
    assert (morning["expected"], morning["not_yet"], morning["absent"]) == (1, 1, 0)
    clock("07:46")
    await _tick(at("07:46"))
    body = await _dash(client, gm, from_="2026-10-13", to="2026-10-13")
    assert (body["kpis"]["expected"], body["kpis"]["absent"]) == (1, 1)
    morning = body["today"]["shifts"][0]
    assert (morning["status"], morning["absent"], morning["not_yet"]) == ("in_progress", 1, 0)
    assert body["today"]["shifts"][1]["status"] == "upcoming"


async def test_business_timezone(client, session, clock, workplace, make_user) -> None:
    """A check-in at 23:30 UTC (06:30 in Phnom Penh) belongs to the next day."""
    staff = await _named(session, make_user, Role.STAFF, "Dara")
    gm = await _gm(session, make_user)
    clock(datetime(2026, 10, 12, 23, 30, tzinfo=UTC))
    r = await client.post("/attendance/check-in", json=position(), headers=auth(staff))
    assert r.status_code == 200, r.text
    clock("09:00")
    assert (await _dash(client, gm, from_="2026-10-13", to="2026-10-13"))["kpis"]["attended"] == 1
    assert (await _dash(client, gm, from_="2026-10-12", to="2026-10-12"))["kpis"]["attended"] == 0


# --- Access --------------------------------------------------------------------------------------


async def test_scope(client, session, clock, team, superadmin, make_user) -> None:
    clock("16:00")
    a, b, sok = team
    gm = await _gm(session, make_user)
    sup = await _named(session, make_user, Role.SUPERVISOR, "Vibol", perms=["attendance.view"])
    everyone = await _dash(client, gm)
    assert {e["user"]["full_name"] for e in everyone["employees"]} == {
        "Arun", "Bopha", "Sok", "Vibol",
    }  # fmt: skip
    # A supervisor: staff and their own row, not other supervisors.
    mine = await _dash(client, sup)
    assert {e["user"]["full_name"] for e in mine["employees"]} == {"Arun", "Bopha", "Vibol"}
    assert {o["user"]["full_name"] for o in mine["employee_options"]} == {
        "Arun", "Bopha", "Vibol",
    }  # fmt: skip
    r = await client.get(URL, params={"employee_ids": [str(a.id), str(sok.id)]}, headers=auth(sup))
    assert_error(r, 403, "FORBIDDEN_SCOPE")
    # Staff have no attendance.view; the superadmin's id is outside everyone's scope.
    assert_error(await client.get(URL, headers=auth(a)), 403, "MISSING_PERMISSION")
    r = await client.get(URL, params={"employee_ids": [str(superadmin.id)]}, headers=auth(gm))
    assert_error(r, 403, "FORBIDDEN_SCOPE")
    as_superadmin = await _dash(client, superadmin)
    assert len(as_superadmin["employees"]) == 4
    for body in (everyone, mine, as_superadmin):
        text = str(body)
        assert str(superadmin.id) not in text and superadmin.full_name not in text
        assert str(gm.id) not in text


async def test_employee_filter_narrows_everything(client, session, clock, team, make_user) -> None:
    clock("16:00")
    a, b, _ = team
    gm = await _gm(session, make_user)
    session.add(
        AuditLog(
            action="attendance.attempt_refused",
            actor_id=a.id,
            target_user_id=a.id,
            details={"action": "check_in", "code": "ATTENDANCE_TOO_FAR", "shift": "morning"},
            created_at=at("07:05", "2026-10-02"),
        )
    )
    await session.commit()
    body = await _dash(client, gm, from_="2026-10-01", to="2026-10-31", employee_ids=[str(b.id)])
    assert [e["user"]["full_name"] for e in body["employees"]] == ["Bopha"]
    assert (body["kpis"]["expected"], body["kpis"]["late"]) == (3, 2)
    assert sum(p["expected"] for p in body["trend"]) == 3
    assert sum(c["expected"] for c in body["heatmap"]) == 3
    assert sum(x["count"] for x in body["lateness_buckets"]) == 2
    assert [g["role"] for g in body["by_role"]] == ["staff"]
    assert body["by_workplace"][0]["employees"] == 1
    assert body["data_quality"]["corrections"] == 1
    assert body["data_quality"]["refused_check_ins"]["total"] == 0
    assert all(s["expected"] == 1 for s in body["today"]["shifts"])
    # The options still list everyone in scope (the UI narrows them by workplace and role).
    assert len(body["employee_options"]) == 3
    both = await _dash(
        client, gm, from_="2026-10-01", to="2026-10-31", employee_ids=[str(a.id), str(b.id)]
    )
    assert both["kpis"]["expected"] == 6
    assert both["data_quality"]["refused_check_ins"]["too_far"] == 1


async def test_role_and_shift_filters(client, session, clock, team, make_user) -> None:
    clock("16:00")
    gm = await _gm(session, make_user)
    sup = await _dash(client, gm, from_="2026-10-01", to="2026-10-31", role="supervisor")
    assert [e["user"]["full_name"] for e in sup["employees"]] == ["Sok"]
    morning = await _dash(client, gm, from_="2026-10-01", to="2026-10-31", shift="morning")
    assert morning["kpis"]["expected"] == 5
    assert {c["shift_code"] for c in morning["heatmap"]} == {"morning"}
    assert [s["code"] for s in morning["today"]["shifts"]] == ["morning"]


# --- Sections ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("minutes", "key"),
    [(1, "1-5"), (5, "1-5"), (6, "6-15"), (15, "6-15"), (16, "16-30"), (30, "16-30"),
     (31, "31-44"), (44, "31-44"), (45, "45+")],
    ids=["1", "5", "6", "15", "16", "30", "31", "44", "45"],
)  # fmt: skip
def test_lateness_bucket(minutes, key) -> None:
    assert bucket_of(minutes) == key


async def test_lateness_buckets_from_records(client, session, clock, workplace, make_user) -> None:
    clock("16:00")
    gm = await _gm(session, make_user)
    staff = await _named(session, make_user, Role.STAFF, "Dara")
    session.add_all(
        [
            _record(staff, workplace, f"2026-10-{i + 1:02d}", "morning", "late",
                    check_in=f"07:{m:02d}", late_minutes=m)
            for i, m in enumerate((5, 6, 15, 16, 30, 31, 44))
        ]
    )  # fmt: skip
    await session.commit()
    body = await _dash(client, gm, from_="2026-10-01", to="2026-10-31")
    assert {b["key"]: b["count"] for b in body["lateness_buckets"]} == {
        "1-5": 1, "6-15": 2, "16-30": 2, "31-44": 2, "45+": 0,
    }  # fmt: skip


async def test_needs_attention(client, session, clock, workplace, make_user) -> None:
    clock("16:00")
    gm = await _gm(session, make_user)
    staff = []
    for n in range(7):  # n absents → score 2n
        u = await _named(session, make_user, Role.STAFF, f"Staff {n}")
        staff.append(u)
        session.add_all(
            [_record(u, workplace, f"2026-10-{d + 1:02d}", "morning", "absent") for d in range(n)]
        )
    await session.commit()
    body = await _dash(client, gm, from_="2026-10-01", to="2026-10-31")
    flagged = {e["user"]["full_name"] for e in body["employees"] if e["needs_attention"]}
    assert flagged == {f"Staff {n}" for n in (2, 3, 4, 5, 6)}
    assert _row(body, staff[0])["score"] == 0
    # Fewer than five with a score: only those; a score of 0 is never flagged.
    few = await _dash(
        client, gm, from_="2026-10-01", to="2026-10-31",
        employee_ids=[str(staff[0].id), str(staff[1].id)],
    )  # fmt: skip
    assert [e["needs_attention"] for e in few["employees"]] == [False, True]


async def test_refused_check_ins(client, session, clock, workplace, make_user) -> None:
    """Refused attempts are the audit entries `attendance.attempt_refused` (no extra table)."""
    staff = await _named(session, make_user, Role.STAFF, "Dara")
    gm = await _gm(session, make_user)
    clock("06:50")
    r = await client.post("/attendance/check-in", json=position(500), headers=auth(staff))
    assert_error(r, 422, "ATTENDANCE_TOO_FAR")
    clock("05:00")
    r = await client.post("/attendance/check-in", json=position(), headers=auth(staff))
    assert_error(r, 409, "ATTENDANCE_TOO_EARLY")
    # Audit times are the real clock's: move them onto the test's day.
    await session.execute(
        update(AuditLog)
        .where(AuditLog.action == "attendance.attempt_refused")
        .values(created_at=at("06:50"))
    )
    session.add(  # refused for accuracy before migration 0027
        AuditLog(
            action="attendance.attempt_refused",
            target_user_id=staff.id,
            details={"action": "check_in", "code": "ATTENDANCE_LOCATION_INACCURATE"},
            created_at=at("06:45", "2026-10-02"),
        )
    )
    await session.commit()
    clock("16:00")
    body = await _dash(client, gm)
    assert body["data_quality"]["refused_check_ins"] == {
        "too_far": 1,
        "poor_gps": 1,
        "other": 1,
        "total": 3,
    }


# --- Validation ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end", "ok"),
    [("2026-01-01", "2027-01-01", True), ("2026-01-01", "2027-01-02", False),
     ("2026-10-10", "2026-10-09", False), ("2026-10-10", "2026-10-10", True)],
    ids=["366d", "367d", "reversed", "one-day"],
)  # fmt: skip
async def test_range(client, session, clock, make_user, start, end, ok) -> None:
    clock("16:00")
    gm = await _gm(session, make_user)
    r = await client.get(URL, params={"from": start, "to": end}, headers=auth(gm))
    if ok:
        assert r.status_code == 200, r.text
    else:
        assert_error(r, 422, "VALIDATION_ERROR")


async def test_defaults_to_this_month(client, session, clock, make_user) -> None:
    clock("16:00")
    gm = await _gm(session, make_user)
    period = (await _dash(client, gm))["period"]
    assert (period["start"], period["end"]) == ("2026-10-01", "2026-10-31")
