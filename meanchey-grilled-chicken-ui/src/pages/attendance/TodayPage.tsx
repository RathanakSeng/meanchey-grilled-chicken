import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'
import { usePermission } from '@/auth/usePermission'
import { ActionMenu } from '@/components/ActionMenu'
import { Icon } from '@/components/icons'
import { Alert, Badge, Button, Card, EmptyState, Input, PageHeader, Select, cx } from '@/components/ui'
import { useErrorMessage } from '@/lib/errors'
import { useFormatDay } from '@/lib/format'
import { paths } from '@/lib/paths'
import type {
  AttendanceDay,
  AttendanceDayCell,
  AttendanceDayRow,
  AttendanceDayShift,
  AttendanceRecord,
  ShiftCode,
} from '@/lib/types'
import {
  businessToday,
  clockTime,
  statusTone,
  useAttendanceDay,
  useDayOffText,
  useShiftName,
  useStatusText,
} from './api'
import { FixSheet, type FixTarget } from './FixSheet'
import { addDays } from './scheduling/shared'

/** A count tile's filter (`?status`, with `?shift`). `present` / `no_record` are older links. */
export type CountStatus = 'checked_in' | 'late' | 'absent' | 'not_yet' | 'forgot_checkout' | 'left_early'
type StatusParam = CountStatus | 'present' | 'no_record' | ''

const ON_TIME_PREVIEW = 5
const LIVE_PHASES = new Set(['check_in_open', 'in_progress', 'check_out_open'])

/** Whole minutes a checked-out shift ended before its scheduled end (0 otherwise), like the API. */
export function leftEarlyMinutes(r: AttendanceRecord | null | undefined): number {
  if (!r || r.checkout_status !== 'checked_out' || !r.check_out_at) return 0
  return Math.max(0, Math.floor((Date.parse(r.scheduled_end) - Date.parse(r.check_out_at)) / 60_000))
}

/** Does a shift cell match a count tile's status? `absent` includes "no record" (past the cutoff). */
export function cellMatches(cell: AttendanceDayCell | undefined, status: StatusParam): boolean {
  if (!status) return true
  if (!cell) return false
  const r = cell.record
  switch (status) {
    case 'checked_in':
      return r?.status === 'present' || r?.status === 'late'
    case 'absent':
      return cell.state === 'no_record' || r?.status === 'absent'
    case 'not_yet':
    case 'no_record':
      return cell.state === status
    case 'forgot_checkout':
      return r?.checkout_status === 'forgot_checkout'
    case 'left_early':
      return leftEarlyMinutes(r) > 0
    default:
      return r?.status === status
  }
}

/** 0 = absent / no record, 1 = late, forgot check-out or left early (needs attention),
 *  2 = not yet, 3 = fine. */
export function severity(row: AttendanceDayRow): number {
  let worst = 3
  for (const c of Object.values(row.shifts)) {
    if (!c) continue
    const r = c.record
    const v =
      c.state === 'no_record' || r?.status === 'absent'
        ? 0
        : r?.status === 'late' || r?.checkout_status === 'forgot_checkout' || leftEarlyMinutes(r) > 0
          ? 1
          : c.state === 'not_yet'
            ? 2
            : 3
    worst = Math.min(worst, v)
  }
  return worst
}

/** The list's groups, in order: needs attention (absent first), not yet, on time. */
export function groupRows(rows: AttendanceDayRow[]) {
  const ranked = rows.map((r, i) => ({ r, i, s: severity(r) }))
  const pick = (test: (s: number) => boolean) =>
    ranked.filter((x) => test(x.s)).sort((a, b) => a.s - b.s || a.i - b.i).map((x) => x.r)
  return { attention: pick((s) => s <= 1), notYet: pick((s) => s === 2), onTime: pick((s) => s === 3) }
}

/** The row's shift at its own workplace (each workplace has its schedule), else the headline one. */
function rowShift(day: AttendanceDay, row: AttendanceDayRow, shift: AttendanceDayShift): AttendanceDayShift {
  const own = day.workplaces.find((w) => w.id === row.workplace?.id)
  return own?.shifts.find((s) => s.code === shift.code) ?? shift
}

/** Today (attendance.view): who's here right now and what needs fixing. One count row per shift
 *  (each count filters the list to that shift and status: ?shift&status, also the bell's links),
 *  search and workplace, then the employees grouped (needs attention, not yet, on time) with both
 *  shifts side by side; Fix with attendance.correct; Export CSV in the ⋯ menu. */
export function TodayPage() {
  const { t } = useTranslation()
  const errorMessage = useErrorMessage()
  const canCorrect = usePermission('attendance.correct')
  const formatDay = useFormatDay()
  const shiftName = useShiftName()
  const statusText = useStatusText()
  const [params, setParams] = useSearchParams()
  const today = businessToday()
  const date = params.get('date') || today
  const status = (params.get('status') ?? '') as StatusParam
  const q = params.get('q') ?? ''
  const workplaceId = params.get('workplace') ?? ''
  const shiftCode = (params.get('shift') ?? '') as ShiftCode | ''
  const day = useAttendanceDay({ date, workplaceId })
  const dayOffText = useDayOffText()
  const [fix, setFix] = useState<FixTarget | null>(null)

  const set = (values: Record<string, string>) => {
    const next = new URLSearchParams(params)
    for (const [key, value] of Object.entries(values)) {
      if (value) next.set(key, value)
      else next.delete(key)
    }
    setParams(next, { replace: true })
  }
  const setDate = (value: string) => set({ date: value === today ? '' : value })
  /** Tap a count: filter to that shift and status; tap it again to clear. */
  const toggleCount = (code: ShiftCode, s: CountStatus) =>
    status === s && shiftCode === code ? set({ shift: '', status: '' }) : set({ shift: code, status: s })

  const matches = (r: AttendanceDayRow) => {
    const needle = q.trim().toLowerCase()
    return (
      !needle ||
      r.user.full_name.toLowerCase().includes(needle) ||
      (r.position ?? '').toLowerCase().includes(needle) ||
      (r.user.telegram_username ?? '').toLowerCase().includes(needle)
    )
  }
  const rows = useMemo(
    () =>
      (day.data?.rows ?? []).filter(
        (r) =>
          matches(r) &&
          (!status ||
            (shiftCode
              ? cellMatches(r.shifts[shiftCode], status)
              : Object.values(r.shifts).some((c) => cellMatches(c, status)))),
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [day.data, q, status, shiftCode],
  )
  const groups = useMemo(() => groupRows(rows), [rows])

  const shifts = day.data?.shifts ?? []
  const tz = day.data?.timezone
  const options = day.data?.workplace_options ?? []
  const several = options.length > 1
  const showWorkplace = several && !workplaceId
  const fixFor = (row: AttendanceDayRow, s: AttendanceDayShift) =>
    canCorrect && day.data
      ? () => setFix({ row, shift: rowShift(day.data!, row, s), cell: row.shifts[s.code], date })
      : undefined
  const notCounted = day.data
    ? [
        ...day.data.starts_later.filter(matches).map((row) => ({ row, later: true })),
        ...day.data.not_tracked.filter(matches).map((row) => ({ row, later: false })),
      ]
    : []

  /** The rows the filters show as a spreadsheet file (BOM so Excel reads Khmer). */
  const exportCsv = () => {
    if (!day.data) return
    const cols = [
      t('attendance.today.employee'),
      t('attendance.today.role'),
      t('userForm.position'),
      t('attendance.today.workplace'),
      ...shifts.flatMap((s) => [
        `${shiftName(s.code)} · ${t('attendance.today.status')}`,
        `${shiftName(s.code)} · ${t('attendance.today.csvIn')}`,
        `${shiftName(s.code)} · ${t('attendance.today.csvOut')}`,
      ]),
    ]
    const cell = (v: string) => `"${v.replace(/"/g, '""')}"`
    const lines = [
      cols,
      ...[...groups.attention, ...groups.notYet, ...groups.onTime].map((row) => [
        row.user.full_name,
        t(`roles.${row.role}`),
        row.position ?? '',
        row.workplace?.name ?? '',
        ...shifts.flatMap((s) => {
          const c = row.shifts[s.code]
          const r = c?.record
          return [
            r ? statusText(r) : t(`attendance.state.${c?.state ?? 'not_yet'}`),
            clockTime(r?.check_in_at, tz),
            r?.checkout_status === 'forgot_checkout' ? t('attendance.status.forgot_checkout') : clockTime(r?.check_out_at, tz),
          ]
        }),
      ]),
    ]
    const blob = new Blob(['﻿' + lines.map((l) => l.map(cell).join(',')).join('\r\n')], {
      type: 'text/csv;charset=utf-8',
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `attendance-${date}.csv`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <>
      <PageHeader
        title={t('attendance.today.title')}
        back={paths.attendance}
        subtitle={
          <>
            {formatDay(date, { dateStyle: 'full' })}
            {date === today && <span className="font-semibold text-brand-700"> · {t('attendance.today.todayTag')}</span>}
          </>
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center rounded-lg bg-white ring-1 ring-inset ring-stone-300">
              <button
                type="button"
                onClick={() => setDate(addDays(date, -1))}
                className="rounded-l-lg p-2 text-stone-600 hover:bg-stone-50"
                aria-label={t('attendance.today.previousDay')}
              >
                <Icon name="chevronLeft" width={18} height={18} />
              </button>
              <input
                type="date"
                value={date}
                max={today}
                onChange={(e) => e.target.value && setDate(e.target.value)}
                aria-label={t('attendance.today.date')}
                className="border-x border-stone-200 bg-transparent px-2 py-1.5 text-sm text-stone-800 focus:outline-none"
              />
              <button
                type="button"
                disabled={date >= today}
                onClick={() => setDate(addDays(date, 1))}
                className="rounded-r-lg p-2 text-stone-600 hover:bg-stone-50 disabled:cursor-not-allowed disabled:opacity-40"
                aria-label={t('attendance.today.nextDay')}
              >
                <Icon name="chevronRight" width={18} height={18} />
              </button>
            </div>
            <Button variant="secondary" disabled={date === today} onClick={() => setDate(today)}>
              {t('attendance.today.todayButton')}
            </Button>
            <ActionMenu
              label={t('attendance.today.more')}
              items={
                day.data && rows.length > 0
                  ? [{ key: 'csv', label: t('attendance.today.export'), icon: 'download', onSelect: exportCsv }]
                  : []
              }
            />
          </div>
        }
      />

      {day.isError && <Alert tone="error">{errorMessage(day.error)}</Alert>}
      {day.data?.day_off && (
        <Alert tone="warning" className="mb-4">
          {t('attendance.today.dayOff', { what: dayOffText(day.data.day_off), name: headlineName(day.data) })}
        </Alert>
      )}

      <ShiftCounts
        day={day.data}
        loading={day.isLoading}
        live={date === today}
        selected={status ? { code: shiftCode, status } : null}
        onPick={toggleCount}
      />

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="relative min-w-0 flex-1 sm:max-w-sm">
          <Icon
            name="search"
            width={16}
            height={16}
            className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-stone-400"
          />
          <Input
            type="search"
            className="pl-9"
            aria-label={t('attendance.today.search')}
            placeholder={t('attendance.today.searchPlaceholder')}
            value={q}
            onChange={(e) => set({ q: e.target.value })}
          />
        </div>
        {several && (
          <Select
            className="w-full sm:w-48"
            aria-label={t('attendance.today.workplace')}
            value={workplaceId}
            onChange={(e) => set({ workplace: e.target.value })}
          >
            <option value="">{t('attendance.today.allWorkplaces')}</option>
            {options.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
          </Select>
        )}
        {status && (
          <button
            type="button"
            onClick={() => set({ shift: '', status: '' })}
            className="inline-flex items-center gap-1 rounded-full bg-brand-50 px-3 py-1 text-sm font-medium text-brand-800 ring-1 ring-brand-200 hover:bg-brand-100"
          >
            {shiftCode
              ? t('attendance.today.filteredTo', { shift: shiftName(shiftCode), status: t(`attendance.today.count.${countKey(status)}`) })
              : t(`attendance.today.count.${countKey(status)}`)}
            <span aria-hidden>×</span>
            <span className="sr-only">{t('attendance.today.clearFilter')}</span>
          </button>
        )}
      </div>

      <div className={cx('space-y-4', day.isFetching && !day.isLoading && 'opacity-70')}>
        {rows.length === 0 ? (
          <Card>
            <EmptyState>{day.isLoading ? t('common.loading') : t('attendance.today.empty')}</EmptyState>
          </Card>
        ) : (
          day.data && (
            <>
              <Group
                title={t('attendance.today.groups.attention')}
                tone="red"
                rows={groups.attention}
                day={day.data}
                showWorkplace={showWorkplace}
                fixFor={fixFor}
              />
              <Group
                title={t('attendance.today.groups.notYet')}
                tone="neutral"
                rows={groups.notYet}
                day={day.data}
                showWorkplace={showWorkplace}
                fixFor={fixFor}
              />
              <Group
                title={t('attendance.today.groups.onTime')}
                tone="green"
                rows={groups.onTime}
                day={day.data}
                showWorkplace={showWorkplace}
                fixFor={fixFor}
                preview={ON_TIME_PREVIEW}
              />
            </>
          )
        )}
        <NotCounted items={notCounted} showWorkplace={showWorkplace} />
      </div>
      {fix && tz && <FixSheet target={fix} timezone={tz} onClose={() => setFix(null)} />}
    </>
  )
}

/** The translation key of a status filter (older links read as their tile). */
function countKey(status: StatusParam): CountStatus {
  if (status === 'present') return 'checked_in'
  if (status === 'no_record') return 'absent'
  return status || 'checked_in'
}

/** The workplace whose day the headline shows: the filtered one, else the default. */
function headlineName(day: AttendanceDay): string {
  const id = day.workplace_id ?? day.workplaces.find((w) => w.is_default)?.id
  return day.workplaces.find((w) => w.id === id)?.name ?? ''
}

// --- Counts --------------------------------------------------------------------------------------

const COUNT_TONE: Record<CountStatus, string> = {
  checked_in: 'text-stone-900',
  late: 'text-amber-700',
  absent: 'text-red-700',
  not_yet: 'text-stone-600',
  forgot_checkout: 'text-violet-700',
  left_early: 'text-violet-700',
}

/** One row per shift: name, times, phase, then tappable counts (forgot / left early only when
 *  above 0). The shift under way (today) is outlined. */
function ShiftCounts({
  day,
  loading,
  live,
  selected,
  onPick,
}: {
  day: AttendanceDay | undefined
  loading: boolean
  live: boolean
  selected: { code: ShiftCode | ''; status: StatusParam } | null
  onPick(code: ShiftCode, status: CountStatus): void
}) {
  const { t } = useTranslation()
  const shiftName = useShiftName()
  if (loading && !day) return <div className="mb-4 h-24 animate-pulse rounded-xl bg-stone-200/70" />
  if (!day || day.shifts.length === 0) return null
  return (
    <div className="mb-4 space-y-2">
      {day.shifts.map((shift) => {
        const k = shift.kpis
        const leftEarly = day.rows.filter((r) => leftEarlyMinutes(r.shifts[shift.code]?.record) > 0).length
        const counts: { status: CountStatus; value: string; n: number; always: boolean }[] = [
          { status: 'checked_in', value: `${k.present + k.late}/${k.expected}`, n: k.present + k.late, always: true },
          { status: 'late', value: String(k.late), n: k.late, always: true },
          { status: 'absent', value: String(k.absent + k.no_record), n: k.absent + k.no_record, always: true },
          { status: 'not_yet', value: String(k.not_yet), n: k.not_yet, always: true },
          { status: 'forgot_checkout', value: String(k.forgot_checkout), n: k.forgot_checkout, always: false },
          { status: 'left_early', value: String(leftEarly), n: leftEarly, always: false },
        ]
        const underway = live && LIVE_PHASES.has(shift.phase)
        return (
          <section
            key={shift.code}
            aria-label={shiftName(shift.code)}
            className={cx(
              'flex flex-col gap-2 rounded-xl bg-white p-3 shadow-sm sm:flex-row sm:items-center sm:gap-4 sm:p-4',
              underway ? 'ring-2 ring-brand-500' : 'ring-1 ring-stone-200',
            )}
          >
            <div className="min-w-0 sm:w-56 sm:shrink-0">
              <p className="flex flex-wrap items-center gap-2 font-semibold text-stone-900">
                {shiftName(shift.code)}
                <Badge tone={underway ? 'brand' : 'neutral'}>{t(`attendance.phase.${shift.phase}`)}</Badge>
              </p>
              <p className="text-xs tabular-nums text-stone-500">
                {clockTime(shift.start, day.timezone)}–{clockTime(shift.end, day.timezone)}
              </p>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {counts
                .filter((c) => c.always || c.n > 0)
                .map((c) => {
                  const active = selected?.code === shift.code && countKey(selected.status) === c.status
                  return (
                    <button
                      key={c.status}
                      type="button"
                      aria-pressed={active}
                      onClick={() => onPick(shift.code, c.status)}
                      className={cx(
                        'inline-flex items-baseline gap-1.5 rounded-lg px-2.5 py-1.5 text-sm ring-1 ring-inset transition',
                        active ? 'bg-brand-50 ring-2 ring-brand-500' : 'bg-stone-50 ring-stone-200 hover:bg-stone-100',
                      )}
                    >
                      <span className="text-stone-600">{t(`attendance.today.count.${c.status}`)}</span>
                      <span className={cx('font-semibold tabular-nums', c.n > 0 ? COUNT_TONE[c.status] : 'text-stone-400')}>
                        {c.value}
                      </span>
                    </button>
                  )
                })}
            </div>
          </section>
        )
      })}
    </div>
  )
}

// --- List ----------------------------------------------------------------------------------------

function Group({
  title,
  tone,
  rows,
  day,
  showWorkplace,
  fixFor,
  preview,
}: {
  title: string
  tone: 'red' | 'neutral' | 'green'
  rows: AttendanceDayRow[]
  day: AttendanceDay
  showWorkplace: boolean
  fixFor(row: AttendanceDayRow, s: AttendanceDayShift): (() => void) | undefined
  /** Show this many, then "Show all N". */
  preview?: number
}) {
  const { t } = useTranslation()
  const shiftName = useShiftName()
  const [all, setAll] = useState(false)
  if (rows.length === 0) return null
  const shown = preview && !all ? rows.slice(0, preview) : rows
  const dot = tone === 'red' ? 'bg-red-600' : tone === 'green' ? 'bg-green-600' : 'bg-stone-400'
  return (
    <section>
      <h2 className="mb-2 flex items-center gap-2 text-sm font-semibold text-stone-700">
        <span className={cx('h-2 w-2 rounded-full', dot)} aria-hidden />
        {title}
        <span className="font-normal text-stone-500">({rows.length})</span>
      </h2>
      <div className="overflow-hidden rounded-xl bg-white shadow-sm ring-1 ring-stone-200">
        <div className="hidden grid-cols-[minmax(0,14rem)_repeat(2,minmax(0,1fr))] gap-4 border-b border-stone-100 px-4 py-2 text-xs font-medium uppercase tracking-wide text-stone-500 md:grid">
          <span>{t('attendance.today.employee')}</span>
          {day.shifts.map((s) => (
            <span key={s.code}>{shiftName(s.code)}</span>
          ))}
        </div>
        <ul className="divide-y divide-stone-100">
          {shown.map((row) => (
            <li
              key={row.user.id ?? row.user.full_name}
              className="grid gap-2 px-4 py-3 md:grid-cols-[minmax(0,14rem)_repeat(2,minmax(0,1fr))] md:gap-4"
            >
              <EmployeeName row={row} showWorkplace={showWorkplace} />
              {day.shifts.map((s) => (
                <div key={s.code} className="rounded-lg bg-stone-50 p-2 md:bg-transparent md:p-0">
                  <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-stone-500 md:hidden">
                    {shiftName(s.code)}
                  </p>
                  <CellView
                    cell={row.shifts[s.code]}
                    shift={rowShift(day, row, s)}
                    timezone={day.timezone}
                    onFix={fixFor(row, s)}
                  />
                </div>
              ))}
            </li>
          ))}
        </ul>
        {preview && rows.length > preview && (
          <button
            type="button"
            onClick={() => setAll(!all)}
            className="w-full border-t border-stone-100 px-4 py-2 text-sm font-medium text-brand-700 hover:bg-stone-50"
          >
            {all ? t('attendance.today.showFewer') : t('attendance.today.showAll', { count: rows.length })}
          </button>
        )}
      </div>
    </section>
  )
}

/** "N not counted today": one collapsed line, opening the Starts later and Not tracked names. */
function NotCounted({ items, showWorkplace }: { items: { row: AttendanceDayRow; later: boolean }[]; showWorkplace: boolean }) {
  const { t } = useTranslation()
  const formatDay = useFormatDay()
  const [open, setOpen] = useState(false)
  if (items.length === 0) return null
  return (
    <section className="rounded-xl bg-white shadow-sm ring-1 ring-stone-200">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-2 px-4 py-2.5 text-left text-sm text-stone-600"
      >
        <Icon name="chevronRight" width={16} height={16} className={cx('text-stone-400 transition', open && 'rotate-90')} />
        {t('attendance.today.notCounted', { count: items.length })}
      </button>
      {open && (
        <ul className="divide-y divide-stone-100 border-t border-stone-100 px-4">
          {items.map(({ row, later }) => (
            <li key={row.user.id ?? row.user.full_name} className="flex items-center justify-between gap-2 py-2">
              <EmployeeName row={row} showWorkplace={showWorkplace} />
              {later && row.starts_on ? (
                <Badge tone="blue">
                  {t('attendance.tracking.startsLater')} · {t('attendance.tracking.startsLaterOn', { date: formatDay(row.starts_on) })}
                </Badge>
              ) : (
                <Badge>{t('attendance.tracking.notTracked')}</Badge>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function EmployeeName({ row, showWorkplace }: { row: AttendanceDayRow; showWorkplace?: boolean }) {
  const { t } = useTranslation()
  const name = row.user.full_name
  const className = cx('font-semibold', row.is_active ? 'text-stone-900' : 'text-stone-500')
  return (
    <div className="min-w-0">
      {row.user.id ? (
        <Link to={paths.attendanceEmployee(row.user.id)} className={cx(className, 'hover:text-brand-700 hover:underline')}>
          {name}
        </Link>
      ) : (
        <p className={className}>{name}</p>
      )}
      {((showWorkplace && row.workplace) || !row.is_active) && (
        <p className="text-xs text-stone-500">
          {[showWorkplace ? row.workplace?.name : null, row.is_active ? null : t('status.inactive')].filter(Boolean).join(' · ')}
        </p>
      )}
    </div>
  )
}

function CellView({
  cell,
  shift,
  timezone,
  onFix,
}: {
  cell?: AttendanceDayCell
  /** The shift at the employee's workplace: their own times show only when they differ. */
  shift: AttendanceDayShift
  timezone: string
  onFix?: () => void
}) {
  const { t } = useTranslation()
  const statusText = useStatusText()
  const r = cell?.record
  const early = leftEarlyMinutes(r)
  const quiet = cell?.state === 'day_off' || cell?.state === 'not_expected'
  const custom =
    cell?.start && cell.end && (cell.start !== clockTime(shift.start, timezone) || cell.end !== clockTime(shift.end, timezone))
  return (
    <div className="flex min-w-0 flex-col items-start gap-1">
      <div className="flex flex-wrap items-center gap-1.5">
        {r ? (
          <Badge tone={statusTone(r)}>{statusText(r)}</Badge>
        ) : (
          <Badge tone={cell?.state === 'no_record' ? 'red' : 'neutral'}>{t(`attendance.state.${cell?.state ?? 'not_yet'}`)}</Badge>
        )}
        {r?.corrected && (
          <span title={r.correction_reason ?? ''}>
            <Badge tone="blue">
              <Icon name="pencil" width={11} height={11} />
              {t('attendance.correctedShort')}
            </Badge>
          </span>
        )}
      </div>
      {r?.check_in_at ? (
        <p className="text-xs tabular-nums text-stone-700">
          {r.checkout_status === 'forgot_checkout' ? (
            <>
              {t('attendance.today.inOnly', { in: clockTime(r.check_in_at, timezone) })} ·{' '}
              <span className="font-medium text-violet-700">{t('attendance.status.forgot_checkout')}</span>
            </>
          ) : (
            t('attendance.inOut', { in: clockTime(r.check_in_at, timezone), out: clockTime(r.check_out_at, timezone) })
          )}
          {early > 0 && (
            <>
              {' · '}
              <span className="font-medium text-violet-700">{t('attendance.today.leftEarly', { count: early })}</span>
            </>
          )}
        </p>
      ) : (
        !quiet && !r && cell?.state !== 'not_yet' && <p className="text-xs text-stone-500">{t('attendance.today.noCheckIn')}</p>
      )}
      {custom && !quiet && (
        <p className="text-xs tabular-nums text-stone-500">{t('attendance.today.custom', { from: cell!.start, to: cell!.end })}</p>
      )}
      {onFix && (
        <button type="button" onClick={onFix} className="inline-flex items-center gap-1 text-xs font-semibold text-brand-700 hover:underline">
          <Icon name={r ? 'pencil' : 'plus'} width={12} height={12} />
          {r ? t('attendance.fix.fix') : t('attendance.fix.add')}
        </button>
      )}
    </div>
  )
}
