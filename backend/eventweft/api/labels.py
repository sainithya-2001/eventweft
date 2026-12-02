"""Labels for every number the API returns (requirements 10.1 and 12.3, design section 9).

A numeric field is `{"value": ..., "label": ...}` (and, where useful, `"unit"` and `"classification"`). The label says
what kind of number it is:

    observed         taken from BTS records or counted in them (delays, counts, control values, the control mean and band)
    modelled         produced by the simulation, or a parameter of it (run totals, rates, queue lengths, thresholds)
    attributed_model the excess the model attributes to the shock (M) and a modelled delay component
                     (`pre_t0_backlog`, `rotation_wait`, `outage_hold`, `capacity_queue`)
    attributed_data  the excess the data attributes to the incident (D, incident day minus the control mean), and a BTS
                     cause-code minute shown as an observed indicator (NAS delay, late aircraft)
    not_attributed   a BTS cause-code minute with no attribution (weather, carrier, security)
    residual         observed excess the model does not reproduce, or its signed error (R, E, percentage error)

A value that does not exist is `null` with its label. It is never 0.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

Label = Literal["observed", "modelled", "attributed_model", "attributed_data", "not_attributed", "residual"]
LABELS: tuple[str, ...] = ("observed", "modelled", "attributed_model", "attributed_data", "not_attributed", "residual")

MODELLED_COMPONENTS = ("pre_t0_backlog", "rotation_wait", "outage_hold", "capacity_queue")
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


def is_labelled(node: object) -> bool:
    return isinstance(node, dict) and "value" in node and node.get("label") in LABELS


def bare_numbers(node: object, path: str = "$") -> list[str]:
    """Paths of numbers that are not inside a labelled object. Empty when every numeric field is labelled."""
    if is_labelled(node):
        assert isinstance(node, dict)
        return [] if not isinstance(node["value"], (list, dict)) else bare_numbers(node["value"], path + ".value")
    if isinstance(node, bool) or node is None or isinstance(node, str):
        return []
    if isinstance(node, (int, float)):
        return [path]
    if isinstance(node, dict):
        return [p for k, v in node.items() for p in bare_numbers(v, f"{path}.{k}")]
    if isinstance(node, (list, tuple)):
        return [p for i, v in enumerate(node) for p in bare_numbers(v, f"{path}[{i}]")]
    return [path]
