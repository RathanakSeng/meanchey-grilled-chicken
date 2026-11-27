import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useAuth } from '@/auth/AuthProvider'
import { Icon } from '@/components/icons'
import { KpiGrid, type Kpi } from '@/components/KpiGrid'
import { Alert, Badge, Button, Card, EmptyState, Input, PageHeader, Select, cx } from '@/components/ui'
import { useErrorMessage } from '@/lib/errors'
import { useCalendarNames, useFormatDay, useLocalized } from '@/lib/format'
import { paths } from '@/lib/paths'
import { isTelegramMiniApp } from '@/lib/telegram'
import type {
  AttendanceDashboard,
  DashboardEmployee,
  DashboardGroup,
  DashboardHeatCell,
  DashboardTodayShift,
  ShiftCode,
} from '@/lib/types'
import { businessToday, useAttendanceDashboard, useShiftName, type DashboardParams } from '../api'
import { exportDashboardXlsx } from './exportDashboard'
import { daysBetween, presetRange, useDashboardFormat, type Preset } from './format'

/** Series colors (validated for colour-blind separation): attendance solid, lateness dashed. */
const ATTENDANCE_COLOR = '#0d9488'
const LATENESS_COLOR = '#d97706'
/** Heatmap: one hue, light → dark = worse ((late + absent) / expected). */
const HEAT_STEPS = ['#fef2f2', '#fecaca', '#f87171', '#dc2626', '#991b1b']
const MAX_DAYS = 366
const PRESETS: Preset[] = ['today', 'week', 'month', 'custom']

function heatColor(rate: number | null): string {
  if (rate == null) return '#f5f5f4'
  if (rate === 0) return HEAT_STEPS[0]
  return HEAT_STEPS[Math.min(4, 1 + Math.floor(rate / 25))]
}

/** Filters in the URL: ?period=today|week|month|custom (&from&to) &workplace &role &shift
 *  &employees=id,id. Default: this month. */
function useDashboardFilters() {
  const [params, setParams] = useSearchParams()
  const today = businessToday()
  const preset = (PRESETS.includes(params.get('period') as Preset) ? params.get('period') : 'month') as Preset
  let [from, to] = preset === 'custom' ? [params.get('from') ?? '', params.get('to') ?? ''] : presetRange(preset, today)
  if (preset === 'custom' && (!from || !to)) [from, to] = presetRange('month', today)
  const filters: DashboardParams = {
    from,
    to,
    workplaceId: params.get('workplace') ?? '',
    role: (params.get('role') ?? '') as DashboardParams['role'],
    shift: (params.get('shift') ?? '') as DashboardParams['shift'],
    employeeIds: (params.get('employees') ?? '').split(',').filter(Boolean),
  }
  const set = (values: Record<string, string>) => {
    const next = new URLSearchParams(params)
    for (const [key, value] of Object.entries(values)) {
      if (value) next.set(key, value)
      else next.delete(key)
    }
    setParams(next, { replace: true })
  }
  return { preset, filters, set, today }
}

/** Attendance → Dashboard (attendance.view): KPIs, today's shifts, trend, heatmap, lateness,
 *  per workplace / role, one row per employee (Excel export) and data quality, over a period
 *  and filters kept in the URL. The numbers are each employee's My attendance figures. */
export function DashboardPage() {
  const { t } = useTranslation()
  const errorMessage = useErrorMessage()
  const formatDay = useFormatDay()
  const { preset, filters, set, today } = useDashboardFilters()
  const tooLong = daysBetween(filters.from, filters.to) > MAX_DAYS
  const reversed = filters.to < filters.from
  const query = useAttendanceDashboard(filters)
  const data = query.data
  const loading = query.isPending
  const filtered = Boolean(filters.workplaceId || filters.role || filters.shift || filters.employeeIds.length)

  return (
    <>
      <PageHeader
        title={t('attendance.dashboard.title')}
        back={paths.attendance}
        subtitle={`${formatDay(filters.from)} – ${formatDay(filters.to)}`}
      />
      <div className="min-w-0 space-y-4">
        <Filters data={data} preset={preset} filters={filters} set={set} today={today} filtered={filtered} />
        {(tooLong || reversed) && (
          <Alert tone="warning">{t(tooLong ? 'attendance.dashboard.tooLong' : 'attendance.dashboard.reversed')}</Alert>
        )}
        {query.isError && !data ? (
          <Alert tone="error">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>{errorMessage(query.error)}</span>
              <Button variant="secondary" onClick={() => void query.refetch()}>
                {t('attendance.dashboard.retry')}
              </Button>
            </div>
          </Alert>
        ) : (
          <Body data={data} loading={loading} filters={filters} preset={preset} />
        )}
      </div>
    </>
  )
}

// --- Filters -------------------------------------------------------------------------------------

function Filters({
  data,
  preset,
  filters,
  set,
  today,
  filtered,
}: {
  data: AttendanceDashboard | undefined
  preset: Preset
  filters: DashboardParams
  set(values: Record<string, string>): void
  today: string
  filtered: boolean
}) {
  const { t } = useTranslation()
  const localized = useLocalized()
  const workplaces = data?.workplace_options ?? []
  const choose = (p: Preset) =>
    p === 'custom' ? set({ period: 'custom', from: filters.from, to: filters.to }) : set({ period: p, from: '', to: '' })
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label={t('attendance.dashboard.period')}>
        {PRESETS.map((p) => (
          <Chip key={p} active={preset === p} onClick={() => choose(p)}>
            {t(`attendance.dashboard.presets.${p}`)}
          </Chip>
        ))}
        {preset === 'custom' && (
          <span className="flex flex-wrap items-center gap-1 text-sm">
            <input
              type="date"
              value={filters.from}
              max={today}
              aria-label={t('attendance.dashboard.from')}
              onChange={(e) => e.target.value && set({ from: e.target.value })}
              className="rounded-lg border-0 bg-white px-2 py-1.5 ring-1 ring-inset ring-stone-300"
            />
            <span className="text-stone-400">–</span>
            <input
              type="date"
              value={filters.to}
              min={filters.from}
              aria-label={t('attendance.dashboard.to')}
              onChange={(e) => e.target.value && set({ to: e.target.value })}
              className="rounded-lg border-0 bg-white px-2 py-1.5 ring-1 ring-inset ring-stone-300"
            />
          </span>
        )}
      </div>
      <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
        {workplaces.length > 1 && (
          <Select
            className="sm:w-48"
            aria-label={t('attendance.today.workplace')}
            value={filters.workplaceId}
            onChange={(e) => set({ workplace: e.target.value })}
          >
            <option value="">{t('attendance.today.allWorkplaces')}</option>
            {workplaces.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
          </Select>
        )}
        <Select
          className="sm:w-40"
          aria-label={t('attendance.today.role')}
          value={filters.role}
          onChange={(e) => set({ role: e.target.value })}
        >
          <option value="">{t('attendance.today.allRoles')}</option>
          <option value="staff">{t('roles.staff')}</option>
          <option value="supervisor">{t('roles.supervisor')}</option>
        </Select>
        <Select
          className="sm:w-44"
          aria-label={t('attendance.dashboard.shift')}
          value={filters.shift}
          onChange={(e) => set({ shift: e.target.value })}
        >
          <option value="">{t('attendance.dashboard.allShifts')}</option>
          {(data?.shifts ?? []).map((s) => (
            <option key={s.code} value={s.code}>
              {localized(s)}
            </option>
          ))}
        </Select>
        <EmployeePicker data={data} filters={filters} onChange={(ids) => set({ employees: ids.join(',') })} />
        {filtered && (
          <Button
            variant="ghost"
            className="col-span-2 sm:col-span-1"
            onClick={() => set({ workplace: '', role: '', shift: '', employees: '' })}
          >
            {t('attendance.dashboard.resetFilters')}
          </Button>
        )}
      </div>
    </div>
  )
}

function Chip({ active, onClick, children }: { active: boolean; onClick(): void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cx(
        'rounded-full px-3 py-1.5 text-sm font-medium ring-1 ring-inset transition',
        active ? 'bg-brand-600 text-white ring-brand-600' : 'bg-white text-stone-700 ring-stone-300 hover:bg-stone-50',
      )}
    >
      {children}
    </button>
  )
}

/** Searchable multi-select of the employees in scope, narrowed by the workplace and role filters. */
function EmployeePicker({
  data,
  filters,
  onChange,
}: {
  data: AttendanceDashboard | undefined
  filters: DashboardParams
  onChange(ids: string[]): void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false)
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])
  const selected = new Set(filters.employeeIds)
  const needle = q.trim().toLowerCase()
  const options = (data?.employee_options ?? []).filter(
    (o) =>
      (!filters.workplaceId || o.workplace_id === filters.workplaceId) &&
      (!filters.role || o.role === filters.role) &&
      (!needle ||
        o.user.full_name.toLowerCase().includes(needle) ||
        (o.user.telegram_username ?? '').toLowerCase().includes(needle)),
  )
  const toggle = (id: string) =>
    onChange(selected.has(id) ? filters.employeeIds.filter((x) => x !== id) : [...filters.employeeIds, id])
  return (
    <div ref={box} className="relative col-span-2 sm:col-span-1">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className={cx(
          'flex w-full items-center justify-between gap-2 rounded-lg bg-white px-3 py-2 text-sm shadow-sm ring-1 ring-inset sm:w-56',
          selected.size ? 'text-brand-700 ring-brand-400' : 'text-stone-700 ring-stone-300',
        )}
      >
        <span className="truncate">
          {selected.size
            ? t('attendance.dashboard.employeesSelected', { count: selected.size })
            : t('attendance.dashboard.allEmployees')}
        </span>
        <Icon name="chevronDown" width={16} height={16} />
      </button>
      {open && (
        <div className="absolute left-0 right-0 z-30 mt-1 rounded-xl bg-white p-2 shadow-lg ring-1 ring-stone-200 sm:w-72">
          <Input
            autoFocus
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={t('attendance.dashboard.searchEmployee')}
            aria-label={t('attendance.dashboard.searchEmployee')}
          />
          <ul className="mt-2 max-h-64 overflow-y-auto">
            {options.map((o) => (
              <li key={o.user.id ?? ''}>
                <label className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-stone-50">
                  <input
                    type="checkbox"
                    checked={selected.has(o.user.id ?? '')}
                    onChange={() => o.user.id && toggle(o.user.id)}
                    className="h-4 w-4 rounded border-stone-300 text-brand-600"
                  />
                  <span className="min-w-0 flex-1 truncate">{o.user.full_name}</span>
                  <span className="text-xs text-stone-500">{t(`roles.${o.role}`)}</span>
                </label>
              </li>
            ))}
            {options.length === 0 && <li className="px-2 py-3 text-center text-sm text-stone-500">{t('attendance.today.empty')}</li>}
          </ul>
          {selected.size > 0 && (
            <Button variant="ghost" block className="mt-1" onClick={() => onChange([])}>
              {t('attendance.dashboard.clearEmployees')}
            </Button>
          )}
        </div>
      )}
    </div>
  )
}

// --- Body ----------------------------------------------------------------------------------------

function Body({
  data,
  loading,
  filters,
  preset,
}: {
  data: AttendanceDashboard | undefined
  loading: boolean
  filters: DashboardParams
  preset: Preset
}) {
  const { t } = useTranslation()
  const empty = data && data.kpis.expected === 0
  return (
    <>
      <Kpis data={data} loading={loading} />
      <TodayStrip data={data} loading={loading} />
      {loading ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Skeleton className="h-72" />
          <Skeleton className="h-72" />
        </div>
      ) : empty ? (
        <Card>
          <EmptyState>{t('attendance.dashboard.empty')}</EmptyState>
        </Card>
      ) : (
        data && (
          <>
            <div className="grid min-w-0 gap-4 lg:grid-cols-2">
              <TrendCard data={data} />
              <HeatmapCard data={data} />
            </div>
            <div className="grid min-w-0 gap-4 lg:grid-cols-2">
              <LatenessCard data={data} />
              <GroupsCard data={data} />
            </div>
            <EmployeesCard data={data} filters={filters} preset={preset} />
          </>
        )
      )}
      {data && <DataQualityCard data={data} />}
    </>
  )
}

function Skeleton({ className }: { className?: string }) {
  return <div className={cx('animate-pulse rounded-xl bg-stone-200/70', className)} />
}

function Kpis({ data, loading }: { data: AttendanceDashboard | undefined; loading: boolean }) {
  const { t } = useTranslation()
  const f = useDashboardFormat()
  const k = data?.kpis
  const items: Kpi[] = [
    {
      key: 'attendance',
      label: t('attendance.dashboard.kpis.attendance'),
      value: k ? f.rate(k.attendance_rate) : undefined,
      detail: k && t('attendance.dashboard.kpis.attendanceDetail', { attended: k.attended, expected: k.expected }),
      icon: 'check',
      tone: 'bg-teal-50 text-teal-700',
    },
    {
      key: 'absence',
      label: t('attendance.dashboard.kpis.absence'),
      value: k ? f.rate(k.absence_rate) : undefined,
      detail:
        k &&
        t('attendance.dashboard.kpis.absenceDetail', {
          absent: f.hours(k.absent_minutes, false),
          scheduled: f.hours(k.scheduled_minutes, false),
        }),
      icon: 'alert',
      tone: 'bg-red-50 text-red-700',
    },
    {
      key: 'lateness',
      label: t('attendance.dashboard.kpis.lateness'),
      value: k ? f.rate(k.lateness_rate) : undefined,
      detail:
        k &&
        t('attendance.dashboard.kpis.latenessDetail', {
          count: k.late,
          average: k.avg_late_minutes == null ? '—' : f.lateMinutes(k.avg_late_minutes),
        }),
      icon: 'clock',
      tone: 'bg-amber-50 text-amber-700',
    },
    {
      key: 'forgot',
      label: t('attendance.dashboard.kpis.forgot'),
      value: k ? f.rate(k.forgot_checkout_rate) : undefined,
      detail: k && t('attendance.dashboard.kpis.forgotDetail', { count: k.forgot }),
      icon: 'logout',
      tone: 'bg-orange-50 text-orange-700',
    },
    {
      key: 'balance',
      label: t('attendance.dashboard.kpis.balance'),
      value: k ? f.hours(k.balance_minutes) : undefined,
      valueClassName: !k || k.balance_minutes === 0 ? undefined : k.balance_minutes < 0 ? 'text-red-700' : 'text-green-700',
      detail:
        k &&
        t('attendance.dashboard.kpis.balanceDetail', {
          extra: f.hours(k.extra_minutes),
          missing: f.hours(-k.missing_minutes),
        }),
      icon: 'scale',
      tone: 'bg-stone-100 text-stone-700',
    },
    {
      key: 'requests',
      label: t('attendance.dashboard.kpis.requests'),
      value: k ? k.requests.pending : undefined,
      detail:
        k &&
        t('attendance.dashboard.kpis.requestsDetail', {
          approved: k.requests.approved,
          rejected: k.requests.rejected,
        }),
      icon: 'clipboard',
      tone: 'bg-sky-50 text-sky-700',
    },
  ]
  return <KpiGrid items={items} loading={loading} />
}

const STATUS_TONE: Record<DashboardTodayShift['status'], 'neutral' | 'brand' | 'green' | 'blue'> = {
  upcoming: 'neutral',
  open: 'brand',
  in_progress: 'green',
  ended: 'blue',
}

function TodayStrip({ data, loading }: { data: AttendanceDashboard | undefined; loading: boolean }) {
  const { t } = useTranslation()
  const localized = useLocalized()
  if (loading) return <Skeleton className="h-28" />
  if (!data) return null
  return (
    <section aria-labelledby="dashboard-today">
      <h2 id="dashboard-today" className="mb-2 flex items-center gap-2 text-sm font-semibold text-stone-700">
        <span className="relative flex h-2 w-2">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-green-400 opacity-75" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-green-500" />
        </span>
        {t('attendance.dashboard.todayLive')}
      </h2>
      {data.today.day_off || data.today.shifts.length === 0 ? (
        <Card>
          <p className="text-sm text-stone-500">{t('attendance.dashboard.todayOff')}</p>
        </Card>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2">
          {data.today.shifts.map((s) => {
            const live = s.status === 'open' || s.status === 'in_progress'
            return (
              <div
                key={s.code}
                className={cx(
                  'rounded-xl bg-white p-4 shadow-sm ring-1',
                  live ? 'ring-2 ring-brand-500' : 'ring-stone-200',
                )}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="font-semibold text-stone-900">{localized(s)}</p>
                    <p className="text-xs text-stone-500 tabular-nums">
                      {s.start}–{s.end}
                    </p>
                  </div>
                  <Badge tone={STATUS_TONE[s.status]}>{t(`attendance.dashboard.shiftStatus.${s.status}`)}</Badge>
                </div>
                <dl className="mt-3 grid grid-cols-4 gap-2 text-center">
                  <Figure label={t('attendance.dashboard.checkedIn')} value={`${s.checked_in}/${s.expected}`} />
                  <Figure label={t('attendance.dashboard.late')} value={s.late} tone="text-amber-700" />
                  <Figure label={t('attendance.dashboard.absent')} value={s.absent + s.no_record} tone="text-red-700" />
                  <Figure label={t('attendance.dashboard.notYet')} value={s.not_yet} />
                </dl>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}

function Figure({ label, value, tone }: { label: string; value: number | string; tone?: string }) {
  return (
    <div className="min-w-0">
      <dd className={cx('text-lg font-semibold tabular-nums', tone ?? 'text-stone-900')}>{value}</dd>
      <dt className="line-clamp-2 text-xs text-stone-500">{label}</dt>
    </div>
  )
}

// --- Charts --------------------------------------------------------------------------------------

function TrendCard({ data }: { data: AttendanceDashboard }) {
  const { t } = useTranslation()
  const names = useCalendarNames()
  const f = useDashboardFormat()
  const points = data.trend.map((p) => ({
    label: names.day(p.start),
    range: p.start === p.end ? names.day(p.start) : `${names.day(p.start)} – ${names.day(p.end)}`,
    attendance: p.attendance_rate,
    lateness: p.lateness_rate,
    expected: p.expected,
  }))
  const attendanceName = t('attendance.dashboard.trendAttendance')
  const latenessName = t('attendance.dashboard.trendLateness')
  return (
    <Card
      title={t(data.period.bucket === 'week' ? 'attendance.dashboard.trendWeekly' : 'attendance.dashboard.trendDaily')}
      className="min-w-0"
    >
      <div className="h-64" role="img" aria-label={t('attendance.dashboard.trendAria')}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={points} margin={{ top: 8, right: 8, bottom: 0, left: -16 }}>
            <CartesianGrid stroke="#e7e5e4" strokeDasharray="0" vertical={false} />
            <XAxis dataKey="label" tick={{ fontSize: 11, fill: '#78716c' }} tickLine={false} axisLine={{ stroke: '#d6d3d1' }} minTickGap={16} />
            <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} unit="%" tick={{ fontSize: 11, fill: '#78716c' }} tickLine={false} axisLine={false} />
            <Tooltip
              labelFormatter={(_, payload) => (payload?.[0]?.payload as { range?: string } | undefined)?.range ?? ''}
              formatter={(value, name) => [f.rate(value as number | null), name]}
              contentStyle={{ borderRadius: 8, borderColor: '#e7e5e4', fontSize: 12 }}
            />
            <Legend wrapperStyle={{ fontSize: 12 }} iconType="plainline" />
            <Line
              type="linear"
              dataKey="attendance"
              name={attendanceName}
              stroke={ATTENDANCE_COLOR}
              strokeWidth={2}
              dot={points.length <= 31 ? { r: 3 } : false}
              activeDot={{ r: 5, stroke: '#fff', strokeWidth: 2 }}
              connectNulls={false}
              isAnimationActive={false}
            />
            <Line
              type="linear"
              dataKey="lateness"
              name={latenessName}
              stroke={LATENESS_COLOR}
              strokeWidth={2}
              strokeDasharray="6 4"
              dot={false}
              activeDot={{ r: 5, stroke: '#fff', strokeWidth: 2 }}
              connectNulls={false}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </Card>
  )
}

function HeatmapCard({ data }: { data: AttendanceDashboard }) {
  const { t } = useTranslation()
  const shiftName = useShiftName()
  const f = useDashboardFormat()
  const [focus, setFocus] = useState<DashboardHeatCell | null>(null)
  const codes = [...new Set(data.heatmap.map((c) => c.shift_code))] as ShiftCode[]
  const cell = (wd: number, code: ShiftCode) => data.heatmap.find((c) => c.weekday === wd && c.shift_code === code)
  const weekday = (wd: number) => t(`common.weekdaysShort.${wd % 7}`)
  const describe = (c: DashboardHeatCell) =>
    t('attendance.dashboard.heatTooltip', {
      day: weekday(c.weekday),
      shift: shiftName(c.shift_code),
      expected: c.expected,
      late: c.late,
      absent: c.absent,
      rate: f.rate(c.rate),
    })
  return (
    <Card title={t('attendance.dashboard.heatmap')} className="min-w-0">
      <div className="grid grid-cols-[auto_repeat(7,minmax(0,1fr))] gap-1 text-xs">
        <span />
        {[1, 2, 3, 4, 5, 6, 7].map((wd) => (
          <span key={wd} className="text-center font-medium text-stone-500">
            {weekday(wd)}
          </span>
        ))}
        {codes.map((code) => (
          <div key={code} className="contents">
            <span className="flex items-center pr-1 font-medium text-stone-600">{shiftName(code)}</span>
            {[1, 2, 3, 4, 5, 6, 7].map((wd) => {
              const c = cell(wd, code)
              if (!c) return <span key={wd} />
              const dark = c.rate != null && c.rate >= 50
              return (
                <button
                  key={wd}
                  type="button"
                  title={describe(c)}
                  aria-label={describe(c)}
                  onMouseEnter={() => setFocus(c)}
                  onFocus={() => setFocus(c)}
                  onClick={() => setFocus(c)}
                  className={cx(
                    'flex h-11 items-center justify-center rounded-md tabular-nums ring-2 ring-white transition hover:ring-stone-400',
                    focus === c && 'ring-stone-500',
                    dark ? 'text-white' : 'text-stone-700',
                  )}
                  style={{ background: heatColor(c.rate) }}
                >
                  {c.expected ? `${Math.round(c.rate ?? 0)}%` : '·'}
                </button>
              )
            })}
          </div>
        ))}
      </div>
      <p className="mt-3 min-h-[2.5rem] text-xs text-stone-600" aria-live="polite">
        {focus ? describe(focus) : t('attendance.dashboard.heatHint')}
      </p>
      <div className="mt-1 flex items-center gap-1 text-xs text-stone-500" aria-hidden>
        <span>{t('attendance.dashboard.better')}</span>
        {HEAT_STEPS.map((c) => (
          <span key={c} className="h-3 w-6 rounded-sm ring-1 ring-stone-200" style={{ background: c }} />
        ))}
        <span>{t('attendance.dashboard.worse')}</span>
      </div>
    </Card>
  )
}

/** Horizontal bars (plain HTML): width = value / max. */
function Bars({ items, color }: { items: { key: string; label: string; value: number; text: string }[]; color: string }) {
  const max = Math.max(1, ...items.map((i) => i.value))
  return (
    <ul className="space-y-2">
      {items.map((i) => (
        <li key={i.key} className="grid grid-cols-[minmax(0,7rem)_1fr_auto] items-center gap-2 text-sm">
          <span className="truncate text-stone-600" title={i.label}>
            {i.label}
          </span>
          <span className="h-3 rounded-r bg-stone-100">
            <span
              className="block h-3 rounded-r"
              style={{ width: `${(i.value / max) * 100}%`, background: color, minWidth: i.value ? 4 : 0 }}
            />
          </span>
          <span className="tabular-nums text-stone-800">{i.text}</span>
        </li>
      ))}
    </ul>
  )
}

function LatenessCard({ data }: { data: AttendanceDashboard }) {
  const { t } = useTranslation()
  const buckets = data.lateness_buckets.filter((b) => b.key !== '45+' || b.count > 0)
  return (
    <Card title={t('attendance.dashboard.latenessBuckets')} className="min-w-0">
      <Bars
        color={LATENESS_COLOR}
        items={buckets.map((b) => ({
          key: b.key,
          label: t('attendance.dashboard.bucket', { range: b.key }),
          value: b.count,
          text: String(b.count),
        }))}
      />
    </Card>
  )
}

function GroupsCard({ data }: { data: AttendanceDashboard }) {
  const { t } = useTranslation()
  const f = useDashboardFormat()
  const bar = (g: DashboardGroup, label: string) => ({
    key: g.id ?? g.role ?? label,
    label,
    value: g.attendance_rate ?? 0,
    text: `${f.rate(g.attendance_rate)} · ${g.attended}/${g.expected}`,
  })
  return (
    <Card title={t('attendance.dashboard.byGroup')} className="min-w-0">
      <div className="space-y-4">
        {data.by_workplace.length > 1 && (
          <div>
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-stone-500">
              {t('attendance.today.workplace')}
            </h3>
            <Bars color={ATTENDANCE_COLOR} items={data.by_workplace.map((g) => bar(g, g.name ?? '—'))} />
          </div>
        )}
        <div>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-stone-500">{t('attendance.today.role')}</h3>
          <Bars color={ATTENDANCE_COLOR} items={data.by_role.map((g) => bar(g, t(`roles.${g.role}`)))} />
        </div>
      </div>
    </Card>
  )
}

// --- Employees -----------------------------------------------------------------------------------

type SortKey =
  | 'name'
  | 'role'
  | 'workplace'
  | 'expected'
  | 'attended'
  | 'rate'
  | 'late_count'
  | 'late_minutes'
  | 'absent'
  | 'forgot'
  | 'extra'
  | 'missing'
  | 'balance'
  | 'pending'
  | 'latest'

const SORT_VALUE: Record<SortKey, (e: DashboardEmployee) => string | number> = {
  name: (e) => e.user.full_name.toLowerCase(),
  role: (e) => e.role,
  workplace: (e) => e.workplace?.name.toLowerCase() ?? '',
  expected: (e) => e.expected,
  attended: (e) => e.attended,
  rate: (e) => e.attendance_rate ?? -1,
  late_count: (e) => e.late_count,
  late_minutes: (e) => e.late_minutes,
  absent: (e) => e.absent,
  forgot: (e) => e.forgot,
  extra: (e) => e.extra_minutes,
  missing: (e) => e.missing_minutes,
  balance: (e) => e.balance_minutes,
  pending: (e) => e.pending_requests,
  latest: (e) => e.latest_request_status ?? '',
}

function EmployeesCard({
  data,
  filters,
  preset,
}: {
  data: AttendanceDashboard
  filters: DashboardParams
  preset: Preset
}) {
  const { t } = useTranslation()
  const f = useDashboardFormat()
  const formatDay = useFormatDay()
  const localized = useLocalized()
  const errorMessage = useErrorMessage()
  const { me } = useAuth()
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean } | null>(null)
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState<string | null>(null)
  const rows = useMemo(() => {
    if (!sort) return data.employees
    const value = SORT_VALUE[sort.key]
    return [...data.employees].sort((a, b) => {
      const x = value(a)
      const y = value(b)
      const c = x < y ? -1 : x > y ? 1 : 0
      return sort.desc ? -c : c
    })
  }, [data.employees, sort])
  const several = data.workplace_options.length > 1

  const columns: { key: SortKey; label: string; numeric?: boolean; hidden?: boolean }[] = [
    { key: 'name', label: t('attendance.today.employee') },
    { key: 'role', label: t('attendance.today.role') },
    { key: 'workplace', label: t('attendance.today.workplace'), hidden: !several },
    { key: 'expected', label: t('attendance.dashboard.cols.expected'), numeric: true },
    { key: 'attended', label: t('attendance.dashboard.cols.attended'), numeric: true },
    { key: 'rate', label: t('attendance.dashboard.cols.rate'), numeric: true },
    { key: 'late_count', label: t('attendance.dashboard.cols.lateCount'), numeric: true },
    { key: 'late_minutes', label: t('attendance.dashboard.cols.lateMinutes'), numeric: true },
    { key: 'absent', label: t('attendance.dashboard.cols.absent'), numeric: true },
    { key: 'forgot', label: t('attendance.dashboard.cols.forgot'), numeric: true },
    { key: 'extra', label: t('attendance.dashboard.cols.extra'), numeric: true },
    { key: 'missing', label: t('attendance.dashboard.cols.missing'), numeric: true },
    { key: 'balance', label: t('attendance.dashboard.cols.balance'), numeric: true },
    { key: 'pending', label: t('attendance.dashboard.cols.pending'), numeric: true },
    { key: 'latest', label: t('attendance.dashboard.cols.latest') },
  ]
  const shown = columns.filter((c) => !c.hidden)
  const toggleSort = (key: SortKey) =>
    setSort((s) => (s?.key === key ? (s.desc ? null : { key, desc: true }) : { key, desc: false }))

  const runExport = async () => {
    setExporting(true)
    setExportError(null)
    try {
      const workplace = data.workplace_options.find((w) => w.id === filters.workplaceId)
      const shift = data.shifts.find((s) => s.code === filters.shift)
      const picked = data.employee_options.filter((o) => o.user.id && filters.employeeIds.includes(o.user.id))
      const info = [
        t('attendance.dashboard.export.period', {
          from: formatDay(filters.from),
          to: formatDay(filters.to),
          preset: t(`attendance.dashboard.presets.${preset}`),
        }),
        workplace && t('attendance.dashboard.export.workplace', { name: workplace.name }),
        filters.role && t('attendance.dashboard.export.role', { role: t(`roles.${filters.role}`) }),
        shift && t('attendance.dashboard.export.shift', { shift: localized(shift) }),
        picked.length > 0 &&
          t('attendance.dashboard.export.employees', { names: picked.map((o) => o.user.full_name).join(', ') }),
      ].filter(Boolean) as string[]
      const hoursNum = (m: number) => Math.round((m / 60) * 10) / 10
      await exportDashboardXlsx({
        title: t('attendance.dashboard.title'),
        info,
        columns: [
          ...shown.map((c) => ({
            header: c.label,
            width: c.key === 'name' ? 26 : c.numeric ? 12 : 16,
            numFmt: ['rate'].includes(c.key) ? '0.0' : ['extra', 'missing', 'balance'].includes(c.key) ? '+0.0;-0.0;0' : undefined,
          })),
          { header: t('attendance.dashboard.needsAttention'), width: 16 },
        ],
        rows: rows.map((e) => [
          ...shown.map((c) => {
            switch (c.key) {
              case 'name':
                return e.user.full_name
              case 'role':
                return t(`roles.${e.role}`)
              case 'workplace':
                return e.workplace?.name ?? ''
              case 'rate':
                return e.attendance_rate
              case 'extra':
                return hoursNum(e.extra_minutes)
              case 'missing':
                return -hoursNum(e.missing_minutes)
              case 'balance':
                return hoursNum(e.balance_minutes)
              case 'pending':
                return e.pending_requests
              case 'latest':
                return e.latest_request_status ? t(`attendance.requests.status.${e.latest_request_status}`) : ''
              default:
                return SORT_VALUE[c.key](e) as number
            }
          }),
          e.needs_attention ? t('attendance.dashboard.needsAttention') : '',
        ]),
        highlighted: new Set(rows.flatMap((e, i) => (e.needs_attention ? [i] : []))),
        fileName: `attendance-dashboard-${filters.from}_${filters.to}.xlsx`,
        preferShare: isTelegramMiniApp,
      })
    } catch (err) {
      setExportError(errorMessage(err))
    } finally {
      setExporting(false)
    }
  }

  const cell = (e: DashboardEmployee, key: SortKey): ReactNode => {
    switch (key) {
      case 'name': {
        const own = e.user.id === me?.user.id
        const to = own ? paths.myAttendance : e.user.id ? paths.attendanceEmployee(e.user.id) : null
        return (
          <span className="flex items-center gap-2">
            {to ? (
              <Link to={to} className="font-medium text-brand-700 hover:underline">
                {e.user.full_name}
              </Link>
            ) : (
              e.user.full_name
            )}
            {e.needs_attention && <Badge tone="red">{t('attendance.dashboard.needsAttention')}</Badge>}
          </span>
        )
      }
      case 'role':
        return t(`roles.${e.role}`)
      case 'workplace':
        return e.workplace?.name ?? '—'
      case 'rate':
        return f.rate(e.attendance_rate)
      case 'late_minutes':
        return e.late_minutes ? f.lateMinutes(e.late_minutes) : '—'
      case 'extra':
        return f.hours(e.extra_minutes)
      case 'missing':
        return f.hours(-e.missing_minutes)
      case 'balance':
        return (
          <span className={e.balance_minutes < 0 ? 'text-red-700' : e.balance_minutes > 0 ? 'text-green-700' : ''}>
            {f.hours(e.balance_minutes)}
          </span>
        )
      case 'pending':
        return e.pending_requests || '—'
      case 'latest':
        return e.latest_request_status ? t(`attendance.requests.status.${e.latest_request_status}`) : '—'
      default:
        return SORT_VALUE[key](e)
    }
  }

  return (
    <Card
      title={t('attendance.dashboard.employees', { count: rows.length })}
      className="min-w-0"
      actions={
        <Button variant="secondary" onClick={() => void runExport()} loading={exporting} disabled={rows.length === 0}>
          <Icon name="download" width={16} height={16} />
          {t('attendance.dashboard.exportExcel')}
        </Button>
      }
    >
      {exportError && (
        <Alert tone="error" className="mb-3">
          {exportError}
        </Alert>
      )}
      {rows.length === 0 ? (
        <EmptyState>{t('attendance.today.empty')}</EmptyState>
      ) : (
        <div className="-mx-4 overflow-x-auto sm:-mx-5">
          <table className="min-w-full text-sm">
            <thead>
              <tr className="border-b border-stone-200 text-left text-xs text-stone-500">
                {shown.map((c) => (
                  <th
                    key={c.key}
                    scope="col"
                    aria-sort={sort?.key === c.key ? (sort.desc ? 'descending' : 'ascending') : 'none'}
                    className={cx('whitespace-nowrap px-3 py-2 font-medium first:pl-4 sm:first:pl-5', c.numeric && 'text-right')}
                  >
                    <button type="button" onClick={() => toggleSort(c.key)} className="inline-flex items-center gap-1 hover:text-stone-800">
                      {c.label}
                      {sort?.key === c.key && <span aria-hidden>{sort.desc ? '▼' : '▲'}</span>}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.user.id ?? e.user.full_name} className={cx('border-b border-stone-100', e.needs_attention && 'bg-red-50/60')}>
                  {shown.map((c) => (
                    <td
                      key={c.key}
                      className={cx('whitespace-nowrap px-3 py-2 first:pl-4 sm:first:pl-5', c.numeric && 'text-right tabular-nums')}
                    >
                      {cell(e, c.key)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

function DataQualityCard({ data }: { data: AttendanceDashboard }) {
  const { t } = useTranslation()
  const q = data.data_quality
  const items = [
    { key: 'corrections', label: t('attendance.dashboard.quality.corrections'), value: q.corrections },
    { key: 'too_far', label: t('attendance.dashboard.quality.tooFar'), value: q.refused_check_ins.too_far },
    { key: 'poor_gps', label: t('attendance.dashboard.quality.poorGps'), value: q.refused_check_ins.poor_gps },
    { key: 'other', label: t('attendance.dashboard.quality.other'), value: q.refused_check_ins.other },
  ]
  return (
    <Card title={t('attendance.dashboard.quality.title')}>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {items.map((i) => (
          <div key={i.key} className="rounded-lg bg-stone-50 p-3">
            <dt className="text-xs text-stone-500">{i.label}</dt>
            <dd className="text-xl font-semibold tabular-nums text-stone-900">{i.value}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-2 text-xs text-stone-500">
        {t('attendance.dashboard.quality.refusedTotal', { count: q.refused_check_ins.total })}
      </p>
    </Card>
  )
}
