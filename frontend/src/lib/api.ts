// Typed API client. All calls proxy through Vite (/api → localhost:8001).
import type {
  ActionItem, Analysis, BandValidation, DecisionRow, Discussion, Glossary,
  Health, Lens, Portfolio, PortfolioIncome, PortfolioRisk, ScoreAudit,
  OverrideEntry, RuleHolding, RuleLimits, RulesEnabled, RulesImportResult,
  RulesOverview, RulesResponse,
  ScreenerRow, SearchResult, Settings, VrpReport, WatchItem, WhatIfResult,
} from '@/types'

/** FastAPI sends `detail` as a string, or (validation) a list of {loc, msg}. */
function readableDetail(detail: unknown): string | null {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const parts = detail.map((d) => {
      if (typeof d === 'string') return d
      if (d && typeof d === 'object') {
        const o = d as { loc?: unknown[]; msg?: string }
        const where = Array.isArray(o.loc) ? o.loc.filter((x) => x !== 'body').join('.') : ''
        return [where, o.msg].filter(Boolean).join(': ')
      }
      return ''
    }).filter(Boolean)
    return parts.length ? parts.join('; ') : null
  }
  if (detail && typeof detail === 'object') {
    const o = detail as { message?: unknown; error?: unknown }
    if (typeof o.message === 'string') return o.message
    if (typeof o.error === 'string') return o.error
    return JSON.stringify(detail)
  }
  return null
}

export interface ReportRun {
  run: string
  /** file stem both formats share, e.g. TickerBands_ZZAA_2026-12-03_2104 */
  name: string
  /** local time with its UTC offset */
  generated: string
}

/** The two renderings of a report run. */
export const reportUrl = (symbol: string, run: string, format: 'html' | 'md') =>
  `/api/analysis/${encodeURIComponent(symbol)}/report${format === 'md' ? '.md' : ''}?run=${
    encodeURIComponent(run)}`

class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init)
  if (!r.ok) {
    let detail = `${r.status}`
    try {
      const body = await r.json()
      detail = readableDetail(body.detail) ?? readableDetail(body.error) ?? detail
    } catch { /* non-JSON error body */ }
    throw new ApiError(r.status, detail)
  }
  // bug-hunt instrumentation: a non-JSON 200 (proxy hiccup, HTML page) must
  // name itself instead of surfacing as a cryptic "parsing failed"
  const ct = r.headers.get('content-type') ?? ''
  if (!ct.includes('application/json')) {
    throw new ApiError(r.status, `expected JSON from ${path} but got ${ct || 'unknown content'} — please report which tab you were on`)
  }
  return r.json()
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export const api = {
  analysis: (symbol: string, refresh = false) =>
    req<Analysis>(`/api/analysis/${encodeURIComponent(symbol)}${refresh ? '?refresh=true' : ''}`),
  prompt: (symbol: string) =>
    req<{ prompt: string; context_hash: string }>(`/api/analysis/${encodeURIComponent(symbol)}/prompt`),
  /** One report run = one stored bundle; the PDF page and the .md file both
   *  render it, so their figures cannot differ. `reuse` hands back that run
   *  when the server still has it, else a new one is made. */
  reportRun: (symbol: string, reuse?: string | null) =>
    req<ReportRun>(`/api/analysis/${encodeURIComponent(symbol)}/report-run${
      reuse ? `?reuse=${encodeURIComponent(reuse)}` : ''}`, { method: 'POST' }),
  sync: () => req<{ ok: boolean; invalidated: number }>(`/api/sync`, { method: 'POST' }),
  search: (q: string) => req<SearchResult[]>(`/api/search?q=${encodeURIComponent(q)}`),
  portfolio: (refresh = false) =>
    req<Portfolio>(`/api/portfolio${refresh ? '?refresh=true' : ''}`),

  watchlist: () => req<WatchItem[]>(`/api/watchlist`),
  addWatch: (symbol: string, note = '', tags: string[] = []) =>
    req<{ ok: boolean; symbol: string }>(`/api/watchlist`, json('POST', { symbol, note, tags })),
  patchWatch: (symbol: string, body: { note?: string; tags?: string[] }) =>
    req<{ ok: boolean }>(`/api/watchlist/${symbol}`, json('PATCH', body)),
  removeWatch: (symbol: string) =>
    req<{ ok: boolean }>(`/api/watchlist/${symbol}`, { method: 'DELETE' }),
  importPortfolioWatchlist: () =>
    req<{ ok: boolean; imported: number; seen: number }>(`/api/watchlist/import-portfolio`, { method: 'POST' }),
  importSchwabWatchlist: () =>
    req<{ ok: boolean; added: number; lists: { name: string; count: number }[] }>(
      `/api/watchlist/import-schwab`, { method: 'POST' }),
  bulkAddWatchlist: (symbols: string) =>
    req<{ ok: boolean; added: number }>(`/api/watchlist/bulk`, json('POST', { symbols })),
  watchlistQuotes: () =>
    req<Record<string, {
      price: number; day_pct: number
      ah_price: number | null; ah_change_pct: number | null; is_extended: boolean
    }>>(`/api/watchlist/quotes`),
  screener: (refresh = false, symbols?: string[]) => {
    const params = new URLSearchParams()
    if (refresh) params.set('refresh', 'true')
    if (symbols?.length) params.set('symbols', symbols.join(','))
    const qs = params.toString()
    return req<ScreenerRow[]>(`/api/watchlist/screener${qs ? `?${qs}` : ''}`)
  },
  portfolioIncome: () => req<PortfolioIncome>(`/api/portfolio/income`),
  portfolioRisk: () => req<PortfolioRisk>(`/api/portfolio/risk`),
  lens: (symbol: string) => req<Lens>(`/api/lens/${encodeURIComponent(symbol)}`),
  vrp: (symbol: string) => req<VrpReport>(`/api/vrp/${encodeURIComponent(symbol)}`),
  whatIf: (changes: Record<string, number>) =>
    req<WhatIfResult>(`/api/portfolio/whatif`, json('POST', { changes })),
  scoreAudit: () => req<ScoreAudit>(`/api/score-audit`),
  bandValidation: () => req<BandValidation>(`/api/settings/band-validation`),
  saveBandEngine: (engine: string) =>
    req<{ ok: boolean; engine: string }>(`/api/settings/band-engine`, json('PUT', { engine })),
  decisions: () => req<DecisionRow[]>(`/api/decisions`),
  actions: () => req<ActionItem[]>(`/api/actions`),
  addAction: (body: { symbol?: string; action: string; rationale?: string; priority?: number }) =>
    req<{ ok: boolean; id: number }>(`/api/actions`, json('POST', body)),
  patchAction: (id: number, body: { status?: string; rationale?: string }) =>
    req<ActionItem>(`/api/actions/${id}`, json('PATCH', body)),
  importActions: () =>
    req<{ ok: boolean; imported: number; seen: number }>(`/api/actions/import-portfolio`, { method: 'POST' }),

  discussions: (ticker?: string) =>
    req<Discussion[]>(`/api/discussions${ticker ? `?ticker=${ticker}` : ''}`),

  glossary: () => req<Glossary>(`/api/glossary`),
  settings: () => req<Settings>(`/api/settings`),
  saveWeights: (weights: Record<string, number>) =>
    req<{ ok: boolean; weights: Record<string, number> }>(`/api/settings/weights`, json('PUT', { weights })),
  health: () => req<Health>(`/api/health`),

  // ─── My rules (docs/RULES_SPEC.md §2) ───
  rules: () => req<RulesResponse>(`/api/rules`),
  saveRuleLimits: (limits: RuleLimits) =>
    req<RulesResponse>(`/api/rules/limits`, json('PUT', limits)),
  saveRulesEnabled: (enabled: RulesEnabled) =>
    req<RulesResponse>(`/api/rules/enabled`, json('PUT', enabled)),
  saveRuleGroups: (groups: Record<string, string[]>) =>
    req<RulesResponse>(`/api/rules/groups`, json('PUT', groups)),
  saveRuleHolding: (holding: RuleHolding) =>
    req<RulesResponse>(`/api/rules/holdings/${encodeURIComponent(holding.symbol)}`, json('PUT', holding)),
  deleteRuleHolding: (symbol: string) =>
    req<RulesResponse>(`/api/rules/holdings/${encodeURIComponent(symbol)}`, { method: 'DELETE' }),
  addRuleOverride: (entry: OverrideEntry) =>
    req<RulesResponse>(`/api/rules/overrides`, json('POST', entry)),
  importRules: (document: unknown, mode: 'replace' | 'merge', overwriteUnreadable = false) =>
    req<RulesImportResult>(`/api/rules/import`, json('POST', {
      document, mode, ...(overwriteUnreadable ? { overwrite_unreadable: true } : {}),
    })),
  rulesOverview: () => req<RulesOverview>(`/api/rules/overview`),
}

export { ApiError }
