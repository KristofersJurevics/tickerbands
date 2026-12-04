"""
analysis/rules_verdict.py — where the user's rules meet the verdict's text.

The verdict is about the security and does not depend on who is reading
(docs/VERDICT_SPEC.md). Two lines beside it are about the reader, and both
must agree with the Rules check (docs/RULES_SPEC.md):

1. the owner line ("You own it: …"). An attractive verdict used to read
   "room to add" while the Rules check below it said adds were blocked.
   `rules_add` condenses the Rules check into what an add may say.
2. the conditions a research note writes (upgrade_if, downgrade_if,
   proposed_triggers). When one concerns the same event as a falsifier the
   user wrote with a number, and uses another number, both are shown and
   labelled. The note's text is never changed, only added to.

Nothing here feeds the verdict, the Setup Score or any signal.
"""
from __future__ import annotations

import re
from typing import Any

# rows whose "blocked" state stops an add, in the order they are named
ADD_ROWS = ("status", "written_reason", "falsifier_watch", "position_size", "group_size",
            "cooling_off", "purchase_this_month")


def rules_add(rc: dict | None) -> dict[str, Any]:
    """What the Rules check allows an add to say.
    → {"status": "not_checked" | "no_rules" | "blocked" | "unknown" | "room",
       "reasons": [...], "room": "<the room-to-add row's result>" | None}"""
    if not rc or rc.get("status") not in ("ok", "no_rules"):
        return {"status": "not_checked", "reasons": [], "room": None}
    if rc["status"] == "no_rules":
        return {"status": "no_rules", "reasons": [], "room": None}
    rows = {r.get("key"): r for r in rc.get("rows") or []}
    reasons = [f"{str(rows[k].get('label') or k).lower()}: {rows[k].get('result')}"
               for k in ADD_ROWS if (rows.get(k) or {}).get("state") == "blocked"]
    room = rc.get("room_to_add") or {}
    room_row = rows.get("room_to_add") or {}
    amount, shares = room.get("amount_usd"), room.get("shares")
    if not reasons and room_row.get("state") == "blocked":
        # blocked by something that has no row of its own (the cash floor,
        # the size of one purchase): the room row says which
        reasons.append(str(room_row.get("result") or room.get("reason") or "no room"))
    if reasons:
        return {"status": "blocked", "reasons": reasons, "room": None}
    if amount is None or room_row.get("state") == "unknown" or "room_to_add" not in rows:
        why = room.get("missing") or room_row.get("detail") or "room to add is not known"
        if isinstance(why, (list, tuple)):
            why = "; ".join(str(w) for w in why)
        return {"status": "unknown", "reasons": [str(why)], "room": None}
    if amount > 0 and shares is None:
        return {"status": "unknown", "room": None,
                "reasons": [f"{room_row.get('result')}: the share count is not known "
                            "(no price to divide by)"]}
    if amount <= 0 or shares < 1:
        return {"status": "blocked", "room": None,
                "reasons": [f"{room_row.get('result') or 'room'} is less than one share"
                            if amount > 0 else str(room_row.get("result") or "no room")]}
    return {"status": "room", "reasons": [], "room": str(room_row.get("result"))}


def rules_add_from_overview(holding_row: dict | None, has_rules: bool) -> dict[str, Any]:
    """The same, for a list row that has only the overview's per-holding
    summary (the Watchlist): cooling-off is checked on the ticker's page."""
    if not has_rules:
        return {"status": "no_rules", "reasons": [], "room": None}
    if not holding_row:
        return {"status": "not_checked", "reasons": [], "room": None}
    room = holding_row.get("room_to_add") or {}
    amount, shares = room.get("amount_usd"), room.get("shares")
    if amount is None:
        return {"status": "unknown", "reasons": [str(room.get("missing")
                                                     or "room to add is not known")],
                "room": None}
    if amount > 0 and shares is None:
        return {"status": "unknown", "room": None,
                "reasons": ["the share count is not known on this page — open the ticker"]}
    if amount <= 0 or shares < 1:
        return {"status": "blocked", "reasons": [str(room.get("reason") or "no room")],
                "room": None}
    return {"status": "room", "reasons": [],
            "room": f"{holding_row.get('room_display')} (cooling-off is checked on its page)"}


# ─── the user's falsifier numbers beside the note's ────────────────────────────

_CMP = (r"at or above|at or below|at least|at most|no more than|no less than|less than|"
        r"more than|greater than|lower than|higher than|below|under|above|over|exceeds?|"
        r"reaches|falls? to|drops? to|rises? to|≥|≤|<|>")
_NUM = r"(?P<cur>\$)?(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>%|x\b|bps\b|[MBK]\b|million\b|billion\b)?"
_THRESH = re.compile(rf"(?:(?P<cmp>{_CMP})\s+)?~?{_NUM}", re.I)
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b")
_YEAR = re.compile(r"\b(?:fy|cy)?\s?((?:19|20)\d{2})\b", re.I)
_QTR = re.compile(r"\bq[1-4]\b(?:\s+(?:fy|cy)?\s?(?:19|20)\d{2})?", re.I)
_STOP = {"the", "a", "an", "of", "in", "on", "to", "for", "and", "or", "by", "its", "is", "are",
         "at", "than", "then", "that", "this", "with", "from", "if", "be", "as", "again", "new",
         "due", "report", "release", "quarter", "year", "fy", "cy", "next", "first", "two",
         "shows", "show", "any", "per", "vs", "it", "not", "no"}
_CMP_WORDS = set(re.findall(r"[a-z]+", _CMP.lower()))
_SPLIT = re.compile(r"\s+(?:or|and|but|while|unless)\s+|[;()]|,\s+(?=[a-z])", re.I)
LINE_WORD = {"upgrade_if": "upgrade", "downgrade_if": "downgrade", "proposed_triggers": "trigger"}


def _unit(m: re.Match) -> str:
    u = (m.group("unit") or "").lower()
    u = {"million": "m", "billion": "b"}.get(u, u)
    return ("$" if m.group("cur") else "") + u


def _value(m: re.Match) -> float:
    return float(m.group("num").replace(",", ""))


def _thresholds(text: str) -> list[re.Match]:
    """Numbers that state a level: with a unit, a currency sign or a
    comparison word. Dates, years and quarter numbers are not levels."""
    clean = _QTR.sub(lambda m: " " * len(m.group()), _DATE.sub(lambda m: " " * len(m.group()), text))
    out = []
    for m in _THRESH.finditer(clean):
        if not (m.group("unit") or m.group("cur") or m.group("cmp")):
            continue
        if not m.group("unit") and not m.group("cur") and _YEAR.fullmatch(m.group("num")):
            continue                                   # "below 2027" is not a level
        out.append(m)
    return out


def _phrase(text: str, m: re.Match) -> str:
    return " ".join(text[m.start():m.end()].split())


def _words(text: str) -> tuple[list[str], set[str]]:
    """(content words in order, years) — dates and quarter labels removed."""
    t = _QTR.sub(" ", _DATE.sub(" ", text.lower()))
    years = set(_YEAR.findall(t))
    t = _YEAR.sub(" ", t)
    t = _THRESH.sub(" ", t)
    words = [w for w in re.findall(r"[a-z][a-z'-]*", t)
             if w not in _STOP and w not in _CMP_WORDS and len(w) > 1]
    return words, years


def _same_word(a: str, b: str) -> bool:
    if a == b:
        return True
    n = min(len(a), len(b))
    return n >= 4 and a[:4] == b[:4]                  # guidance · guides · guided


def _about_the_same(f_words: list[str], f_years: set[str], clause: str) -> bool:
    c_words, c_years = _words(clause)
    if f_years and c_years and not (f_years & c_years):
        return False                                   # another year's figure
    if f_years and not c_years:
        return False                                   # the falsifier names a year; this does not
    hits = sum(1 for w in f_words if any(_same_word(w, c) for c in c_words))
    acronym = "".join(w[0] for w in f_words)
    if len(acronym) >= 3 and acronym in c_words:       # net revenue retention · NRR
        return True
    need = 2 if len(f_words) >= 2 else 1
    return hits >= need and hits * 2 >= len(f_words)


def align_thresholds(meta: dict | None, falsifiers: list[dict] | None) -> dict[str, Any]:
    """A copy of the note's condition lists with the user's falsifier number
    added wherever a line sets another number for the same event:

        … below 16% [your falsifier (id): below 20% · app's downgrade line: below 16%]

    A line is paired with a falsifier when it names the falsifier's id, or
    when one of its clauses is about the same thing (the falsifier's words,
    the same year when it names one) and carries a number in the same unit.
    Equal numbers are left alone. → {"upgrade_if", "downgrade_if",
    "proposed_triggers", "threshold_conflicts": [{list, index, falsifier_id,
    yours, apps, label}]} — lists absent from the note stay absent."""
    meta = meta or {}
    out: dict[str, Any] = {k: list(meta.get(k) or []) for k in LINE_WORD if k in meta}
    out["threshold_conflicts"] = []
    numbered = []
    for f in falsifiers or []:
        text = str((f or {}).get("text") or "")
        ms = _thresholds(text)
        if len(ms) != 1:                               # no level, or several: not guessed at
            continue
        words, years = _words(text)
        numbered.append({"id": f.get("id"), "m": ms[0], "text": text, "words": words,
                         "years": years, "unit": _unit(ms[0]), "value": _value(ms[0])})
    if not numbered:
        return out
    for key, word in LINE_WORD.items():
        for i, line in enumerate(out.get(key) or []):
            line = str(line)
            labels = []
            for f in numbered:
                fid = str(f["id"] or "")
                named = bool(fid) and re.search(rf"(?<![\w-]){re.escape(fid)}(?![\w-])", line, re.I)
                clauses = [line] if named else [c for c in _SPLIT.split(line) if c and c.strip()]
                found = None
                for c in clauses:
                    if not named and not _about_the_same(f["words"], f["years"], c):
                        continue
                    same_unit = [m for m in _thresholds(c) if _unit(m) == f["unit"]]
                    if not same_unit:
                        continue
                    if any(abs(_value(m) - f["value"]) < 1e-9 for m in same_unit):
                        found = None                   # the user's number is already there
                        break
                    found = (c, same_unit[0])
                    break
                if not found:
                    continue
                yours = _phrase(f["text"], f["m"])
                apps = _phrase(found[0], found[1])
                label = (f"your falsifier ({fid}): {yours} · app's {word} line: {apps}"
                         if fid else f"your falsifier: {yours} · app's {word} line: {apps}")
                labels.append(label)
                out["threshold_conflicts"].append(
                    {"list": key, "index": i, "falsifier_id": f["id"], "yours": yours,
                     "apps": apps, "label": label})
            if labels:
                out[key][i] = f"{line} [{'; '.join(labels)}]"
    return out


def apply_to_stance(stance: dict | None, holding: dict | None) -> list[dict]:
    """Annotate the shown stance's condition lists in place (its
    `research_meta` is replaced by a copy; the stored note is not touched).
    → the conflicts found."""
    if not stance or not isinstance(stance.get("research_meta"), dict):
        return []
    aligned = align_thresholds(stance["research_meta"], (holding or {}).get("falsifiers"))
    conflicts = aligned.pop("threshold_conflicts")
    if conflicts:
        stance["research_meta"] = {**stance["research_meta"], **aligned}
    stance["threshold_conflicts"] = conflicts
    return conflicts
