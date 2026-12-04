// "My rules" (docs/RULES_SPEC.md). The user's own investing rules, the
// per-ticker Rules check and the portfolio overview. The backend is the
// authority; every field here is read defensively (older backends omit them).

export type RuleStatus = 'intact' | 'weakened' | 'broken' | 'unproven' | 'no_thesis'
export type RowState = 'ok' | 'blocked' | 'attention' | 'unknown'

export interface RuleLimits {
  single_stock_cap_pct: number
  related_group_cap_pct: number
  at_limit_tolerance_pct: number
  cash_floor_usd: number
  max_new_purchase_pct: number
  max_new_purchases_per_month: number
  cooling_off_hours_after_news: number
  borrowing_allowed: boolean
  harvest_loss_min_usd: number
  harvest_loss_min_pct: number
  wash_sale_days_each_side: number
  review_max_days: number
  benchmark: string
  scoreboard_start: string | null
  /** What the monthly purchase limit counts; null = not set (read as single stocks). */
  purchase_limit_scope: 'single_stocks' | 'all' | null
  /** Symbols that never use the month's purchase (a cash or T-bill fund). */
  purchase_limit_exempt: string[]
}

export type RuleCheckKey =
  | 'written_reason' | 'status' | 'review' | 'position_size' | 'group_size'
  | 'room_to_add' | 'cooling_off' | 'purchase_this_month' | 'tax'
  | 'falsifier_watch' | 'scoreboard'

export type RulesEnabled = Record<RuleCheckKey, boolean>

export interface Falsifier {
  /** Assigned by the server; absent on a falsifier not yet saved. */
  id?: string
  text: string
  check_by: string | null
  [k: string]: unknown
}

export interface RuleHolding {
  symbol: string
  kind: string
  reason: string
  falsifiers: Falsifier[]
  falsifiers_required: boolean
  status: RuleStatus | string
  status_note: string
  next_review: string | null
  last_reviewed?: string | null
  confirmed_by_user: boolean
  /** keys the page does not show are carried through to the save untouched */
  [k: string]: unknown
}

export interface OverrideEntry {
  date: string
  symbol: string
  rule: string
  falsifier_id?: string | null
  what_fired: string
  decision: string
  reason_given: string
  outcome_note: string
}

export interface RulesDoc {
  schema_version: number
  updated: string | null
  limits: RuleLimits
  enabled: RulesEnabled
  groups: Record<string, string[]>
  holdings: RuleHolding[]
  overrides_log: OverrideEntry[]
}

/** GET /api/rules — the store with defaults filled in. */
export interface RulesResponse extends Partial<RulesDoc> {
  exists?: boolean
  error?: string | null
}

export interface RulesImportResult {
  ok?: boolean
  /** {holdings: string[], groups: string[], limits: bool, enabled: bool, overrides: number} */
  imported?: unknown
  /** [{what, why}] */
  skipped?: unknown
  mode?: string
  notes?: string[]
  backup_of_unreadable?: string | null
  [k: string]: unknown
}

// ─── the per-ticker Rules check (analysis payload `rules_check`) ────────────

export interface FalsifierWatchItem {
  id?: string
  text?: string | null
  state?: 'not_triggered' | 'triggered' | 'unknown' | string
  fact?: string | null
  source?: string | null
  date?: string | null
  check_by?: string | null
  display?: string | null
  flags?: string[]
}

/** `inputs` of the falsifier_watch row. */
export interface FalsifierWatchInputs {
  items?: FalsifierWatchItem[]
  unknown_ids?: string[]
  note?: { note_id?: unknown; created_ts?: string | null; status?: string | null } | null
}

export interface RulesCheckRow {
  key?: string
  label?: string
  result?: string
  detail?: string | null
  state?: RowState | string
  value?: unknown
  inputs?: unknown
  rule?: string | null
  warnings?: string[]
  /** older payloads put the falsifier list here; now it is inputs.items */
  items?: FalsifierWatchItem[]
}

export interface RoomToAdd {
  amount_usd?: number | null
  /** older payloads */
  usd?: number | null
  binding?: string | null
  binding_label?: string | null
  reason_key?: string | null
  shares?: number | null
  price?: number | null
  reason?: string | null
  /** set when the amount cannot be computed — what is missing */
  missing?: string | null
  notes?: string[]
  candidates?: { key?: string; label?: string; amount_usd?: number | null }[]
}

export interface RulesCheck {
  status?: 'ok' | 'no_rules' | 'error' | string
  rows?: RulesCheckRow[]
  room_to_add?: RoomToAdd | null
  as_of?: string | null
  warnings?: string[]
  error?: string | null
  message?: string | null
  has_entry?: boolean
  held?: boolean | null
}

// ─── the portfolio overview (GET /api/rules/overview) ───────────────────────

/** A cell the backend may send as a bare value or as a judged row. */
export type Judged = string | number | null | {
  result?: string; state?: RowState | string; detail?: string | null
  value?: unknown; [k: string]: unknown
}

/** Overview tax cell: {missing, qualifies, gain, gain_pct, recent_purchase,
 * loss_sale_clears} and, from newer backends, a ready {result, state, detail}. */
export interface OverviewTaxCell {
  missing?: string | null
  qualifies?: boolean | null
  gain?: number | null
  gain_pct?: number | null
  recent_purchase?: string | null
  loss_sale_clears?: string | null
  result?: string
  state?: string
  detail?: string | null
}

export interface OverviewHoldingRow {
  symbol: string
  held?: boolean
  kind?: string | null
  status?: string | null
  weight_pct?: number | null
  /** the backend's limit word: under · at · over (at or over blocks adds) */
  weight_state?: 'under' | 'at' | 'over' | string | null
  cap_pct?: number | null
  weight?: Judged
  position_size?: Judged
  group?: string | string[] | null
  groups?: string[] | null
  room_to_add?: RoomToAdd | Judged
  /** the backend's ready text for the room cell ("—" when it cannot be computed) */
  room_display?: string | null
  review?: Judged
  next_review?: string | null
  tax?: OverviewTaxCell | Judged
  tax_flag?: Judged
  reason?: string | null
  written_reason?: Judged
  has_entry?: boolean
  market_value?: number | null
  /** why the weight / room could not be computed */
  missing?: string | null
  [k: string]: unknown
}

export interface OverviewGroupRow {
  name?: string
  group?: string
  /** the backend sends `pct`; weight_pct is accepted for older payloads */
  pct?: number | null
  weight_pct?: number | null
  cap_pct?: number | null
  members?: string[]
  symbols?: string[]
  value?: number | null
  /** under · at · over · unknown */
  state?: string
  missing?: string | null
  result?: string
  detail?: string | null
}

/** The benchmark beside one scoreboard period (price return). */
export interface ScoreboardBenchmark {
  symbol?: string
  return_pct?: number | null
  start_close?: number | null
  end_close?: number | null
  start_date?: string | null
  end_date?: string | null
  dividends_included?: boolean | null
  basis?: string | null
  missing?: string | null
}

export interface ScoreboardPeriod {
  label?: string
  period?: string
  start?: string | null
  end?: string | null
  /** the account's money-weighted return over the period (%, not annualized) */
  return_pct?: number | null
  annualized_pct?: number | null
  start_value?: number | null
  start_basis?: string | null
  end_value?: number | null
  end_basis?: string | null
  net_flows?: number | null
  method?: string | null
  /** "ok" | "unknown" */
  status?: string
  /** ready text ("—" when unknown) */
  result?: string
  /** when unknown: what is missing; when ok: dates and basis */
  detail?: string | null
  account_return_pct?: number | null
  account_mwr_pct?: number | null
  /** nested object from the backend; a bare symbol from older payloads */
  benchmark?: ScoreboardBenchmark | string | null
  benchmark_return_pct?: number | null
  dividends_included?: boolean | null
  dividends_label?: string | null
  benchmark_dividends_label?: string | null
  annualized?: boolean | null
  days?: number | null
  reason?: string | null
  missing?: string | null
  note?: string | null
  state?: string
}

export interface Scoreboard {
  benchmark?: string | null
  method?: string | null
  periods?: ScoreboardPeriod[]
  rows?: ScoreboardPeriod[]
  notes?: string[]
  /** set when the scoreboard could not be built */
  error?: string | null
  warnings?: string[]
  note?: string | null
  status?: string
  reason?: string | null
}

export interface RulesOverview {
  status?: 'ok' | 'no_rules' | 'error' | string
  error?: string | null
  message?: string | null
  as_of?: string | null
  account_total?: number | null
  account_missing?: string | null
  holdings?: OverviewHoldingRow[]
  rows?: OverviewHoldingRow[]
  cash?: Judged & Record<string, unknown>
  cash_vs_floor?: Judged & Record<string, unknown>
  groups?: OverviewGroupRow[] | Record<string, OverviewGroupRow>
  purchase_this_month?: Judged
  /** account positions with no rules entry */
  no_rules_entry?: string[]
  /** rules entries not held in the account */
  not_held?: string[]
  missing_entries?: string[]
  no_entry?: string[]
  holdings_without_entry?: string[]
  scoreboard?: Scoreboard | ScoreboardPeriod[] | null
  warnings?: string[]
}
