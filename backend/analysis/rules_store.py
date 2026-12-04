"""
analysis/rules_store.py — the user's own investing rules (docs/RULES_SPEC.md §1–§2).

One JSON file in the instance directory (`config.RULES_PATH`, normally
~/.tickerbands/rules.json). Read fresh on every use; written atomically
(temp file in the same directory + os.replace). A missing file means "no
rules set". A file that cannot be read is reported and never overwritten by
an ordinary write — only an explicit import with `overwrite_unreadable`
replaces it, and the unreadable copy is kept beside it.

Nothing here judges a holding; analysis/rules_check.py does that. Nothing
here (or there) feeds the Setup Score, the verdict or any computed signal.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import tempfile
import threading
from typing import Any

import config
from analysis import market_clock as mc

SCHEMA_VERSION = 2

DEFAULT_LIMITS: dict[str, Any] = {
    "single_stock_cap_pct": 10, "related_group_cap_pct": 35, "at_limit_tolerance_pct": 0.25,
    "cash_floor_usd": 3000, "max_new_purchase_pct": 3, "max_new_purchases_per_month": 1,
    "cooling_off_hours_after_news": 48, "borrowing_allowed": False,
    "harvest_loss_min_usd": 2000, "harvest_loss_min_pct": 5, "wash_sale_days_each_side": 30,
    "review_max_days": 90, "benchmark": "SPY", "scoreboard_start": None,
    # what the monthly purchase limit counts: "single_stocks" | "all";
    # None = not set, read as single stocks and shown as assumed
    "purchase_limit_scope": None,
    # symbols that never use the month's purchase (a cash or T-bill fund)
    "purchase_limit_exempt": [],
}
PURCHASE_SCOPES = ("single_stocks", "all")
CHECK_KEYS = ("written_reason", "status", "review", "position_size", "group_size",
              "room_to_add", "cooling_off", "purchase_this_month", "tax",
              "falsifier_watch", "scoreboard")
DEFAULT_ENABLED: dict[str, bool] = {k: True for k in CHECK_KEYS}
STATUSES = ("intact", "weakened", "broken", "unproven", "no_thesis")

_PCT_LIMITS = ("single_stock_cap_pct", "related_group_cap_pct", "at_limit_tolerance_pct",
               "max_new_purchase_pct", "harvest_loss_min_pct")
_USD_LIMITS = ("cash_floor_usd", "harvest_loss_min_usd")
_INT_LIMITS = ("max_new_purchases_per_month", "cooling_off_hours_after_news",
               "wash_sale_days_each_side", "review_max_days")

# Every write is read-modify-write: the lock is held from the read through
# the save so two requests at once cannot lose one another's change.
_WRITE_LOCK = threading.RLock()


class RulesError(ValueError):
    """A write that cannot be made: invalid content (`kind` "invalid") or
    an unreadable file on disk (`kind` "unreadable")."""

    def __init__(self, message: str, kind: str = "invalid"):
        super().__init__(message)
        self.kind = kind


def path() -> str:
    return config.RULES_PATH


def today_ny() -> str:
    return mc.now_ny().date().isoformat()


def defaults() -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "updated": None,
            "limits": dict(DEFAULT_LIMITS), "enabled": dict(DEFAULT_ENABLED),
            "groups": {}, "holdings": [], "overrides_log": [], "falsifier_seq": {}}


def norm_symbol(s: Any) -> str:
    return str(s or "").strip().lstrip("$").upper().strip()


def holding_defaults(symbol: str) -> dict[str, Any]:
    return {"symbol": symbol, "kind": "", "reason": "", "falsifiers": [],
            "falsifiers_required": True, "status": "unproven", "status_note": "",
            "next_review": None, "last_reviewed": None, "confirmed_by_user": False}


def _id_seq(symbol: str, fid: Any) -> int:
    """n for an id of the server's form "<symbol-lower>-<n>", else 0."""
    m = re.fullmatch(re.escape(symbol.lower()) + r"-(\d+)", str(fid or ""))
    return int(m.group(1)) if m else 0


def _falsifiers(symbol: str, raw: Any, seq: int = 0) -> tuple[Any, int]:
    """Strings (version 1) and dicts without an id get "<symbol-lower>-<n>"
    from the holding's counter, which only increases — an id is never
    reused, even after its falsifier is deleted (an older research note's
    falsifier_watch must not attach to a different falsifier). Ids sent are
    kept. Dicts get check_by defaulted; anything else is left for
    validate(). → (falsifiers, the counter after them)."""
    if not isinstance(raw, list):
        return raw, seq
    seq = max([int(seq or 0)] + [_id_seq(symbol, f.get("id")) for f in raw
                                 if isinstance(f, dict)])
    taken = {str(f.get("id")) for f in raw if isinstance(f, dict) and f.get("id")}

    def new_id() -> str:
        nonlocal seq
        while True:
            seq += 1
            fid = f"{symbol.lower()}-{seq}"
            if fid not in taken:
                taken.add(fid)
                return fid

    out = []
    for f in raw:
        if isinstance(f, str):
            out.append({"id": new_id(), "text": f, "check_by": None})
        elif isinstance(f, dict):
            g = dict(f)
            g.setdefault("check_by", None)
            if not g.get("id"):
                g["id"] = new_id()
            out.append(g)
        else:
            out.append(f)
    return out, seq


def fill_holding(h: dict, updated: str | None = None,
                 seq_map: dict[str, int] | None = None) -> dict:
    """One holding with every key present; v1 conventions converted.
    `seq_map` (the store's `falsifier_seq`, symbol → last id number given)
    is read for the holding's counter and updated in place."""
    sym = norm_symbol(h.get("symbol"))
    out = holding_defaults(sym)
    out.update({k: v for k, v in h.items() if k != "symbol"})
    out["symbol"] = sym
    if "falsifiers_required" not in h:
        out["falsifiers_required"] = h.get("kind") != "core_fund"
    seq0 = (seq_map or {}).get(sym, 0)
    out["falsifiers"], seq = _falsifiers(sym, out.get("falsifiers") or [],
                                         seq0 if isinstance(seq0, int) else 0)
    if seq_map is not None and seq:
        seq_map[sym] = max(seq, seq0 if isinstance(seq0, int) else 0)
    if not out.get("last_reviewed") and updated:
        out["last_reviewed"] = updated
    return out


def upgrade(doc: Any, seq_seed: dict[str, int] | None = None
            ) -> tuple[dict[str, Any], list[str]]:
    """A version-1 or version-2 document → a version-2 document with every
    default filled (spec §1). Never changes a reason, a status or a limit
    that is present. `seq_seed` (the store's falsifier counters) makes
    falsifiers without an id continue from them. A schema_version above
    SCHEMA_VERSION is refused. → (document, notes about what was converted)."""
    if not isinstance(doc, dict):
        raise RulesError("the rules document must be a JSON object")
    notes: list[str] = []
    try:
        ver = int(doc.get("schema_version") or 1)
    except (TypeError, ValueError):
        ver = 1
    if ver > SCHEMA_VERSION:
        raise RulesError(f"rules file is from a newer version (schema_version {ver}; this "
                         f"app reads up to version {SCHEMA_VERSION})")
    if ver < 2:
        notes.append("converted from version 1: falsifiers given ids, core funds marked "
                     "falsifiers_required false, missing settings take the defaults")
    updated = doc.get("updated")
    out = defaults()
    out["updated"] = updated
    lim = doc.get("limits")
    out["limits"] = {**DEFAULT_LIMITS, **(lim if isinstance(lim, dict) else {})}
    ex = out["limits"].get("purchase_limit_exempt")
    if isinstance(ex, list):
        out["limits"]["purchase_limit_exempt"] = [norm_symbol(x) for x in ex if norm_symbol(x)]
    elif ex is None:
        out["limits"]["purchase_limit_exempt"] = []
    en = doc.get("enabled")
    out["enabled"] = {**DEFAULT_ENABLED, **(en if isinstance(en, dict) else {})}
    g = doc.get("groups")
    if isinstance(g, dict):
        out["groups"] = {str(k): ([norm_symbol(s) for s in v] if isinstance(v, list) else v)
                         for k, v in g.items()}
    elif g is not None:
        out["groups"] = g
    fsq = doc.get("falsifier_seq")
    if isinstance(fsq, dict):
        out["falsifier_seq"] = {norm_symbol(k): v for k, v in fsq.items()}
    elif fsq is not None:
        out["falsifier_seq"] = fsq
    if seq_seed and isinstance(out["falsifier_seq"], dict):
        for k, v in seq_seed.items():       # an import continues the store's counters
            cur = out["falsifier_seq"].get(k)
            if isinstance(v, int) and (not isinstance(cur, int) or v > cur):
                out["falsifier_seq"][k] = v
    hs = doc.get("holdings")
    if isinstance(hs, list):
        seq_map = out["falsifier_seq"] if isinstance(out["falsifier_seq"], dict) else None
        out["holdings"] = [fill_holding(h, updated, seq_map) if isinstance(h, dict) else h
                           for h in hs]
    elif hs is not None:
        out["holdings"] = hs
    ol = doc.get("overrides_log")
    if ol is not None:
        out["overrides_log"] = ol
    out["schema_version"] = SCHEMA_VERSION
    return out, notes


# ─── validation ────────────────────────────────────────────────────────────────

def _is_date(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    try:
        dt.date.fromisoformat(v[:10])
        return len(v) == 10
    except ValueError:
        return False


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate(doc: dict) -> list[str]:
    """Readable messages, one per problem; [] = valid (spec §2)."""
    errs: list[str] = []
    lim = doc.get("limits")
    if not isinstance(lim, dict):
        errs.append("limits must be an object")
        lim = {}
    for k in lim:
        if k not in DEFAULT_LIMITS:
            errs.append(f"unknown limit '{k}'")
    for k in _PCT_LIMITS:
        v = lim.get(k)
        if not _num(v) or not 0 <= v <= 100:
            errs.append(f"limits.{k} must be a percentage from 0 to 100 (got {v!r})")
    for k in _USD_LIMITS:
        v = lim.get(k)
        if not _num(v) or v < 0:
            errs.append(f"limits.{k} must be a dollar amount of 0 or more (got {v!r})")
    for k in _INT_LIMITS:
        v = lim.get(k)
        if not _num(v) or v < 0 or int(v) != v:
            errs.append(f"limits.{k} must be a whole number of 0 or more (got {v!r})")
    if not isinstance(lim.get("borrowing_allowed"), bool):
        errs.append("limits.borrowing_allowed must be true or false")
    b = lim.get("benchmark")
    if not isinstance(b, str) or not b.strip():
        errs.append("limits.benchmark must be a ticker symbol")
    sc = lim.get("purchase_limit_scope")
    if sc is not None and sc not in PURCHASE_SCOPES:
        errs.append("limits.purchase_limit_scope must be \"single_stocks\", \"all\" or null "
                    f"(got {sc!r})")
    ex = lim.get("purchase_limit_exempt")
    if not isinstance(ex, list) or not all(isinstance(x, str) and x.strip() for x in ex):
        errs.append(f"limits.purchase_limit_exempt must be a list of ticker symbols (got {ex!r})")
    ss = lim.get("scoreboard_start")
    if ss is not None and not _is_date(ss):
        errs.append(f"limits.scoreboard_start must be a date (YYYY-MM-DD) or null (got {ss!r})")

    en = doc.get("enabled")
    if not isinstance(en, dict):
        errs.append("enabled must be an object")
    else:
        for k, v in en.items():
            if k not in DEFAULT_ENABLED:
                errs.append(f"enabled: unknown check '{k}'")
            elif not isinstance(v, bool):
                errs.append(f"enabled.{k} must be true or false")

    gs = doc.get("groups")
    if not isinstance(gs, dict):
        errs.append("groups must be an object of name → list of symbols")
    else:
        for name, syms in gs.items():
            if not str(name).strip():
                errs.append("a group needs a name")
            if not isinstance(syms, list) or not all(isinstance(s, str) and s.strip()
                                                     for s in syms):
                errs.append(f"group '{name}' must be a list of symbols")

    hs = doc.get("holdings")
    if not isinstance(hs, list):
        errs.append("holdings must be a list")
        hs = []
    seen: set[str] = set()
    for i, h in enumerate(hs):
        if not isinstance(h, dict):
            errs.append(f"holding {i + 1} must be an object")
            continue
        sym = h.get("symbol") or f"#{i + 1}"
        if not h.get("symbol"):
            errs.append(f"holding {i + 1} has no symbol")
        elif sym in seen:
            errs.append(f"duplicate symbol {sym} in holdings")
        seen.add(sym)
        if h.get("status") not in STATUSES:
            errs.append(f"{sym}: status must be one of {', '.join(STATUSES)} "
                        f"(got {h.get('status')!r})")
        for k in ("reason", "kind", "status_note"):
            if h.get(k) is not None and not isinstance(h.get(k), str):
                errs.append(f"{sym}: {k} must be text")
        for k in ("falsifiers_required", "confirmed_by_user"):
            if not isinstance(h.get(k), bool):
                errs.append(f"{sym}: {k} must be true or false")
        for k in ("next_review", "last_reviewed"):
            if h.get(k) is not None and not _is_date(h.get(k)):
                errs.append(f"{sym}: {k} must be a date (YYYY-MM-DD) or null")
        fs = h.get("falsifiers")
        if not isinstance(fs, list):
            errs.append(f"{sym}: falsifiers must be a list")
            continue
        ids: set[str] = set()
        for f in fs:
            if not isinstance(f, dict):
                errs.append(f"{sym}: each falsifier must be an object with id and text")
                continue
            fid = f.get("id")
            if not isinstance(fid, str) or not fid.strip():
                errs.append(f"{sym}: a falsifier has no id")
            elif fid in ids:
                errs.append(f"{sym}: falsifier id '{fid}' is used twice")
            ids.add(fid)
            if not isinstance(f.get("text"), str) or not f["text"].strip():
                errs.append(f"{sym}: falsifier '{fid}' has no text")
            if f.get("check_by") is not None and not _is_date(f.get("check_by")):
                errs.append(f"{sym}: falsifier '{fid}' check_by must be a date or null")
    ol = doc.get("overrides_log")
    if not isinstance(ol, list) or not all(isinstance(x, dict) for x in ol):
        errs.append("overrides_log must be a list of objects")
    fsq = doc.get("falsifier_seq", {})
    if not isinstance(fsq, dict) or not all(_num(v) and v >= 0 and int(v) == v
                                            for v in fsq.values()):
        errs.append("falsifier_seq must be an object of symbol → whole number")
    return errs


# ─── read / write ──────────────────────────────────────────────────────────────

def _read_raw(p: str) -> tuple[Any, str | None]:
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f), None
    except (OSError, ValueError, UnicodeDecodeError) as e:
        return None, f"rules file could not be read: {type(e).__name__}: {e}"[:300]


def load(p: str | None = None) -> dict[str, Any]:
    """{"doc", "exists", "error", "converted_from_v1", "path"} — the store with
    defaults filled in. Missing file → defaults, exists False. Unreadable or
    invalid → defaults, exists True, `error` says why (nothing is written)."""
    p = p or path()
    out = {"doc": defaults(), "exists": os.path.exists(p), "error": None,
           "converted_from_v1": False, "path": p}
    if not out["exists"]:
        return out
    raw, err = _read_raw(p)
    if err:
        out["error"] = err
        return out
    try:
        doc, notes = upgrade(raw)
    except RulesError as e:
        out["error"] = f"rules file could not be read: {e}"
        return out
    errs = validate(doc)
    if errs:
        out["error"] = "rules file could not be read: " + "; ".join(errs[:5])
        return out
    out["doc"] = doc
    out["converted_from_v1"] = bool(notes)
    return out


def _write_atomic(doc: dict, p: str) -> None:
    d = os.path.dirname(os.path.abspath(p))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".rules-", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save(doc: dict, p: str | None = None) -> dict:
    """Validate and write atomically; `updated` = today's New York date."""
    p = p or path()
    doc = copy.deepcopy(doc)
    doc["schema_version"] = SCHEMA_VERSION
    doc["updated"] = today_ny()
    errs = validate(doc)
    if errs:
        raise RulesError("; ".join(errs))
    _write_atomic(doc, p)
    return doc


def _current_for_write() -> dict:
    st = load()
    if st["error"]:
        raise RulesError(f"{st['error']} — fix or move the file before saving; it was "
                         "not overwritten", kind="unreadable")
    return st["doc"]


def set_section(name: str, value: Any) -> dict:
    """PUT /api/rules/limits | enabled | groups — the whole object."""
    if name not in ("limits", "enabled", "groups"):
        raise RulesError(f"unknown section '{name}'")
    with _WRITE_LOCK:
        return _set_section(name, value)


def _set_section(name: str, value: Any) -> dict:
    doc = _current_for_write()
    if not isinstance(value, dict):
        raise RulesError(f"{name} must be an object")
    if name == "groups":
        value = {str(k).strip(): ([norm_symbol(s) for s in v] if isinstance(v, list) else v)
                 for k, v in value.items()}
    if name == "limits":
        unknown = [k for k in value if k not in DEFAULT_LIMITS]
        if unknown:
            raise RulesError(f"unknown limit(s): {', '.join(unknown)}")
        value = {**DEFAULT_LIMITS, **value}
    if name == "enabled":
        value = {**DEFAULT_ENABLED, **value}
    doc[name] = value
    return save(doc)


_HOLDING_KEYS = frozenset(holding_defaults(""))


def put_holding(symbol: str, holding: dict) -> dict:
    """Create or replace one holding. The known keys come from the request
    (a known key not sent takes its default); keys the app does not know
    that the existing entry has are kept unless the request sends them.
    `last_reviewed` = today (New York) unless given. Falsifiers without an
    id get the next "<symbol-lower>-<n>" from the holding's counter."""
    sym = norm_symbol(symbol)
    if not sym:
        raise RulesError("a holding needs a symbol")
    if not isinstance(holding, dict):
        raise RulesError("a holding must be an object")
    with _WRITE_LOCK:
        doc = _current_for_write()
        old = next((x for x in doc["holdings"] if x.get("symbol") == sym), None) or {}
        extra = {k: v for k, v in old.items() if k not in _HOLDING_KEYS and k not in holding}
        seq_map = doc.setdefault("falsifier_seq", {})
        h = fill_holding({**extra, **holding, "symbol": sym}, seq_map=seq_map)
        if not holding.get("last_reviewed"):
            h["last_reviewed"] = today_ny()
        doc["holdings"] = [x for x in doc["holdings"] if x.get("symbol") != sym] + [h]
        return save(doc)


def delete_holding(symbol: str) -> bool:
    """Remove one holding. Its falsifier counter is kept, so a holding
    added again later does not reuse an old falsifier id."""
    sym = norm_symbol(symbol)
    with _WRITE_LOCK:
        doc = _current_for_write()
        keep = [x for x in doc["holdings"] if x.get("symbol") != sym]
        if len(keep) == len(doc["holdings"]):
            return False
        doc["holdings"] = keep
        save(doc)
        return True


def add_override(entry: dict) -> dict:
    if not isinstance(entry, dict):
        raise RulesError("an override entry must be an object")
    e = {"date": today_ny(), "symbol": "", "rule": "", "falsifier_id": None,
         "what_fired": "", "decision": "", "reason_given": "", "outcome_note": "", **entry}
    e["symbol"] = norm_symbol(e.get("symbol"))
    if e.get("date") and not _is_date(e["date"]):
        raise RulesError("override date must be YYYY-MM-DD")
    with _WRITE_LOCK:
        doc = _current_for_write()
        doc["overrides_log"] = list(doc.get("overrides_log") or []) + [e]
        return save(doc)


def import_document(incoming: Any, mode: str = "merge",
                    overwrite_unreadable: bool = False) -> dict[str, Any]:
    """POST /api/rules/import. `replace`: the imported document becomes the
    store. `merge`: holdings and groups whose symbol / name is not in the
    store are added, existing ones kept (reported as skipped); limits and
    on/off settings are kept — unless there is no rules file yet, when they
    come from the imported document; override entries are appended.
    Top-level keys that are not part of a rules file are dropped and
    listed in `dropped_keys`. Falsifier counters only increase."""
    if mode not in ("replace", "merge"):
        raise RulesError("mode must be 'replace' or 'merge'")
    with _WRITE_LOCK:
        return _import(incoming, mode, overwrite_unreadable)


def _keep_known_ids(incoming: Any, store: dict) -> Any:
    """A falsifier arriving without an id whose text matches one already in
    the store for the same symbol keeps that falsifier's id (re-importing
    the same version-1 file does not renumber it); the rest get new ids."""
    if not isinstance(incoming, dict) or not isinstance(incoming.get("holdings"), list):
        return incoming
    have = {h.get("symbol"): {str(f.get("text") or "").strip(): f.get("id")
                              for f in h.get("falsifiers") or [] if isinstance(f, dict)}
            for h in store.get("holdings") or [] if isinstance(h, dict)}
    out = copy.deepcopy(incoming)
    for h in out["holdings"]:
        if not isinstance(h, dict) or not isinstance(h.get("falsifiers"), list):
            continue
        known = have.get(norm_symbol(h.get("symbol"))) or {}
        fs = []
        for f in h["falsifiers"]:
            text = f if isinstance(f, str) else f.get("text") if isinstance(f, dict) else None
            fid = known.get(str(text or "").strip()) if text else None
            if fid and (isinstance(f, str) or not f.get("id")):
                f = {**(f if isinstance(f, dict) else {"text": f}), "id": fid}
            fs.append(f)
        h["falsifiers"] = fs
    return out


def _import(incoming: Any, mode: str, overwrite_unreadable: bool) -> dict[str, Any]:
    st = load()
    if not st["error"]:
        incoming = _keep_known_ids(incoming, st["doc"])
    seed = st["doc"].get("falsifier_seq") if not st["error"] else None
    new, notes = upgrade(incoming, seq_seed=seed if isinstance(seed, dict) else None)
    errs = validate(new)
    if errs:
        raise RulesError("; ".join(errs))
    # GET /api/rules adds these beside the document; a file saved from it
    # round-trips without them being reported
    known_top = set(defaults()) | {"exists", "error", "converted_from_v1", "defaults",
                                   "statuses"}
    dropped = [str(k) for k in incoming if k not in known_top]
    backup = None
    if st["error"]:
        if not (mode == "replace" and overwrite_unreadable):
            raise RulesError(f"{st['error']} — not overwritten (import with mode "
                             "'replace' and overwrite_unreadable to replace it)",
                             kind="unreadable")
        backup = f"{st['path']}.unreadable-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}"
        os.replace(st["path"], backup)
        st = load()
    report: dict[str, Any] = {
        "mode": mode, "converted_from_v1": bool(notes), "notes": notes,
        "imported": {"holdings": [], "groups": [], "limits": False, "enabled": False,
                     "overrides": 0},
        "skipped": [], "backup_of_unreadable": backup, "dropped_keys": dropped,
        "store_existed": bool(st["exists"])}
    for k in dropped:
        report["skipped"].append({"what": f"top-level key '{k}'",
                                  "why": "not part of a rules file — dropped"})
    old_seq = st["doc"].get("falsifier_seq") or {}
    if mode == "replace":
        doc = new
        report["imported"].update({
            "holdings": [h["symbol"] for h in new["holdings"]],
            "groups": list(new["groups"]), "limits": True, "enabled": True,
            "overrides": len(new["overrides_log"])})
    else:
        doc = st["doc"]
        if not st["exists"]:
            # no rules file yet: nothing of the user's to keep — the file's
            # limits and on/off settings are taken (defaults where it has none)
            doc["limits"], doc["enabled"] = new["limits"], new["enabled"]
            report["imported"]["limits"] = isinstance(incoming.get("limits"), dict)
            report["imported"]["enabled"] = isinstance(incoming.get("enabled"), dict)
            report["notes"].append("no rules file yet — limits and on/off settings taken "
                                   "from the imported file (defaults where it has none)")
        have = {h["symbol"] for h in doc["holdings"]}
        for h in new["holdings"]:
            if h["symbol"] in have:
                report["skipped"].append({"what": f"holding {h['symbol']}",
                                          "why": "already in your rules (kept yours)"})
            else:
                doc["holdings"].append(h)
                report["imported"]["holdings"].append(h["symbol"])
        for name, syms in new["groups"].items():
            if name in doc["groups"]:
                report["skipped"].append({"what": f"group {name}",
                                          "why": "already in your rules (kept yours)"})
            else:
                doc["groups"][name] = syms
                report["imported"]["groups"].append(name)
        if st["exists"] and incoming.get("limits"):
            report["skipped"].append({"what": "limits", "why": "merge keeps your limits"})
        if st["exists"] and incoming.get("enabled"):
            report["skipped"].append({"what": "enabled", "why": "merge keeps your settings"})
        known = {json.dumps(x, sort_keys=True) for x in doc["overrides_log"]}
        for e in new["overrides_log"]:
            if json.dumps(e, sort_keys=True) not in known:
                doc["overrides_log"].append(e)
                report["imported"]["overrides"] += 1
    # falsifier counters never go down: the larger of the store's and the file's
    seq = dict(old_seq) if isinstance(old_seq, dict) else {}
    for k, v in (new.get("falsifier_seq") or {}).items():
        seq[k] = max(int(seq.get(k) or 0), int(v or 0))
    doc["falsifier_seq"] = seq
    save(doc)
    return report
