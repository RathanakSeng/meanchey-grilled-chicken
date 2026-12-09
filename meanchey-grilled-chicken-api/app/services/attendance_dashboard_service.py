"""The attendance dashboard (`GET /attendance/dashboard`, docs/FEATURES.md §22.18).

Every per-employee figure is My attendance's: the records that count come from
`attendance_kpi_service.load_period` and the numbers from `summary.kpis`, so a dashboard row
equals the employee's My attendance KPIs for the same period. The KPIs, the previous period's
KPIs and the heatmap only add up those records (no second calculation).

- **Scope** (`attendance.view`): the corrections scope (GM / superadmin → staff and supervisors,
  a supervisor → staff) plus a tracked viewer's own row (a supervisor). The superadmin and the
  general managers are never tracked, so never listed. An `employee_ids` entry outside the scope
  → `403 FORBIDDEN_SCOPE` (nothing is dropped silently).
- **Filters:** the workplace is the employee's current one (their records elsewhere still count
  for them); `role`; `shift` keeps that shift's records only; `employee_ids` narrows every
  section.
- **Queries:** a fixed number per request (users, then records, workplaces, versions, holidays,
  overrides, exceptions and requests once for the period and once for the previous one), never
  one per employee or per day.
"""

import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.attendance import clock
from app.attendance import summary as summ
from app.attendance import windows as win
from app.attendance.workplaces import DEFAULT_SHIFTS, TRACKED_ROLES
from app.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.models import AttendanceRecord, AttendanceRequest, AttendanceWorkplace, Role, User
from app.models.attendance import SHIFT_CODES
from app.permissions.hierarchy import MANAGEABLE_ROLES
from app.schemas.attendance import UserWorkplace
from app.schemas.attendance_dashboard import (
    DashboardEmployee,
    DashboardEmployeeOption,
    DashboardHeatCell,
    DashboardHeatEmployee,
    DashboardKpis,
    DashboardOut,
    DashboardPeriod,
    DashboardPrevious,
    DashboardRequests,
    DashboardShiftName,
)
from app.schemas.common import UserRef
from app.services import attendance_kpi_service as kpi_svc
from app.services import attendance_service as svc

MAX_DAYS = 366
ATTENTION_TOP = 5

_rate = summ.rate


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


def previous_period(start: date, end: date) -> tuple[date, date]:
    """The period of the same length just before. Whole months (1st → a month's last day) → the
    same number of months before (October → September); anything else (a week, a custom range)
    → the same number of days ending the day before `start`."""
    if start.day == 1 and end == _month_end(end):
        months = (end.year - start.year) * 12 + end.month - start.month + 1
        first = start
        for _ in range(months):
            first = (first - timedelta(days=1)).replace(day=1)
        return first, start - timedelta(days=1)
    days = (end - start).days + 1
    return start - timedelta(days=days), start - timedelta(days=1)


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
        k = self.k
        return k.absent.total_shifts * 2 + k.late.count + k.forgot_checkout + k.left_early


def _listed(
    scoped: Sequence[User],
    data: kpi_svc.PeriodData,
    end: date,
    keep: Callable[[User, kpi_svc.PeriodData], bool],
) -> list[User]:
    """Active employees whose attendance exists by the end of the period, and anyone with records
    in it (an employee deactivated since), narrowed by the filters; supervisors first."""
    period_end = win.local(end + timedelta(days=1), win.DAY_START, svc.tz())
    out = [
        u
        for u in scoped
        if (
            data.records.get(u.id)
            or (
                u.is_active
                and u.created_at < period_end
                and (u.attendance_start_date is None or u.attendance_start_date <= end)
            )
        )
        and keep(u, data)
    ]
    out.sort(key=lambda u: (u.role != Role.SUPERVISOR, u.full_name.casefold(), u.id))
    return out


def _rows(
    users: list[User], data: kpi_svc.PeriodData, codes: list[str], shift: str | None
) -> list[_Row]:
    rows: list[_Row] = []
    for u in users:
        counted = data.counted(u)
        if shift is not None:
            counted = [r for r in counted if r.shift_code == shift]
        rows.append(_Row(u, data.current(u), summ.kpis(counted, codes), counted))
    return rows


async def _requests(
    session: AsyncSession, ids: list[uuid.UUID], start: date, end: date
) -> list[AttendanceRequest]:
    """Requests of these employees submitted in [start, end] (business days), oldest first."""
    if not ids:
        return []
    zone = svc.tz()
    return list(
        await session.scalars(
            select(AttendanceRequest)
            .where(
                AttendanceRequest.user_id.in_(ids),
                AttendanceRequest.submitted_at >= win.local(start, win.DAY_START, zone),
                AttendanceRequest.submitted_at
                < win.local(end + timedelta(days=1), win.DAY_START, zone),
            )
            .order_by(AttendanceRequest.submitted_at)
        )
    )


def _kpis(rows: list[_Row], requests: list[AttendanceRequest]) -> DashboardKpis:
    expected = sum(r.expected for r in rows)
    attended = sum(r.attended for r in rows)
    late = sum(r.k.late.count for r in rows)
    late_minutes = sum(r.k.late.minutes for r in rows)
    extra = sum(r.k.extra_minutes for r in rows)
    missing = sum(r.k.missing_minutes for r in rows)
    counts = Counter(r.status for r in requests)
    return DashboardKpis(
        expected=expected,
        attended=attended,
        attendance_rate=_rate(attended, expected),
        absent=sum(r.k.absent.total_shifts for r in rows),
        late=late,
        late_minutes=late_minutes,
        lateness_rate=_rate(late, attended),
        avg_late_minutes=round(late_minutes / late, 1) if late else None,
        extra_minutes=extra,
        missing_minutes=missing,
        balance_minutes=extra - missing,
        requests=DashboardRequests(
            pending=counts["pending"], approved=counts["approved"], rejected=counts["rejected"]
        ),
    )


def _heatmap(rows: list[_Row], codes: list[str], shift: str | None) -> list[DashboardHeatCell]:
    """Weekday × shift over the counted records, with who was late / absent in each cell."""
    cells: dict[tuple[int, str], list[int]] = {
        (wd, c): [0, 0, 0] for wd in range(1, 8) for c in codes
    }  # expected, late, absent
    people: dict[tuple[int, str], dict[uuid.UUID, list[int]]] = {key: {} for key in cells}
    users = {r.user.id: r.user for r in rows}
    for row in rows:
        for rec in row.counted:
            key = (rec.work_date.isoweekday(), rec.shift_code)
            late, absent = rec.status == "late", rec.status == "absent"
            cell = cells[key]
            cell[0] += 1
            cell[1] += late
            cell[2] += absent
            if late or absent:
                mine = people[key].setdefault(row.user.id, [0, 0])
                mine[0] += late
                mine[1] += absent
    out: list[DashboardHeatCell] = []
    for (wd, c), v in cells.items():
        if shift is not None and c != shift:
            continue
        who = sorted(
            people[(wd, c)].items(),
            key=lambda kv: (-(kv[1][0] + kv[1][1]), users[kv[0]].full_name.casefold(), kv[0]),
        )
        out.append(
            DashboardHeatCell(
                weekday=wd,
                shift_code=c,  # type: ignore[arg-type]
                expected=v[0],
                late=v[1],
                absent=v[2],
                rate=_rate(v[1] + v[2], v[0]),
                employees=[
                    DashboardHeatEmployee(
                        user=UserRef.model_validate(users[uid]), late=n[0], absent=n[1]
                    )
                    for uid, n in who
                ],
            )
        )
    return out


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
    prev_start, prev_end = previous_period(start, end)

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

    def keep(u: User, data: kpi_svc.PeriodData) -> bool:
        current = data.current(u)
        return (
            (role is None or u.role == role)
            and (not wanted or u.id in wanted)
            and (workplace_id is None or (current is not None and current.id == workplace_id))
        )

    codes = list(SHIFT_CODES)
    data = await kpi_svc.load_period(session, scoped, start, end)
    listed = _listed(scoped, data, end, keep)
    rows = _rows(listed, data, codes, shift)
    requests = await _requests(session, [u.id for u in listed], start, end)
    pending_of = Counter(r.user_id for r in requests if r.status == "pending")
    latest_of = {r.user_id: r.status for r in requests}  # ordered: the last one wins

    # The previous period: the same filters, listing rule and calculation (an employee who
    # started part-way through it counts from their start date, like any period).
    prev = await kpi_svc.load_period(session, scoped, prev_start, prev_end)
    prev_listed = _listed(scoped, prev, prev_end, keep)
    prev_kpis = _kpis(
        _rows(prev_listed, prev, codes, shift),
        await _requests(session, [u.id for u in prev_listed], prev_start, prev_end),
    )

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
            early_leave=r.k.left_early,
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

    # --- Options and names ---
    names = {s["code"]: (s["name_km"], s["name_en"]) for s in DEFAULT_SHIFTS}
    if data.default is not None:
        names.update(
            {
                d.code: (d.name_km, d.name_en)
                for d in data.calendar.schedule(data.default.id, today).defs
            }
        )
    candidates = _listed(scoped, data, end, lambda u, d: True)
    return DashboardOut(
        timezone=get_settings().business_timezone,
        server_time=now.astimezone(zone),
        period=DashboardPeriod(start=start, end=end, days=(end - start).days + 1, today=today),
        kpis=_kpis(rows, requests),
        previous=DashboardPrevious(start=prev_start, end=prev_end, kpis=prev_kpis),
        heatmap=_heatmap(rows, codes, shift),
        employees=employees,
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
