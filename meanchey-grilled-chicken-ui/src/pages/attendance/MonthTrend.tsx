import { useTranslation } from 'react-i18next'
import { Bar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import colors from 'tailwindcss/colors'
import type { AttendanceSummary } from '@/lib/types'
import { useDashboardFormat } from './dashboard/format'

/** A whole year: the attendance rate per month (line) and times late (bars); months before the
 *  start date or in the future are empty. Tapping a month opens it. Colours: the Tailwind theme. */
export function MonthTrend({ summary, onMonth }: { summary: AttendanceSummary; onMonth(month: number): void }) {
  const { t } = useTranslation()
  const f = useDashboardFormat()
  const since = summary.employee.since.slice(0, 7)
  const year = summary.period.year
  const data = Array.from({ length: 12 }, (_, i) => {
    const month = i + 1
    const m = summary.months?.find((x) => x.month === month)
    const key = `${year}-${String(month).padStart(2, '0')}`
    // Before the start date or in the future: empty.
    const shown = m && key >= since
    return {
      month,
      label: t(`common.monthsShort.${month}`),
      rate: shown ? m.attendance_rate : null,
      late: shown ? m.late_count : null,
      detail: shown ? m : null,
    }
  })
  const rateName = t('attendance.trend.rate')
  const lateName = t('attendance.trend.lateCount')
  const axis = { fontSize: 11, fill: colors.stone[500] }
  return (
    <div>
      <div className="h-56" role="img" aria-label={t('attendance.trend.yearAria')}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart
            data={data}
            margin={{ top: 8, right: 0, bottom: 0, left: -12 }}
            onClick={(e) => {
              const month = (e?.activePayload?.[0]?.payload as { month?: number; detail?: unknown } | undefined)
              if (month?.month && month.detail) onMonth(month.month)
            }}
            className="cursor-pointer"
          >
            <CartesianGrid stroke={colors.stone[200]} vertical={false} />
            <XAxis dataKey="label" tick={axis} tickLine={false} axisLine={{ stroke: colors.stone[300] }} interval={0} />
            <YAxis yAxisId="rate" domain={[0, 100]} ticks={[0, 50, 100]} unit="%" tick={axis} tickLine={false} axisLine={false} />
            <YAxis yAxisId="late" orientation="right" allowDecimals={false} tick={axis} tickLine={false} axisLine={false} width={28} />
            <Tooltip
              formatter={(value, name) => [name === rateName ? f.rate(value as number | null) : value, name]}
              contentStyle={{ borderRadius: 8, borderColor: colors.stone[200], fontSize: 12 }}
              cursor={{ fill: colors.stone[100] }}
            />
            <Bar yAxisId="late" dataKey="late" name={lateName} fill={colors.amber[400]} radius={[3, 3, 0, 0]} maxBarSize={18} isAnimationActive={false} />
            <Line
              yAxisId="rate"
              type="linear"
              dataKey="rate"
              name={rateName}
              stroke={colors.green[600]}
              strokeWidth={2}
              dot={{ r: 3, fill: colors.green[600] }}
              connectNulls={false}
              isAnimationActive={false}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-stone-600">
        <li className="flex items-center gap-1.5">
          <span className="h-0.5 w-4 bg-green-600" aria-hidden />
          {rateName}
        </li>
        <li className="flex items-center gap-1.5">
          <span className="h-3 w-2 rounded-t-sm bg-amber-400" aria-hidden />
          {lateName}
        </li>
        <li className="text-stone-500">{t('attendance.trend.monthHint')}</li>
      </ul>
    </div>
  )
}
