import { Suspense, lazy, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { Card, cx } from '@/components/ui'
import { useCalendarNames } from '@/lib/format'
import type { AttendanceRecord, AttendanceSummary, AttendanceSummaryDay, AttendanceSummaryDayShift, ShiftCode } from '@/lib/types'
import { businessToday } from './api'
import { addDays } from './scheduling/shared'

// The year chart uses recharts: loaded only when a whole year is shown (the Mini App stays light).
const MonthTrend = lazy(() => import('./MonthTrend').then((m) => ({ default: m.MonthTrend })))

/** A shift's colour in the strip. */
export type StripKind = 'on_time' | 'late' | 'absent' | 'checkout' | 'off' | 'none' | 'future'

const KIND_CLASS: Record<StripKind, string> = {
  on_time: 'bg-green-500',
  late: 'bg-amber-500',
  absent: 'bg-red-500',
  checkout: 'bg-violet-500',
  off: 'bg-stone-300',
  none: 'bg-stone-100 ring-1 ring-inset ring-stone-200',
  future: 'border border-dashed border-stone-200',
}
const LEGEND: StripKind[] = ['on_time', 'late', 'absent', 'checkout', 'off']

/** Whole minutes a checked-out shift ended before its scheduled end (as the API counts it). */
function leftEarly(r: AttendanceRecord | null): number {
  if (!r || r.checkout_status !== 'checked_out' || !r.check_out_at) return 0
  return Math.max(0, Math.floor((Date.parse(r.scheduled_end) - Date.parse(r.check_out_at)) / 60_000))
}

/** Absent > late > forgot check-out / left early > on time; days that don't count are grey. */
export function stripKind(day: AttendanceSummaryDay | undefined, shift: AttendanceSummaryDayShift | undefined, date: string, since: string, today: string): StripKind {
  if (date > today) return 'future'
  if (date < since || !day || day.day_off || day.not_tracked) return 'off'
  const r = shift?.record
  if (!r) return 'none'
  if (r.status === 'absent') return 'absent'
  if (r.status === 'late') return 'late'
  if (r.checkout_status === 'forgot_checkout' || leftEarly(r) > 0) return 'checkout'
  return 'on_time'
}

/** The personal trend under the KPI cards: a day strip for a month, a monthly trend for a year.
 *  Tapping a day calls `onDay` (scroll to its row); a shift with `onFix` opens Fix; tapping a month
 *  calls `onMonth` (switch the period to it). */
export function TrendChart({
  summary,
  onDay,
  onFix,
  onMonth,
}: {
  summary: AttendanceSummary
  onDay(date: string): void
  onFix?: (date: string, s: AttendanceSummaryDayShift) => void
  onMonth(month: number): void
}) {
  const { t } = useTranslation()
  return (
    <Card title={t(summary.period.month ? 'attendance.trend.month' : 'attendance.trend.year')} className="min-w-0">
      {summary.period.month ? (
        <DayStrip summary={summary} onDay={onDay} onFix={onFix} />
      ) : (
        <Suspense fallback={<div className="h-56 animate-pulse rounded-lg bg-stone-100" />}>
          <MonthTrend summary={summary} onMonth={onMonth} />
        </Suspense>
      )}
    </Card>
  )
}

function DayStrip({
  summary,
  onDay,
  onFix,
}: {
  summary: AttendanceSummary
  onDay(date: string): void
  onFix?: (date: string, s: AttendanceSummaryDayShift) => void
}) {
  const { t } = useTranslation()
  const names = useCalendarNames()
  const today = businessToday()
  const since = summary.employee.since
  const codes: ShiftCode[] = summary.shifts.map((s) => s.code)
  const days = useMemo(() => {
    const byDate = new Map(summary.days.map((d) => [d.date, d]))
    const first = summary.period.start
    const next = new Date(`${first}T00:00:00Z`)
    next.setUTCMonth(next.getUTCMonth() + 1)
    const last = addDays(next.toISOString().slice(0, 10), -1)
    const out: { date: string; day?: AttendanceSummaryDay; late: number }[] = []
    for (let d = first; d <= last; d = addDays(d, 1)) {
      const day = byDate.get(d)
      const counts = day && !day.day_off && !day.not_tracked
      out.push({ date: d, day, late: counts ? day.shifts.reduce((n, s) => n + (s.record?.late_minutes ?? 0), 0) : 0 })
    }
    return out
  }, [summary])
  const maxLate = Math.max(1, ...days.map((d) => d.late))
  const kindText = (k: StripKind) => t(`attendance.trend.kind.${k}`)
  return (
    <div>
      <div className="grid gap-px sm:gap-0.5" style={{ gridTemplateColumns: `repeat(${days.length}, minmax(0, 1fr))` }}>
        {days.map(({ date, day, late }) => {
          const n = Number(date.slice(8))
          const label = names.day(date)
          return (
            <div key={date} className="flex min-w-0 flex-col items-stretch gap-px">
              {/* Late minutes that day. */}
              <div className="flex h-5 items-end justify-center" title={late ? t('attendance.trend.lateMinutes', { day: label, count: late }) : undefined}>
                {late > 0 && <span className="w-1/2 min-w-[2px] rounded-t-sm bg-amber-400" style={{ height: `${Math.max(12, (late / maxLate) * 100)}%` }} />}
              </div>
              {codes.map((code) => {
                const s = day?.shifts.find((x) => x.code === code)
                const kind = stripKind(day, s, date, since, today)
                const text = `${label} · ${t(`attendance.shiftsShort.${code}`)}: ${kindText(kind)}`
                const fix = onFix && s && kind !== 'future' && date >= since ? () => onFix(date, s) : undefined
                return (
                  <button
                    key={code}
                    type="button"
                    title={text}
                    aria-label={text}
                    disabled={kind === 'future'}
                    onClick={fix ?? (() => onDay(date))}
                    className={cx('h-4 rounded-[3px] sm:h-5', KIND_CLASS[kind], kind !== 'future' && 'hover:opacity-80')}
                  />
                )
              })}
              <button
                type="button"
                onClick={() => onDay(date)}
                disabled={date > today || !day}
                aria-label={t('attendance.trend.goToDay', { day: label })}
                className={cx(
                  'mt-0.5 text-center text-[10px] tabular-nums text-stone-500 disabled:text-stone-300',
                  n % 7 !== 1 && n !== days.length && 'max-sm:invisible',
                )}
              >
                {n}
              </button>
            </div>
          )
        })}
      </div>
      <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-stone-600">
        {LEGEND.map((k) => (
          <li key={k} className="flex items-center gap-1.5">
            <span className={cx('h-3 w-3 rounded-sm', KIND_CLASS[k])} aria-hidden />
            {kindText(k)}
          </li>
        ))}
        <li className="flex items-center gap-1.5">
          <span className="h-3 w-1.5 rounded-t-sm bg-amber-400" aria-hidden />
          {t('attendance.trend.lateBar')}
        </li>
      </ul>
      {onFix && <p className="mt-1 text-xs text-stone-500">{t('attendance.trend.fixHint')}</p>}
    </div>
  )
}
