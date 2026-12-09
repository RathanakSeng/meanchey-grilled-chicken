import { useCallback, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { addDays } from '../scheduling/shared'

/** The dashboard's period presets; `custom` reads ?from&to. */
export type Preset = 'month' | 'last_month' | 'week' | 'custom'

function monthRange(first: string): [string, string] {
  const next = new Date(`${first}T00:00:00Z`)
  next.setUTCMonth(next.getUTCMonth() + 1)
  return [first, addDays(next.toISOString().slice(0, 10), -1)]
}

/** [from, to] of a preset (dates as YYYY-MM-DD in the business time zone). */
export function presetRange(preset: Exclude<Preset, 'custom'>, today: string): [string, string] {
  if (preset === 'week') {
    const weekday = new Date(`${today}T00:00:00Z`).getUTCDay() || 7 // Monday = 1 … Sunday = 7
    const monday = addDays(today, 1 - weekday)
    return [monday, addDays(monday, 6)]
  }
  const first = `${today.slice(0, 8)}01`
  if (preset === 'last_month') return monthRange(`${addDays(first, -1).slice(0, 8)}01`)
  return monthRange(first)
}

/** Days in [from, to], inclusive. */
export function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000) + 1
}

/** Rates "92.5%", hours "+2 h" / "−3.5 h", late minutes "1h 20" / "15m" (one decimal at most). */
export function useDashboardFormat() {
  const { t, i18n } = useTranslation()
  const locale = i18n.language === 'km' ? 'km-KH' : 'en-GB'
  const one = useMemo(
    () => new Intl.NumberFormat(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 }),
    [locale],
  )
  const upToOne = useMemo(() => new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }), [locale])
  const rate = useCallback((value: number | null | undefined) => (value == null ? '—' : `${one.format(value)}%`), [one])
  const hours = useCallback(
    (minutes: number, signed = true) => {
      const value = Math.round((Math.abs(minutes) / 60) * 10) / 10
      const sign = !signed || value === 0 ? '' : minutes > 0 ? '+' : '−'
      return t('attendance.dashboard.hours', { value: `${sign}${upToOne.format(value)}` })
    },
    [t, upToOne],
  )
  const lateMinutes = useCallback(
    (minutes: number) => {
      const m = Math.round(minutes)
      const h = Math.floor(m / 60)
      return h
        ? t('attendance.dashboard.lateHm', { h, m: String(m % 60).padStart(2, '0') })
        : t('attendance.dashboard.lateM', { m })
    },
    [t],
  )
  return { rate, hours, lateMinutes, number: upToOne.format }
}
