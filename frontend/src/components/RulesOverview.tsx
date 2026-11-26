// Portfolio-level view of the user's own rules (docs/RULES_SPEC.md §5, §6):
// one row per holding against the limits, cash vs the floor, each group vs
// its cap, this month's purchase, holdings with no entry — and the quarterly
// scoreboard. Read defensively: any cell the backend can't compute is "—"
// with the reason, never an estimate.
import { ListChecks } from 'lucide-react'
import type { ReactNode } from 'react'
import { fmtDate, fmtMoney, fmtNum, fmtPct, plColor } from '@/lib/format'
import { isRoom, judged, normRules, roomText, statusMeta, statusTone } from '@/lib/rules'
import { cn } from '@/lib/utils'
import { Badge, Card, CardTitle, FinePrint, Notes } from '@/components/ui'
import { useRules, useRulesOverview } from '@/hooks'
import type {
  Judged, OverviewGroupRow, OverviewHoldingRow, OverviewTaxCell, RowState, RulesOverview, Scoreboard,
  ScoreboardBenchmark, ScoreboardPeriod,
} from '@/types'

const stateText: Record<RowState, string> = {
  blocked: 'text-down', attention: 'text-warn', unknown: 'text-faint', ok: 'text-text',
}
const barTone: Record<RowState, string> = {
  blocked: 'bg-down', attention: 'bg-warn', unknown: 'bg-faint', ok: 'bg-accent/70',
}

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const obj = (v: unknown): Record<string, unknown> | null =>
  v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : null

// the backend's limit words → row states. "at" blocks adding just like
// "over" (spec §3, "At the limit"), matching the analysis card's rows.
function limitState(s: unknown): RowState {
  if (s === 'under' || s === 'ok') return 'ok'
  if (s === 'attention') return 'attention'
  if (s === 'at' || s === 'over' || s === 'blocked' || s === 'below') return 'blocked'
  return 'unknown'
}

/** weight vs cap: the backend's `weight_pct` / `weight_state`; nothing re-derived. */
function weightOf(r: OverviewHoldingRow, cap: number) {
  const ps = obj(r.position_size) ?? obj(r.weight)
  const w = num(r.weight_pct) ?? num(ps?.weight_pct) ?? num(ps?.value) ?? num(r.weight)
  const c = num(r.cap_pct) ?? num(ps?.cap_pct) ?? cap
  const state: RowState = r.weight_state != null ? limitState(r.weight_state)
    : ps?.state ? limitState(ps.state) : 'unknown'
  const why = typeof r.missing === 'string' && r.missing ? r.missing
    : typeof ps?.detail === 'string' ? ps.detail : null
  return { w, c, state, why }
}

function WeightBar({ w, c, state, why }: { w: number | null; c: number; state: RowState; why?: string | null }) {
  if (w == null) return <span className="text-faint" title={why ?? undefined}>—{why && <span className="block text-[11px]">{why}</span>}</span>
  const pct = Math.min(100, c > 0 ? (w / c) * 100 : 0)
  return (
    <span className="flex items-center gap-2" title={`${fmtPct(w, 1)} of the account; cap ${fmtPct(c, 0)}`}>
      <span className={cn('tnum w-11 text-right', stateText[state])}>{fmtPct(w, 1)}</span>
      <span className="relative h-1.5 w-14 overflow-hidden rounded-full bg-surface-3" aria-hidden>
        <span className={cn('absolute inset-y-0 left-0 rounded-full', barTone[state])} style={{ width: `${pct}%` }} />
      </span>
      <span className="tnum text-[11px] text-faint">/ {fmtNum(c, 0)}%</span>
    </span>
  )
}

function JudgedCell({ v, className }: { v: Judged | undefined; className?: string }) {
  const j = judged(v)
  return (
    <span className={cn(j.state ? stateText[j.state] : j.text === '—' ? 'text-faint' : 'text-muted', className)}
      title={j.detail ?? undefined}>{j.text}</span>
  )
}

const money0 = (v: number) => `$${Math.round(Math.abs(v)).toLocaleString('en-US')}`

/** The overview's tax cell → text. The backend's `result` when present,
 * else built from {missing, qualifies, gain, gain_pct, recent_purchase,
 * loss_sale_clears}. */
function taxCell(r: OverviewHoldingRow): Judged {
  const t = (obj(r.tax) ?? obj(r.tax_flag)) as OverviewTaxCell | null
  if (!t) {
    if (typeof r.tax === 'string' || typeof r.tax === 'number') return r.tax
    const why = r.held === false ? 'not held'
      : typeof r.missing === 'string' && r.missing ? r.missing : null
    return { result: r.held === false ? 'Not held' : '—', state: r.held === false ? 'ok' : 'unknown', detail: why }
  }
  if (typeof t.result === 'string' && t.result) {
    return { result: t.result, state: t.state ?? undefined, detail: t.detail ?? t.missing ?? null }
  }
  if (t.missing) return { result: '—', state: 'unknown', detail: t.missing }
  const g = num(t.gain), gp = num(t.gain_pct)
  const parts: string[] = []
  if (t.qualifies && g != null) {
    parts.push(`Loss of ${money0(g)}${gp != null ? ` (−${Math.abs(gp).toFixed(1)}%)` : ''} qualifies`)
  }
  if (t.recent_purchase) {
    parts.push(`Bought ${fmtDate(t.recent_purchase)} — a loss sale before ${t.loss_sale_clears ? fmtDate(t.loss_sale_clears) : '—'} loses its tax benefit`)
  }
  if (parts.length) return { result: parts.join(' · '), state: 'attention', detail: null }
  if (g == null) return { result: '—', state: 'unknown', detail: 'no cost basis for the whole position' }
  return {
    result: 'No tax-loss candidate', state: 'ok',
    detail: g >= 0 ? `gain of ${money0(g)}` : `loss of ${money0(g)}${gp != null ? `, −${Math.abs(gp).toFixed(1)}%` : ''}, under both thresholds`,
  }
}

/** The room cell: the backend's `room_display`; "—" with what is missing. */
function roomCell(r: OverviewHoldingRow): { text: string; none: boolean; why: string | null } {
  const ra = isRoom(r.room_to_add) ? r.room_to_add : null
  const view = ra ? roomText(ra) : null
  const missing = (ra && typeof ra.missing === 'string' && ra.missing) || (typeof r.missing === 'string' && r.missing) || null
  const disp = typeof r.room_display === 'string' && r.room_display.trim() ? r.room_display.trim() : null
  const text = disp ?? view?.text ?? judged(r.room_to_add as Judged).text
  if (text === '—') return { text, none: false, why: missing ?? view?.missing ?? null }
  const none = view?.none ?? /^No room/.test(text)
  const extra = [view?.binding ? `limited by the ${view.binding}` : null, ...(view?.notes ?? [])].filter(Boolean)
  return { text, none, why: extra.length ? extra.join('; ') : null }
}

function groupsOf(o: RulesOverview): OverviewGroupRow[] {
  const g = o.groups
  if (Array.isArray(g)) return g
  if (g && typeof g === 'object') return Object.entries(g).map(([name, v]) => ({ name, ...(v as OverviewGroupRow) }))
  return []
}

function Summary({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="text-[11px] uppercase tracking-wide text-faint">{label}</div>
      <div className="mt-0.5 text-[13px]">{children}</div>
    </div>
  )
}

export function RulesOverviewCard({ onAnalyze, onEditRules, onOpenRules }: {
  onAnalyze?: (s: string) => void
  onEditRules?: (s: string) => void
  onOpenRules?: () => void
}) {
  const { data: o, error, isLoading } = useRulesOverview()
  const { data: rulesRaw } = useRules()
  if (isLoading) return null
  const openLink = onOpenRules && (
    <button type="button" onClick={onOpenRules} className="flex items-center gap-1 text-xs text-accent hover:underline">
      <ListChecks className="h-3.5 w-3.5" /> Rules page
    </button>
  )
  if (error || !o) {
    return (
      <Card><CardTitle right={openLink}>My rules</CardTitle>
        <p className="text-[13px] text-faint">Rules overview unavailable{error ? ` — ${(error as Error).message}` : ''}.</p>
      </Card>
    )
  }
  if (o.status === 'no_rules' || rulesRaw?.exists === false) {
    return (
      <Card className="py-3">
        <p className="text-[13px] text-muted">
          No rules set —{' '}
          <button type="button" onClick={onOpenRules} className="text-accent hover:underline">add them on the Rules page</button>
        </p>
      </Card>
    )
  }
  if (o.status === 'error') {
    return <Card><CardTitle right={openLink}>My rules</CardTitle><p className="text-[13px] text-down">{o.error ?? 'The rules overview could not be built.'}</p></Card>
  }

  const rules = normRules(rulesRaw)
  const cap = rules.limits.single_stock_cap_pct
  const rows = (o.holdings ?? o.rows ?? []).filter((r) => r && typeof r.symbol === 'string')
  const groups = groupsOf(o)
  // the backend sends cash as {value, floor, state, above_floor, missing}
  const cashRaw = (o.cash_vs_floor ?? o.cash) as (Judged & Record<string, unknown>) | undefined
  const cashObj = cashRaw && typeof cashRaw === 'object' ? cashRaw as Record<string, unknown> : null
  const cash: Judged | undefined = cashObj && typeof cashObj.result !== 'string' && num(cashObj.value) != null
    ? {
        result: `$${Math.round(num(cashObj.value)!).toLocaleString('en-US')}`
          + (num(cashObj.floor) != null ? ` (floor $${Math.round(num(cashObj.floor)!).toLocaleString('en-US')})` : ''),
        state: limitState(cashObj.state),
        detail: typeof cashObj.missing === 'string' ? cashObj.missing : null,
      } as Judged
    : cashObj && typeof cashObj.missing === 'string'
      ? { result: '—', state: 'unknown', detail: cashObj.missing } as Judged
      : cashRaw
  const missing = ((o.no_rules_entry ?? o.missing_entries ?? o.no_entry ?? o.holdings_without_entry ?? []) as unknown[])
    .filter((x): x is string => typeof x === 'string')
  const notHeld = ((o.not_held ?? []) as unknown[]).filter((x): x is string => typeof x === 'string')

  return (
    <Card>
      <CardTitle right={openLink}>My rules</CardTitle>
      {o.account_missing && <p className="mb-2 text-xs text-faint">Account figures are “—”: {o.account_missing}.</p>}
      <div className="mb-3 grid grid-cols-2 gap-x-6 gap-y-3 md:grid-cols-4">
        <Summary label="Cash vs floor"><JudgedCell v={cash} /></Summary>
        <Summary label="Purchase this month"><JudgedCell v={o.purchase_this_month} /></Summary>
        {groups.map((g, i) => {
          const name = g.name ?? g.group ?? `group ${i + 1}`
          const gc = num(g.cap_pct) ?? rules.limits.related_group_cap_pct
          const w = num(g.pct) ?? num(g.weight_pct)
          // the backend's state (under · at · over); not re-derived here
          const st: RowState = limitState(g.state)
          const why = g.missing ?? g.detail ?? null
          const members = g.members ?? g.symbols
          return (
            <Summary key={name} label={`Group · ${name}`}>
              <span title={members?.length ? members.join(', ') : undefined}>
                {w != null ? <WeightBar w={w} c={gc} state={st} />
                  : <span className={stateText[st]} title={why ?? undefined}>{g.result ?? '—'}{why && <span className="block text-[11px] text-faint">{why}</span>}</span>}
              </span>
            </Summary>
          )
        })}
      </div>

      {rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-[13px] [&_td]:py-1.5 [&_td]:align-top [&_td:not(:first-child)]:pl-3 [&_th:not(:first-child)]:pl-3">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wide text-faint">
                <th className="pb-2 font-medium">Symbol</th>
                <th className="pb-2 font-medium">Status</th>
                <th className="pb-2 font-medium">Weight vs cap</th>
                <th className="pb-2 font-medium">Group</th>
                <th className="pb-2 font-medium">Room to add</th>
                <th className="pb-2 font-medium">Review</th>
                <th className="pb-2 font-medium">Tax</th>
                <th className="pb-2 font-medium">Written reason</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const wt = weightOf(r, cap)
                const st = typeof r.status === 'string' ? r.status : null
                const grp = Array.isArray(r.groups) ? r.groups.join(', ')
                  : Array.isArray(r.group) ? r.group.join(', ') : r.group || '—'
                const room = roomCell(r)
                const reason = typeof r.reason === 'string' && r.reason ? r.reason : judged(r.written_reason).text
                return (
                  <tr key={r.symbol} className="border-t border-border/60">
                    <td>
                      <button type="button" className="font-bold hover:text-accent" onClick={() => onAnalyze?.(r.symbol)}
                        title={`Analyze ${r.symbol}`}>{r.symbol}</button>
                      {r.held === false && <span className="block text-[11px] text-faint">not held</span>}
                    </td>
                    <td className="whitespace-nowrap">
                      {st ? <Badge tone={statusTone(st)} title={statusMeta(st)?.allows}>{statusMeta(st)?.label ?? st}</Badge>
                        : r.has_entry === false
                          ? <button type="button" onClick={() => onEditRules?.(r.symbol)} className="text-xs text-warn hover:underline">no entry</button>
                          : <span className="text-faint">—</span>}
                    </td>
                    <td className="whitespace-nowrap"><WeightBar {...wt} /></td>
                    <td className="text-muted">{grp}</td>
                    <td className={cn('tnum', room.none ? 'text-down' : room.text !== '—' ? 'text-text' : 'text-faint')}
                      title={room.why ?? undefined}>
                      {room.text}
                      {room.text === '—' && room.why && <span className="block text-[11px] text-faint">{room.why}</span>}
                    </td>
                    <td className="whitespace-nowrap">
                      {r.review != null ? <JudgedCell v={r.review} />
                        : <span className="tnum text-muted">{r.next_review ? fmtDate(r.next_review) : '—'}</span>}
                    </td>
                    <td><TaxCell v={taxCell(r)} /></td>
                    <td className="max-w-56">
                      <span className={cn('line-clamp-2', reason === '—' ? 'text-faint' : 'text-muted')} title={reason}>{reason}</span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {missing.length > 0 && (
        <p className="mt-3 flex flex-wrap items-center gap-1.5 text-xs text-muted">
          Holdings with no rules entry:
          {missing.map((m) => (
            <button key={m} type="button" onClick={() => onEditRules?.(m)} aria-label={`Add a rules entry for ${m}`}
              className="rounded-md border border-warn/30 bg-warn/10 px-1.5 py-0.5 font-medium text-warn hover:bg-warn/20">{m}</button>
          ))}
        </p>
      )}
      {notHeld.length > 0 && (
        <p className="mt-1.5 text-xs text-faint">On file, not held: {notHeld.join(', ')}</p>
      )}
      <Notes notes={o.warnings ?? []} />
    </Card>
  )
}

function TaxCell({ v }: { v: Judged }) {
  const j = judged(v)
  return (
    <span className={cn(j.state ? stateText[j.state] : 'text-muted', j.text === '—' && 'text-faint')} title={j.detail ?? undefined}>
      {j.text}
      {j.detail && (j.text === '—' || j.text === 'No tax-loss candidate') && <span className="block text-[11px] text-faint">{j.detail}</span>}
    </span>
  )
}

// ─── quarterly scoreboard (§6) ──────────────────────────────────────────────

function periodsOf(s: RulesOverview['scoreboard']): { periods: ScoreboardPeriod[]; meta: Scoreboard | null } {
  if (Array.isArray(s)) return { periods: s, meta: null }
  if (s && typeof s === 'object') return { periods: s.periods ?? s.rows ?? [], meta: s }
  return { periods: [], meta: null }
}

const benchOf = (p: ScoreboardPeriod): ScoreboardBenchmark | null => obj(p.benchmark) as ScoreboardBenchmark | null

/** account figure: `return_pct` (older payloads: account_return_pct / account_mwr_pct) */
const acctOf = (p: ScoreboardPeriod) => num(p.return_pct) ?? num(p.account_return_pct) ?? num(p.account_mwr_pct)
const benchPctOf = (p: ScoreboardPeriod) => num(benchOf(p)?.return_pct) ?? num(p.benchmark_return_pct)

const divLabel = (p: ScoreboardPeriod) =>
  p.dividends_label ?? (p.dividends_included === true ? 'account includes dividends'
    : p.dividends_included === false ? 'account excludes dividends' : null)
const benchDivLabel = (p: ScoreboardPeriod) => {
  const b = benchOf(p)
  if (p.benchmark_dividends_label) return p.benchmark_dividends_label
  if (b?.dividends_included === true) return 'dividends included'
  if (b?.dividends_included === false) return 'price only'
  return null
}

function Figure({ v, why }: { v: number | null | undefined; why?: string | null }) {
  if (v == null) return <span className="text-faint" title={why ?? undefined}>—</span>
  return <span className={cn('tnum font-medium', plColor(v))}>{fmtPct(v, 2, true)}</span>
}

export function ScoreboardCard() {
  const { data: o } = useRulesOverview()
  const { data: rulesRaw } = useRules()
  if (!o || o.status === 'no_rules' || o.status === 'error' || rulesRaw?.exists === false) return null
  if (rulesRaw?.enabled && (rulesRaw.enabled as Record<string, boolean>).scoreboard === false) return null
  const { periods, meta } = periodsOf(o.scoreboard)
  if (!periods.length && !meta) return null
  const symOf = (p: ScoreboardPeriod) => (typeof p.benchmark === 'string' ? p.benchmark : benchOf(p)?.symbol) || null
  const bench = (typeof meta?.benchmark === 'string' && meta.benchmark)
    || periods.map(symOf).find(Boolean) || normRules(rulesRaw).limits.benchmark
  const error = typeof meta?.error === 'string' && meta.error ? meta.error : null
  const emptyWhy = error ?? meta?.reason ?? meta?.note ?? null
  const notes = [...(meta?.notes ?? []), ...(meta?.warnings ?? [])].filter((x): x is string => typeof x === 'string')

  return (
    <Card>
      <CardTitle>Quarterly scoreboard <span className="normal-case text-faint">· account vs {bench}, deposits removed</span></CardTitle>
      {error && <p className="mb-2 text-[13px] text-down">Scoreboard not available: {error}</p>}
      {!periods.length ? (
        !error && <p className="text-[13px] text-faint">{emptyWhy ?? 'Nothing to score yet.'}</p>
      ) : (
        <table className="w-full text-[13px] [&_td]:py-1.5 [&_td]:align-top [&_td:not(:first-child)]:pl-3 [&_th:not(:first-child)]:pl-3">
          <thead>
            <tr className="text-left text-[11px] uppercase tracking-wide text-faint">
              <th className="pb-2 font-medium">Period</th>
              <th className="pb-2 text-right font-medium" title="Money-weighted return: deposits, withdrawals and transfers removed">Account</th>
              <th className="pb-2 text-right font-medium">{bench}</th>
              <th className="pb-2 font-medium">Notes</th>
            </tr>
          </thead>
          <tbody>
            {periods.map((p, i) => {
              const acct = acctOf(p)
              const b = benchOf(p)
              const bpct = benchPctOf(p)
              // why the account figure is "—": the period's `detail` (what is missing)
              const acctWhy = acct == null
                ? (p.detail || p.reason || p.missing || (p.status && p.status !== 'ok' ? 'not computed' : null)) : null
              const benchWhy = bpct == null ? (b?.missing || p.reason || p.missing || 'not available') : null
              const ann = num(p.annualized_pct)
              const short = p.annualized === false || (p.annualized == null && p.days != null && p.days < 365)
              const dl = divLabel(p)
              const bdl = benchDivLabel(p)
              const noteParts = [
                acctWhy ? `account —: ${acctWhy}` : null,
                benchWhy ? `${b?.symbol ?? bench} —: ${benchWhy}` : null,
                acct != null && ann != null ? `annualized ${fmtPct(ann, 2, true)}` : null,
                acct != null && short ? 'not annualized' : null,
                acct != null ? dl : null,
                acct != null && p.status === 'ok' && p.detail ? p.detail : null,
                p.note,
              ].filter(Boolean)
              return (
                <tr key={p.label ?? p.period ?? i} className="border-t border-border/60">
                  <td>
                    <span className="font-medium">{p.label ?? p.period ?? `Period ${i + 1}`}</span>
                    {(p.start || p.end) && <span className="block text-[11px] text-faint">{fmtDate(p.start)} – {fmtDate(p.end)}</span>}
                  </td>
                  <td className="text-right">
                    <Figure v={acct} why={acctWhy} />
                    {p.net_flows != null && p.net_flows !== 0 && (
                      <span className="block text-[11px] text-faint">net flows {p.net_flows > 0 ? '+' : '−'}{fmtMoney(Math.abs(p.net_flows), 0)} removed</span>
                    )}
                  </td>
                  <td className="text-right">
                    <Figure v={bpct} why={benchWhy} />
                    {bpct != null && bdl && <span className="block text-[11px] text-faint">{bdl}</span>}
                  </td>
                  <td className="text-xs text-faint">{noteParts.join(' · ') || '—'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
      <Notes notes={notes} />
      {meta?.method && <FinePrint>Method: {meta.method}.</FinePrint>}
      <FinePrint>Purchases and transfers in other accounts are not visible here.</FinePrint>
    </Card>
  )
}
