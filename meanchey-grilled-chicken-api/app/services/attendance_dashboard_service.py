"""The attendance dashboard (`GET /attendance/dashboard`, docs/FEATURES.md §22.18).

Every per-employee figure is My attendance's: the records that count come from
`attendance_kpi_service.load_period` and the numbers from `summary.kpis`, so a dashboard row
equals the employee's My attendance KPIs for the same period. The sections only add up those
records (no second calculation).

- **Scope** (`attendance.view`): the corrections scope (GM / superadmin → staff and supervisors,
  a supervisor → staff) plus a tracked viewer's own row (a supervisor). The superadmin and the
  general managers are never tracked, so never listed. An `employee_ids` entry outside the scope
  → `403 FORBIDDEN_SCOPE` (nothing is dropped silently).
- **Filters:** the workplace is the employee's current one (their records elsewhere still count
  for them); `role`; `shift` keeps that shift's records only; `employee_ids` narrows every
  section.
- **Queries:** a fixed number per request (users, records, workplaces, versions, holidays,
  overrides, exceptions, requests, refused attempts, today's day view), never one per employee
  or per day.
"""

import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.attendance import clock
from app.attendance import summary as summ
from app.attendance import windows as win
from app.attendance.workplaces import DEFAULT_SHIFTS, TRACKED_ROLES
from app.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.models import (
    AttendanceRecord,
    AttendanceRequest,
    AttendanceWorkplace,
    AuditLog,
    Role,
    User,
)
from app.models.attendance import SHIFT_CODES
from app.permissions.hierarchy import MANAGEABLE_ROLES
from app.schemas.attendance import UserWorkplace
from app.schemas.attendance_dashboard import (
    DashboardBucket,
    DashboardDataQuality,
    DashboardEmployee,
    DashboardEmployeeOption,
    DashboardGroup,
    DashboardHeatCell,
    DashboardKpis,
    DashboardOut,
    DashboardPeriod,
    DashboardRefused,
    DashboardRequests,
    DashboardShiftName,
    DashboardToday,
    DashboardTodayShift,
    DashboardTrendPoint,
)
from app.schemas.common import UserRef
from app.services import attendance_kpi_service as kpi_svc
from app.services import attendance_service as svc

MAX_DAYS = 366
# Longer ranges get weekly trend buckets.
DAILY_MAX_DAYS = 62
ATTENTION_TOP = 5
REFUSED_ACTION = "attendance.attempt_refused"
TOO_FAR = ErrorCode.ATTENDANCE_TOO_FAR.value
# Refused for GPS accuracy until migration 0027 (the code is gone; old audit entries keep it).
POOR_GPS = "ATTENDANCE_LOCATION_INACCURATE"
BUCKETS = (("1-5", 5), ("6-15", 15), ("16-30", 30), ("31-44", 44))

PHASE_STATUS = {
    "upcoming": "upcoming",
    "check_in_open": "open",
    "in_progress": "in_progress",
    "check_out_open": "in_progress",
    "closed": "ended",
}


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator * 100 / denominator, 1) if denominator else None


def _query_error(field: str, msg: str) -> AppError:
    return AppError(
        422,
        ErrorCode.VALIDATION_ERROR,
        msg,
        {"fields": [{"loc": ["query", field], "type": "value_error", "msg": msg}]},
    )


def _month_end(day: date) -> date:
    nxt = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return nxt - timedelta(days=1)


def resolve_period(start: date | None, end: date | None, today: date) -> tuple[date, date]:
    """Default: this month. One bound alone: its month. `to` < `from` or more than 366 days →
    VALIDATION_ERROR."""
    if start is None and end is None:
        start, end = today.replace(day=1), _month_end(today)
    elif start is None:
        assert end is not None
        start = end.replace(day=1)
    elif end is None:
        end = _month_end(start)
    if end < start:
        raise _query_error("to", "`to` can't be before `from`")
    if (end - start).days + 1 > MAX_DAYS:
        raise _query_error("to", f"The period can be at most {MAX_DAYS} days")
    return start, end


def bucket_of(minutes: int) -> str:
    for key, top in BUCKETS:
        if minutes <= top:
            return key
    return "45+"


@dataclass
class _Row:
    user: User
    workplace: AttendanceWorkplace | None
    k: summ.Kpis
    counted: list[AttendanceRecord]

    @property
    def expected(self) -> int:
        return self.k.present.total_shifts + self.k.absent.total_shifts

    @property
    def attended(self) -> int:
        return self.k.present.total_shifts

    @property
    def score(self) -> int:
        return self.k.absent.total_shifts * 2 + self.k.late.count + self.k.forgot_checkout


def _group(rows: list[_Row], **key: object) -> DashboardGroup:
    expected = sum(r.expected for r in rows)
    attended = sum(r.attended for r in rows)
    return DashboardGroup(
        **key,  # type: ignore[arg-type]
        employees=len(rows),
        expected=expected,
        attended=attended,
        late=sum(r.k.late.count for r in rows),
        absent=sum(r.k.absent.total_shifts for r in rows),
        attendance_rate=_rate(attended, expected),
    )


def _trend_buckets(start: date, end: date, today: date) -> tuple[str, list[tuple[date, date]]]:
    kind = "week" if (end - start).days + 1 > DAILY_MAX_DAYS else "day"
    last = min(end, today)
    out: list[tuple[date, date]] = []
    if kind == "day":
        d = start
        while d <= last:
            out.append((d, d))
            d += timedelta(days=1)
    else:
        monday = start - timedelta(days=start.isoweekday() - 1)
        while monday <= last:
            out.append((max(monday, start), min(monday + timedelta(days=6), last)))
            monday += timedelta(days=7)
    return kind, out


async def dashboard(
    session: AsyncSession,
    viewer: User,
    start: date | None,
    end: date | None,
    workplace_id: uuid.UUID | None = None,
    role: Role | None = None,
    shift: str | None = None,
    employee_ids: list[uuid.UUID] | None = None,
) -> DashboardOut:
    zone = svc.tz()
    now = clock.now()
    today = win.work_date(now, zone)
    start, end = resolve_period(start, end, today)

    # --- Scope and filters ---
    roles = MANAGEABLE_ROLES[viewer.role] & TRACKED_ROLES
    own = viewer.role in TRACKED_ROLES
    in_scope = or_(User.role.in_(roles), User.id == viewer.id) if own else User.role.in_(roles)
    scoped = list(await session.scalars(select(User).where(in_scope)))
    wanted = set(employee_ids or ())
    if wanted - {u.id for u in scoped}:
        raise AppError(403, ErrorCode.FORBIDDEN_SCOPE, "Target user is outside your scope")
    if workplace_id is not None and await session.get(AttendanceWorkplace, workplace_id) is None:
        raise AppError(404, ErrorCode.ATTENDANCE_WORKPLACE_NOT_FOUND, "Workplace not found")

    data = await kpi_svc.load_period(session, scoped, start, end)
    period_end = win.local(end + timedelta(days=1), win.DAY_START, zone)
    # Listed: active employees whose attendance exists by the end of the period, and anyone
    # with records in it (an employee deactivated since).
    candidates = [
        u
        for u in scoped
        if data.records.get(u.id)
        or (
            u.is_active
            and u.created_at < period_end
            and (u.attendance_start_date is None or u.attendance_start_date <= end)
        )
    ]
    candidates.sort(key=lambda u: (u.role != Role.SUPERVISOR, u.full_name.casefold(), u.id))

    def keep(u: User, by_workplace: bool = True) -> bool:
        current = data.current(u)
        return (
            (role is None or u.role == role)
            and (not wanted or u.id in wanted)
            and (
                not by_workplace or workplace_id is None or (current and current.id == workplace_id)
            )
        )

    listed = [u for u in candidates if keep(u)]
    codes = list(SHIFT_CODES)
    rows: list[_Row] = []
    for u in listed:
        counted = data.counted(u)
        if shift is not None:
            counted = [r for r in counted if r.shift_code == shift]
        rows.append(_Row(u, data.current(u), summ.kpis(counted, codes), counted))

    # --- Requests submitted in the period ---
    ids = [u.id for u in listed]
    period_start = win.local(start, win.DAY_START, zone)
    requests: list[AttendanceRequest] = (
        list(
            await session.scalars(
                select(AttendanceRequest)
                .where(
                    AttendanceRequest.user_id.in_(ids),
                    AttendanceRequest.submitted_at >= period_start,
                    AttendanceRequest.submitted_at < period_end,
                )
                .order_by(AttendanceRequest.submitted_at)
            )
        )
        if ids
        else []
    )
    request_counts = Counter(r.status for r in requests)
    pending_of = Counter(r.user_id for r in requests if r.status == "pending")
    latest_of = {r.user_id: r.status for r in requests}  # ordered: the last one wins

    # --- KPIs ---
    expected = sum(r.expected for r in rows)
    attended = sum(r.attended for r in rows)
    late = sum(r.k.late.count for r in rows)
    late_minutes = sum(r.k.late.minutes for r in rows)
    forgot = sum(r.k.forgot_checkout for r in rows)
    absent_minutes = sum(r.k.absent.minutes for r in rows)
    scheduled = sum(r.k.scheduled_minutes for r in rows)
    extra = sum(r.k.extra_minutes for r in rows)
    missing = sum(r.k.missing_minutes for r in rows)
    kpis = DashboardKpis(
        expected=expected,
        attended=attended,
        attendance_rate=_rate(attended, expected),
        absent=sum(r.k.absent.total_shifts for r in rows),
        absent_minutes=absent_minutes,
        scheduled_minutes=scheduled,
        absence_rate=_rate(absent_minutes, scheduled),
        late=late,
        late_minutes=late_minutes,
        lateness_rate=_rate(late, attended),
        avg_late_minutes=round(late_minutes / late, 1) if late else None,
        forgot=forgot,
        forgot_checkout_rate=_rate(forgot, attended),
        extra_minutes=extra,
        missing_minutes=missing,
        balance_minutes=extra - missing,
        requests=DashboardRequests(
            pending=request_counts["pending"],
            approved=request_counts["approved"],
            rejected=request_counts["rejected"],
        ),
    )

    # --- Trend, heatmap, lateness buckets (over the counted records) ---
    counted_all = [rec for r in rows for rec in r.counted]
    kind, spans = _trend_buckets(start, end, today)
    index = {}
    for i, (a, b) in enumerate(spans):
        d = a
        while d <= b:
            index[d] = i
            d += timedelta(days=1)
    tally = [[0, 0, 0] for _ in spans]  # expected, attended, late
    heat: dict[tuple[int, str], list[int]] = {
        (wd, c): [0, 0, 0] for wd in range(1, 8) for c in codes
    }  # expected, late, absent
    late_buckets = Counter()
    for rec in counted_all:
        absent = rec.status == "absent"
        if (i := index.get(rec.work_date)) is not None:
            tally[i][0] += 1
            tally[i][1] += 0 if absent else 1
            tally[i][2] += rec.status == "late"
        cell = heat[(rec.work_date.isoweekday(), rec.shift_code)]
        cell[0] += 1
        cell[1] += rec.status == "late"
        cell[2] += absent
        if rec.status == "late":
            late_buckets[bucket_of(rec.late_minutes)] += 1
    trend = [
        DashboardTrendPoint(
            start=a,
            end=b,
            expected=t[0],
            attended=t[1],
            late=t[2],
            attendance_rate=_rate(t[1], t[0]),
            lateness_rate=_rate(t[2], t[1]),
        )
        for (a, b), t in zip(spans, tally, strict=True)
    ]
    heatmap = [
        DashboardHeatCell(
            weekday=wd,
            shift_code=c,  # type: ignore[arg-type]
            expected=v[0],
            late=v[1],
            absent=v[2],
            rate=_rate(v[1] + v[2], v[0]),
        )
        for (wd, c), v in heat.items()
        if shift is None or c == shift
    ]
    lateness = [
        DashboardBucket(key=k, count=late_buckets[k])  # type: ignore[arg-type]
        for k in (*(b[0] for b in BUCKETS), "45+")
    ]

    # --- Breakdowns ---
    by_wp: dict[uuid.UUID | None, list[_Row]] = {}
    for r in rows:
        by_wp.setdefault(r.workplace.id if r.workplace else None, []).append(r)
    by_workplace = [
        _group(
            group,
            id=wid,
            name=data.workplaces[wid].name if wid in data.workplaces else None,
        )
        for wid, group in sorted(
            by_wp.items(),
            key=lambda kv: (
                not (kv[0] in data.workplaces and data.workplaces[kv[0]].is_default),
                (data.workplaces[kv[0]].name.casefold() if kv[0] in data.workplaces else ""),
            ),
        )
    ]
    by_role = [
        _group([r for r in rows if r.user.role == rl], role=rl)
        for rl in (Role.STAFF, Role.SUPERVISOR)
        if any(r.user.role == rl for r in rows)
    ]

    # --- Employees ---
    ranked = sorted(
        (r for r in rows if r.score > 0),
        key=lambda r: (-r.score, r.user.full_name.casefold(), r.user.id),
    )
    attention = {r.user.id for r in ranked[:ATTENTION_TOP]}
    employees = [
        DashboardEmployee(
            user=UserRef.model_validate(r.user),
            role=r.user.role,
            workplace=UserWorkplace(id=r.workplace.id, name=r.workplace.name)
            if r.workplace
            else None,
            expected=r.expected,
            attended=r.attended,
            late_count=r.k.late.count,
            late_minutes=r.k.late.minutes,
            absent=r.k.absent.total_shifts,
            forgot=r.k.forgot_checkout,
            extra_minutes=r.k.extra_minutes,
            missing_minutes=r.k.missing_minutes,
            balance_minutes=r.k.balance_minutes,
            attendance_rate=_rate(r.attended, r.expected),
            pending_requests=pending_of[r.user.id],
            latest_request_status=latest_of.get(r.user.id),  # type: ignore[arg-type]
            score=r.score,
            needs_attention=r.user.id in attention,
        )
        for r in rows
    ]

    # --- Data quality ---
    corrections = sum(
        1
        for u in listed
        for rec in data.records.get(u.id, [])
        if rec.corrected and (shift is None or rec.shift_code == shift)
    )
    refused: Counter[str] = Counter()
    if ids:
        conditions = [
            AuditLog.action == REFUSED_ACTION,
            AuditLog.target_user_id.in_(ids),
            AuditLog.created_at >= period_start,
            AuditLog.created_at < period_end,
            AuditLog.details["action"].astext == "check_in",
        ]
        if shift is not None:
            conditions.append(AuditLog.details["shift"].astext == shift)
        code = AuditLog.details["code"].astext
        for value, count in await session.execute(
            select(code, func.count()).where(and_(*conditions)).group_by(code)
        ):
            refused[value or ""] += count
    total = sum(refused.values())
    data_quality = DashboardDataQuality(
        corrections=corrections,
        refused_check_ins=DashboardRefused(
            too_far=refused[TOO_FAR],
            poor_gps=refused[POOR_GPS],
            other=total - refused[TOO_FAR] - refused[POOR_GPS],
            total=total,
        ),
    )

    # --- Today (ignores the period; the other filters apply) ---
    today_ids = {u.id for u in candidates if keep(u, by_workplace=False)}
    day = await svc.day_view(
        session, viewer, today, workplace_id, only=today_ids, include_self=True
    )
    today_out = DashboardToday(
        date=today,
        day_off=day.day_off is not None,
        shifts=[
            DashboardTodayShift(
                code=s.code,
                name_km=s.name_km,
                name_en=s.name_en,
                start=s.start.astimezone(zone).strftime("%H:%M"),
                end=s.end.astimezone(zone).strftime("%H:%M"),
                status=PHASE_STATUS[s.phase],  # type: ignore[arg-type]
                expected=s.kpis.expected,
                checked_in=s.kpis.present + s.kpis.late,
                late=s.kpis.late,
                absent=s.kpis.absent,
                not_yet=s.kpis.not_yet,
                no_record=s.kpis.no_record,
            )
            for s in day.shifts
            if shift is None or s.code == shift
        ],
    )

    # --- Options and names ---
    names = {s["code"]: (s["name_km"], s["name_en"]) for s in DEFAULT_SHIFTS}
    if data.default is not None:
        names.update(
            {
                d.code: (d.name_km, d.name_en)
                for d in data.calendar.schedule(data.default.id, today).defs
            }
        )
    return DashboardOut(
        timezone=get_settings().business_timezone,
        server_time=now.astimezone(zone),
        period=DashboardPeriod(
            start=start, end=end, days=(end - start).days + 1, bucket=kind, today=today
        ),  # type: ignore[arg-type]
        kpis=kpis,
        today=today_out,
        trend=trend,
        heatmap=heatmap,
        lateness_buckets=lateness,
        by_workplace=by_workplace,
        by_role=by_role,
        employees=employees,
        data_quality=data_quality,
        shifts=[
            DashboardShiftName(code=c, name_km=names[c][0], name_en=names[c][1])  # type: ignore[arg-type]
            for c in codes
            if c in names
        ],
        workplace_options=[
            UserWorkplace(id=w.id, name=w.name)
            for w in sorted(
                (w for w in data.workplaces.values() if w.is_active),
                key=lambda w: (not w.is_default, w.name.casefold()),
            )
        ],
        employee_options=[
            DashboardEmployeeOption(
                user=UserRef.model_validate(u),
                role=u.role,
                workplace_id=(c.id if (c := data.current(u)) else None),
            )
            for u in candidates
        ],
    )
