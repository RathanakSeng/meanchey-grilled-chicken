"""`GET /attendance/dashboard`: KPIs, today's shifts, trend, heatmap, lateness, breakdowns,
one row per employee and data quality, over a period and filters (docs/FEATURES.md §22.18).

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
    """`start` / `end`: `from` / `to` as asked (inclusive); `bucket`: the trend's (weeks above
    62 days); `today`: the business date (figures never go past it)."""

    start: date
    end: date
    days: int
    bucket: Literal["day", "week"]
    today: date


class DashboardRate(BaseModel):
    rate: float | None
    numerator: int
    denominator: int


class DashboardRequests(BaseModel):
    pending: int
    approved: int
    rejected: int


class DashboardKpis(BaseModel):
    expected: int  # recorded shifts that count (attended + absent)
    attended: int  # checked in (present + late)
    attendance_rate: float | None  # attended / expected
    absent: int
    absent_minutes: int
    scheduled_minutes: int
    absence_rate: float | None  # absent minutes / scheduled minutes
    late: int
    late_minutes: int
    lateness_rate: float | None  # late / attended (check-ins)
    avg_late_minutes: float | None  # over late check-ins only
    forgot: int
    forgot_checkout_rate: float | None  # forgot / attended
    extra_minutes: int
    missing_minutes: int
    balance_minutes: int  # extra - missing (signed)
    requests: DashboardRequests


class DashboardTodayShift(BaseModel):
    code: ShiftCode
    name_km: str
    name_en: str
    start: str  # "HH:MM" (the filtered workplace's, else the default's)
    end: str
    status: Literal["upcoming", "open", "in_progress", "ended"]
    expected: int
    checked_in: int  # present + late
    late: int
    absent: int
    not_yet: int  # no record, the check-in window still open (before the absent cutoff)
    no_record: int  # past the cutoff without a record (the scheduler hasn't written it yet)


class DashboardToday(BaseModel):
    date: date
    day_off: bool  # the headline workplace's day is off
    shifts: list[DashboardTodayShift]


class DashboardTrendPoint(BaseModel):
    start: date  # the bucket's first day (a week starts on Monday, clipped to `from`)
    end: date
    expected: int
    attended: int
    late: int
    attendance_rate: float | None
    lateness_rate: float | None


class DashboardHeatCell(BaseModel):
    weekday: int  # ISO: Monday = 1 … Sunday = 7
    shift_code: ShiftCode
    expected: int
    late: int
    absent: int
    rate: float | None  # (late + absent) / expected


class DashboardBucket(BaseModel):
    key: Literal["1-5", "6-15", "16-30", "31-44", "45+"]
    count: int


class DashboardGroup(BaseModel):
    """One workplace (`id`, `name`) or one role (`role`)."""

    id: uuid.UUID | None = None
    name: str | None = None
    role: Role | None = None
    employees: int
    expected: int
    attended: int
    late: int
    absent: int
    attendance_rate: float | None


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
    extra_minutes: int
    missing_minutes: int
    balance_minutes: int
    attendance_rate: float | None
    pending_requests: int
    latest_request_status: RequestStatus | None
    score: int  # absent × 2 + late_count + forgot
    needs_attention: bool  # among the top 5 scores, and score > 0


class DashboardRefused(BaseModel):
    too_far: int
    poor_gps: int  # ATTENDANCE_LOCATION_INACCURATE (refused until migration 0027)
    other: int  # outside the windows, duplicates, day off…
    total: int


class DashboardDataQuality(BaseModel):
    corrections: int  # corrected records in the period
    refused_check_ins: DashboardRefused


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
    today: DashboardToday
    trend: list[DashboardTrendPoint]
    heatmap: list[DashboardHeatCell]
    lateness_buckets: list[DashboardBucket]
    by_workplace: list[DashboardGroup]
    by_role: list[DashboardGroup]
    employees: list[DashboardEmployee]
    data_quality: DashboardDataQuality
    shifts: list[DashboardShiftName]
    workplace_options: list[UserWorkplace]
    employee_options: list[DashboardEmployeeOption]
