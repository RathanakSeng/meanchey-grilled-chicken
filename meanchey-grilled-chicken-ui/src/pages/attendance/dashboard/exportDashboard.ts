import { saveFile } from '@/pages/workstation/orders/exportDeliveryNote'

/**
 * The dashboard's employee table as an Excel file, built in the browser with exceljs (like the
 * delivery note) and downloaded straight away: exactly the rows on screen, in their order, under a
 * header with the period and the active filters. Headers and texts are already translated by the
 * caller (the current language). No React in here.
 */

const XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

export interface DashboardExportInput {
  title: string
  /** Header lines under the title: "Period: …", "Workplace: …". */
  info: string[]
  columns: { header: string; width: number; numFmt?: string }[]
  rows: (string | number | null)[][]
  /** Rows (by index) to tint: needs attention. */
  highlighted: Set<number>
  fileName: string
  preferShare: boolean
}

export async function exportDashboardXlsx(input: DashboardExportInput): Promise<void> {
  const { default: ExcelJS } = await import('exceljs')
  const workbook = new ExcelJS.Workbook()
  const sheet = workbook.addWorksheet('Attendance', { views: [{ state: 'frozen', ySplit: input.info.length + 3 }] })
  const font = (text: string) => (/[ក-៿]/.test(text) ? 'Khmer OS Content' : 'Calibri')

  sheet.addRow([input.title]).font = { bold: true, size: 14, name: font(input.title) }
  for (const line of input.info) sheet.addRow([line]).font = { size: 11, name: font(line) }
  sheet.addRow([])
  const header = sheet.addRow(input.columns.map((c) => c.header))
  header.eachCell((cell) => {
    cell.font = { bold: true, name: font(String(cell.value ?? '')) }
    cell.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FFF5F5F4' } }
    cell.alignment = { vertical: 'middle', wrapText: true }
  })
  input.columns.forEach((c, i) => {
    const column = sheet.getColumn(i + 1)
    column.width = c.width
    if (c.numFmt) column.numFmt = c.numFmt
  })
  input.rows.forEach((values, index) => {
    const row = sheet.addRow(values)
    row.eachCell((cell) => {
      if (typeof cell.value === 'string') cell.font = { name: font(cell.value) }
      if (input.highlighted.has(index)) {
        cell.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FFFEF2F2' } }
      }
    })
  })

  const buffer = (await workbook.xlsx.writeBuffer()) as ArrayBuffer
  await saveFile(new Blob([buffer], { type: XLSX_MIME }), input.fileName, input.preferShare)
}
