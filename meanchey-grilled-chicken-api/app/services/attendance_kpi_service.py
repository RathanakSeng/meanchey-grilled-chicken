"""Which attendance records count for an employee over a period: the one calculation behind
My attendance (`attendance_service._summary`) and the dashboard (`attendance_dashboard_service`).

`load_period` loads, for any number of employees at once (a fixed number of queries, never one
per employee or per day), their records in [start, end], every workplace, and the days resolver
(schedule versions, holidays, the employees' overrides and holiday exceptions). Then:

- a record's day is evaluated at the workplace of that day's first record (records keep it),
  else the employee's current workplace, with the employee's own schedule (`Days.resolve`);
- **records on days off** (kept corrected ones) and **days inside an untracked period** don't
  count; everything else does, with its snapshot times and stored minutes (`summary.kpis`).

Only recorded shifts count: a check-in, or the automatic absent the scheduler writes at the
cutoff (start + absent after). So a shift counts once its outcome is known, never before.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.attendance import summary as summ
from app.attendance.days import DayOff, Days, load_days
from app.attendance.tracking import in_period
from app.models import AttendanceRecord, AttendanceWorkplace, User


@dataclass
class PeriodData:
    start: date
    end: date
    calendar: Days
    # Every workplace (archived too: old records keep theirs), and the active default.
    workplaces: dict[uuid.UUID, AttendanceWorkplace]
    default: AttendanceWorkplace | None
    users: dict[uuid.UUID, User]
    # Per employee, by date then scheduled start.
    records: dict[uuid.UUID, list[AttendanceRecord]]

    def current(self, user: User) -> AttendanceWorkplace | None:
        """Where the employee checks in: their workplace while active, else the default (the
        same rule as `workplaces.user_workplace`)."""
        w = self.workplaces.get(user.workplace_id) if user.workplace_id else None
        return w if w is not None and w.is_active else self.default

    def off_on(self, user: User, day: date) -> DayOff | None:
        """At the workplace of that day's records (they keep it), else the current one."""
        recorded = [r for r in self.records.get(user.id, []) if r.work_date == day]
        return self._off(user, day, recorded)

    def _off(self, user: User, day: date, recorded: list[AttendanceRecord]) -> DayOff | None:
        first = min(recorded, key=lambda r: r.scheduled_start) if recorded else None
        if first is not None and first.workplace_id in self.calendar.workplaces:
            wid: uuid.UUID | None = first.workplace_id
        else:
            current = self.current(user)
            wid = current.id if current is not None else None
        return self.calendar.day_off(wid, day, user.id) if wid is not None else None

    def offs(self, user: User) -> dict[date, DayOff | None]:
        """The day off (or None) of every date the employee has records on."""
        by_day: dict[date, list[AttendanceRecord]] = {}
        for r in self.records.get(user.id, []):
            by_day.setdefault(r.work_date, []).append(r)
        return {d: self._off(user, d, rs) for d, rs in by_day.items()}

    def counted(self, user: User) -> list[AttendanceRecord]:
        """The records that count: not on a day off, not inside an untracked period."""
        offs = self.offs(user)
        periods = user.attendance_periods
        return [
            r
            for r in self.records.get(user.id, [])
            if offs[r.work_date] is None and not in_period(periods, r.work_date)
        ]


async def load_period(
    session: AsyncSession, users: Sequence[User], start: date, end: date
) -> PeriodData:
    ids = [u.id for u in users]
    workplaces = {w.id: w for w in await session.scalars(select(AttendanceWorkplace))}
    default = next((w for w in workplaces.values() if w.is_default and w.is_active), None)
    records: dict[uuid.UUID, list[AttendanceRecord]] = {}
    if ids:
        for r in await session.scalars(
            select(AttendanceRecord)
            .where(
                AttendanceRecord.user_id.in_(ids),
                AttendanceRecord.work_date >= start,
                AttendanceRecord.work_date <= end,
            )
            .order_by(AttendanceRecord.work_date, AttendanceRecord.scheduled_start)
        ):
            records.setdefault(r.user_id, []).append(r)
    calendar = await load_days(session, list(workplaces.values()), start, end, ids)
    return PeriodData(
        start=start,
        end=end,
        calendar=calendar,
        workplaces=workplaces,
        default=default,
        users={u.id: u for u in users},
        records=records,
    )


def employee_kpis(
    data: PeriodData, user: User, shift_codes: Sequence[str], shift: str | None = None
) -> summ.Kpis:
    """The employee's KPIs over the period (optionally one shift only)."""
    counted = data.counted(user)
    if shift is not None:
        counted = [r for r in counted if r.shift_code == shift]
    return summ.kpis(counted, shift_codes)
