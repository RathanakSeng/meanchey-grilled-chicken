"""`GET /attendance/dashboard`: KPIs (with the previous period's), the weekday × shift heatmap
and one row per employee, over a period and filters (docs/FEATURES.md §22.18).

Rates are percentages with one decimal (0–100), null when their denominator is 0. Minutes are
whole minutes (the UI shows hours)."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

from app.models.enums import Role
from app.schemas.attendance import ShiftCode, UserWorkplace
from app.schemas.common import UserRef

RequestStatus = Literal["pending", "approved", "rejected"]


class DashboardPeriod(BaseModel):
    """`start` / `end`: `from` / `to` as asked (inclusive); `today`: the business date (figures
    never go past it)."""

    start: date
    end: date
    days: int
    today: date


class DashboardRequests(BaseModel):
    pending: int
    approved: int
    rejected: int


class DashboardKpis(BaseModel):
    expected: int  # recorded shifts that count (attended + absent)
    attended: int  # checked in (present + late)
    attendance_rate: float | None  # attended / expected
    absent: int
    late: int
    late_minutes: int
    lateness_rate: float | None  # late / attended (check-ins)
    avg_late_minutes: float | None  # over late check-ins only
    extra_minutes: int
    missing_minutes: int
    balance_minutes: int  # extra - missing (signed)
    requests: DashboardRequests


class DashboardPrevious(BaseModel):
    """The period of the same length just before (whole months → the months before, else the
    same number of days ending the day before `from`), same filters and calculation."""

    start: date
    end: date
    kpis: DashboardKpis


class DashboardHeatEmployee(BaseModel):
    user: UserRef
    late: int
    absent: int


class DashboardHeatCell(BaseModel):
    weekday: int  # ISO: Monday = 1 … Sunday = 7
    shift_code: ShiftCode
    expected: int
    late: int
    absent: int
    rate: float | None  # (late + absent) / expected
    # Who was late or absent there (late + absent > 0), most first; they add up to the cell.
    employees: list[DashboardHeatEmployee]


class DashboardEmployee(BaseModel):
    user: UserRef
    role: Role
    workplace: UserWorkplace | None
    expected: int
    attended: int
    late_count: int
    late_minutes: int
    absent: int
    forgot: int
    early_leave: int  # checked out before the scheduled end
    extra_minutes: int
    missing_minutes: int
    balance_minutes: int
    attendance_rate: float | None
    pending_requests: int
    latest_request_status: RequestStatus | None
    score: int  # absent × 2 + late_count + forgot + early_leave
    needs_attention: bool  # among the top 5 scores, and score > 0


class DashboardShiftName(BaseModel):
    code: ShiftCode
    name_km: str
    name_en: str


class DashboardEmployeeOption(BaseModel):
    """The employee filter's options (in scope, before the workplace / role filters)."""

    user: UserRef
    role: Role
    workplace_id: uuid.UUID | None


class DashboardOut(BaseModel):
    timezone: str
    server_time: datetime
    period: DashboardPeriod
    kpis: DashboardKpis
    previous: DashboardPrevious
    heatmap: list[DashboardHeatCell]
    employees: list[DashboardEmployee]
    shifts: list[DashboardShiftName]
    workplace_options: list[UserWorkplace]
    employee_options: list[DashboardEmployeeOption]
