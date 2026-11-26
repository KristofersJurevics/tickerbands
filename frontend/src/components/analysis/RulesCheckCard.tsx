// The "My rules" card (docs/RULES_SPEC.md §3, §8): the user's own rules
// applied to the ticker being viewed — blocked rows first, then attention,
// unknown, ok. Room to add is the headline. The app is a referee: every row
// names the rule and the number; nothing here is a buy or sell signal, and
// nothing here feeds the verdict or the Setup Score.
import { AlertTriangle, Check, ChevronRight, Pencil, X } from 'lucide-react'
import { useState } from 'react'
import { fmtDate } from '@/lib/format'
import { STATE_ORDER, asState, roomText } from '@/lib/rules'
import { cn } from '@/lib/utils'
import { Card, CardTitle, FinePrint, Notes } from '@/components/ui'
import { useRules } from '@/hooks'
import type { FalsifierWatchInputs, FalsifierWatchItem, RowState, RulesCheck, RulesCheckRow } from '@/types'

const STATE_WORD: Record<RowState, string> = {
  blocked: 'Blocked', attention: 'Needs attention', unknown: 'Unknown', ok: 'OK',
}

function Marker({ state }: { state: RowState }) {
  const cls = 'h-3.5 w-3.5 shrink-0'
  return (
    <span className="mt-0.5 inline-flex w-4 shrink-0 justify-center" title={STATE_WORD[state]}>
      {state === 'blocked' && <X className={cn(cls, 'text-down')} aria-hidden />}
      {state === 'attention' && <AlertTriangle className={cn(cls, 'text-warn')} aria-hidden />}
      {state === 'unknown' && <span aria-hidden className="text-[13px] leading-4 text-faint">—</span>}
      {state === 'ok' && <Check className={cn(cls, 'text-faint')} aria-hidden />}
      <span className="sr-only">{STATE_WORD[state]}:</span>
    </span>
  )
}

const LONG_DETAIL = 140

function Detail({ text }: { text: string }) {
  const [open, setOpen] = useState(false)
  if (text.length <= LONG_DETAIL) return <p className="mt-0.5 text-xs leading-snug text-faint">{text}</p>
  return (
    <div className="mt-0.5 text-xs leading-snug text-faint">
      <p className={cn(!open && 'line-clamp-2')}>{text}</p>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
        className="mt-0.5 flex items-center gap-0.5 text-faint hover:text-muted">
        <ChevronRight className={cn('h-3 w-3 transition-transform', open && 'rotate-90')} />
        {open ? 'Less' : 'More'}
      </button>
    </div>
  )
}

const WATCH_WORD: Record<string, string> = { not_triggered: 'not triggered', triggered: 'triggered', unknown: 'unknown' }

const watchInputs = (row: RulesCheckRow): FalsifierWatchInputs | null =>
  row.inputs && typeof row.inputs === 'object' && !Array.isArray(row.inputs) ? row.inputs as FalsifierWatchInputs : null

/** The falsifier list lives in `row.inputs.items`; `row.items` for older payloads. */
function watchItems(row: RulesCheckRow): FalsifierWatchItem[] {
  const v = watchInputs(row)?.items ?? row.items
  return Array.isArray(v) ? v.filter((x): x is FalsifierWatchItem => !!x && typeof x === 'object') : []
}

const strs = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string' && !!x) : [])

function FalsifierWatch({ items, texts, unknownIds }: {
  items: FalsifierWatchItem[]; texts: Record<string, string>; unknownIds: string[]
}) {
  return (
    <>
    <ul className="mt-1.5 space-y-1.5">
      {items.map((f, i) => {
        const triggered = f.state === 'triggered'
        const text = f.text ?? (f.id ? texts[f.id] : undefined) ?? f.id ?? `Falsifier ${i + 1}`
        return (
          <li key={f.id ?? i} className={cn('rounded-md border px-2 py-1.5 text-xs',
            triggered ? 'border-down/30 bg-down/[0.06]' : 'border-border/60')}>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3">
              <span className="min-w-0 text-text">{text}</span>
              <span className={cn('shrink-0 font-medium',
                triggered ? 'text-down' : f.state === 'not_triggered' ? 'text-muted' : 'text-faint')}>
                {WATCH_WORD[f.state ?? ''] ?? f.state ?? 'unknown'}
              </span>
            </div>
            {(f.fact || f.source || f.date) && (
              <p className="mt-0.5 text-faint">
                {f.fact}{f.fact && (f.source || f.date) ? ' — ' : ''}
                {f.source && (/^https?:\/\//.test(f.source)
                  ? <a href={f.source} target="_blank" rel="noreferrer" className="text-accent hover:underline">source</a>
                  : f.source)}
                {f.source && f.date ? ', ' : ''}{f.date && fmtDate(f.date)}
              </p>
            )}
            {f.check_by && <p className="mt-0.5 text-faint">Check by {fmtDate(f.check_by)}</p>}
            {strs(f.flags).map((fl) => <p key={fl} className="mt-0.5 text-warn">{fl}</p>)}
            {triggered && !f.source && !strs(f.flags).some((fl) => /without a source/.test(fl)) && (
              <p className="mt-0.5 text-warn">Marked triggered with no source — check it yourself.</p>
            )}
            {f.id && <span className="mt-0.5 block font-mono text-[10px] text-faint">{f.id}</span>}
          </li>
        )
      })}
    </ul>
    {unknownIds.length > 0 && (
      <p className="mt-1.5 text-xs text-warn">
        The research note lists falsifier id{unknownIds.length === 1 ? '' : 's'} not in your rules: {unknownIds.join(', ')}
      </p>
    )}
    </>
  )
}

function RuleRow({ row, texts }: { row: RulesCheckRow; texts: Record<string, string> }) {
  const state = asState(row.state)
  const isWatch = row.key === 'falsifier_watch'
  const items = isWatch ? watchItems(row) : []
  const unknownIds = isWatch ? strs(watchInputs(row)?.unknown_ids) : []
  // row warnings not already shown beside a falsifier
  const shown = new Set(items.flatMap((f) => strs(f.flags)))
  const warnings = strs(row.warnings).filter((w) => !shown.has(w) && !(unknownIds.length && /not in your rules/.test(w)))
  const result = row.result?.trim() || '—'
  return (
    <li className={cn('flex gap-2 rounded-md px-2 py-1.5',
      state === 'blocked' && 'bg-down/[0.07]', state === 'attention' && 'bg-warn/[0.07]')}>
      <Marker state={state} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-x-3 text-[13px] leading-5">
          <span className="w-40 shrink-0 text-muted max-sm:w-auto">{row.label ?? row.key ?? 'Rule'}</span>
          <span className={cn('min-w-0 flex-1', state === 'unknown' ? 'text-faint' : 'text-text',
            state === 'blocked' && 'font-medium text-down')}>{result}</span>
        </div>
        {(row.detail || items.length > 0 || unknownIds.length > 0 || warnings.length > 0) && (
          <div className="sm:pl-43">
            {row.detail && <Detail text={row.detail} />}
            {(items.length > 0 || unknownIds.length > 0) && <FalsifierWatch items={items} texts={texts} unknownIds={unknownIds} />}
            {warnings.map((w) => <p key={w} className="mt-0.5 text-xs text-warn">{w}</p>)}
          </div>
        )}
      </div>
    </li>
  )
}

export function RulesCheckCard({ rc, symbol, onEditRules, onOpenRules }: {
  rc: RulesCheck | null | undefined
  symbol: string
  onEditRules?: (symbol: string) => void
  onOpenRules?: () => void
}) {
  const { data: rules } = useRules()
  if (!rc) return null // older backend: no rules check at all

  const editLink = onEditRules && (
    <button type="button" onClick={() => onEditRules(symbol)}
      className="flex items-center gap-1 text-xs text-accent hover:underline">
      <Pencil className="h-3 w-3" /> Edit rules for {symbol}
    </button>
  )

  if (rc.status === 'no_rules') {
    return (
      <Card className="py-3">
        <p className="text-[13px] text-muted">
          No rules set —{' '}
          <button type="button" onClick={onOpenRules} className="text-accent hover:underline">add them on the Rules page</button>
        </p>
      </Card>
    )
  }
  if (rc.status === 'error') {
    return (
      <Card>
        <CardTitle right={editLink}>My rules</CardTitle>
        <p className="text-[13px] text-down">{rc.error ?? rc.message ?? rc.warnings?.[0] ?? 'The rules check could not run.'}</p>
      </Card>
    )
  }

  const texts: Record<string, string> = {}
  for (const h of rules?.holdings ?? []) {
    for (const f of Array.isArray(h.falsifiers) ? h.falsifiers : []) {
      if (f && typeof f === 'object' && f.id) texts[f.id] = f.text
    }
  }
  const all = (rc.rows ?? []).filter((r) => r && typeof r === 'object')
  const roomRow = all.find((r) => r.key === 'room_to_add')
  const rows = all.filter((r) => r !== roomRow)
    .map((r, i) => ({ r, i }))
    .sort((a, b) => (STATE_ORDER[asState(a.r.state)] - STATE_ORDER[asState(b.r.state)]) || a.i - b.i)
    .map(({ r }) => r)
  const room = rc.room_to_add ? roomText(rc.room_to_add) : null
  const roomState = roomRow ? asState(roomRow.state) : room?.none ? 'blocked' : 'ok'
  const roomUnknown = !room || room.text === '—'
  // what is missing when the amount is "—": the row's detail, else room_to_add.missing
  const roomWhy = roomUnknown ? (roomRow?.detail || room?.missing || null) : null
  const roomSub = !roomUnknown ? [room?.binding ? `Limited by the ${room.binding}` : null].filter(Boolean).join('') : ''

  return (
    <Card>
      <CardTitle right={editLink}>My rules</CardTitle>
      {(rc.room_to_add || roomRow) && (
        <div className={cn('mb-3 rounded-lg border px-3 py-2',
          roomUnknown ? 'border-border' : room?.none ? 'border-down/30 bg-down/[0.05]' : 'border-accent/30 bg-accent/[0.05]')}>
          <div className="text-[11px] uppercase tracking-wide text-faint">Room to add</div>
          <div className={cn('tnum text-lg font-semibold',
            roomUnknown ? 'text-faint' : room?.none || roomState === 'blocked' ? 'text-down' : 'text-text')}>
            {roomUnknown ? (roomRow?.result?.trim() || '—') : room!.text}
          </div>
          {roomSub && <p className="text-xs text-muted">{roomSub}</p>}
          {roomUnknown
            ? roomWhy && <Detail text={roomWhy} />
            : roomRow?.detail ? <Detail text={roomRow.detail} />
              : room?.notes.length ? <Detail text={room.notes.join('; ')} /> : null}
        </div>
      )}
      {rows.length ? (
        <ul className="space-y-0.5">
          {rows.map((r, i) => <RuleRow key={r.key ?? i} row={r} texts={texts} />)}
        </ul>
      ) : (
        <p className="text-[13px] text-faint">No checks are switched on.</p>
      )}
      <Notes notes={rc.warnings ?? []} />
      {rc.as_of && <FinePrint>As of {fmtDate(rc.as_of)}. Your rules, applied as written — not advice, and not part of the verdict.</FinePrint>}
    </Card>
  )
}
