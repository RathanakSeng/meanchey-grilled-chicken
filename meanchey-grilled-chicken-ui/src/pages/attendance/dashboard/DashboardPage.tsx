import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'
import { useAuth } from '@/auth/AuthProvider'
import { Icon } from '@/components/icons'
import { KpiGrid, type Kpi } from '@/components/KpiGrid'
import { Alert, Badge, Button, Card, EmptyState, Input, PageHeader, Select, cx } from '@/components/ui'
import { useErrorMessage } from '@/lib/errors'
import { useFormatDay, useLocalized } from '@/lib/format'
import { paths } from '@/lib/paths'
import { isTelegramMiniApp } from '@/lib/telegram'
import type { AttendanceDashboard, DashboardEmployee, DashboardHeatCell, ShiftCode, UserRef } from '@/lib/types'
import { businessToday, useAttendanceDashboard, useShiftName, type DashboardParams } from '../api'
import { exportDashboardXlsx } from './exportDashboard'
import { daysBetween, presetRange, useDashboardFormat, type Preset } from './format'

const MAX_DAYS = 366
const PRESETS: Preset[] = ['month', 'last_month', 'week', 'custom']
/** Heatmap: one hue, light → dark = more problems (late + absent) in the cell. */
const HEAT_STEPS = ['bg-stone-50 text-stone-400', 'bg-red-100 text-red-900', 'bg-red-200 text-red-900', 'bg-red-400 text-white', 'bg-red-600 text-white', 'bg-red-800 text-white']

function heatClass(count: number, max: number): string {
  if (count === 0) return HEAT_STEPS[0]
  return HEAT_STEPS[Math.min(5, 1 + Math.floor(((count - 1) / Math.max(1, max)) * 5))]
}

/** Filters in the URL: ?period=month|last_month|week|custom (&from&to) &workplace &role &shift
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

/** Attendance → Dashboard (attendance.view): how the period went and who needs a talk. Four KPIs
 *  against the previous period, when problems happen (weekday × shift, with who is behind each
 *  cell) and one row per employee (Excel export with every detail column). Filters live in the
 *  URL. The numbers are each employee's My attendance figures. */
export function DashboardPage() {
  const { t } = useTranslation()
  const errorMessage = useErrorMessage()
  const formatDay = useFormatDay()
  const { preset, filters, set, today } = useDashboardFilters()
  const tooLong = daysBetween(filters.from, filters.to) > MAX_DAYS
  const reversed = filters.to < filters.from
  const query = useAttendanceDashboard(filters)
  const data = query.data
  const [sort, setSort] = useState<Sort>(null)
  const rows = useSortedRows(data, sort)
  const exporter = useExport(data, rows, filters, preset)

  return (
    <>
      <PageHeader
        title={t('attendance.dashboard.title')}
        back={paths.attendance}
        subtitle={`${formatDay(filters.from)} – ${formatDay(filters.to)}`}
      />
      <div className="min-w-0 space-y-4">
        <Filters
          data={data}
          preset={preset}
          filters={filters}
          set={set}
          today={today}
          excel={
            <Button
              variant="secondary"
              className="ml-auto"
              onClick={() => void exporter.run()}
              loading={exporter.busy}
              disabled={rows.length === 0}
            >
              <Icon name="download" width={16} height={16} />
              {t('attendance.dashboard.exportExcel')}
            </Button>
          }
        />
        {(tooLong || reversed) && (
          <Alert tone="warning">{t(tooLong ? 'attendance.dashboard.tooLong' : 'attendance.dashboard.reversed')}</Alert>
        )}
        {exporter.error && <Alert tone="error">{exporter.error}</Alert>}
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
          <>
            <Kpis data={data} loading={query.isPending} />
            {query.isPending ? (
              <div className="space-y-4">
                <Skeleton className="h-48" />
                <Skeleton className="h-72" />
              </div>
            ) : data && data.kpis.expected === 0 ? (
              <Card>
                <EmptyState>{t('attendance.dashboard.empty')}</EmptyState>
              </Card>
            ) : (
              data && (
                <>
                  <HeatmapCard data={data} />
                  <EmployeesCard data={data} rows={rows} sort={sort} onSort={setSort} />
                </>
              )
            )}
          </>
        )}
      </div>
    </>
  )
}

function Skeleton({ className }: { className?: string }) {
  return <div className={cx('animate-pulse rounded-xl bg-stone-200/70', className)} />
}

// --- Filters -------------------------------------------------------------------------------------

function Filters({
  data,
  preset,
  filters,
  set,
  today,
  excel,
}: {
  data: AttendanceDashboard | undefined
  preset: Preset
  filters: DashboardParams
  set(values: Record<string, string>): void
  today: string
  excel: ReactNode
}) {
  const { t } = useTranslation()
  const workplaces = data?.workplace_options ?? []
  const choose = (p: Preset) =>
    p === 'custom' ? set({ period: 'custom', from: filters.from, to: filters.to }) : set({ period: p === 'month' ? '' : p, from: '', to: '' })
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
      <div className="flex flex-wrap items-center gap-2">
        {workplaces.length > 1 && (
          <Select
            className="w-full sm:w-48"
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
        <EmployeePicker data={data} filters={filters} onChange={(ids) => set({ employees: ids.join(',') })} />
        <MoreFilters data={data} filters={filters} set={set} />
        {excel}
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

/** Closes a popover on an outside click or Escape. */
function usePopover() {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', esc)
    }
  }, [open])
  return { open, setOpen, box }
}

function PopoverButton({ open, active, onClick, children }: { open: boolean; active: boolean; onClick(): void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-expanded={open}
      onClick={onClick}
      className={cx(
        'flex w-full items-center justify-between gap-2 rounded-lg bg-white px-3 py-2 text-sm shadow-sm ring-1 ring-inset',
        active ? 'text-brand-700 ring-brand-400' : 'text-stone-700 ring-stone-300',
      )}
    >
      {children}
      <Icon name="chevronDown" width={16} height={16} />
    </button>
  )
}

/** "More": Role and Shift, in a popover; the button counts the ones set. */
function MoreFilters({
  data,
  filters,
  set,
}: {
  data: AttendanceDashboard | undefined
  filters: DashboardParams
  set(values: Record<string, string>): void
}) {
  const { t } = useTranslation()
  const localized = useLocalized()
  const { open, setOpen, box } = usePopover()
  const count = Number(Boolean(filters.role)) + Number(Boolean(filters.shift))
  return (
    <div ref={box} className="relative">
      <PopoverButton open={open} active={count > 0} onClick={() => setOpen(!open)}>
        <span>{count ? t('attendance.dashboard.moreCount', { count }) : t('attendance.dashboard.more')}</span>
      </PopoverButton>
      {open && (
        <div className="absolute left-0 z-30 mt-1 w-64 space-y-2 rounded-xl bg-white p-3 shadow-lg ring-1 ring-stone-200">
          <label className="block text-xs font-medium text-stone-600">
            {t('attendance.today.role')}
            <Select className="mt-1" value={filters.role} onChange={(e) => set({ role: e.target.value })}>
              <option value="">{t('attendance.today.allRoles')}</option>
              <option value="staff">{t('roles.staff')}</option>
              <option value="supervisor">{t('roles.supervisor')}</option>
            </Select>
          </label>
          <label className="block text-xs font-medium text-stone-600">
            {t('attendance.dashboard.shift')}
            <Select className="mt-1" value={filters.shift} onChange={(e) => set({ shift: e.target.value })}>
              <option value="">{t('attendance.dashboard.allShifts')}</option>
              {(data?.shifts ?? []).map((s) => (
                <option key={s.code} value={s.code}>
                  {localized(s)}
                </option>
              ))}
            </Select>
          </label>
          {count > 0 && (
            <Button variant="ghost" block onClick={() => set({ role: '', shift: '' })}>
              {t('attendance.dashboard.clearMore')}
            </Button>
          )}
        </div>
      )}
    </div>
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
  const { open, setOpen, box } = usePopover()
  const [q, setQ] = useState('')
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
    <div ref={box} className="relative w-full sm:w-56">
      <PopoverButton open={open} active={selected.size > 0} onClick={() => setOpen(!open)}>
        <span className="truncate">
          {selected.size
            ? t('attendance.dashboard.employeesSelected', { count: selected.size })
            : t('attendance.dashboard.allEmployees')}
        </span>
      </PopoverButton>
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

// --- KPIs ----------------------------------------------------------------------------------------

/** "vs Nov" (a whole month), "vs last week" (Monday–Sunday), else "vs previous 5 days". */
function useComparedTo(data: AttendanceDashboard | undefined): string {
  const { t } = useTranslation()
  if (!data) return ''
  const { start, end } = data.previous
  const days = daysBetween(start, end)
  if (start.endsWith('-01') && presetRange('month', start)[1] === end) {
    return t('attendance.dashboard.vs', { what: t(`common.monthsShort.${Number(start.slice(5, 7))}`) })
  }
  if (days === 7 && new Date(`${start}T00:00:00Z`).getUTCDay() === 1) return t('attendance.dashboard.vsLastWeek')
  return t('attendance.dashboard.vsDays', { count: days })
}

/** ▲ / ▼ and the size of the change, green when better, red when worse (stone when neutral). */
function Delta({ value, text, better }: { value: number; text: string; better: 'up' | 'down' | null }) {
  const { t } = useTranslation()
  const good = better === null || value === 0 ? null : (value > 0) === (better === 'up')
  return (
    <span className={cx('font-medium', good === null ? 'text-stone-500' : good ? 'text-green-700' : 'text-red-700')}>
      {value === 0 ? t('attendance.dashboard.same') : `${value > 0 ? '▲' : '▼'} ${text}`}
    </span>
  )
}

function Kpis({ data, loading }: { data: AttendanceDashboard | undefined; loading: boolean }) {
  const { t } = useTranslation()
  const f = useDashboardFormat()
  const vs = useComparedTo(data)
  const k = data?.kpis
  const p = data?.previous.kpis
  /** The change and "vs Nov"; nothing to compare with when the previous period had no shifts. */
  const delta = (value: number | null, text: string, better: 'up' | 'down' | null, needsShifts = true) =>
    value == null || (needsShifts && !p?.expected) ? (
      <span className="text-stone-400">{t('attendance.dashboard.noPrevious', { vs })}</span>
    ) : (
      <>
        <Delta value={Math.round(value * 10) / 10} text={text} better={better} /> <span>{vs}</span>
      </>
    )
  const rateDelta = k && p && k.attendance_rate != null && p.attendance_rate != null ? k.attendance_rate - p.attendance_rate : null
  const items: Kpi[] = [
    {
      key: 'attendance',
      label: t('attendance.dashboard.kpis.attendance'),
      value: k ? f.rate(k.attendance_rate) : undefined,
      detail: k && p && (
        <>
          <span className="block">{t('attendance.dashboard.kpis.attendanceDetail', { attended: k.attended, expected: k.expected })}</span>
          <span className="block">{delta(rateDelta, f.number(Math.abs(rateDelta ?? 0)), 'up')}</span>
        </>
      ),
      icon: 'check',
      tone: 'bg-teal-50 text-teal-700',
    },
    {
      key: 'late',
      label: t('attendance.dashboard.kpis.late'),
      value: k?.late,
      detail: k && p && (
        <>
          <span className="block">
            {t('attendance.dashboard.kpis.lateDetail', {
              average: k.avg_late_minutes == null ? '—' : f.lateMinutes(k.avg_late_minutes),
            })}
          </span>
          <span className="block">{delta(k.late - p.late, String(Math.abs(k.late - p.late)), 'down')}</span>
        </>
      ),
      icon: 'clock',
      tone: 'bg-amber-50 text-amber-700',
    },
    {
      key: 'balance',
      label: t('attendance.dashboard.kpis.balance'),
      value: k ? f.hours(k.balance_minutes) : undefined,
      valueClassName: !k || k.balance_minutes === 0 ? undefined : k.balance_minutes < 0 ? 'text-red-700' : 'text-green-700',
      detail: k && p && (
        <>
          <span className="block">
            {t('attendance.dashboard.kpis.balanceDetail', { extra: f.hours(k.extra_minutes), missing: f.hours(-k.missing_minutes) })}
          </span>
          <span className="block">
            {delta(k.balance_minutes - p.balance_minutes, f.hours(Math.abs(k.balance_minutes - p.balance_minutes), false), 'up')}
          </span>
        </>
      ),
      icon: 'scale',
      tone: 'bg-stone-100 text-stone-700',
    },
    {
      key: 'requests',
      label: t('attendance.dashboard.kpis.requests'),
      value: k?.requests.pending,
      detail: k && p && (
        <>
          <span className="block">{t('attendance.dashboard.kpis.requestsDetail')}</span>
          <span className="block">
            {delta(k.requests.pending - p.requests.pending, String(Math.abs(k.requests.pending - p.requests.pending)), null, false)}
          </span>
        </>
      ),
      icon: 'clipboard',
      tone: 'bg-sky-50 text-sky-700',
      href: paths.attendanceRequests,
    },
  ]
  return <KpiGrid items={items} loading={loading} />
}

// --- When problems happen ------------------------------------------------------------------------

function HeatmapCard({ data }: { data: AttendanceDashboard }) {
  const { t } = useTranslation()
  const shiftName = useShiftName()
  const [focus, setFocus] = useState<{ weekday: number; code: ShiftCode } | null>(null)
  const codes = [...new Set(data.heatmap.map((c) => c.shift_code))] as ShiftCode[]
  const cell = (wd: number, code: ShiftCode) => data.heatmap.find((c) => c.weekday === wd && c.shift_code === code)
  const max = Math.max(0, ...data.heatmap.map((c) => c.late + c.absent))
  const weekday = (wd: number) => t(`common.weekdaysShort.${wd % 7}`)
  const picked = focus && cell(focus.weekday, focus.code)
  const describe = (c: DashboardHeatCell) =>
    t('attendance.dashboard.heatCell', { day: weekday(c.weekday), shift: shiftName(c.shift_code), late: c.late, absent: c.absent })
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
              const n = c.late + c.absent
              const active = focus?.weekday === wd && focus.code === code
              return (
                <button
                  key={wd}
                  type="button"
                  aria-label={describe(c)}
                  title={describe(c)}
                  aria-pressed={active}
                  disabled={n === 0}
                  onClick={() => setFocus(active ? null : { weekday: wd, code })}
                  className={cx(
                    'flex h-11 items-center justify-center rounded-md text-sm font-semibold tabular-nums ring-2 transition',
                    heatClass(n, max),
                    active ? 'ring-stone-800' : 'ring-transparent hover:ring-stone-400',
                    n === 0 && 'cursor-default font-normal',
                  )}
                >
                  {c.expected ? n : '·'}
                </button>
              )
            })}
          </div>
        ))}
      </div>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-stone-500">
        <span>{t('attendance.dashboard.heatHint')}</span>
        <span className="flex items-center gap-1" aria-hidden>
          {t('attendance.dashboard.heatFewer')}
          {HEAT_STEPS.slice(1).map((c) => (
            <span key={c} className={cx('h-3 w-5 rounded-sm', c)} />
          ))}
          {t('attendance.dashboard.heatMore')}
        </span>
      </div>
      {picked && (
        <div className="mt-3 rounded-lg bg-stone-50 p-3" aria-live="polite">
          <p className="mb-2 text-sm font-semibold text-stone-800">{describe(picked)}</p>
          <ul className="divide-y divide-stone-200/70">
            {picked.employees.map((e) => (
              <li key={e.user.id ?? e.user.full_name} className="flex items-center justify-between gap-3 py-1.5 text-sm">
                <EmployeeLink user={e.user} />
                <span className="flex gap-2 text-xs">
                  {e.late > 0 && <Badge tone="amber">{t('attendance.dashboard.lateTimes', { count: e.late })}</Badge>}
                  {e.absent > 0 && <Badge tone="red">{t('attendance.dashboard.absentTimes', { count: e.absent })}</Badge>}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  )
}

/** The employee's attendance page; the viewer's own row → My attendance. */
function EmployeeLink({ user }: { user: UserRef }) {
  const { me } = useAuth()
  const to = user.id === me?.user.id ? paths.myAttendance : user.id ? paths.attendanceEmployee(user.id) : null
  return to ? (
    <Link to={to} className="font-medium text-brand-700 hover:underline">
      {user.full_name}
    </Link>
  ) : (
    <span>{user.full_name}</span>
  )
}

// --- Employees -----------------------------------------------------------------------------------

type SortKey = 'name' | 'attendance' | 'late' | 'absent' | 'forgot' | 'early' | 'balance' | 'request'
type Sort = { key: SortKey; desc: boolean } | null

const SORT_VALUE: Record<SortKey, (e: DashboardEmployee) => string | number> = {
  name: (e) => e.user.full_name.toLowerCase(),
  attendance: (e) => e.attendance_rate ?? -1,
  late: (e) => e.late_count * 100_000 + e.late_minutes,
  absent: (e) => e.absent,
  forgot: (e) => e.forgot,
  early: (e) => e.early_leave,
  balance: (e) => e.balance_minutes,
  request: (e) => e.pending_requests,
}

/** Default: needs attention first (the API's score, highest first), then the API's order. */
function useSortedRows(data: AttendanceDashboard | undefined, sort: Sort): DashboardEmployee[] {
  return useMemo(() => {
    const list = (data?.employees ?? []).map((e, i) => ({ e, i }))
    const by = sort ? SORT_VALUE[sort.key] : null
    return list
      .sort((a, b) => {
        if (!by) return b.e.score - a.e.score || a.i - b.i
        const x = by(a.e)
        const y = by(b.e)
        const c = x < y ? -1 : x > y ? 1 : 0
        return (sort!.desc ? -c : c) || a.i - b.i
      })
      .map((x) => x.e)
  }, [data, sort])
}

function EmployeesCard({
  data,
  rows,
  sort,
  onSort,
}: {
  data: AttendanceDashboard
  rows: DashboardEmployee[]
  sort: Sort
  onSort(sort: Sort): void
}) {
  const { t } = useTranslation()
  const f = useDashboardFormat()
  const several = data.workplace_options.length > 1
  const columns: { key: SortKey; label: string; numeric?: boolean }[] = [
    { key: 'name', label: t('attendance.today.employee') },
    { key: 'attendance', label: t('attendance.dashboard.cols.attendance'), numeric: true },
    { key: 'late', label: t('attendance.dashboard.cols.late'), numeric: true },
    { key: 'absent', label: t('attendance.dashboard.cols.absent'), numeric: true },
    { key: 'forgot', label: t('attendance.dashboard.cols.forgot'), numeric: true },
    { key: 'early', label: t('attendance.dashboard.cols.earlyLeave'), numeric: true },
    { key: 'balance', label: t('attendance.dashboard.cols.balance'), numeric: true },
    { key: 'request', label: t('attendance.dashboard.cols.request') },
  ]
  // Ascending, descending, then the default order again.
  const toggle = (key: SortKey) => onSort(sort?.key === key ? (sort.desc ? null : { key, desc: true }) : { key, desc: false })
  const dash = <span className="text-stone-300">—</span>
  const cell = (e: DashboardEmployee, key: SortKey): ReactNode => {
    switch (key) {
      case 'name':
        return (
          <span className="flex items-start gap-2">
            <span
              className={cx('mt-1.5 h-2 w-2 shrink-0 rounded-full', e.needs_attention ? 'bg-red-600' : 'bg-transparent')}
              title={e.needs_attention ? t('attendance.dashboard.needsAttention') : undefined}
              aria-label={e.needs_attention ? t('attendance.dashboard.needsAttention') : undefined}
              role={e.needs_attention ? 'img' : undefined}
            />
            <span className="min-w-0">
              <EmployeeLink user={e.user} />
              {several && e.workplace && <span className="block text-xs text-stone-500">{e.workplace.name}</span>}
            </span>
          </span>
        )
      case 'attendance':
        return e.expected ? t('attendance.dashboard.attendanceCell', { attended: e.attended, expected: e.expected, rate: f.rate(e.attendance_rate) }) : dash
      case 'late':
        return e.late_count ? `${e.late_count} · ${f.lateMinutes(e.late_minutes)}` : dash
      case 'absent':
        return e.absent || dash
      case 'forgot':
        return e.forgot || dash
      case 'early':
        return e.early_leave || dash
      case 'balance':
        return (
          <span className={e.balance_minutes < 0 ? 'text-red-700' : e.balance_minutes > 0 ? 'text-green-700' : ''}>
            {f.hours(e.balance_minutes)}
          </span>
        )
      case 'request':
        return e.pending_requests ? <Badge tone="amber">{t('attendance.dashboard.pending')}</Badge> : dash
    }
  }
  return (
    <Card title={t('attendance.dashboard.employees', { count: rows.length })} className="min-w-0">
      {rows.length === 0 ? (
        <EmptyState>{t('attendance.today.empty')}</EmptyState>
      ) : (
        <div className="-mx-4 overflow-x-auto sm:-mx-5">
          <table className="min-w-full text-sm">
            <thead>
              <tr className="border-b border-stone-200 text-left text-xs text-stone-500">
                {columns.map((c) => (
                  <th
                    key={c.key}
                    scope="col"
                    aria-sort={sort?.key === c.key ? (sort.desc ? 'descending' : 'ascending') : 'none'}
                    className={cx('whitespace-nowrap px-3 py-2 font-medium first:pl-4 sm:first:pl-5', c.numeric && 'text-right')}
                  >
                    <button type="button" onClick={() => toggle(c.key)} className="inline-flex items-center gap-1 hover:text-stone-800">
                      {c.label}
                      {sort?.key === c.key && <span aria-hidden>{sort.desc ? '▼' : '▲'}</span>}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.user.id ?? e.user.full_name} className="border-b border-stone-100 align-top">
                  {columns.map((c) => (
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

// --- Excel ---------------------------------------------------------------------------------------

/** The rows on screen, in their order, with every detail column (more than the table shows). */
function useExport(data: AttendanceDashboard | undefined, rows: DashboardEmployee[], filters: DashboardParams, preset: Preset) {
  const { t } = useTranslation()
  const formatDay = useFormatDay()
  const localized = useLocalized()
  const errorMessage = useErrorMessage()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const run = async () => {
    if (!data) return
    setBusy(true)
    setError(null)
    try {
      const several = data.workplace_options.length > 1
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
        picked.length > 0 && t('attendance.dashboard.export.employees', { names: picked.map((o) => o.user.full_name).join(', ') }),
      ].filter(Boolean) as string[]
      const hours = (m: number) => Math.round((m / 60) * 10) / 10
      const H = '+0.0;-0.0;0'
      const columns: { header: string; width: number; numFmt?: string; value(e: DashboardEmployee): string | number | null }[] = [
        { header: t('attendance.today.employee'), width: 26, value: (e) => e.user.full_name },
        { header: t('attendance.today.role'), width: 14, value: (e) => t(`roles.${e.role}`) },
        ...(several ? [{ header: t('attendance.today.workplace'), width: 18, value: (e: DashboardEmployee) => e.workplace?.name ?? '' }] : []),
        { header: t('attendance.dashboard.cols.expected'), width: 12, value: (e) => e.expected },
        { header: t('attendance.dashboard.cols.attended'), width: 12, value: (e) => e.attended },
        { header: t('attendance.dashboard.cols.rate'), width: 12, numFmt: '0.0', value: (e) => e.attendance_rate },
        { header: t('attendance.dashboard.cols.lateCount'), width: 12, value: (e) => e.late_count },
        { header: t('attendance.dashboard.cols.lateMinutes'), width: 12, value: (e) => e.late_minutes },
        { header: t('attendance.dashboard.cols.absent'), width: 12, value: (e) => e.absent },
        { header: t('attendance.dashboard.cols.forgot'), width: 12, value: (e) => e.forgot },
        { header: t('attendance.dashboard.cols.earlyLeave'), width: 12, value: (e) => e.early_leave },
        { header: t('attendance.dashboard.cols.extra'), width: 12, numFmt: H, value: (e) => hours(e.extra_minutes) },
        { header: t('attendance.dashboard.cols.missing'), width: 12, numFmt: H, value: (e) => -hours(e.missing_minutes) },
        { header: t('attendance.dashboard.cols.balanceHours'), width: 12, numFmt: H, value: (e) => hours(e.balance_minutes) },
        { header: t('attendance.dashboard.cols.pending'), width: 12, value: (e) => e.pending_requests },
        {
          header: t('attendance.dashboard.cols.latest'),
          width: 16,
          value: (e) => (e.latest_request_status ? t(`attendance.requests.status.${e.latest_request_status}`) : ''),
        },
        { header: t('attendance.dashboard.needsAttention'), width: 16, value: (e) => (e.needs_attention ? t('attendance.dashboard.needsAttention') : '') },
      ]
      await exportDashboardXlsx({
        title: t('attendance.dashboard.title'),
        info,
        columns: columns.map(({ header, width, numFmt }) => ({ header, width, numFmt })),
        rows: rows.map((e) => columns.map((c) => c.value(e))),
        highlighted: new Set(rows.flatMap((e, i) => (e.needs_attention ? [i] : []))),
        fileName: `attendance-dashboard-${filters.from}_${filters.to}.xlsx`,
        preferShare: isTelegramMiniApp,
      })
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  return { run, busy, error }
}
