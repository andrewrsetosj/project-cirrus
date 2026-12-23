import {
  Chart as ChartJS,
  CategoryScale,
  LinearScale,
  BarElement,
  LineElement,
  PointElement,
  Filler,
  Tooltip,
} from 'chart.js'
import { Bar, Line, Scatter } from 'react-chartjs-2'
import { r2 } from '../utils/compute'

ChartJS.register(
  CategoryScale, LinearScale,
  BarElement,
  LineElement, PointElement,
  Filler, Tooltip
)

// ── Shared constants ────────────────────────────────────────────────────────
const GAIN   = 'rgba(0,212,138,0.75)'
const GAIN_B = '#00d48a'
const LOSS   = 'rgba(255,69,96,0.75)'
const LOSS_B = '#ff4560'
const CYAN   = '#00c8e1'

const barCols    = vals => vals.map(v => v >= 0 ? GAIN : LOSS)
const borderCols = vals => vals.map(v => v >= 0 ? GAIN_B : LOSS_B)

// Neon glow: datasets opt in with a `glow` color; benchmarks stay flat
const neonGlow = {
  id: 'neonGlow',
  beforeDatasetDraw(chart, args) {
    const glow = chart.data.datasets[args.index]?.glow
    if (!glow) return
    chart.ctx.save()
    chart.ctx.shadowColor = glow
    chart.ctx.shadowBlur = 8
  },
  afterDatasetDraw(chart, args) {
    if (chart.data.datasets[args.index]?.glow) chart.ctx.restore()
  },
}

const fmtTip = v => {
  const abs = Math.abs(v).toFixed(2).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return (v < 0 ? '  -$' : '  $') + abs
}

const MONTHS = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec']

const tooltipBase = {
  backgroundColor: '#111928',
  borderColor: 'rgba(255,255,255,0.08)',
  borderWidth: 1,
  titleColor: '#7888a4',
  bodyColor: '#dde4f0',
  titleFont: { family: 'Inter', size: 11 },
  bodyFont: { family: 'JetBrains Mono', size: 12 },
  padding: 10,
}

const scaleBase = {
  grid: { color: 'rgba(255,255,255,0.04)' },
  border: { color: 'rgba(255,255,255,0.05)' },
}

const tickBase = {
  color: '#3d5068',
  font: { family: 'Inter', size: 10 },
}

const dollarTick = {
  ...tickBase,
  font: { family: 'JetBrains Mono', size: 10 },
  callback: v => (v < 0 ? '-$' : '$') + Math.abs(v).toLocaleString(),
}

const axisTitle = text => ({
  display: true, text,
  color: '#3d5068',
  font: { family: 'Inter', size: 10, weight: '600' },
})

// Fade a hex colour toward transparent — used to push reference lines back.
const dim = (hex, alpha) => {
  const n = parseInt(hex.slice(1), 16)
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`
}

// ── Equity Curve ─────────────────────────────────────────────────────────────
export const INDEX_COLORS = {
  SPY: '#bd7042',  // muted clay
  RSP: '#3f9a6e',  // muted sage
  QQQ: '#7f6fbd',  // muted lavender
  VT:  '#4f8fbf',  // muted steel blue
  IWM: '#b89a3e',  // muted ochre
  XLK: '#b0607f',  // muted rose
}
// Every comparison fund, in display order, and the ones drawn until the user
// picks otherwise with the fund toggles on the dashboard.
export const BENCHMARK_SYMS = ['SPY', 'RSP', 'QQQ', 'VT', 'IWM', 'XLK']
export const DEFAULT_BENCHMARKS = ['SPY', 'RSP', 'QQQ']

// Direct labels at each line's end (datasets opt in with `endLabel`)
const endLabels = {
  id: 'endLabels',
  afterDatasetsDraw(chart) {
    const { ctx } = chart
    chart.data.datasets.forEach((ds, di) => {
      if (!ds.endLabel || !chart.isDatasetVisible(di)) return
      const meta = chart.getDatasetMeta(di)
      let el = null
      for (let i = meta.data.length - 1; i >= 0; i--) {
        if (ds.data[i] != null) { el = meta.data[i]; break }
      }
      if (!el) return
      ctx.save()
      ctx.font = '600 10px "JetBrains Mono", monospace'
      ctx.fillStyle = ds.borderColor
      ctx.textBaseline = 'middle'
      ctx.fillText(ds.endLabel, el.x + 7, el.y)
      ctx.restore()
    })
  },
}

// Dashed vertical crosshair at the hovered index
const crosshair = {
  id: 'crosshair',
  afterDraw(chart) {
    const active = chart.tooltip?.getActiveElements?.() ?? []
    if (!active.length) return
    const x = active[0].element.x
    const { top, bottom } = chart.chartArea
    const { ctx } = chart
    ctx.save()
    ctx.strokeStyle = 'rgba(0,200,225,0.35)'
    ctx.lineWidth = 1
    ctx.setLineDash([3, 3])
    ctx.beginPath()
    ctx.moveTo(x, top)
    ctx.lineTo(x, bottom)
    ctx.stroke()
    ctx.restore()
  },
}

function lookupPrice(history, dateStr) {
  if (history[dateStr] != null) return history[dateStr]
  const d = new Date(dateStr + 'T12:00:00Z')
  for (let i = 1; i <= 5; i++) {
    d.setUTCDate(d.getUTCDate() - 1)
    const s = d.toISOString().slice(0, 10)
    if (history[s] != null) return history[s]
  }
  return null
}

// A lot's share count restated through every split up to today, matching the
// split-adjusted closes. Mirrors shares_in_current_terms() in analytics.py: the
// count is as of the sale for a trade, as of shares_as_of (or open) for a lot.
function sharesInCurrentTerms(lot, splits) {
  const asOf = lot.close_date ?? lot.shares_as_of ?? lot.open_date
  let factor = 1
  for (const [date, ratio] of Object.entries(splits ?? {})) {
    if (date > asOf) factor *= ratio
  }
  return lot.shares * factor
}

// Mark to market every lot still held on `date`: open positions opened by then,
// plus trades that had opened but not yet closed. Lots whose symbol has no price
// for that date are skipped. Returns 0 while holdingsHistory is still loading,
// which degrades the line to realized-only rather than breaking it.
function unrealizedAt(date, positions, trades, holdingsHistory) {
  const closes = holdingsHistory.closes ?? {}
  const splits = holdingsHistory.splits ?? {}
  let sum = 0
  const mark = lot => {
    const price = lookupPrice(closes[lot.symbol] ?? {}, date)
    if (price != null) sum += price * sharesInCurrentTerms(lot, splits[lot.symbol]) - lot.total_buy
  }
  positions.forEach(p => { if (p.open_date <= date) mark(p) })
  trades.forEach(t => { if (t.open_date <= date && t.close_date > date) mark(t) })
  return r2(sum)
}

function buildFundLine(history, contributions, dates, startDate, clamped) {
  if (!Object.keys(history).length) return null
  const tranches = contributions
    .map(c => {
      const buyOn = clamped && startDate && c.date < startDate ? startDate : c.date
      const price = lookupPrice(history, buyOn)
      return price ? { date: buyOn, shares: c.amount / price, cost: c.amount } : null
    })
    .filter(Boolean)
  if (!tranches.length) return null

  const line = dates.map(date => {
    const priceNow = lookupPrice(history, date)
    if (!priceNow) return null
    const active = tranches.filter(tr => tr.date <= date)
    if (!active.length) return null
    const value    = r2(active.reduce((s, tr) => s + tr.shares * priceNow, 0))
    const costSoFar = r2(active.reduce((s, tr) => s + tr.cost, 0))
    return r2(value - costSoFar)
  })
  return [null, 0, ...line]
}

export function EquityCurve({ account = 'ira', trades, spyData = {}, contributions = [], indexHistory = {},
                              positions = [], holdingsHistory = {}, prices = {}, clamped = false,
                              shown = DEFAULT_BENCHMARKS }) {
  const isAll = account === 'all'
  const sorted = [...trades].sort((a, b) =>
    a.close_date < b.close_date ? -1 : a.close_date > b.close_date ? 1 : a.id - b.id
  )
  // Open positions count too — see the matching note in Dashboard.
  const firstInvestDate = [...trades, ...positions]
    .reduce((min, x) => (min == null || x.open_date < min ? x.open_date : min), null)
  const accountDate = contributions.length
    ? contributions.reduce((min, c) => c.date < min ? c.date : min, contributions[0].date)
    : ''

  // Plot total gain (realized + open positions marked to market), so the line is
  // the same quantity the fund lines show rather than realized P&L alone.
  let cum = 0
  const tradeData = sorted.map(t => {
    cum = r2(cum + t.net)
    return r2(cum + unrealizedAt(t.close_date, positions, trades, holdingsHistory))
  })
  const tradeLabels = sorted.map(t => `${t.symbol} · ${t.close_date}`)

  // The points above sit on sale dates, so without this the line would stop at
  // the last sale's closing prices. End it at today, open lots at live prices
  // (falling back to the latest close for any symbol without a quote yet).
  const today = new Date().toLocaleDateString('en-CA')   // local YYYY-MM-DD
  const closes = holdingsHistory.closes ?? {}
  const splits = holdingsHistory.splits ?? {}
  const openNow = r2(positions.reduce((sum, p) => {
    const price = prices[p.symbol] ?? lookupPrice(closes[p.symbol] ?? {}, today)
    return price != null ? sum + price * sharesInCurrentTerms(p, splits[p.symbol]) - p.total_buy : sum
  }, 0))
  const showToday = sorted.length > 0
  const pointDates = [...sorted.map(t => t.close_date), ...(showToday ? [today] : [])]

  const data   = [0, 0, ...tradeData, ...(showToday ? [r2(cum + openNow)] : [])]
  const labels = [`Creation · ${accountDate}`, `Start · ${firstInvestDate ?? accountDate}`, ...tradeLabels,
                  ...(showToday ? [`Today · ${today}`] : [])]

  const color = data[data.length - 1] >= 0 ? CYAN : LOSS_B
  const lineLabel = isAll ? 'Total' : 'Portfolio'

  const fundDatasets = sorted.length && contributions.length
    ? [
        ...BENCHMARK_SYMS.map(sym => ({ sym, history: (sym === 'SPY' ? spyData : indexHistory[sym]) ?? {} })),
      ].flatMap(({ sym, history }) => {
        const line = buildFundLine(history, contributions, pointDates, firstInvestDate, clamped)
        if (!line) return []
        return [{
          label: sym,
          endLabel: sym,
          data: line,
          borderColor: INDEX_COLORS[sym],
          borderWidth: 1.5,
          hidden: !shown.includes(sym),
          pointRadius: ctx => ctx.dataIndex === line.length - 1 ? 2.5 : 0,
          pointHoverRadius: 4,
          pointBackgroundColor: INDEX_COLORS[sym],
          fill: false,
          tension: 0.35,
          spanGaps: true,
        }]
      })
    : []

  return (
    <div style={{ height: 220 }}>
      <Line
        plugins={[neonGlow, endLabels, crosshair]}
        data={{
          labels,
          datasets: [
            {
              label: lineLabel,
              endLabel: isAll ? 'TOTAL' : 'YOU',
              data,
              glow: color === CYAN ? 'rgba(0,200,225,0.65)' : 'rgba(255,69,96,0.55)',
              borderColor: color,
              borderWidth: 2.25,
              pointRadius: ctx => ctx.dataIndex === data.length - 1 ? 3.5 : 0,
              pointBackgroundColor: color,
              pointBorderColor: color,
              pointHoverRadius: 5,
              fill: true,
              backgroundColor: (ctx) => {
                const chart = ctx.chart
                const { ctx: c, chartArea } = chart
                if (!chartArea) return 'transparent'
                const grad = c.createLinearGradient(0, chartArea.top, 0, chartArea.bottom)
                grad.addColorStop(0, color === CYAN ? 'rgba(0,200,225,0.18)' : 'rgba(255,69,96,0.18)')
                grad.addColorStop(1, 'rgba(0,0,0,0)')
                return grad
              },
              tension: 0.35,
            },
            {
              label: 'Break Even',
              data: Array(data.length).fill(0),
              borderColor: 'rgba(255,255,255,0.28)',
              borderWidth: 1.5,
              borderDash: [6, 5],
              pointRadius: 0,
              pointHoverRadius: 0,
              fill: false,
              tension: 0,
            },
            ...fundDatasets,
          ]
        }}
        options={{
          responsive: true,
          maintainAspectRatio: false,
          animation: { duration: 600 },
          layout: { padding: { right: 44 } },
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: {
              display: true,
              position: 'bottom',
              align: 'start',
              labels: {
                filter: item => item.text !== 'Break Even',
                color: '#7888a4',
                font: { family: 'Inter', size: 10 },
                boxWidth: 18,
                boxHeight: 2,
                padding: 10,
              },
            },
            tooltip: {
              ...tooltipBase,
              filter: item => item.dataset.label !== 'Break Even',
              itemSort: (a, b) => b.parsed.y - a.parsed.y,
              callbacks: {
                title: ctx => ctx[0]?.label ?? '',
                label: ctx => {
                  const lbl = ctx.dataset.label
                  const prefix = lbl === lineLabel ? `  ${isAll ? 'Total' : 'Your'} P&L` : `  ${lbl} equiv`
                  return `${prefix}: ${fmtTip(ctx.parsed.y).trim()}`
                },
              }
            }
          },
          scales: {
            x: {
              ...scaleBase,
              ticks: { ...tickBase, maxRotation: 40, maxTicksLimit: 12 },
            },
            y: {
              ...scaleBase,
              ticks: dollarTick,
              title: axisTitle('Cumulative P&L ($)'),
            }
          }
        }}
      />
    </div>
  )
}

// ── Portfolio value over time ────────────────────────────────────────────────
// Unlike EquityCurve, whose x-axis is trade-close events, this one is calendar
// time: a year of holding and a busy week are drawn to scale. `mode` picks what
// the y-axis measures — dollars, or flow-neutral growth of an initial 1.00.
export function PortfolioTimeSeries({ series = [], benchmarks = {}, mode = 'value', shown = DEFAULT_BENCHMARKS }) {
  if (!series.length) return null

  const labels = series.map(r => r.date)

  // Growth mode restates every line as a return index so lines with different
  // amounts of money in them can be compared on shape rather than size.
  const asGrowth = rows => {
    const out = []
    let level = 1, prev = null
    for (const r of rows) {
      if (prev != null && prev > 0) level *= (r.value - (r.flow ?? 0)) / prev
      out.push(r2((level - 1) * 100))
      prev = r.value
    }
    return out
  }
  const shape = rows => mode === 'growth' ? asGrowth(rows) : rows.map(r => r.value)

  const mine = shape(series)
  const up   = mine[mine.length - 1] >= (mode === 'growth' ? 0 : mine[0])
  const color = up ? CYAN : LOSS_B

  // Each benchmark is shaped on its own rows, then matched to the portfolio's
  // dates. Computing growth first means a date the benchmark lacks leaves a gap
  // in the line rather than a zero that would corrupt the compounding.
  // Drawn thinner and dimmed so the portfolio line reads first — they are
  // reference, not subject.
  const benchSets = Object.entries(benchmarks).flatMap(([sym, rows]) => {
    if (!rows?.length) return []
    const shaped = shape(rows)
    const byDate = new Map(rows.map((r, i) => [r.date, shaped[i]]))
    return [{
      label: sym, endLabel: sym,
      data: labels.map(d => byDate.has(d) ? byDate.get(d) : null),
      borderColor: dim(INDEX_COLORS[sym], 0.62), borderWidth: 1,
      hidden: !shown.includes(sym),
      pointRadius: 0, pointHoverRadius: 3, fill: false, tension: 0.2, spanGaps: true,
    }]
  })

  // A zero baseline only means something when the axis is a return.
  const zeroLine = mode === 'growth'
    ? { color: ctx => ctx.tick?.value === 0 ? 'rgba(255,255,255,0.16)' : 'rgba(255,255,255,0.04)',
        lineWidth: ctx => ctx.tick?.value === 0 ? 1 : 1 }
    : undefined

  const fmt = v => mode === 'growth'
    ? `${v >= 0 ? '+' : ''}${v.toFixed(1)}%`
    : `$${Number(v).toLocaleString(undefined, { maximumFractionDigits: 0 })}`

  return (
    <div style={{ height: 300 }}>
      <Line
        plugins={[neonGlow, endLabels, crosshair]}
        data={{
          labels,
          datasets: [
            {
              label: mode === 'growth' ? 'Return' : 'Portfolio',
              endLabel: 'YOU',
              data: mine,
              glow: up ? 'rgba(0,200,225,0.65)' : 'rgba(255,69,96,0.55)',
              borderColor: color,
              borderWidth: 2.25,
              pointRadius: 0,
              pointHoverRadius: 4,
              fill: mode !== 'growth',
              backgroundColor: ctx => {
                const { chart } = ctx
                const { ctx: c, chartArea } = chart
                if (!chartArea) return 'transparent'
                const grad = c.createLinearGradient(0, chartArea.top, 0, chartArea.bottom)
                grad.addColorStop(0, up ? 'rgba(0,200,225,0.22)' : 'rgba(255,69,96,0.20)')
                grad.addColorStop(1, 'rgba(0,0,0,0)')
                return grad
              },
              tension: 0.2,
            },
            ...benchSets,
          ],
        }}
        options={{
          responsive: true,
          maintainAspectRatio: false,
          interaction: { mode: 'index', intersect: false },
          layout: { padding: { right: 44 } },
          plugins: {
            tooltip: {
              ...tooltipBase,
              callbacks: {
                title: items => items[0]?.label ?? '',
                label: ctx => `${ctx.dataset.label}: ${fmt(ctx.parsed.y)}`,
              },
            },
          },
          scales: {
            x: { ...scaleBase, ticks: { ...tickBase, maxRotation: 0, maxTicksLimit: 10, autoSkip: true } },
            y: {
              ...scaleBase,
              ...(zeroLine ? { grid: { ...(scaleBase.grid ?? {}), ...zeroLine } } : {}),
              ticks: { ...tickBase, callback: v => fmt(v), maxTicksLimit: 6 },
              title: axisTitle(mode === 'growth' ? 'Time-weighted return' : 'Value ($)'),
            },
          },
        }}
      />
    </div>
  )
}

// ── P&L by Symbol ────────────────────────────────────────────────────────────
export function SymbolPL({ trades }) {
  const map = {}
  trades.forEach(t => { map[t.symbol] = r2((map[t.symbol] || 0) + t.net) })
  const entries = Object.entries(map).sort((a, b) => b[1] - a[1])
  const labels  = entries.map(([s]) => s)
  const data    = entries.map(([, v]) => v)

  return (
    <div style={{ height: 220 }}>
      <Bar
        data={{
          labels,
          datasets: [{
            data,
            backgroundColor: barCols(data),
            borderColor: borderCols(data),
            borderWidth: 1,
            borderRadius: 3,
            borderSkipped: false,
          }]
        }}
        options={{
          responsive: true, maintainAspectRatio: false, animation: { duration: 500 },
          plugins: { legend: { display: false }, tooltip: { ...tooltipBase, callbacks: { label: ctx => fmtTip(ctx.parsed.y) } } },
          scales: {
            x: { ...scaleBase, ticks: tickBase },
            y: { ...scaleBase, ticks: dollarTick, title: axisTitle('Net P&L ($)') },
          }
        }}
      />
    </div>
  )
}

// ── Monthly P&L ──────────────────────────────────────────────────────────────
export function MonthlyPL({ trades }) {
  const map = {}
  trades.forEach(t => {
    const m = t.close_date.slice(0, 7)
    map[m] = r2((map[m] || 0) + t.net)
  })
  const entries = Object.entries(map).sort(([a], [b]) => a.localeCompare(b))
  const labels  = entries.map(([m]) => {
    const [y, mo] = m.split('-')
    return `${MONTHS[+mo - 1]} '${y.slice(2)}`
  })
  const data = entries.map(([, v]) => v)

  return (
    <div style={{ height: 220 }}>
      <Bar
        data={{
          labels,
          datasets: [{
            data,
            backgroundColor: barCols(data),
            borderColor: borderCols(data),
            borderWidth: 1,
            borderRadius: 3,
            borderSkipped: false,
          }]
        }}
        options={{
          responsive: true, maintainAspectRatio: false, animation: { duration: 500 },
          plugins: { legend: { display: false }, tooltip: { ...tooltipBase, callbacks: { label: ctx => fmtTip(ctx.parsed.y) } } },
          scales: {
            x: { ...scaleBase, ticks: tickBase },
            y: { ...scaleBase, ticks: dollarTick, title: axisTitle('Net P&L ($)') },
          }
        }}
      />
    </div>
  )
}

// ── Win / Loss by Symbol ──────────────────────────────────────────────────────
export function WinLossChart({ trades }) {
  const map = {}
  trades.forEach(t => {
    if (!map[t.symbol]) map[t.symbol] = { win: 0, loss: 0 }
    if (t.net >= 0) map[t.symbol].win  = r2(map[t.symbol].win  + t.net)
    else            map[t.symbol].loss = r2(map[t.symbol].loss + t.net)
  })
  const syms = Object.keys(map).sort((a, b) =>
    (map[b].win + map[b].loss) - (map[a].win + map[a].loss)
  )

  return (
    <div style={{ height: 220 }}>
      <Bar
        data={{
          labels: syms,
          datasets: [
            {
              label: 'Gains',
              data: syms.map(s => map[s].win),
              backgroundColor: GAIN,
              borderColor: GAIN_B,
              borderWidth: 1,
              borderRadius: 3,
              borderSkipped: false,
            },
            {
              label: 'Losses',
              data: syms.map(s => map[s].loss),
              backgroundColor: LOSS,
              borderColor: LOSS_B,
              borderWidth: 1,
              borderRadius: 3,
              borderSkipped: false,
            },
          ]
        }}
        options={{
          responsive: true, maintainAspectRatio: false, animation: { duration: 500 },
          plugins: {
            legend: {
              display: true,
              position: 'top',
              align: 'end',
              labels: {
                color: '#7888a4',
                font: { family: 'Inter', size: 11 },
                boxWidth: 10,
                boxHeight: 10,
                padding: 12,
              }
            },
            tooltip: {
              ...tooltipBase,
              callbacks: { label: ctx => `  ${ctx.dataset.label}: ${fmtTip(ctx.parsed.y).trim()}` }
            }
          },
          scales: {
            x: { ...scaleBase, ticks: tickBase },
            y: { ...scaleBase, ticks: dollarTick, title: axisTitle('P&L ($)') },
          }
        }}
      />
    </div>
  )
}

// ── Hold Days vs Return scatter ───────────────────────────────────────────────
export function HoldScatter({ trades }) {
  const datasets = [
    {
      label: 'Winners',
      data: trades.filter(t => t.net >= 0).map(t => ({ x: t.days_held, y: t.net, sym: t.symbol })),
      backgroundColor: GAIN,
      borderColor: GAIN_B,
      borderWidth: 1,
      pointRadius: 6,
      pointHoverRadius: 8,
    },
    {
      label: 'Losers',
      data: trades.filter(t => t.net < 0).map(t => ({ x: t.days_held, y: t.net, sym: t.symbol })),
      backgroundColor: LOSS,
      borderColor: LOSS_B,
      borderWidth: 1,
      pointRadius: 6,
      pointHoverRadius: 8,
    },
  ]

  return (
    <div style={{ height: 220 }}>
      <Scatter
        data={{ datasets }}
        options={{
          responsive: true, maintainAspectRatio: false, animation: { duration: 500 },
          plugins: {
            legend: {
              display: true,
              position: 'top',
              align: 'end',
              labels: {
                color: '#7888a4',
                font: { family: 'Inter', size: 11 },
                boxWidth: 10,
                boxHeight: 10,
                padding: 12,
              }
            },
            tooltip: {
              ...tooltipBase,
              callbacks: {
                label: ctx => {
                  const { x, y, sym } = ctx.raw
                  return `  ${sym} · ${x}d held · ${fmtTip(y).trim()}`
                }
              }
            }
          },
          scales: {
            x: { ...scaleBase, ticks: { ...tickBase, callback: v => `${v}d` }, title: axisTitle('Days Held') },
            y: { ...scaleBase, ticks: dollarTick, title: axisTitle('Net P&L ($)') },
          }
        }}
      />
    </div>
  )
}
