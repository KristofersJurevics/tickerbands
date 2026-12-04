// "My rules" helpers: the spec's defaults, plain labels, and a normaliser so
// every screen reads one shape whatever an older or partial store sends.
import type {
  Falsifier, Judged, RoomToAdd, RowState, RuleCheckKey, RuleHolding, RuleLimits,
  RulesDoc, RulesEnabled, RulesResponse, RuleStatus,
} from '@/types'
import { fmtMoney, fmtNum } from '@/lib/format'

// ─── defaults (docs/RULES_SPEC.md §1) ───────────────────────────────────────

export const DEFAULT_LIMITS: RuleLimits = {
  single_stock_cap_pct: 10, related_group_cap_pct: 35, at_limit_tolerance_pct: 0.25,
  cash_floor_usd: 3000, max_new_purchase_pct: 3, max_new_purchases_per_month: 1,
  cooling_off_hours_after_news: 48, borrowing_allowed: false,
  harvest_loss_min_usd: 2000, harvest_loss_min_pct: 5, wash_sale_days_each_side: 30,
  review_max_days: 90, benchmark: 'SPY', scoreboard_start: null,
  purchase_limit_scope: null, purchase_limit_exempt: [],
}

export const CHECK_KEYS: RuleCheckKey[] = [
  'written_reason', 'status', 'review', 'position_size', 'group_size', 'room_to_add',
  'cooling_off', 'purchase_this_month', 'tax', 'falsifier_watch', 'scoreboard',
]

export const DEFAULT_ENABLED: RulesEnabled = Object.fromEntries(
  CHECK_KEYS.map((k) => [k, true])) as RulesEnabled

// ─── plain labels ──────────────────────────────────────────────────────────

type LimitKind = 'pct' | 'usd' | 'int' | 'num' | 'bool' | 'ticker' | 'date' | 'choice' | 'tickers'
export interface LimitMeta {
  key: keyof RuleLimits; label: string; unit: string; kind: LimitKind; help: string; step?: number
  /** kind "choice": [stored value ('' = not set), label] */
  options?: [string, string][]
}

export const LIMIT_META: LimitMeta[] = [
  { key: 'single_stock_cap_pct', label: 'Single stock cap', unit: '% of account', kind: 'pct', help: 'The largest share of the account one stock may be.' },
  { key: 'related_group_cap_pct', label: 'Related group cap', unit: '% of account', kind: 'pct', help: 'The largest share for one group of related holdings combined.' },
  { key: 'at_limit_tolerance_pct', label: '“At the limit” margin', unit: 'points', kind: 'num', step: 0.05, help: 'How close to a cap counts as at the limit, which blocks adding.' },
  { key: 'cash_floor_usd', label: 'Cash floor', unit: '$', kind: 'usd', step: 100, help: 'Cash you always keep; room to add never dips below it.' },
  { key: 'max_new_purchase_pct', label: 'Largest new purchase', unit: '% of account', kind: 'pct', step: 0.5, help: 'The most one purchase may be, as a share of the account.' },
  { key: 'max_new_purchases_per_month', label: 'Purchases per month', unit: 'per month', kind: 'int', help: 'How many buys a calendar month allows (see what counts, below).' },
  { key: 'purchase_limit_scope', label: 'What the monthly limit counts', unit: '', kind: 'choice',
    options: [['', 'Not set (single stocks only, shown as assumed)'], ['single_stocks', 'Single stocks only'], ['all', 'Every purchase, funds included']],
    help: 'Single stocks only: buying a fund or a cash fund does not use the month’s purchase.' },
  { key: 'purchase_limit_exempt', label: 'Never counted', unit: 'tickers', kind: 'tickers',
    help: 'Symbols that never use the month’s purchase, for example a T-bill fund you park cash in. Separate with spaces or commas.' },
  { key: 'cooling_off_hours_after_news', label: 'Cooling-off wait', unit: 'hours', kind: 'int', help: 'Wait after a big move or news before trading on it.' },
  { key: 'borrowing_allowed', label: 'Borrowing allowed', unit: '', kind: 'bool', help: 'Whether buying with borrowed money (margin) is allowed.' },
  { key: 'harvest_loss_min_usd', label: 'Tax-loss flag (dollars)', unit: '$', kind: 'usd', step: 100, help: 'A loss at least this large is flagged as a tax-loss sale candidate.' },
  { key: 'harvest_loss_min_pct', label: 'Tax-loss flag (percent)', unit: '%', kind: 'pct', help: 'A loss at least this large, in percent, is flagged too.' },
  { key: 'wash_sale_days_each_side', label: 'Wash-sale window', unit: 'days each side', kind: 'int', help: 'No repurchase this many days before or after a loss sale.' },
  { key: 'review_max_days', label: 'Longest gap between reviews', unit: 'days', kind: 'int', help: 'A holding not reviewed for this long shows as overdue.' },
  { key: 'benchmark', label: 'Scoreboard benchmark', unit: 'ticker', kind: 'ticker', help: 'What the quarterly scoreboard compares the account against.' },
  { key: 'scoreboard_start', label: 'Scoreboard start', unit: 'date', kind: 'date', help: 'Optional: adds a “since this date” row to the scoreboard.' },
]

export const CHECK_META: Record<RuleCheckKey, { label: string; help: string }> = {
  written_reason: { label: 'Written reason', help: 'A reason and at least two falsifiers on file.' },
  status: { label: 'Status', help: 'What the holding’s status allows.' },
  review: { label: 'Review date', help: 'Days to the next review; overdue when past.' },
  position_size: { label: 'Position size', help: 'Share of the account vs the single stock cap.' },
  group_size: { label: 'Group size', help: 'Each group containing the stock vs the group cap.' },
  room_to_add: { label: 'Room to add', help: 'Dollars you could add within every rule.' },
  cooling_off: { label: 'Cooling-off', help: 'A wait after a big move or news.' },
  purchase_this_month: { label: 'Purchase this month', help: 'Whether the month’s purchase is used.' },
  tax: { label: 'Tax', help: 'Tax-loss candidates and wash-sale dates.' },
  falsifier_watch: { label: 'Falsifier watch', help: 'Latest research facts on each falsifier.' },
  scoreboard: { label: 'Quarterly scoreboard', help: 'Account return beside the benchmark.' },
}

export const STATUSES: { key: RuleStatus; label: string; allows: string }[] = [
  { key: 'intact', label: 'Intact', allows: 'Hold; adds allowed within the other rules.' },
  { key: 'weakened', label: 'Weakened', allows: 'Hold, no adds.' },
  { key: 'broken', label: 'Broken', allows: 'Sell, or record why you are overriding it.' },
  { key: 'unproven', label: 'Unproven', allows: 'Hold; adds only in planned steps.' },
  { key: 'no_thesis', label: 'No thesis', allows: 'Write a reason or plan the exit; no adds.' },
]
export const statusMeta = (s?: string | null) => STATUSES.find((x) => x.key === s)

export const statusTone = (s?: string | null): 'up' | 'warn' | 'down' | 'neutral' | 'accent' =>
  s === 'intact' ? 'up' : s === 'weakened' || s === 'no_thesis' ? 'warn'
    : s === 'broken' ? 'down' : s === 'unproven' ? 'accent' : 'neutral'

export const KIND_SUGGESTIONS = ['conviction', 'core_fund', 'income', 'rotation', 'speculative']

// ─── normalising the store ─────────────────────────────────────────────────

const str = (v: unknown, d = ''): string => (typeof v === 'string' ? v : d)
const bool = (v: unknown, d: boolean): boolean => (typeof v === 'boolean' ? v : d)

/** Falsifiers as loaded. Ids are kept exactly as the server sent them and
 * never invented here: the server assigns ids (never reused) on save. Keys
 * the page does not show are carried through. */
export function normFalsifiers(raw: unknown): Falsifier[] {
  if (!Array.isArray(raw)) return []
  const out: Falsifier[] = []
  raw.forEach((f) => {
    if (typeof f === 'string') out.push({ text: f, check_by: null })
    else if (f && typeof f === 'object') {
      const o = f as Record<string, unknown>
      const g: Falsifier = { ...o, text: str(o.text), check_by: str(o.check_by) || null }
      if (typeof o.id === 'string' && o.id) g.id = o.id
      else delete g.id
      out.push(g)
    }
  })
  return out
}

export function normHolding(raw: unknown): RuleHolding | null {
  if (!raw || typeof raw !== 'object') return null
  const o = raw as Record<string, unknown>
  const symbol = str(o.symbol).toUpperCase().trim()
  if (!symbol) return null
  return {
    ...o, // unknown keys ride along so a save never drops them
    symbol,
    kind: str(o.kind),
    reason: str(o.reason),
    falsifiers: normFalsifiers(o.falsifiers),
    falsifiers_required: bool(o.falsifiers_required, o.kind !== 'core_fund'),
    status: str(o.status, 'unproven') || 'unproven',
    status_note: str(o.status_note),
    next_review: str(o.next_review) || null,
    last_reviewed: str(o.last_reviewed) || null,
    confirmed_by_user: bool(o.confirmed_by_user, false),
  }
}

export function normRules(r: RulesResponse | undefined): RulesDoc {
  const limits = { ...DEFAULT_LIMITS, ...(r?.limits ?? {}) } as RuleLimits
  const enabled = { ...DEFAULT_ENABLED, ...(r?.enabled ?? {}) } as RulesEnabled
  const groups: Record<string, string[]> = {}
  if (r?.groups && typeof r.groups === 'object') {
    for (const [k, v] of Object.entries(r.groups)) groups[k] = Array.isArray(v) ? v.map(String) : []
  }
  return {
    schema_version: typeof r?.schema_version === 'number' ? r.schema_version : 2,
    updated: r?.updated ?? null,
    limits, enabled, groups,
    holdings: (Array.isArray(r?.holdings) ? r!.holdings : []).map(normHolding)
      .filter((h): h is RuleHolding => !!h),
    overrides_log: Array.isArray(r?.overrides_log) ? r!.overrides_log : [],
  }
}

/** A falsifier is a fact about the business, not a share price. Soft check. */
export function looksLikePriceFalsifier(text: string): boolean {
  return /\bprice\b/i.test(text) || /\$\s?\d/.test(text)
    || /\b(stock|shares?)\s+(falls?|drops?|declines?|sinks?)\b/i.test(text)
}

export const newHolding = (symbol: string): RuleHolding => ({
  symbol, kind: '', reason: '', falsifiers: [], falsifiers_required: true,
  status: 'unproven', status_note: '', next_review: null, confirmed_by_user: false,
})

// ─── row states, judged cells, room to add ─────────────────────────────────

export const STATE_ORDER: Record<string, number> = { blocked: 0, attention: 1, unknown: 2, ok: 3 }
export const asState = (s: unknown): RowState =>
  s === 'blocked' || s === 'attention' || s === 'ok' ? s : 'unknown'

export function judged(v: Judged | undefined): { text: string; state?: RowState; detail?: string | null } {
  if (v == null) return { text: '—' }
  if (typeof v === 'string') return { text: v || '—' }
  if (typeof v === 'number') return { text: fmtNum(v) }
  const text = typeof v.result === 'string' ? v.result
    : v.value != null && typeof v.value !== 'object' ? String(v.value) : '—'
  return { text: text || '—', state: v.state ? asState(v.state) : undefined, detail: v.detail ?? null }
}

export interface RoomView {
  text: string
  /** zero room (blocked) */
  none: boolean
  /** the amount could not be computed: what is missing */
  missing: string | null
  /** the limit that sets the amount, e.g. "3% new-purchase limit" */
  binding: string | null
  notes: string[]
}

export function roomText(r: RoomToAdd | null | undefined): RoomView {
  const blank = { none: false, missing: null, binding: null, notes: [] as string[] }
  if (!r) return { text: '—', ...blank }
  const notes = Array.isArray(r.notes) ? r.notes.filter((x): x is string => typeof x === 'string') : []
  const missing = typeof r.missing === 'string' && r.missing ? r.missing : null
  // the backend sends `amount_usd`; `usd` is accepted for older payloads
  const usd = typeof r.amount_usd === 'number' ? r.amount_usd : typeof r.usd === 'number' ? r.usd : null
  const binding = typeof r.binding_label === 'string' && r.binding_label ? r.binding_label : null
  if (usd != null && usd > 0) {
    const sh = r.shares != null ? ` (${fmtNum(r.shares, 0)} share${r.shares === 1 ? '' : 's'}${r.price != null ? ` at ${fmtMoney(r.price)}` : ''})` : ''
    return { text: `${fmtMoney(usd, 0)}${sh}`, none: false, missing: null, binding, notes }
  }
  if (usd === 0 || (usd == null && r.reason && !missing)) {
    return { text: `No room${r.reason ? ` — ${r.reason}` : ''}`, none: true, missing: null, binding: null, notes }
  }
  return { text: '—', none: false, missing: missing ?? 'room to add not computed', binding: null, notes }
}

export const isRoom = (v: unknown): v is RoomToAdd =>
  !!v && typeof v === 'object' && !('result' in v)
  && ('amount_usd' in v || 'usd' in v || 'shares' in v || 'reason' in v || 'missing' in v)

/** Today's date in New York (YYYY-MM-DD) — the rules' calendar, whatever the browser's zone. */
export const todayIso = () => {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date())
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? ''
  return `${get('year')}-${get('month')}-${get('day')}`
}
