"""Python port of `frontend/lib/whatif.ts`: the frozen response variants compared with the baseline (design section 5.3).

A response variant has the baseline's rate table and different ground-stop windows. The rate variants change calibration,
not the response, so they are left out. Every number comes from the records: M from each record's window totals, the
earlier-lift minutes from the two candidate end times, the staggered minutes from the variant's windows.

The port follows the TypeScript line for line, so the two give equal values from equal records:

- `Math.round` rounds halves up; `js_round` does the same (Python's `round` rounds halves to even).
- Times are compared as UTC milliseconds, as `Date.getTime` gives them.
- `sorted` is stable, as `Array.prototype.sort` is.

`frontend/test/fixtures/what-if-expected.json` holds the expected result; both implementations are tested against it.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from eventweft.api.labels import num

MINUTE_MS = 60_000
METRIC = "total_excess_departure_delay_minutes"
BASELINE_SHARE_UNIT = "fraction of baseline M"  # frontend/lib/format.ts BASELINE_SHARE_UNIT
SHARE_UNIT = "fraction (M / D)"  # frontend/lib/format.ts SHARE_UNIT
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def js_round(x: float) -> int:
    """`Math.round`: halves round up, towards positive infinity."""
    return math.floor(x + 0.5)


def ms(iso: str) -> int:
    """UTC milliseconds of an ISO time, as `new Date(iso).getTime()`."""
    parsed = datetime.fromisoformat(iso)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return (parsed - _EPOCH) // timedelta(milliseconds=1)


@dataclass
class Card:
    variant: str
    kind: str
    title: str
    body_before: str
    minutes: dict[str, Any] | None
    body_after: str
    time: str | None
    time_note: str
    M: dict[str, Any]
    difference: dict[str, Any]
    difference_share: dict[str, Any]
    per_minute: dict[str, Any] | None


@dataclass
class WhatIf:
    cards: list[Card] = field(default_factory=list)
    share: dict[str, Any] = field(default_factory=dict)


def _windows(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    gs = record.get("ground_stop")
    return list(gs.get("windows", [])) if gs else []


def _same_windows(a: Sequence[Mapping[str, Any]], b: Sequence[Mapping[str, Any]]) -> bool:
    def key(w: Mapping[str, Any]) -> str:
        return f"{w['start_utc']}/{w['end_utc']}/{','.join(w.get('airport_codes') or [])}"

    return "|".join(sorted(key(w) for w in a)) == "|".join(sorted(key(w) for w in b))


def _in_description_order(codes: Sequence[str], description: str | None) -> list[str]:
    text = description or ""

    def position(code: str) -> int:
        i = text.find(code)
        return 10**9 if i < 0 else i

    return sorted(codes, key=position)


def _join_and(items: Sequence[str]) -> str:
    if len(items) <= 1:
        return items[0] if items else ""
    return f"{', '.join(items[:-1])} and {items[-1]}"


def reproduced_share(position: Mapping[str, Any]) -> dict[str, Any]:
    """`reproducedShare` (frontend/lib/headline.ts): M / D over the window, total minutes. Undefined when D is 0 or missing.
    It is a ratio of two labelled values, not one of the six labels; it carries the frontend's derived label `m_over_d`."""
    h = position["headline"][METRIC]
    m, d = h["M"]["value"], h["D"]["value"]
    value = None if m is None or d is None or d == 0 else m / d
    return {"value": value, "label": "m_over_d", "unit": SHARE_UNIT}


def what_if(records: Sequence[Mapping[str, Any]], incident: Mapping[str, Any] | None) -> WhatIf | None:
    """`whatIfOf`: one card per response variant, in the records' order, and the baseline share M / D."""
    baseline = next((r for r in records if r["variant"] == "baseline"), None)
    if baseline is None:
        return None
    base_m = baseline["positions"]["included"]["headline"][METRIC]["M"]
    base_windows = _windows(baseline)
    if not base_windows:
        return None
    base_end = max(ms(w["end_utc"]) for w in base_windows)
    cards: list[Card] = []
    for r in records:
        windows = _windows(r)
        if r["variant"] == "baseline" or r.get("rate_table") != baseline.get("rate_table") or not windows or _same_windows(windows, base_windows):
            continue
        m = r["positions"]["included"]["headline"][METRIC]["M"]
        diff = None if base_m["value"] is None or m["value"] is None else base_m["value"] - m["value"]
        card = Card(
            variant=r["variant"], kind="other", title=r.get("description") or r["variant"], body_before="", minutes=None,
            body_after="", time=None, time_note="", M=m,
            difference=num(diff, "modelled", "minutes"),
            difference_share=num(None if diff is None or not base_m["value"] else diff / base_m["value"], "modelled", BASELINE_SHARE_UNIT),
            per_minute=None,
        )  # fmt: skip
        partial = [w for w in windows if w.get("airport_codes")]
        if len(windows) == 1 and not windows[0].get("airport_codes"):
            # the whole stop ends at a different time: name it by the candidate whose end reading it is
            end = windows[0]["end_utc"]
            earlier = js_round((base_end - ms(end)) / MINUTE_MS)
            gs = (incident or {}).get("ground_stop") or {}
            candidate = next((c for c in gs.get("candidates", []) if c.get("end") and c["end"].get("model_reading_utc") == end), None)
            selected_end = (gs.get("selected") or {}).get("end_utc")
            # the minutes come from the two candidate end times when both are known, else from the windows
            minutes = js_round((ms(selected_end) - ms(candidate["end"]["model_reading_utc"])) / MINUTE_MS) if candidate and selected_end else earlier
            card.kind = "earlier_lift" if minutes > 0 else "other"
            card.title = "Stop lifted earlier" if minutes > 0 else "Stop lifted later"
            card.body_before = "Lifted "
            card.minutes = num(abs(minutes), "modelled", "minutes")
            card.body_after = " earlier than the baseline." if minutes > 0 else " later than the baseline."
            card.time = end
            if candidate:
                label = re.sub(r"statements$", "statement", re.sub(r"^S\d+\s+", "", candidate["label"]), flags=re.IGNORECASE)
                card.time_note = f"the {label} time"
            if minutes > 0 and diff is not None:
                card.per_minute = num(js_round(diff / minutes / 100) * 100, "modelled", "minutes")
        elif partial:
            # some airports are released earlier than the rest
            rest = next((w for w in windows if not w.get("airport_codes")), None)
            early = partial[0]
            codes = _in_description_order(early["airport_codes"], r.get("description"))
            shift = None if rest is None else js_round((ms(rest["end_utc"]) - ms(early["end_utc"])) / MINUTE_MS)
            card.kind = "staggered_release"
            card.title = f"{_join_and(codes)} released before the other airports"
            card.body_before = "Released "
            card.minutes = None if shift is None else num(shift, "modelled", "minutes")
            card.body_after = " before the other airports."
            card.time = early["end_utc"]
            card.time_note = ""
        cards.append(card)
    return WhatIf(cards=cards, share=reproduced_share(baseline["positions"]["included"]))


CAMEL = {"body_before": "bodyBefore", "body_after": "bodyAfter", "time_note": "timeNote",
         "difference_share": "differenceShare", "per_minute": "perMinute"}  # fmt: skip


def as_frontend(w: WhatIf) -> dict[str, Any]:
    """The result with the frontend's field names, for the shared expected-values file."""
    return {
        "cards": [{CAMEL.get(k, k): v for k, v in vars(c).items()} for c in w.cards],
        "share": w.share,
    }
