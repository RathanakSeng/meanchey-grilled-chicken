"""The attendance dashboard (`GET /attendance/dashboard`): one source of truth with My
attendance, what counts as expected (holidays, own schedules, start dates, untracked periods,
the absent cutoff), the business time zone, scope, filters, the KPIs and the previous period,
the heatmap and who is behind each cell, early leave, and range validation."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import update

from app.attendance import scheduler
from app.main import app
from app.models import (
    AttendanceEmployeeOverride,
    AttendanceHoliday,
    AttendanceUntrackedPeriod,
    Role,
    User,
)
from app.services.attendance_dashboard_service import previous_period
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
    assert k["balance_minutes"] == k["extra_minutes"] - k["missing_minutes"]
    assert body["period"] == {
        "start": "2026-10-01",
        "end": "2026-10-31",
        "days": 31,
        "today": "2026-10-13",
    }
    heat = {(c["weekday"], c["shift_code"]): c for c in body["heatmap"]}
    assert len(heat) == 14
    # Mondays (5 and 12 Oct), morning: 2 late.
    monday = dict(heat[(1, "morning")])
    assert [e["user"]["full_name"] for e in monday.pop("employees")] == ["Bopha"]
    assert monday == {
        "weekday": 1,
        "shift_code": "morning",
        "expected": 2,
        "late": 2,
        "absent": 0,
        "rate": 100.0,
    }
    assert [e["user"]["full_name"] for e in body["employees"]] == ["Sok", "Arun", "Bopha"]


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
    clock("07:46")
    await _tick(at("07:46"))
    body = await _dash(client, gm, from_="2026-10-13", to="2026-10-13")
    assert (body["kpis"]["expected"], body["kpis"]["absent"]) == (1, 1)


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
    body = await _dash(client, gm, from_="2026-10-01", to="2026-10-31", employee_ids=[str(b.id)])
    assert [e["user"]["full_name"] for e in body["employees"]] == ["Bopha"]
    assert (body["kpis"]["expected"], body["kpis"]["late"]) == (3, 2)
    assert sum(c["expected"] for c in body["heatmap"]) == 3
    assert {e["user"]["full_name"] for c in body["heatmap"] for e in c["employees"]} == {"Bopha"}
    # The options still list everyone in scope (the UI narrows them by workplace and role).
    assert len(body["employee_options"]) == 3
    both = await _dash(
        client, gm, from_="2026-10-01", to="2026-10-31", employee_ids=[str(a.id), str(b.id)]
    )
    assert both["kpis"]["expected"] == 6


async def test_role_and_shift_filters(client, session, clock, team, make_user) -> None:
    clock("16:00")
    gm = await _gm(session, make_user)
    sup = await _dash(client, gm, from_="2026-10-01", to="2026-10-31", role="supervisor")
    assert [e["user"]["full_name"] for e in sup["employees"]] == ["Sok"]
    morning = await _dash(client, gm, from_="2026-10-01", to="2026-10-31", shift="morning")
    assert morning["kpis"]["expected"] == 5
    assert {c["shift_code"] for c in morning["heatmap"]} == {"morning"}


# --- Sections ------------------------------------------------------------------------------------


async def test_removed_sections(client, session, clock, team, make_user) -> None:
    clock("16:00")
    body = await _dash(client, await _gm(session, make_user))
    assert set(body) == {
        "timezone", "server_time", "period", "kpis", "previous", "heatmap", "employees",
        "shifts", "workplace_options", "employee_options",
    }  # fmt: skip
    for gone in ("absence_rate", "absent_minutes", "scheduled_minutes", "forgot",
                 "forgot_checkout_rate"):  # fmt: skip
        assert gone not in body["kpis"]
    assert "forgot" in body["employees"][0] and "early_leave" in body["employees"][0]


@pytest.mark.parametrize(
    ("start", "end", "prev"),
    [("2026-10-01", "2026-10-31", ("2026-09-01", "2026-09-30")),
     ("2026-03-01", "2026-03-31", ("2026-02-01", "2026-02-28")),
     ("2026-01-01", "2026-01-31", ("2025-12-01", "2025-12-31")),
     ("2026-08-01", "2026-10-31", ("2026-05-01", "2026-07-31")),
     ("2026-10-12", "2026-10-18", ("2026-10-05", "2026-10-11")),
     ("2026-10-02", "2026-10-06", ("2026-09-27", "2026-10-01")),
     ("2026-10-13", "2026-10-13", ("2026-10-12", "2026-10-12"))],
    ids=["month", "feb", "jan", "3-months", "week", "custom", "one-day"],
)  # fmt: skip
def test_previous_period(start, end, prev) -> None:
    got = previous_period(date.fromisoformat(start), date.fromisoformat(end))
    assert tuple(d.isoformat() for d in got) == prev


PREVIOUS = {
    # (from, to) → the previous period's (expected, attended, late)
    "month": ("2026-10-01", "2026-10-31", (2, 2, 1)),
    "week": ("2026-10-12", "2026-10-18", (4, 2, 1)),
    "custom": ("2026-10-02", "2026-10-06", (3, 3, 1)),
}


@pytest.mark.parametrize("key", list(PREVIOUS), ids=list(PREVIOUS))
async def test_previous_kpis(client, session, clock, workplace, team, make_user, key) -> None:
    """`previous` is the dashboard of the period just before, with the same filters; Zin starts
    on 21 Sep (part-way through September) and counts from then."""
    clock("16:00")
    gm = await _gm(session, make_user)
    zin = await _named(session, make_user, Role.STAFF, "Zin")
    await session.execute(
        update(User).where(User.id == zin.id).values(attendance_start_date=date(2026, 9, 21))
    )
    session.add(
        _record(zin, workplace, "2026-09-22", "morning", "late", check_in="07:10",
                late_minutes=10, check_out="12:00")
    )  # fmt: skip
    await session.commit()
    start, end, (expected, attended, late) = PREVIOUS[key]
    body = await _dash(client, gm, from_=start, to=end)
    prev = body["previous"]
    k = prev["kpis"]
    assert (k["expected"], k["attended"], k["late"]) == (expected, attended, late)
    # The same as asking for that period directly.
    direct = await _dash(client, gm, from_=prev["start"], to=prev["end"])
    assert k == direct["kpis"]
    # Filters apply to it too.
    only = await _dash(client, gm, from_=start, to=end, employee_ids=[str(zin.id)])
    assert only["previous"]["kpis"]["expected"] == (1 if key == "month" else 0)


async def test_heat_employees(client, session, clock, team, make_user) -> None:
    """Each cell lists who was late or absent there; they add up to the cell, and a supervisor
    sees only their scope."""
    clock("16:00")
    gm = await _gm(session, make_user)
    sup = await _named(session, make_user, Role.SUPERVISOR, "Vibol", perms=["attendance.view"])
    for viewer, hidden in ((gm, set()), (sup, {"Sok"})):
        body = await _dash(client, viewer, from_="2026-10-01", to="2026-10-31")
        names = set()
        for c in body["heatmap"]:
            assert sum(e["late"] for e in c["employees"]) == c["late"]
            assert sum(e["absent"] for e in c["employees"]) == c["absent"]
            assert all(e["late"] + e["absent"] > 0 for e in c["employees"])
            names |= {e["user"]["full_name"] for e in c["employees"]}
        assert names == {"Arun", "Bopha", "Sok"} - hidden
    heat = {(c["weekday"], c["shift_code"]): c for c in body["heatmap"]}
    # Monday afternoon (5 Oct): Bopha absent.
    who = heat[(1, "afternoon")]["employees"]
    assert [(e["user"]["full_name"], e["late"], e["absent"]) for e in who] == [("Bopha", 0, 1)]


async def test_early_leave(client, session, clock, workplace, make_user) -> None:
    """A check-out (by correction) before the scheduled end counts as early leave and in the
    score; a check-out at or after the end doesn't."""
    clock("16:00")
    gm = await _gm(session, make_user)
    staff = await _named(session, make_user, Role.STAFF, "Dara")
    session.add_all(
        [
            _record(staff, workplace, "2026-10-01", "morning", "present", check_out="11:20",
                    corrected=True, correction_reason="Sick", source="correction"),
            _record(staff, workplace, "2026-10-02", "morning", "present", check_out="12:00"),
            _record(staff, workplace, "2026-10-05", "morning", "present",
                    checkout="forgot_checkout"),
        ]
    )  # fmt: skip
    await session.commit()
    row = _row(await _dash(client, gm, from_="2026-10-01", to="2026-10-31"), staff)
    assert (row["early_leave"], row["forgot"], row["score"]) == (1, 1, 2)
    assert row["needs_attention"]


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
