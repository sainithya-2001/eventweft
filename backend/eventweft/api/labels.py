"""Labels for every number the API returns (requirements 10.1 and 12.3, design section 9).

A numeric field is `{"value": ..., "label": ...}` (and, where useful, `"unit"` and `"classification"`). The label says
what kind of number it is: `observed`, `modelled`, `attributed_model`, `attributed_data`, `not_attributed` or `residual`.
`LABEL_MEANINGS` below is the one definition of what each label means, which numbers carry it, and how to describe them.
The MCP tool `explain_label` returns it unchanged.

One derived quantity is not one of the six: M / D, the share of the observed excess the model reproduces. The API does not
return it; the interface and the MCP What-if comparison do, with the derived label `m_over_d` (`DERIVED_LABEL_MEANINGS`).

A value that does not exist is `null` with its label. It is never 0.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

Label = Literal["observed", "modelled", "attributed_model", "attributed_data", "not_attributed", "residual"]
LABELS: tuple[str, ...] = ("observed", "modelled", "attributed_model", "attributed_data", "not_attributed", "residual")

MODELLED_COMPONENTS = ("pre_t0_backlog", "rotation_wait", "outage_hold", "capacity_queue")

@dataclass(frozen=True)
class LabelMeaning:
    meaning: str
    carried_by: str
    say: str
    avoid: str


LABEL_MEANINGS: Mapping[Label, LabelMeaning] = {
    "observed": LabelMeaning(
        meaning="Taken from BTS records or counted in them.",
        carried_by="flight delays and counts, control-day values, the control mean and its band, airport locations",
        say="'BTS records show', 'observed'",
        avoid="calling it modelled or attributed; it is what the data records, before any comparison",
    ),
    "modelled": LabelMeaning(
        meaning="Produced by the simulation under the frozen configuration, or a parameter of it.",
        carried_by="run totals, departure rates (a throughput proxy, not capacity), queue lengths, thresholds, What-if differences and gaps between source readings run as model inputs",
        say="'the model gives', 'modelled', 'in the frozen run'",
        avoid="presenting it as observed, or as a fact about what happened",
    ),
    "attributed_model": LabelMeaning(
        meaning="The excess the model associates with the ground stop: M = S_outage - S_no_outage, and its delay components (pre_t0_backlog, rotation_wait, outage_hold, capacity_queue).",
        carried_by="M and the modelled delay components",
        say="'the model attributes', 'modelled excess (M)'",
        avoid="presenting M as a proven effect of the outage; it is an attribution by a defined method",
    ),
    "attributed_data": LabelMeaning(
        meaning="The excess the data associates with the incident: D = incident day minus the control mean. BTS NAS and late-aircraft delay-category minutes, shown as observed indicators, also carry it.",
        carried_by="D, NAS delay and late-aircraft delay minutes",
        say="'observed excess over the control days (D)'",
        avoid="presenting D as a proven effect of the incident; it is a difference from matched control days",
    ),
    "not_attributed": LabelMeaning(
        meaning="A BTS delay-category minute (weather, carrier, security) that the attribution method does not assign to the incident.",
        carried_by="weather, carrier and security delay minutes",
        say="'recorded by BTS as weather (or carrier, security) delay'",
        avoid="adding it to D or M, or calling it part of the incident's impact",
    ),
    "residual": LabelMeaning(
        meaning="What the model does not reproduce: R = D - M, its signed error E = M - D, and the percentage error E / D. Positive R means the model under-reproduces.",
        carried_by="R, E and the percentage error",
        say="'the model is furthest off', 'residual (R)', 'not reproduced by the model'",
        avoid="calling R 'unexplained': it may reflect model limits, missing data, other operational factors or the control baseline",
    ),
}

DERIVED_LABELS: tuple[str, ...] = ("m_over_d",)
DERIVED_LABEL_MEANINGS: Mapping[str, LabelMeaning] = {
    "m_over_d": LabelMeaning(
        meaning="M / D over the summary window, total minutes: the share of the observed excess (D, attributed_data) that the model reproduces (M, attributed_model). A ratio of two labelled values, not one of the six labels. 1 - M / D is the share not reproduced.",
        carried_by="the baseline share in the What-if comparison and in the interface headline",
        say="'the model reproduces 80% of the observed excess (M / D)'",
        avoid="presenting it as the share of delay the outage produced; it compares two attributions",
    ),
}


CAUSE_LABELS: Mapping[str, Label] = {
    "CarrierDelay": "not_attributed",
    "WeatherDelay": "not_attributed",
    "SecurityDelay": "not_attributed",
    "NASDelay": "attributed_data",
    "LateAircraftDelay": "attributed_data",
}


def num(value: float | int | None, label: Label, unit: str | None = None, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"value": value, "label": label}
    if unit is not None:
        out["unit"] = unit
    out.update(extra)
    return out


def is_labelled(node: object, allowed: tuple[str, ...] = LABELS) -> bool:
    return isinstance(node, dict) and "value" in node and node.get("label") in allowed


def labels_used(node: object) -> list[str]:
    """The labels of every labelled number in `node`: the six in the order of LABELS, then any derived label."""
    found: set[str] = set()
    allowed = LABELS + DERIVED_LABELS

    def walk(n: object) -> None:
        if is_labelled(n, allowed):
            assert isinstance(n, dict)
            found.add(str(n["label"]))
            if isinstance(n["value"], (list, dict)):
                walk(n["value"])
            return
        if isinstance(n, dict):
            for v in n.values():
                walk(v)
        elif isinstance(n, (list, tuple)):
            for v in n:
                walk(v)

    walk(node)
    return [label for label in allowed if label in found]


def bare_numbers(node: object, path: str = "$", allowed: tuple[str, ...] = LABELS) -> list[str]:
    """Paths of numbers that are not inside a labelled object. Empty when every numeric field is labelled. `allowed` is
    the six labels; the MCP checks pass `LABELS + DERIVED_LABELS`."""
    if is_labelled(node, allowed):
        assert isinstance(node, dict)
        return [] if not isinstance(node["value"], (list, dict)) else bare_numbers(node["value"], path + ".value", allowed)
    if isinstance(node, bool) or node is None or isinstance(node, str):
        return []
    if isinstance(node, (int, float)):
        return [path]
    if isinstance(node, dict):
        return [p for k, v in node.items() for p in bare_numbers(v, f"{path}.{k}", allowed)]
    if isinstance(node, (list, tuple)):
        return [p for i, v in enumerate(node) for p in bare_numbers(v, f"{path}[{i}]", allowed)]
    return [path]
