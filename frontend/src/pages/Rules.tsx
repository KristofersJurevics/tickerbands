// The Rules page (docs/RULES_SPEC.md §1, §2, §8): the user's own investing
// rules — limits, on/off per check, groups, one entry per holding, the
// overrides log, import and export. The app is a referee, not an adviser:
// these rules drive only the "for you" part, never the verdict or the score.
// Every write goes through the API (which validates); save errors are shown
// next to the thing that failed.
import { Download, FileUp, ListChecks, Plus, RotateCcw, Save, Trash2, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { fmtDate } from '@/lib/format'
import {
  CHECK_KEYS, CHECK_META, DEFAULT_LIMITS, KIND_SUGGESTIONS, LIMIT_META, STATUSES,
  looksLikePriceFalsifier, newHolding, normHolding, normRules,
  statusMeta, statusTone, todayIso,
} from '@/lib/rules'
import { cn } from '@/lib/utils'
import { Badge, Button, Card, CardTitle, FinePrint, SkeletonCard, Switch } from '@/components/ui'
import { useRules, useRulesMutations, useRulesOverview } from '@/hooks'
import type { OverrideEntry, RuleHolding, RuleLimits, RulesDoc, RulesEnabled } from '@/types'

const INPUT = 'rounded-lg border border-border bg-bg px-2.5 py-1.5 text-sm outline-none focus:border-accent/60 disabled:opacity-60'
const errText = (e: unknown) => (e instanceof Error ? e.message : e ? String(e) : '')

function FieldError({ children, id }: { children?: ReactNode; id?: string }) {
  if (!children) return null
  return <p id={id} role="alert" className="mt-1 text-xs text-down">{children}</p>
}

function SoftNote({ children }: { children: ReactNode }) {
  return <p className="mt-1 text-xs text-warn">{children}</p>
}

// ─── limits ─────────────────────────────────────────────────────────────────

type LimitDraft = Record<keyof RuleLimits, string | boolean>

const toDraft = (l: RuleLimits): LimitDraft => Object.fromEntries(
  LIMIT_META.map((m) => [m.key, m.kind === 'bool' ? !!l[m.key]
    : m.kind === 'tickers' ? (Array.isArray(l[m.key]) ? (l[m.key] as string[]).join(' ') : '')
      : l[m.key] == null ? '' : String(l[m.key])]),
) as LimitDraft

function parseLimits(d: LimitDraft): { limits?: RuleLimits; errors: Partial<Record<keyof RuleLimits, string>> } {
  const errors: Partial<Record<keyof RuleLimits, string>> = {}
  const out: Record<string, unknown> = {}
  for (const m of LIMIT_META) {
    const v = d[m.key]
    if (m.kind === 'bool') { out[m.key] = !!v; continue }
    const s = String(v).trim()
    if (m.kind === 'ticker') {
      if (!/^[A-Za-z.\-]{1,10}$/.test(s)) errors[m.key] = 'Enter a ticker, e.g. SPY'
      out[m.key] = s.toUpperCase(); continue
    }
    if (m.kind === 'choice') {
      if (!(m.options ?? []).some(([val]) => val === s)) errors[m.key] = 'Pick one of the options'
      out[m.key] = s || null; continue
    }
    if (m.kind === 'tickers') {
      const syms = s.split(/[\s,;]+/).filter(Boolean).map((x) => x.replace(/^\$/, '').toUpperCase())
      if (syms.some((x) => !/^[A-Z.\-]{1,10}$/.test(x))) errors[m.key] = 'Tickers only, e.g. SGOV BIL'
      out[m.key] = [...new Set(syms)]; continue
    }
    if (m.kind === 'date') {
      if (s && !/^\d{4}-\d{2}-\d{2}$/.test(s)) errors[m.key] = 'Use a date (YYYY-MM-DD) or leave empty'
      out[m.key] = s || null; continue
    }
    const n = Number(s)
    if (s === '' || !Number.isFinite(n)) { errors[m.key] = 'Enter a number'; continue }
    if (n < 0) errors[m.key] = 'Cannot be negative'
    if (m.kind === 'pct' && n > 100) errors[m.key] = 'A percentage between 0 and 100'
    if (m.kind === 'int' && !Number.isInteger(n)) errors[m.key] = 'A whole number'
    out[m.key] = n
  }
  return Object.keys(errors).length ? { errors } : { limits: out as unknown as RuleLimits, errors }
}

function LimitsCard({ doc }: { doc: RulesDoc }) {
  const { limits: save } = useRulesMutations()
  const serverKey = JSON.stringify(doc.limits)
  const [draft, setDraft] = useState<LimitDraft>(() => toDraft(doc.limits))
  const [errors, setErrors] = useState<Partial<Record<keyof RuleLimits, string>>>({})
  // the server copy changed (a save, an import) → start from it again
  useEffect(() => { setDraft(toDraft(doc.limits)); setErrors({}) }, [serverKey]) // eslint-disable-line react-hooks/exhaustive-deps

  const dirty = JSON.stringify(draft) !== JSON.stringify(toDraft(doc.limits))
  const apiErr = errText(save.error)
  const onSave = () => {
    const { limits, errors: errs } = parseLimits(draft)
    setErrors(errs)
    if (limits) save.mutate(limits)
  }
  const defaults = toDraft(DEFAULT_LIMITS)

  return (
    <Card className="@container">
      <CardTitle right={
        <div className="flex items-center gap-2">
          {dirty && <Button variant="ghost" onClick={() => { setDraft(toDraft(doc.limits)); setErrors({}); save.reset() }}>Undo changes</Button>}
          <Button variant="accent" disabled={!dirty || save.isPending} onClick={onSave}>
            <Save className="h-4 w-4" /> {save.isPending ? 'Saving…' : 'Save limits'}
          </Button>
        </div>
      }>Limits</CardTitle>
      <div className="grid grid-cols-1 gap-x-6 gap-y-3 @xl:grid-cols-2">
        {LIMIT_META.map((m) => {
          const id = `limit-${m.key}`
          const v = draft[m.key]
          const isDefault = String(v) === String(defaults[m.key])
          const fieldErr = errors[m.key] ?? apiErr.split('; ').filter((x) => x.includes(m.key)).join('; ')
          return (
            <div key={m.key} className="min-w-0">
              <div className="flex items-center justify-between gap-2">
                <label htmlFor={id} className="text-[13px] font-medium">{m.label}</label>
                <span className="flex items-center gap-2 text-[11px]">
                  {isDefault
                    ? <span className="text-faint">default</span>
                    : (
                      <button type="button" className="text-accent hover:underline"
                        onClick={() => setDraft({ ...draft, [m.key]: defaults[m.key] })}
                        aria-label={`Reset ${m.label} to the default`}>
                        reset to default ({m.kind === 'bool' ? (defaults[m.key] ? 'on' : 'off')
                          : m.kind === 'choice' ? 'not set' : String(defaults[m.key]) || 'empty'})
                      </button>
                    )}
                </span>
              </div>
              <div className="mt-1 flex items-center gap-2">
                {m.kind === 'bool' ? (
                  <Switch id={id} label={m.label} checked={!!v}
                    onChange={(b) => setDraft({ ...draft, [m.key]: b })} />
                ) : m.kind === 'choice' ? (
                  <select id={id} value={String(v)} aria-describedby={`${id}-help`}
                    onChange={(e) => setDraft({ ...draft, [m.key]: e.target.value })}
                    className={cn(INPUT, 'w-full max-w-xs')}>
                    {(m.options ?? []).map(([val, label]) => <option key={val} value={val}>{label}</option>)}
                  </select>
                ) : m.kind === 'tickers' ? (
                  <input id={id} type="text" value={String(v)} placeholder="SGOV BIL"
                    aria-invalid={!!fieldErr} aria-describedby={`${id}-help`}
                    onChange={(e) => setDraft({ ...draft, [m.key]: e.target.value })}
                    className={cn(INPUT, 'w-full max-w-xs uppercase', fieldErr && 'border-down/60')} />
                ) : (
                  <input id={id}
                    type={m.kind === 'date' ? 'date' : m.kind === 'ticker' ? 'text' : 'number'}
                    step={m.step ?? (m.kind === 'int' ? 1 : 'any')} min={m.kind === 'date' || m.kind === 'ticker' ? undefined : 0}
                    value={String(v)} aria-invalid={!!fieldErr} aria-describedby={`${id}-help`}
                    onChange={(e) => setDraft({ ...draft, [m.key]: e.target.value })}
                    className={cn(INPUT, 'w-32', m.kind === 'ticker' && 'uppercase', fieldErr && 'border-down/60')} />
                )}
                {m.unit && <span className="text-xs text-muted">{m.unit}</span>}
              </div>
              <p id={`${id}-help`} className="mt-0.5 text-xs text-faint">{m.help}</p>
              <FieldError>{fieldErr}</FieldError>
            </div>
          )
        })}
      </div>
      {apiErr && !LIMIT_META.some((m) => apiErr.includes(m.key)) && <FieldError>Not saved: {apiErr}</FieldError>}
    </Card>
  )
}

// ─── checks on/off ──────────────────────────────────────────────────────────

function ChecksCard({ doc }: { doc: RulesDoc }) {
  const { enabled: save } = useRulesMutations()
  const [local, setLocal] = useState<RulesEnabled>(doc.enabled)
  const serverKey = JSON.stringify(doc.enabled)
  useEffect(() => { setLocal(doc.enabled) }, [serverKey]) // eslint-disable-line react-hooks/exhaustive-deps
  const flip = (k: keyof RulesEnabled, v: boolean) => {
    const next = { ...local, [k]: v }
    setLocal(next)
    save.mutate(next, { onError: () => setLocal(doc.enabled) })
  }
  return (
    <Card>
      <CardTitle>Checks</CardTitle>
      <p className="mb-2 text-xs text-faint">A check that is off shows no row anywhere. Saved when you flip it.</p>
      <ul className="divide-y divide-border/50">
        {CHECK_KEYS.map((k) => (
          <li key={k} className="flex items-center justify-between gap-3 py-1.5">
            <span className="min-w-0">
              <span className="block text-[13px]">{CHECK_META[k].label}</span>
              <span className="block text-[11px] text-faint">{CHECK_META[k].help}</span>
            </span>
            <Switch label={`${CHECK_META[k].label} check`} checked={local[k] !== false}
              disabled={save.isPending} onChange={(v) => flip(k, v)} />
          </li>
        ))}
      </ul>
      <FieldError>{save.error ? `Not saved: ${errText(save.error)}` : ''}</FieldError>
    </Card>
  )
}

// ─── groups ─────────────────────────────────────────────────────────────────

type GroupDraft = { id: number; name: string; tickers: string[]; adding: string }
const toGroupDraft = (g: Record<string, string[]>): GroupDraft[] =>
  Object.entries(g).map(([name, tickers], i) => ({ id: i, name, tickers: [...tickers], adding: '' }))
const splitTickers = (s: string) =>
  s.split(/[\s,]+/).map((t) => t.trim().toUpperCase()).filter((t) => /^[A-Z.\-]{1,10}$/.test(t))

function GroupsCard({ doc }: { doc: RulesDoc }) {
  const { groups: save } = useRulesMutations()
  const serverKey = JSON.stringify(doc.groups)
  const [draft, setDraft] = useState<GroupDraft[]>(() => toGroupDraft(doc.groups))
  const [newName, setNewName] = useState('')
  const [localErr, setLocalErr] = useState('')
  const nextId = useRef(1000)
  useEffect(() => { setDraft(toGroupDraft(doc.groups)); setLocalErr('') }, [serverKey]) // eslint-disable-line react-hooks/exhaustive-deps

  const asObject = (d: GroupDraft[]) => Object.fromEntries(d.map((g) => [g.name.trim(), g.tickers]))
  const dirty = JSON.stringify(asObject(draft)) !== JSON.stringify(doc.groups)
  const upd = (id: number, patch: Partial<GroupDraft>) =>
    setDraft(draft.map((g) => (g.id === id ? { ...g, ...patch } : g)))
  const addTickers = (g: GroupDraft) => {
    const add = splitTickers(g.adding).filter((t) => !g.tickers.includes(t))
    upd(g.id, { tickers: [...g.tickers, ...add], adding: '' })
  }
  const addGroup = () => {
    const name = newName.trim()
    if (!name) return
    if (draft.some((g) => g.name.trim().toLowerCase() === name.toLowerCase())) {
      setLocalErr(`A group called “${name}” already exists`); return
    }
    setDraft([...draft, { id: nextId.current++, name, tickers: [], adding: '' }])
    setNewName(''); setLocalErr('')
  }
  const onSave = () => {
    const names = draft.map((g) => g.name.trim())
    if (names.some((n) => !n)) { setLocalErr('Every group needs a name'); return }
    if (new Set(names.map((n) => n.toLowerCase())).size !== names.length) { setLocalErr('Two groups have the same name'); return }
    setLocalErr('')
    save.mutate(asObject(draft))
  }

  return (
    <Card>
      <CardTitle right={
        <Button variant="accent" disabled={!dirty || save.isPending} onClick={onSave}>
          <Save className="h-4 w-4" /> {save.isPending ? 'Saving…' : 'Save groups'}
        </Button>
      }>Groups</CardTitle>
      <p className="mb-2 text-xs text-faint">
        Related holdings that move together; each group is checked against the related group cap.
      </p>
      {!draft.length && <p className="py-1 text-sm text-faint">No groups yet.</p>}
      <ul className="space-y-3">
        {draft.map((g) => (
          <li key={g.id} className="rounded-lg border border-border/70 p-2.5">
            <div className="flex items-center gap-2">
              <input value={g.name} aria-label="Group name"
                onChange={(e) => upd(g.id, { name: e.target.value })}
                className={cn(INPUT, 'min-w-0 flex-1 py-1 font-medium')} />
              <Button variant="ghost" ariaLabel={`Remove group ${g.name}`} title="Remove group"
                onClick={() => setDraft(draft.filter((x) => x.id !== g.id))}>
                <Trash2 className="h-4 w-4" />
              </Button>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              {g.tickers.map((t) => (
                <span key={t} className="inline-flex items-center gap-1 rounded-md border border-border bg-surface-2 py-0.5 pl-1.5 pr-0.5 text-xs font-medium">
                  {t}
                  <button type="button" aria-label={`Remove ${t} from ${g.name}`}
                    onClick={() => upd(g.id, { tickers: g.tickers.filter((x) => x !== t) })}
                    className="rounded p-0.5 text-faint hover:bg-surface-3 hover:text-text">
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
              <input value={g.adding} placeholder="Add ticker" aria-label={`Add tickers to ${g.name}`}
                onChange={(e) => upd(g.id, { adding: e.target.value })}
                onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addTickers(g) } }}
                onBlur={() => g.adding.trim() && addTickers(g)}
                className={cn(INPUT, 'w-28 py-0.5 text-xs uppercase')} />
            </div>
          </li>
        ))}
      </ul>
      <div className="mt-3 flex items-center gap-2">
        <input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="New group name"
          aria-label="New group name" onKeyDown={(e) => e.key === 'Enter' && addGroup()}
          className={cn(INPUT, 'min-w-0 flex-1')} />
        <Button onClick={addGroup} disabled={!newName.trim()}><Plus className="h-4 w-4" /> Add group</Button>
      </div>
      <FieldError>{localErr || (save.error ? `Not saved: ${errText(save.error)}` : '')}</FieldError>
    </Card>
  )
}

// ─── holdings ───────────────────────────────────────────────────────────────

function StatusPill({ status }: { status?: string | null }) {
  const m = statusMeta(status)
  return <Badge tone={statusTone(status)} title={m?.allows}>{m?.label ?? (status || '—')}</Badge>
}

function HoldingEditor({ initial, isNew, onClose }: {
  initial: RuleHolding; isNew: boolean; onClose: () => void
}) {
  const { holding: save, removeHolding } = useRulesMutations()
  const [d, setD] = useState<RuleHolding>(initial)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [localErr, setLocalErr] = useState('')
  // React keys for the falsifier rows: ids exist only after the server saves
  // them (it assigns ids and never reuses one), so rows are keyed locally.
  const nextKey = useRef(initial.falsifiers.length)
  const [fkeys, setFkeys] = useState<number[]>(() => initial.falsifiers.map((_, i) => i))
  const sym = d.symbol
  const dirty = isNew || JSON.stringify(d) !== JSON.stringify(initial)
  const set = (patch: Partial<RuleHolding>) => setD({ ...d, ...patch })
  const setF = (i: number, patch: Partial<RuleHolding['falsifiers'][number]>) =>
    set({ falsifiers: d.falsifiers.map((f, j) => (j === i ? { ...f, ...patch } : f)) })
  const addF = () => {
    setFkeys([...fkeys, nextKey.current++])
    set({ falsifiers: [...d.falsifiers, { text: '', check_by: null }] })
  }
  const removeF = (i: number) => {
    setFkeys(fkeys.filter((_, j) => j !== i))
    set({ falsifiers: d.falsifiers.filter((_, j) => j !== i) })
  }
  const onSave = () => {
    if (d.falsifiers.some((f) => !f.text.trim())) { setLocalErr('A falsifier is empty — write it or remove it'); return }
    setLocalErr('')
    // The full entry as loaded (keys this page does not show included) with the
    // edits on top. last_reviewed left out: the server stamps today's date on a
    // save (spec §2). Ids exactly as loaded; a new falsifier goes without one.
    const { last_reviewed: _lr, ...rest } = d // eslint-disable-line @typescript-eslint/no-unused-vars
    const falsifiers = d.falsifiers.map((f) => {
      const { id, ...g } = f
      const out = { ...g, text: f.text.trim(), check_by: f.check_by || null }
      return id ? { id, ...out } : out
    })
    save.mutate({ ...rest, falsifiers }, { onSuccess: () => { if (isNew) onClose() } })
  }
  const st = statusMeta(d.status)
  const fewFalsifiers = d.falsifiers_required && d.falsifiers.filter((f) => f.text.trim()).length < 2
  const p = `h-${sym}`

  return (
    <div className="mt-4 rounded-xl border border-accent/30 bg-surface-2/40 p-4" aria-label={`Rules entry for ${sym}`} role="region">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-sm font-semibold">
          {isNew ? 'New entry — ' : ''}{sym}
          {d.last_reviewed && <span className="ml-2 text-xs font-normal text-faint">last reviewed {fmtDate(d.last_reviewed)}</span>}
        </h4>
        <Button variant="ghost" onClick={onClose} ariaLabel="Close the editor"><X className="h-4 w-4" /></Button>
      </div>

      <div className="grid grid-cols-1 gap-4 @3xl:grid-cols-2">
        <div className="min-w-0 space-y-3">
          <div>
            <label htmlFor={`${p}-kind`} className="text-[13px] font-medium">Kind</label>
            <input id={`${p}-kind`} list="rules-kinds" value={d.kind} placeholder="e.g. conviction"
              onChange={(e) => set({ kind: e.target.value })} className={cn(INPUT, 'mt-1 block w-full')} />
            <datalist id="rules-kinds">{KIND_SUGGESTIONS.map((k) => <option key={k} value={k} />)}</datalist>
          </div>
          <div>
            <label htmlFor={`${p}-reason`} className="text-[13px] font-medium">Reason — why you own it</label>
            <textarea id={`${p}-reason`} rows={4} value={d.reason}
              onChange={(e) => set({ reason: e.target.value })}
              placeholder="What has to stay true about the business for you to keep owning it"
              className={cn(INPUT, 'mt-1 block w-full resize-y')} />
          </div>
          <div className="grid grid-cols-1 gap-3 @lg:grid-cols-2">
            <div>
              <label htmlFor={`${p}-status`} className="text-[13px] font-medium">Status</label>
              <select id={`${p}-status`} value={d.status} onChange={(e) => set({ status: e.target.value })}
                className={cn(INPUT, 'mt-1 block w-full')}>
                {STATUSES.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
                {!st && <option value={d.status}>{d.status}</option>}
              </select>
              <p className="mt-0.5 text-xs text-faint">{st?.allows ?? 'Unknown status — pick one of the five.'}</p>
            </div>
            <div>
              <label htmlFor={`${p}-review`} className="text-[13px] font-medium">Next review</label>
              <input id={`${p}-review`} type="date" value={d.next_review ?? ''}
                onChange={(e) => set({ next_review: e.target.value || null })}
                className={cn(INPUT, 'mt-1 block w-full')} />
            </div>
          </div>
          <div>
            <label htmlFor={`${p}-note`} className="text-[13px] font-medium">Status note</label>
            <input id={`${p}-note`} value={d.status_note} onChange={(e) => set({ status_note: e.target.value })}
              placeholder="Optional: why the status is what it is" className={cn(INPUT, 'mt-1 block w-full')} />
          </div>
        </div>

        <div className="min-w-0">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[13px] font-medium" id={`${p}-flabel`}>Falsifiers</span>
            <span className="flex items-center gap-2 text-xs text-muted">
              <label htmlFor={`${p}-freq`}>Required (two or more)</label>
              <Switch id={`${p}-freq`} label="Falsifiers required" checked={d.falsifiers_required}
                onChange={(v) => set({ falsifiers_required: v })} />
            </span>
          </div>
          <p className="mt-0.5 text-xs text-faint">
            A falsifier is a fact about the business that would prove the reason wrong — not a share price.
          </p>
          <ul className="mt-2 space-y-2" aria-labelledby={`${p}-flabel`}>
            {d.falsifiers.map((f, i) => (
              <li key={fkeys[i] ?? `x${i}`} className="rounded-lg border border-border/70 p-2">
                <div className="flex items-start gap-2">
                  <textarea rows={2} value={f.text} aria-label={`Falsifier ${i + 1}`}
                    placeholder="e.g. Gross margin below 60% in the next report"
                    onChange={(e) => setF(i, { text: e.target.value })}
                    className={cn(INPUT, 'min-w-0 flex-1 resize-y py-1')} />
                  <Button variant="ghost" ariaLabel={`Remove falsifier ${i + 1}`} title="Remove"
                    onClick={() => removeF(i)}>
                    <Trash2 className="h-4 w-4" />
                  </Button>
                </div>
                <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-muted">
                  <label htmlFor={`${p}-f${i}-by`}>Check by</label>
                  <input id={`${p}-f${i}-by`} type="date" value={f.check_by ?? ''}
                    onChange={(e) => setF(i, { check_by: e.target.value || null })}
                    className={cn(INPUT, 'py-0.5 text-xs')} />
                  {f.id
                    ? <span className="ml-auto font-mono text-[11px] text-faint" title="Stable id, used by research notes">{f.id}</span>
                    : <span className="ml-auto text-[11px] text-faint" title="The server assigns a stable id when you save">new — id on save</span>}
                </div>
                {looksLikePriceFalsifier(f.text) && (
                  <SoftNote>This reads like a share price. Price is an outcome; a falsifier should be a fact about the business.</SoftNote>
                )}
              </li>
            ))}
          </ul>
          <Button className="mt-2" onClick={addF}><Plus className="h-4 w-4" /> Add falsifier</Button>
          {fewFalsifiers && <SoftNote>Fewer than two falsifiers — the Rules check will say so.</SoftNote>}
        </div>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-border pt-3">
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={d.confirmed_by_user}
            onChange={(e) => set({ confirmed_by_user: e.target.checked })}
            className="h-4 w-4 accent-[var(--color-accent)]" />
          I confirm this entry
        </label>
        {!d.confirmed_by_user && <span className="text-xs text-faint">Unconfirmed entries show as a draft.</span>}
        <span className="ml-auto flex flex-wrap items-center gap-2">
          {!isNew && (confirmDelete ? (
            <>
              <span className="text-xs text-down">Delete the entry for {sym}?</span>
              <Button variant="danger" disabled={removeHolding.isPending}
                onClick={() => removeHolding.mutate(sym, { onSuccess: onClose })}>Yes, delete</Button>
              <Button variant="ghost" onClick={() => setConfirmDelete(false)}>Keep</Button>
            </>
          ) : (
            <Button variant="ghost" onClick={() => setConfirmDelete(true)}><Trash2 className="h-4 w-4" /> Delete</Button>
          ))}
          {!isNew && dirty && <Button variant="ghost" onClick={() => { setD(initial); setLocalErr(''); save.reset() }}>Undo changes</Button>}
          <Button variant="accent" disabled={!dirty || save.isPending} onClick={onSave}>
            <Save className="h-4 w-4" /> {save.isPending ? 'Saving…' : isNew ? 'Save entry' : 'Save changes'}
          </Button>
        </span>
      </div>
      <FieldError>
        {localErr || (save.error ? `Not saved: ${errText(save.error)}` : '')
          || (removeHolding.error ? `Not deleted: ${errText(removeHolding.error)}` : '')}
      </FieldError>
    </div>
  )
}

function HoldingsCard({ doc, focusSymbol, missing, notHeld }: {
  doc: RulesDoc; focusSymbol?: string | null; missing: string[]; notHeld: string[]
}) {
  const [selected, setSelected] = useState<string | null>(null)
  const [draftNew, setDraftNew] = useState<RuleHolding | null>(null)
  const [adding, setAdding] = useState('')
  const [addErr, setAddErr] = useState('')
  const ref = useRef<HTMLDivElement>(null)
  const open = (s: string) => {
    const sym = s.trim().toUpperCase()
    if (!/^[A-Z.\-]{1,10}$/.test(sym)) { setAddErr('Enter a ticker'); return }
    setAddErr('')
    if (doc.holdings.some((h) => h.symbol === sym)) { setDraftNew(null); setSelected(sym) }
    else { setSelected(null); setDraftNew(newHolding(sym)) }
    setAdding('')
    requestAnimationFrame(() => ref.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
  }
  // "Edit rules for <symbol>" from the Analysis page lands here
  const handled = useRef<string | null>(null)
  useEffect(() => {
    if (focusSymbol && handled.current !== focusSymbol) { handled.current = focusSymbol; open(focusSymbol) }
  }, [focusSymbol]) // eslint-disable-line react-hooks/exhaustive-deps

  const current = selected ? doc.holdings.find((h) => h.symbol === selected) : null
  const missingNow = missing.filter((m) => !doc.holdings.some((h) => h.symbol === m))

  return (
    <Card className="@container">
      <div ref={ref} className="scroll-mt-4" />
      <CardTitle right={
        <div className="flex items-center gap-2">
          <input value={adding} onChange={(e) => setAdding(e.target.value)} placeholder="Ticker"
            aria-label="Ticker to add a rules entry for" onKeyDown={(e) => e.key === 'Enter' && open(adding)}
            className={cn(INPUT, 'w-24 py-1 uppercase')} />
          <Button onClick={() => open(adding)} disabled={!adding.trim()}><Plus className="h-4 w-4" /> Add holding</Button>
        </div>
      }>Holdings</CardTitle>
      <FieldError>{addErr}</FieldError>
      {!!missingNow.length && (
        <p className="mb-2 flex flex-wrap items-center gap-1.5 text-xs text-muted">
          In your account with no entry:
          {missingNow.map((m) => (
            <button key={m} type="button" onClick={() => open(m)} aria-label={`Add a rules entry for ${m}`}
              className="rounded-md border border-warn/30 bg-warn/10 px-1.5 py-0.5 font-medium text-warn hover:bg-warn/20">
              + {m}
            </button>
          ))}
        </p>
      )}
      {!!notHeld.length && (
        <p className="mb-2 text-xs text-faint">On file, not held: {notHeld.join(', ')}</p>
      )}
      {!doc.holdings.length ? (
        <p className="py-2 text-sm text-faint">
          No holdings yet. Add one by ticker: write why you own it and at least two facts that would prove you wrong.
        </p>
      ) : (
        <table className="w-full text-[13px]">
          <thead>
            <tr className="text-left text-[11px] uppercase tracking-wide text-faint">
              <th className="pb-2 font-medium">Symbol</th>
              <th className="pb-2 font-medium max-md:hidden">Kind</th>
              <th className="pb-2 font-medium">Status</th>
              <th className="pb-2 font-medium">Next review</th>
              <th className="pb-2 font-medium">Confirmed</th>
            </tr>
          </thead>
          <tbody>
            {doc.holdings.map((h) => {
              const active = h.symbol === selected
              return (
                <tr key={h.symbol} className={cn('border-t border-border/60', active && 'bg-surface-2')}>
                  <td className="py-1.5">
                    <button type="button" onClick={() => (active ? setSelected(null) : open(h.symbol))}
                      aria-expanded={active} aria-label={`Edit the entry for ${h.symbol}`}
                      className="font-bold text-text hover:text-accent">{h.symbol}</button>
                    {notHeld.includes(h.symbol) && <span className="ml-1.5 text-[11px] text-faint">on file, not held</span>}
                  </td>
                  <td className="py-1.5 text-muted max-md:hidden">{h.kind || '—'}</td>
                  <td className="py-1.5"><StatusPill status={h.status} /></td>
                  <td className="tnum py-1.5 text-muted">{h.next_review ? fmtDate(h.next_review) : '—'}</td>
                  <td className="py-1.5">
                    {h.confirmed_by_user ? <span className="text-muted">yes</span> : <Badge tone="warn">draft</Badge>}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
      {current && <HoldingEditor key={`e-${current.symbol}-${JSON.stringify(current)}`} initial={current} isNew={false} onClose={() => setSelected(null)} />}
      {draftNew && <HoldingEditor key={`n-${draftNew.symbol}`} initial={draftNew} isNew onClose={() => {
        const sym = draftNew.symbol
        setDraftNew(null)
        if (doc.holdings.some((h) => h.symbol === sym)) setSelected(sym)
      }} />}
    </Card>
  )
}

// ─── overrides log ──────────────────────────────────────────────────────────

const RULE_OPTIONS = ['falsifier', 'status', 'position_size', 'group_size', 'cooling_off',
  'purchase_this_month', 'cash_floor', 'tax', 'review', 'written_reason']

const emptyOverride = (): OverrideEntry => ({
  date: todayIso(), symbol: '', rule: 'falsifier', falsifier_id: null,
  what_fired: '', decision: '', reason_given: '', outcome_note: '',
})

function OverridesCard({ doc }: { doc: RulesDoc }) {
  const { override: save } = useRulesMutations()
  const [open, setOpen] = useState(false)
  const [f, setF] = useState<OverrideEntry>(emptyOverride)
  const [localErr, setLocalErr] = useState('')
  const holding = doc.holdings.find((h) => h.symbol === f.symbol.trim().toUpperCase())
  const set = (patch: Partial<OverrideEntry>) => setF({ ...f, ...patch })
  const submit = () => {
    if (!f.symbol.trim() || !f.what_fired.trim() || !f.decision.trim() || !f.reason_given.trim()) {
      setLocalErr('Symbol, what fired, decision and reason are needed'); return
    }
    setLocalErr('')
    save.mutate({ ...f, symbol: f.symbol.trim().toUpperCase(), falsifier_id: f.rule === 'falsifier' ? f.falsifier_id || null : null },
      { onSuccess: () => { setF(emptyOverride()); setOpen(false) } })
  }
  const log = [...doc.overrides_log].reverse()
  const fid = (k: string) => `ov-${k}`

  return (
    <Card className="@container">
      <CardTitle right={!open && <Button onClick={() => setOpen(true)}><Plus className="h-4 w-4" /> Record an override</Button>}>
        Overrides log
      </CardTitle>
      <p className="mb-2 text-xs text-faint">When a rule fires and you decide not to follow it, write down why. The log is yours; the app never edits it.</p>
      {open && (
        <div className="mb-3 rounded-lg border border-border/70 p-3">
          <div className="grid grid-cols-1 gap-3 @lg:grid-cols-3">
            <div>
              <label htmlFor={fid('date')} className="text-xs font-medium">Date</label>
              <input id={fid('date')} type="date" value={f.date} onChange={(e) => set({ date: e.target.value })} className={cn(INPUT, 'mt-1 block w-full')} />
            </div>
            <div>
              <label htmlFor={fid('symbol')} className="text-xs font-medium">Symbol</label>
              <input id={fid('symbol')} list="ov-symbols" value={f.symbol} onChange={(e) => set({ symbol: e.target.value })}
                placeholder="ZZAA" className={cn(INPUT, 'mt-1 block w-full uppercase')} />
              <datalist id="ov-symbols">{doc.holdings.map((h) => <option key={h.symbol} value={h.symbol} />)}</datalist>
            </div>
            <div>
              <label htmlFor={fid('rule')} className="text-xs font-medium">Rule</label>
              <select id={fid('rule')} value={f.rule} onChange={(e) => set({ rule: e.target.value })} className={cn(INPUT, 'mt-1 block w-full')}>
                {RULE_OPTIONS.map((r) => <option key={r} value={r}>{r.replace(/_/g, ' ')}</option>)}
              </select>
            </div>
            {f.rule === 'falsifier' && !!holding?.falsifiers.length && (
              <div className="@lg:col-span-3">
                <label htmlFor={fid('fid')} className="text-xs font-medium">Which falsifier</label>
                <select id={fid('fid')} value={f.falsifier_id ?? ''} onChange={(e) => set({ falsifier_id: e.target.value || null })} className={cn(INPUT, 'mt-1 block w-full')}>
                  <option value="">—</option>
                  {holding.falsifiers.map((x) => <option key={x.id} value={x.id}>{x.id} — {x.text}</option>)}
                </select>
              </div>
            )}
            {([['what_fired', 'What fired'], ['decision', 'Decision'], ['reason_given', 'Reason'], ['outcome_note', 'Outcome note (optional)']] as const).map(([k, label]) => (
              <div key={k} className="@lg:col-span-3">
                <label htmlFor={fid(k)} className="text-xs font-medium">{label}</label>
                <textarea id={fid(k)} rows={k === 'reason_given' ? 2 : 1} value={f[k] ?? ''}
                  onChange={(e) => set({ [k]: e.target.value } as Partial<OverrideEntry>)}
                  className={cn(INPUT, 'mt-1 block w-full resize-y')} />
              </div>
            ))}
          </div>
          <div className="mt-3 flex items-center justify-end gap-2">
            <Button variant="ghost" onClick={() => { setOpen(false); setLocalErr(''); save.reset() }}>Cancel</Button>
            <Button variant="accent" onClick={submit} disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Record override'}</Button>
          </div>
          <FieldError>{localErr || (save.error ? `Not saved: ${errText(save.error)}` : '')}</FieldError>
        </div>
      )}
      {!log.length ? <p className="py-1 text-sm text-faint">No overrides recorded.</p> : (
        <ul className="divide-y divide-border/50">
          {log.map((o, i) => (
            <li key={`${o.date}-${o.symbol}-${i}`} className="py-2 text-[13px]">
              <div className="flex flex-wrap items-center gap-2">
                <span className="tnum text-muted">{fmtDate(o.date)}</span>
                <Badge tone="accent">{o.symbol}</Badge>
                <span className="text-xs text-faint">{(o.rule || '').replace(/_/g, ' ')}{o.falsifier_id ? ` · ${o.falsifier_id}` : ''}</span>
              </div>
              <p className="mt-1"><span className="text-muted">Fired:</span> {o.what_fired || '—'}</p>
              <p><span className="text-muted">Decision:</span> {o.decision || '—'}</p>
              <p><span className="text-muted">Reason:</span> {o.reason_given || '—'}</p>
              {o.outcome_note && <p><span className="text-muted">Outcome:</span> {o.outcome_note}</p>}
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

// ─── import / export ────────────────────────────────────────────────────────

interface Preview {
  doc: unknown; version: number | string; counts: [string, number][]; fileName: string
  /** problems the server rejects the whole import for (rules_store.validate) */
  rejects: string[]
  /** merge only: entries already in your rules, which the server keeps as they are */
  kept: string[]
}

const PCT_LIMITS = ['single_stock_cap_pct', 'related_group_cap_pct', 'at_limit_tolerance_pct', 'max_new_purchase_pct', 'harvest_loss_min_pct']
const USD_LIMITS = ['cash_floor_usd', 'harvest_loss_min_usd']
const INT_LIMITS = ['max_new_purchases_per_month', 'cooling_off_hours_after_news', 'wash_sale_days_each_side', 'review_max_days']
const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v)
const isDate = (v: unknown) => typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v) && !Number.isNaN(Date.parse(v))
const normSym = (v: unknown) => String(v ?? '').trim().replace(/^\$/, '').toUpperCase().trim()

/** Mirrors the server's validation (backend analysis/rules_store.py validate,
 * after the version-1 upgrade fills defaults) so the preview can say up front
 * that the import will be rejected. The server stays the authority. */
function importRejects(o: Record<string, unknown>): string[] {
  const errs: string[] = []
  const limIn = o.limits
  const limObj = limIn && typeof limIn === 'object' && !Array.isArray(limIn) ? limIn as Record<string, unknown> : {}
  const lim: Record<string, unknown> = { ...DEFAULT_LIMITS, ...limObj }
  for (const k of Object.keys(lim)) if (!(k in DEFAULT_LIMITS)) errs.push(`unknown limit “${k}”`)
  for (const k of PCT_LIMITS) { const v = lim[k]; if (!isNum(v) || v < 0 || v > 100) errs.push(`limits.${k} must be a percentage from 0 to 100 (got ${JSON.stringify(v)})`) }
  for (const k of USD_LIMITS) { const v = lim[k]; if (!isNum(v) || v < 0) errs.push(`limits.${k} must be a dollar amount of 0 or more (got ${JSON.stringify(v)})`) }
  for (const k of INT_LIMITS) { const v = lim[k]; if (!isNum(v) || v < 0 || !Number.isInteger(v)) errs.push(`limits.${k} must be a whole number of 0 or more (got ${JSON.stringify(v)})`) }
  if (typeof lim.borrowing_allowed !== 'boolean') errs.push('limits.borrowing_allowed must be true or false')
  if (typeof lim.benchmark !== 'string' || !lim.benchmark.trim()) errs.push('limits.benchmark must be a ticker symbol')
  if (lim.scoreboard_start != null && !isDate(lim.scoreboard_start)) errs.push('limits.scoreboard_start must be a date (YYYY-MM-DD) or empty')

  const en = o.enabled
  if (en && typeof en === 'object' && !Array.isArray(en)) {
    for (const [k, v] of Object.entries(en)) {
      if (!(CHECK_KEYS as string[]).includes(k)) errs.push(`enabled: unknown check “${k}”`)
      else if (typeof v !== 'boolean') errs.push(`enabled.${k} must be true or false`)
    }
  }
  const gs = o.groups
  if (gs != null) {
    if (typeof gs !== 'object' || Array.isArray(gs)) errs.push('groups must be an object of name → list of symbols')
    else {
      for (const [name, syms] of Object.entries(gs)) {
        if (!name.trim()) errs.push('a group needs a name')
        if (!Array.isArray(syms) || !syms.every((x) => typeof x === 'string' && x.trim())) errs.push(`group “${name}” must be a list of symbols`)
      }
    }
  }
  const hs = o.holdings
  if (hs != null && !Array.isArray(hs)) errs.push('holdings must be a list')
  const seen = new Set<string>()
  const list: unknown[] = Array.isArray(hs) ? hs : []
  list.forEach((h, i) => {
    if (!h || typeof h !== 'object' || Array.isArray(h)) { errs.push(`holding ${i + 1} must be an object`); return }
    const x = h as Record<string, unknown>
    const sym = normSym(x.symbol)
    if (!sym) errs.push(`holding ${i + 1} has no symbol`)
    else if (seen.has(sym)) errs.push(`${sym} is listed twice`)
    if (sym) seen.add(sym)
    const label = sym || `holding ${i + 1}`
    if ('status' in x && !STATUSES.some((st) => st.key === x.status)) {
      errs.push(`${label}: unknown status “${String(x.status)}” (must be one of ${STATUSES.map((st) => st.key).join(', ')})`)
    }
    for (const k of ['reason', 'kind', 'status_note']) if (x[k] != null && typeof x[k] !== 'string') errs.push(`${label}: ${k} must be text`)
    for (const k of ['falsifiers_required', 'confirmed_by_user']) if (k in x && typeof x[k] !== 'boolean') errs.push(`${label}: ${k} must be true or false`)
    for (const k of ['next_review', 'last_reviewed']) if (x[k] != null && !isDate(x[k])) errs.push(`${label}: ${k} must be a date (YYYY-MM-DD) or null`)
    const fs = x.falsifiers
    if (fs != null && !Array.isArray(fs)) { errs.push(`${label}: falsifiers must be a list`); return }
    const ids = new Set<string>()
    for (const f of Array.isArray(fs) ? fs : []) {
      if (typeof f === 'string') { if (!f.trim()) errs.push(`${label}: a falsifier has no text`); continue }
      if (!f || typeof f !== 'object') { errs.push(`${label}: each falsifier must be an object with id and text`); continue }
      const ff = f as Record<string, unknown>
      if (typeof ff.id === 'string' && ff.id) {
        if (ids.has(ff.id)) errs.push(`${label}: falsifier id “${ff.id}” is used twice`)
        ids.add(ff.id)
      }
      if (typeof ff.text !== 'string' || !ff.text.trim()) errs.push(`${label}: falsifier ${typeof ff.id === 'string' ? `“${ff.id}” ` : ''}has no text`)
      if (ff.check_by != null && !isDate(ff.check_by)) errs.push(`${label}: falsifier check_by must be a date or null`)
    }
  })
  const ol = o.overrides_log
  if (ol != null && (!Array.isArray(ol) || !ol.every((e) => e && typeof e === 'object' && !Array.isArray(e)))) {
    errs.push('overrides_log must be a list of objects')
  }
  return errs
}

function previewOf(raw: unknown, fileName: string, current: RulesDoc): Preview | { error: string } {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return { error: 'The file is not a rules document (expected a JSON object).' }
  const o = raw as Record<string, unknown>
  const holdings = Array.isArray(o.holdings) ? o.holdings : []
  const syms = holdings.map((h) => normHolding(h)?.symbol).filter((x): x is string => !!x)
  const groups = o.groups && typeof o.groups === 'object' && !Array.isArray(o.groups) ? Object.keys(o.groups) : []
  const overrides = Array.isArray(o.overrides_log) ? o.overrides_log.length : 0
  const limits = o.limits && typeof o.limits === 'object' ? Object.keys(o.limits).length : 0
  const have = new Set(current.holdings.map((h) => h.symbol))
  const kept = [
    ...[...new Set(syms)].filter((x) => have.has(x)).map((x) => `holding ${x}`),
    ...groups.filter((g) => g in current.groups).map((g) => `group ${g}`),
  ]
  const firstF = holdings.find((h) => h && typeof h === 'object' && Array.isArray((h as Record<string, unknown>).falsifiers))
  const v1 = firstF ? ((firstF as { falsifiers: unknown[] }).falsifiers.some((x) => typeof x === 'string')) : false
  const version = typeof o.schema_version === 'number' ? o.schema_version : v1 ? 1 : '?'
  return {
    doc: raw, fileName, version, rejects: importRejects(o), kept,
    counts: [['holdings', syms.length], ['groups', groups.length], ['overrides', overrides], ['limits given', limits]],
  }
}

/** The import report → plain lines ("Holdings: ZZAA, ZZBB", "Skipped holding ZZCC — already in your rules"). */
function resultLines(r: unknown): string[] {
  if (!r || typeof r !== 'object') return []
  const o = r as Record<string, unknown>
  const out: string[] = []
  const imp = o.imported
  if (imp && typeof imp === 'object' && !Array.isArray(imp)) {
    const parts: string[] = []
    for (const [k, v] of Object.entries(imp)) {
      if (Array.isArray(v)) parts.push(`${k}: ${v.length ? v.join(', ') : 'none'}`)
      else if (typeof v === 'number') parts.push(`${k}: ${v}`)
      else if (typeof v === 'boolean') parts.push(`${k}: ${v ? 'yes' : 'kept'}`)
    }
    if (parts.length) out.push(`Imported${typeof o.mode === 'string' ? ` (${o.mode})` : ''} — ${parts.join(' · ')}`)
  }
  const sk = o.skipped
  if (Array.isArray(sk)) {
    for (const s of sk) {
      if (typeof s === 'string') out.push(`Skipped ${s}`)
      else if (s && typeof s === 'object') {
        const x = s as { what?: unknown; why?: unknown }
        out.push(`Skipped ${String(x.what ?? 'an item')}${x.why ? ` — ${String(x.why)}` : ''}`)
      }
    }
  }
  if (Array.isArray(o.notes)) for (const n of o.notes) if (typeof n === 'string') out.push(n)
  if (typeof o.backup_of_unreadable === 'string') out.push(`The unreadable file was kept as ${o.backup_of_unreadable}`)
  return out
}

function ImportExportCard({ raw, unreadable, exists }: { raw: RulesDoc; unreadable: boolean; exists: boolean }) {
  const { importDoc } = useRulesMutations()
  const [preview, setPreview] = useState<Preview | null>(null)
  const [fileErr, setFileErr] = useState('')
  // no rules saved yet: Replace is the natural choice (Merge would keep the
  // starting limits and settings, not the file's)
  const [mode, setMode] = useState<'merge' | 'replace'>(exists ? 'merge' : 'replace')
  useEffect(() => { if (!exists) setMode('replace') }, [exists])
  const [result, setResult] = useState<string[] | null>(null)
  const [overwrite, setOverwrite] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const onFile = async (file?: File | null) => {
    setPreview(null); setResult(null); setFileErr(''); importDoc.reset()
    if (!file) return
    try {
      const p = previewOf(JSON.parse(await file.text()), file.name, raw)
      if ('error' in p) setFileErr(p.error); else setPreview(p)
    } catch (e) {
      setFileErr(`Could not read ${file.name}: ${errText(e)}`)
    }
  }
  const doImport = () => {
    if (!preview) return
    importDoc.mutate({ document: preview.doc, mode, overwriteUnreadable: unreadable && mode === 'replace' && overwrite }, {
      onSuccess: (r) => { setResult(resultLines(r)); setPreview(null); if (fileRef.current) fileRef.current.value = '' },
    })
  }
  const doExport = () => {
    const blob = new Blob([JSON.stringify(raw, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url; a.download = `tickerbands-rules-${todayIso()}.json`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <Card>
      <CardTitle right={<Button variant="ghost" onClick={doExport}><Download className="h-4 w-4" /> Export</Button>}>
        Import / export
      </CardTitle>
      <label htmlFor="rules-import-file" className="text-[13px] font-medium">Import from a .json file</label>
      <div className="mt-1 flex items-center gap-2">
        <FileUp className="h-4 w-4 shrink-0 text-faint" />
        <input id="rules-import-file" ref={fileRef} type="file" accept=".json,application/json"
          onChange={(e) => onFile(e.target.files?.[0])}
          className="min-w-0 flex-1 text-xs text-muted file:mr-2 file:rounded-md file:border file:border-border file:bg-surface-2 file:px-2 file:py-1 file:text-xs file:text-text" />
      </div>
      <p className="mt-1 text-xs text-faint">Older (version 1) files are converted on import; nothing is saved until you choose below.</p>
      <FieldError>{fileErr}</FieldError>
      {preview && (
        <div className="mt-3 rounded-lg border border-border/70 p-3 text-[13px]">
          <p className="font-medium">{preview.fileName} <span className="text-xs font-normal text-faint">· version {preview.version}</span></p>
          <p className="mt-1 text-muted">{preview.counts.map(([k, n]) => `${n} ${k}`).join(' · ')}</p>
          {!!preview.rejects.length && (
            <div role="alert" className="mt-2 rounded-md border border-down/40 bg-down/[0.06] px-2.5 py-2 text-xs text-down">
              <p className="font-medium">This import will be rejected — nothing is imported while any of these remain:</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {preview.rejects.map((s) => <li key={s}>{s}</li>)}
              </ul>
              <p className="mt-1 text-faint">Fix the file and choose it again.</p>
            </div>
          )}
          {!preview.rejects.length && mode === 'merge' && !!preview.kept.length && (
            <p className="mt-1.5 text-xs text-muted">Already in your rules, kept as they are: {preview.kept.join(', ')}. Limits and settings in the file are not applied in a merge.</p>
          )}
          <fieldset className="mt-3 space-y-1.5">
            <legend className="text-xs font-medium text-muted">How to import</legend>
            {!exists && (
              <p className="text-xs text-faint">No rules are saved yet, so Replace is selected: the file’s limits and settings are used as they are. Merge would keep the starting values instead.</p>
            )}
            <label className="flex items-start gap-2 text-xs">
              <input type="radio" name="rules-import-mode" checked={mode === 'merge'} onChange={() => setMode('merge')} className="mt-0.5 accent-[var(--color-accent)]" />
              <span><span className="font-medium text-text">Merge</span> — adds holdings and groups you don’t have yet and appends overrides; your existing entries, limits and settings are kept.</span>
            </label>
            <label className="flex items-start gap-2 text-xs">
              <input type="radio" name="rules-import-mode" checked={mode === 'replace'} onChange={() => setMode('replace')} className="mt-0.5 accent-[var(--color-accent)]" />
              <span><span className="font-medium text-text">Replace</span> — the file becomes your rules; current entries not in it are removed.</span>
            </label>
          </fieldset>
          {unreadable && mode === 'replace' && (
            <label className="mt-2 flex items-start gap-2 text-xs text-warn">
              <input type="checkbox" checked={overwrite} onChange={(e) => setOverwrite(e.target.checked)} className="mt-0.5 accent-[var(--color-accent)]" />
              Your current rules file can’t be read. Replace it anyway (the server keeps the unreadable copy beside it).
            </label>
          )}
          {unreadable && mode === 'merge' && (
            <p className="mt-2 text-xs text-warn">Your current rules file can’t be read, so nothing can be merged into it — choose Replace to import.</p>
          )}
          <div className="mt-3 flex justify-end gap-2">
            <Button variant="ghost" onClick={() => { setPreview(null); if (fileRef.current) fileRef.current.value = '' }}>Cancel</Button>
            <Button variant={mode === 'replace' && exists ? 'danger' : 'accent'}
              disabled={importDoc.isPending || preview.rejects.length > 0 || (unreadable && !(mode === 'replace' && overwrite))}
              title={preview.rejects.length ? 'This import will be rejected — fix the problems listed' : undefined}
              onClick={doImport}>
              {importDoc.isPending ? 'Importing…' : mode === 'replace' ? 'Replace my rules' : 'Merge into my rules'}
            </Button>
          </div>
        </div>
      )}
      <FieldError>{importDoc.error ? `Not imported: ${errText(importDoc.error)}` : ''}</FieldError>
      {result && (
        <div className="mt-2 rounded-lg bg-up/[0.07] px-2.5 py-2 text-xs text-up">
          Import done.{result.length > 0 && <ul className="mt-1 space-y-0.5 text-muted">{result.map((l, i) => <li key={i}>{l}</li>)}</ul>}
        </div>
      )}
    </Card>
  )
}

// ─── page ───────────────────────────────────────────────────────────────────

export default function Rules({ focusSymbol }: { focusSymbol?: string | null }) {
  const { data, isLoading, error } = useRules()
  const { data: overview } = useRulesOverview()
  const doc = useMemo(() => normRules(data), [data])
  // the overview's `no_rules_entry` (positions with no entry) and `not_held`
  // (entries not in the account); older key names accepted as fallbacks
  const missing = useMemo(() => {
    const m = overview?.no_rules_entry ?? overview?.missing_entries ?? overview?.no_entry ?? overview?.holdings_without_entry
    return Array.isArray(m) ? m.filter((x): x is string => typeof x === 'string') : []
  }, [overview])
  const notHeld = useMemo(() => {
    const m = overview?.not_held
    return Array.isArray(m) ? m.filter((x): x is string => typeof x === 'string') : []
  }, [overview])

  if (isLoading) return <div className="space-y-4"><SkeletonCard lines={3} /><SkeletonCard lines={8} /></div>
  if (error) {
    return (
      <Card>
        <CardTitle>My rules</CardTitle>
        <p className="text-sm text-down">Could not load your rules: {errText(error)}</p>
      </Card>
    )
  }
  const exists = data?.exists !== false

  return (
    <div className="@container space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="flex items-center gap-2 text-lg font-semibold"><ListChecks className="h-5 w-5 text-accent" /> My rules</h2>
          <p className="mt-0.5 max-w-2xl text-sm text-muted">
            Write down your own investing rules; the app checks each holding against them and shows which rule applies and the number behind it. It never tells you to buy or sell on price.
          </p>
        </div>
        {exists && doc.updated && <span className="text-xs text-faint">updated {fmtDate(doc.updated)}</span>}
      </div>

      {data?.error && (
        <div role="alert" className="rounded-xl border border-down/40 bg-down/[0.07] px-4 py-2.5 text-sm text-down">
          {data.error}
        </div>
      )}
      {!exists && !data?.error && (
        <div className="flex items-start gap-2 rounded-xl border border-accent/30 bg-accent/[0.06] px-4 py-2.5 text-[13px]">
          <RotateCcw className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
          <span>No rules saved yet. The values below are starting points — edit and save any section to make it yours, or import a file.</span>
        </div>
      )}

      <div className="grid grid-cols-1 items-start gap-4 @5xl:grid-cols-3">
        <div className="min-w-0 @5xl:col-span-2"><LimitsCard doc={doc} /></div>
        <div className="grid min-w-0 grid-cols-1 gap-4"><ChecksCard doc={doc} /></div>
      </div>

      <HoldingsCard doc={doc} focusSymbol={focusSymbol} missing={missing} notHeld={notHeld} />

      <div className="grid grid-cols-1 items-start gap-4 @5xl:grid-cols-2">
        <GroupsCard doc={doc} />
        <ImportExportCard raw={doc} unreadable={!!data?.error} exists={exists} />
      </div>

      <OverridesCard doc={doc} />

      <FinePrint>
        Your rules stay in your own instance directory. They drive only the “for you” part of the app — never the verdict, the Setup Score or any computed signal.
      </FinePrint>
    </div>
  )
}
