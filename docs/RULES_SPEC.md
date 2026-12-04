# My rules — specification

A user writes their own investing rules in the app; the app checks every holding against them and shows which rule applies and the number behind it. The app is a referee, not an adviser: it never tells the user to buy or sell on price alone, never predicts direction, and nothing here feeds the Setup Score or any computed buy/sell signal. The stock-level verdict (docs/VERDICT_SPEC.md) is unchanged and stays independent of the user; the rules drive only the "for you" part.

Everything a user enters stays in their instance directory. The repo holds the feature, the defaults and fictional test data only.

## 1. The rules store

File `~/.tickerbands/rules.json` (`config.RULES_PATH`; env `TICKERBANDS_RULES_PATH` / test override). The app reads it fresh on every use and writes it atomically (temp file + rename). A missing file means "no rules set" — every consumer then shows nothing or "no rules set", never an error. A malformed file is reported ("rules file could not be read: …") and never overwritten silently.

```json
{
  "schema_version": 2,
  "updated": "2031-03-10",
  "limits": {
    "single_stock_cap_pct": 10, "related_group_cap_pct": 35, "at_limit_tolerance_pct": 0.25,
    "cash_floor_usd": 3000, "max_new_purchase_pct": 3, "max_new_purchases_per_month": 1,
    "cooling_off_hours_after_news": 48, "borrowing_allowed": false,
    "harvest_loss_min_usd": 2000, "harvest_loss_min_pct": 5, "wash_sale_days_each_side": 30,
    "review_max_days": 90, "benchmark": "SPY", "scoreboard_start": null,
    "purchase_limit_scope": null, "purchase_limit_exempt": []
  },
  "enabled": {"written_reason": true, "status": true, "review": true, "position_size": true,
              "group_size": true, "room_to_add": true, "cooling_off": true,
              "purchase_this_month": true, "tax": true, "falsifier_watch": true, "scoreboard": true},
  "groups": {"zz": ["ZZAA", "ZZBB"]},
  "holdings": [
    {"symbol": "ZZAA", "kind": "conviction", "reason": "…",
     "falsifiers": [{"id": "zzaa-margin", "text": "Gross margin below 60% in the next report", "check_by": "2031-05-01"}],
     "falsifiers_required": true,
     "status": "intact", "status_note": "", "next_review": "2031-05-01",
     "last_reviewed": "2031-03-10", "confirmed_by_user": true}
  ],
  "overrides_log": [{"date": "2031-03-01", "symbol": "ZZAA", "rule": "falsifier", "falsifier_id": "zzaa-margin",
                     "what_fired": "…", "decision": "…", "reason_given": "…", "outcome_note": ""}],
  "falsifier_seq": {"ZZAA": 3}
}
```

**Falsifier ids are never reused within a holding.** `falsifier_seq` keeps, per symbol, the last number the server gave; it only increases and survives deleting a falsifier or the whole holding. A falsifier sent without an id gets `<symbol-lower>-<seq + 1>`; ids sent by the client are kept (the counter moves past any `<symbol-lower>-<n>` it sees). This keeps an older research note's `falsifier_watch` from attaching to a different falsifier.

**Schema version:** a file with `schema_version` above the app's (2) is not read — "rules file is from a newer version" — and is never overwritten by an ordinary write.

**Defaults** for a new user are the values above (limits and all checks enabled, no groups, no holdings) and are labelled in the UI as starting points to edit. A rule switched off in `enabled` produces no row.

**Version 1 import** (the layout older files use): `holdings[].falsifiers` is a list of strings → each becomes `{id: "<symbol-lower>-<n>", text, check_by: null}` (a string whose text matches a falsifier already in the store for that symbol keeps that falsifier's id; the others take the next numbers from `falsifier_seq`, so a re-import never reuses or renumbers an id); missing `last_reviewed` ← the file's `updated`; `kind == "core_fund"` → `falsifiers_required: false`; missing `at_limit_tolerance_pct`, `benchmark`, `scoreboard_start`, `enabled` take the defaults. Import never changes a reason, status or limit.

**Statuses** (fixed vocabulary): `intact` — hold, adds allowed within the other rules · `weakened` — hold, no adds · `broken` — your rule says sell, or record why you are overriding it · `unproven` — hold, adds only in planned steps · `no_thesis` — write a reason or plan the exit (no adds).

## 2. API

- `GET /api/rules` → the store with defaults filled in, plus `{"exists": bool, "error": str|null}`.
- `PUT /api/rules/limits`, `PUT /api/rules/enabled`, `PUT /api/rules/groups` (whole object each).
- `PUT /api/rules/holdings/{symbol}` (create or replace one holding; the known keys come from the request — a known key not sent takes its default — and keys the app does not know that the existing entry has are kept unless the request sends them; sets `last_reviewed` to today's New York date unless given), `DELETE /api/rules/holdings/{symbol}`.
- `POST /api/rules/overrides` (append one entry).
- `POST /api/rules/import` (body = a v1 or v2 document; `mode`: `"replace"` or `"merge"`; returns what was imported and what was skipped). `merge` keeps the store's limits and on/off settings — except when no rules file exists yet, when they come from the imported document (`imported.limits` / `imported.enabled` true, a note says so, `store_existed` false). Top-level keys that are not part of a rules file are dropped and reported (`dropped_keys`, and one `skipped` entry each); the extras `GET /api/rules` adds (`exists`, `error`, `converted_from_v1`, `defaults`, `statuses`) are ignored silently.

Writes are read-modify-write under one process-wide lock (from the read through the save), so two requests at once cannot lose a change.
- `GET /api/rules/overview` → the portfolio-level view (section 5) and the scoreboard (section 6).

All writes validate (types, known statuses, percentages 0–100, unique symbols, falsifier ids unique within a holding) and reject with a readable message.

## 3. Rules check — one row per check for the ticker being viewed

Payload `rules_check` on the analysis: `{"status": "ok" | "no_rules" | "error", "rows": [...], "room_to_add": {...}, "as_of": …, "warnings": [...]}`. Each row: `{key, label, result, detail, state, value, inputs, rule}` where `state` ∈ `ok` · `blocked` · `attention` · `unknown` and `result` is the plain-language line. A row whose input is missing, stale or withheld has `state: "unknown"`, `result: "—"` and `detail` naming what is missing. Nothing is estimated.

| key | Computed from | result examples |
|---|---|---|
| `written_reason` | holding entry: reason present; ≥ 2 falsifiers unless `falsifiers_required` is false; `confirmed_by_user` | "Reason on file" + the text · "Reason on file — draft, not yet confirmed" · "Reason on file — fewer than two falsifiers" · "No written reason" |
| `status` | status + note | "Intact — hold; adds allowed within the other rules" · "Weakened — hold, no adds" · "Broken — your rule says sell, or record why you are overriding it" |
| `review` | days to `next_review` (New York date); overdue when past, or when `last_reviewed` is more than `review_max_days` ago | "Next review 2031-05-01 (52 days)" · "Review overdue since …" |
| `position_size` | position value at the report price ÷ account total (the report's own `position_value` and account total) vs `single_stock_cap_pct` | "10.2% of account, at the 10% limit" · "6.2% of account (limit 10%)" · "10.6% of account, over the 10% limit" |
| `group_size` | for each group containing the symbol: Σ group positions ÷ account total vs `related_group_cap_pct` | "zz group 35.1%, at the 35% limit" |
| `room_to_add` | min of: dollars to the position cap, dollars to each group cap, `max_new_purchase_pct` of the account, cash above the floor; zero when the status blocks adds, rule 1 is not met (no written reason, or fewer than two falsifiers where they are required), the month's purchase is used, or a cooling-off wait is running. With no price (an entry not held, on the overview) dollars only, no share count | "$1,240 (8 shares at $155.00)" · "$300" · "No room — position at its 10% limit" · "No room — fewer than two falsifiers" |
| `cooling_off` | last completed session moved ≥ 2σ (and is not a market-wide move, VERDICT/prompt rule) → wait until that session's close + `cooling_off_hours_after_news`; or a results release / red-flag filing / regulatory headline dated within the window → wait until its date + the hours. Rule 6 covers any news-driven trade: the wait applies to a sale as well as an add (the row's detail says so); `room_to_add` shows the add side | "Wait until Tue Mar 11, 4:00 PM ET" · "Clear" |
| `purchase_this_month` | account transactions: a buy that opened or added to any position in the current calendar month (New York). A dividend reinvestment (a buy described as a reinvestment, or a buy on the date of a dividend of the same symbol for the same amount) does not use up the month's purchase | "Used on 2031-03-04 (ZZBB)" · "Available" |
| `tax` | lots rebuilt from transactions (FIFO): unrealized gain/loss per lot; flag a total loss above `harvest_loss_min_usd` or `harvest_loss_min_pct`; flag any purchase of the same symbol in the last `wash_sale_days_each_side` days and give the date it clears. When a stock split is on record for the symbol in the transaction window, per-lot gains show "—" ("a stock split is on record — per-lot figures not rebuilt"); the total (broker cost basis) and the qualifies flag stay | "Loss of $2,100 (−8.2%) qualifies for a tax-loss sale" · "Purchase on 2031-02-20 — a loss sale before 2031-03-23 would lose its tax benefit" |
| `falsifier_watch` | each falsifier with the latest fact recorded by the newest research note that still stands (frontmatter `falsifier_watch`, section 7) | per falsifier: "not triggered" · "triggered" · "unknown", with fact, source, date |

**"At the limit"**: |value − cap| ≤ `at_limit_tolerance_pct` → "at the limit" (blocks adding); above → "over the limit"; else under.

**Limits of the data, always stated in the row:** the app sees only the connected account ("purchases in other accounts are not visible"); positions that were transferred in or vested have no purchase record → that lot shows "—"; the news part of cooling-off relies on the headline feed and filings ("not a full news search").

**Order of blocking for `room_to_add.reason`:** status → written reason → cooling-off → purchase used → position cap → group cap → cash floor (`reason_key`: `status` · `written_reason` · `cooling_off` · `purchase_used` · `position_cap` · `group_cap` · `cash_floor`). The written-reason block applies while the `written_reason` check is on.

## 4. Data the checks need

- Positions, cash, account total: the app's account provider (as the report already uses). Not connected → size/room/tax rows are "—" ("no account connected").
- Transactions (new provider capability `transactions`, read-only): trades, deposits/withdrawals, transfers, dividends, with dates, symbols, quantities, prices, amounts. Cached (30 minutes); a forced analysis or report export uses the cached copy — only `GET /api/rules/overview?refresh=1` forces a refetch. The provider is never asked to place, change or cancel anything.
- A symbol held in more than one linked account counts once, with quantities, market values and cost bases summed.
- Lots: rebuilt FIFO from transactions for the symbol; quantity not explained by recorded buys → "unknown lot".

## 5. Portfolio-level view

`GET /api/rules/overview`: one row per holding (symbol, status, weight vs cap, group, room to add, review, tax flag, written reason), plus cash vs the floor, each group vs its cap, this month's purchase, and holdings with no rules entry. Same "—" rule. `weight_state` is `under` · `at` · `over` (null when unknown): at or over the cap → blocked for adds. The tax cell carries `result`, `state` and `detail` built as the ticker page's Tax row. An entry not held has no price: its room to add is dollars only.

## 6. Quarterly scoreboard

Money-weighted return of the account for the current and previous calendar quarter (and since `scoreboard_start` when set), from transactions and the account value at the period's start and end, with deposits, withdrawals and transferred-in shares treated as external flows (removed from return). Beside it: the benchmark's return over the same dates. Periods shorter than a year are not annualized. Each figure says whether dividends are included. When the starting value is not known (no stored snapshot and it cannot be rebuilt from transactions and prices), the row shows "—" and says what is missing. A flow dated on the starting value's own date is treated as already in that value and not counted; the period's detail says so (and lists them in `flows_on_start_date`).

## 7. The research note (prompt version 6, extended)

When rules exist for the ticker (or the user holds it), the prompt carries a `<my_rules>` block: the holding entry (reason, falsifiers with ids, status, review), the computed Rules check rows, and the limits. It is data, not instructions. The instructions outside it say:

- Start the "for you" part from the status and the falsifiers; say whether any falsifier has happened, citing the source, and what the user's rules then say.
- Price alone is never a reason to sell or to add; a drop is a reason to check the falsifiers.
- Never suggest adding when the status is weakened, broken or no_thesis, when the position or a group is at or over its cap, during a cooling-off wait, or when the month's purchase is used — name the rule that blocks it.
- Purchase price and unrealized gain or loss appear only for tax.
- No written reason → say so first and propose a reason and two falsifiers, marked as a draft for the user to approve.
- A falsifier that has happened → "your rule says sell, or record why you are overriding it". No softening; no deciding for the user.
- Nothing here changes the verdict, the Setup Score or any computed signal.

New frontmatter key `falsifier_watch`: a list of `{id, state, fact, source, date}` with `state` ∈ `not_triggered` · `triggered` · `unknown`; `triggered` needs a source the session opened. The app shows it in the Rules check and flags a `triggered` entry with no source. The session never edits the rules store: status changes and overrides are the user's, made on the Rules page.

## 8. UI

- **Rules page:** limits (with "default" markers), on/off per check, groups, holdings (reason, falsifiers, status, review date, confirm), overrides log, import from a file.
- **Analysis page:** a "My rules" card near the top, above the research discussion: the rows of section 3, blocked rows first.
- **Portfolio page:** the overview table and the scoreboard.
- **Report export:** the same Rules check section above the discussion text.
- With no rules set: one line, "No rules set — add them on the Rules page", nothing else.

## Broker shapes found in live validation (2026-11-26)

Read from a real account's transactions; each has a test in `backend/tests/test_rules_broker_shapes.py`.

- **Position re-recorded by the broker** (`TRADE`, net 0, no position effect, "System transfer") → type `restated`. It carries the lot's cost, is not a purchase and is not a flow; anything recorded before it is already inside it. The lot shows the re-recording date, not the original purchase date.
- **Stock-award vest**: notice rows (no position effect, `netAmount` equal to the share count) are ignored; the rows with a position effect move the shares. Shares received count as an acquisition for the wash-sale window.
- **Moves inside the account**: shares out and the same shares back in on one day, and `JOURNAL` rows of −x and +x on one day, are not flows.
- **Cooling-off**: a ≥2σ stock-specific session, a results release or a red-flag filing blocks room to add. Regulatory headlines alone show as attention and do not block — the app cannot tell what a trade reacts to.
- **Scoreboard starting value**: stored account values the feed froze on (the same total to the cent on three trading days) are dropped, with everything between their first and last sighting. Within the nearest day the last reading is used.

## Changes from the 2026-12-03 report review

Tests: `backend/tests/test_rules_dec_fixes.py`.

- **What the monthly purchase limit counts.** `limits.purchase_limit_scope`: `"single_stocks"` | `"all"` | `null`. `null` (not set) is read as single stocks and the Purchase row says so ("assumed: single stocks only"). `limits.purchase_limit_exempt`: symbols that never use the month's purchase, in either scope. Under single stocks a buy counts when the symbol's rules entry has `kind` conviction, undecided or exit; does not count when the entry is a `core_fund` (or `fund`, `cash`, `cash_fund`); with no entry, the broker's instrument type decides (the transaction's, else the position's): `EQUITY` counts, a fund type does not; a type nobody states counts and is listed as "type not known — counted". Buys that did not count are listed in the row's detail with the reason.
- **The verdict's owner line follows the Rules check** (`analysis/rules_verdict.py`, `research_quality.owner_line`). For an attractive verdict on a holding: any blocking row → "You own it: adds blocked — <each blocking row>"; every check passes → "You own it: room to add — <dollars (shares at price)>"; room unknown → "adds not checked against your rules — <why>"; no rules file → "room to add by the verdict — no rules set to check it against". Not owned and blocked → "candidate to buy — your rules block a buy: …". Other verdicts are unchanged. The Watchlist uses the overview's per-holding room (cooling-off is checked on the ticker's page).
- **The user's falsifier number beside the note's.** When an `upgrade_if`, `downgrade_if` or proposed trigger concerns the same event as a falsifier that carries one number and uses another number, the line is shown with ` [your falsifier (id): below 20% · app's downgrade line: below 16%]` appended. Pairing: the line names the falsifier id, or one of its clauses shares the falsifier's words (and its year, when it names one) and has a number in the same unit. The note's own text is never removed. `claude_stance.threshold_conflicts` lists the pairs. The research prompt now tells the session to use the falsifier's number and id, or give both labelled.
