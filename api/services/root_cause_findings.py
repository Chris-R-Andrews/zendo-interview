"""The words of a root cause analysis: the short summary, and the findings
shown above it. Both name tenants and places with the same functions, so they
always agree."""
from __future__ import annotations

from collections import defaultdict

from api.schemas import Finding, LoadStep, RackChange, RootCauseAnalysis, StepGroupChange

DOMINANT_TENANT_SHARE = 0.8
MAX_NAMED = 2
NOTABLE_OTHER_CHANGE_KW = 1.0
HOT_RACK_PCT = 80.0


def summarise(a: RootCauseAnalysis) -> str:
    """A short plain-text summary of the analysis."""
    if a.steps:
        return " ".join(_rise_sentences(a))
    return " ".join(_no_rise_sentences(a))


def findings(a: RootCauseAnalysis) -> list[Finding]:
    """The key results as four labelled findings. After a rise: when, how much,
    which racks and whose. Without a rise: what the current load is made of."""
    if a.steps:
        return [_when(a), _how_much(a), _which_racks(a), _whose(a)]
    return [_no_rise(a), _load(a), _largest_tenant(a), _largest_place_and_hot_racks(a)]


def _rise_sentences(a: RootCauseAnalysis) -> list[str]:
    sentences = [_when_and_how_much_sentence(a)]
    abnormal = _abnormal_racks(a)
    if not abnormal:
        sentences.append(
            "No rack is outside its normal range: the increase is consistent with routine "
            "variation across the racks beneath this device."
        )
        return sentences
    sentences.append(_abnormal_racks_sentence(a))
    other_racks = len(a.racks) - len(abnormal)
    if other_racks and abs(a.other_change_kw) >= NOTABLE_OTHER_CHANGE_KW:
        subject = "The other rack" if other_racks == 1 else f"The other {other_racks} racks"
        sentences.append(f"{subject} changed by {_signed_kw(a.other_change_kw)}.")
    return sentences


def _when_and_how_much_sentence(a: RootCauseAnalysis) -> str:
    how_much = f"Load increased {_kw(a.change_kw)} ({a.baseline_pct:.0f}% → {a.current_pct:.0f}% of capacity)"
    if len(a.steps) == 1:
        return f"{how_much} from {a.steps[0].onset:%H:%M} UTC."
    each_step = [f"{_signed_kw(step.change_kw)} from {step.onset:%H:%M} UTC{_whose_step(step, a.downstream_kind)}" for step in a.steps]
    return f"{how_much} in {len(a.steps)} steps: {_join_with_and(each_step)}."


def _abnormal_racks_sentence(a: RootCauseAnalysis) -> str:
    count = a.abnormal_rack_count
    if count == 1:
        subject = "1 rack above its normal range accounts for"
    else:
        subject = f"{count} racks above their normal range account for"
    where = [_responsible_tenants(a)]
    places = _responsible_places(a)
    if places:
        where.append(places)
    return f"{subject} {_signed_kw(a.abnormal_change_kw)}: {', '.join(where)}."


def _no_rise_sentences(a: RootCauseAnalysis) -> list[str]:
    sentences = [
        f"No significant load increase in the last {a.lookback_hours:g} h.",
        f"Load at {a.analysed_at:%H:%M} UTC: {_kw(a.current_kw)} ({a.current_pct:.0f}% of capacity).",
    ]
    if a.by_tenant:
        shares = ", ".join(f"{group.key} {group.load_share_pct:.0f}%" for group in a.by_tenant)
        sentences.append(f"Current load by tenant: {shares}.")
    if a.downstream_kind and a.by_downstream:
        largest = a.by_downstream[0]
        sentences.append(f"Largest {a.downstream_kind}: {largest.key}, {largest.load_share_pct:.0f}% of the load.")
    hot_racks = _hot_racks(a)
    if hot_racks:
        sentences.append(_hot_racks_sentence(hot_racks))
    return sentences


def _hot_racks_sentence(hot_racks: list[RackChange]) -> str:
    if len(hot_racks) == 1:
        subject = f"1 rack is above {HOT_RACK_PCT:.0f}% of its own rating"
    else:
        subject = f"{len(hot_racks)} racks are above {HOT_RACK_PCT:.0f}% of their own rating"
    if len(hot_racks) > MAX_NAMED:
        return f"{subject}."
    names = [rack.rack_name or f"rack {rack.rack_id}" for rack in hot_racks]
    return f"{subject}: {_join_with_and(names)}."


def _when(a: RootCauseAnalysis) -> Finding:
    first_onset = f"{a.steps[0].onset:%H:%M}"
    if len(a.steps) == 1:
        baseline = f"{a.baseline_start:%H:%M}–{a.baseline_end:%H:%M}"
        return Finding(label="When", value=f"{first_onset} UTC", detail=f"Baseline {baseline}")
    each_step = [f"{_signed_kw(step.change_kw)} at {step.onset:%H:%M}{_whose_step(step, a.downstream_kind)}" for step in a.steps]
    return Finding(
        label="When", value=f"{len(a.steps)} steps from {first_onset} UTC", detail=", ".join(each_step)
    )


def _how_much(a: RootCauseAnalysis) -> Finding:
    return Finding(
        label="Rise",
        value=_signed_kw(a.change_kw),
        detail=f"{a.baseline_pct:.0f}% → {a.current_pct:.0f}% of capacity",
    )


def _which_racks(a: RootCauseAnalysis) -> Finding:
    count = a.abnormal_rack_count
    if count == 0:
        return Finding(label="Cause", value="No rack above normal range", detail="Routine variation across racks")
    return Finding(
        label="Cause",
        value=f"{count} {'rack' if count == 1 else 'racks'} above normal range",
        detail=f"{_signed_kw(a.abnormal_change_kw)}; other racks {_signed_kw(a.other_change_kw)}",
        alert=True,
    )


def _whose(a: RootCauseAnalysis) -> Finding:
    if a.abnormal_rack_count == 0:
        largest = a.by_tenant[0] if a.by_tenant else None
        return Finding(
            label="Largest change",
            value=largest.key if largest else "—",
            detail=_signed_kw(largest.change_kw) if largest else "",
        )
    places = _responsible_places(a)
    if places is None:
        return Finding(label="Tenant", value=_responsible_tenants(a), detail="")
    return Finding(label=f"Tenant and {a.downstream_kind}", value=_responsible_tenants(a), detail=places)


def _no_rise(a: RootCauseAnalysis) -> Finding:
    return Finding(label="Rise", value="None significant", detail=f"In the last {a.lookback_hours:g} h")


def _load(a: RootCauseAnalysis) -> Finding:
    return Finding(
        label=f"Load at {a.analysed_at:%H:%M} UTC",
        value=_kw(a.current_kw),
        detail=f"{a.current_pct:.0f}% of capacity",
    )


def _largest_tenant(a: RootCauseAnalysis) -> Finding:
    if not a.by_tenant:
        return Finding(label="Largest tenant", value="—", detail="")
    largest = a.by_tenant[0]
    return Finding(label="Largest tenant", value=largest.key, detail=f"{largest.load_share_pct:.0f}% of the load")


def _largest_place_and_hot_racks(a: RootCauseAnalysis) -> Finding:
    hot_count = len(_hot_racks(a))
    hot_text = f"{hot_count} {'rack' if hot_count == 1 else 'racks'} above {HOT_RACK_PCT:.0f}% of rating"
    if not a.by_downstream:
        return Finding(
            label=f"Racks above {HOT_RACK_PCT:.0f}% of rating", value=str(hot_count), detail="", alert=hot_count > 0
        )
    largest = a.by_downstream[0]
    return Finding(
        label=f"Largest {a.downstream_kind}",
        value=largest.key,
        detail=f"{largest.load_share_pct:.0f}% of the load · {hot_text}",
        alert=hot_count > 0,
    )


def _whose_step(step: LoadStep, downstream_kind: str | None) -> str:
    """The tenants and places behind one step, in brackets, e.g.
    " (Helix AI, D-PDU-07)". Empty if nothing rose."""
    named = [_main_contributors(step.by_tenant, "tenants")]
    if downstream_kind:
        named.append(_main_contributors(step.by_downstream, f"{downstream_kind}s"))
    named = [names for names in named if names]
    return f" ({', '.join(named)})" if named else ""


def _main_contributors(changes: list[StepGroupChange], plural: str) -> str | None:
    """The fewest groups that together make up 80% of a step's rise, e.g.
    "Helix AI" or "3 tenants". None if nothing rose."""
    rises = [change for change in changes if change.change_kw > 0]
    total_rise_kw = sum(change.change_kw for change in rises)
    if total_rise_kw <= 0:
        return None
    named = []
    covered_kw = 0.0
    for change in rises:
        named.append(change.key)
        covered_kw += change.change_kw
        if covered_kw >= DOMINANT_TENANT_SHARE * total_rise_kw:
            break
    return _names_or_count(named, plural)


def _responsible_tenants(a: RootCauseAnalysis) -> str:
    """The tenant behind most of the abnormal racks' change, or else every
    tenant with an abnormal rack (or how many there are, if more than two)."""
    abnormal = _abnormal_racks(a)
    dominant = _dominant_tenant(abnormal)
    if dominant:
        return dominant
    tenants = sorted({_tenant_of(rack) for rack in abnormal})
    return _names_or_count(tenants, "tenants")


def _responsible_places(a: RootCauseAnalysis) -> str | None:
    """The devices or rows below this device that have abnormal racks. None if
    this device has nothing below it to group by."""
    if not a.downstream_kind:
        return None
    places = [group.key for group in a.by_downstream if group.abnormal_rack_count > 0]
    return _names_or_count(places, f"{a.downstream_kind}s")


def _dominant_tenant(racks: list[RackChange]) -> str | None:
    """The tenant responsible for at least 80% of the racks' change, if any."""
    change_by_tenant: dict[str, float] = defaultdict(float)
    for rack in racks:
        change_by_tenant[_tenant_of(rack)] += rack.change_kw
    total_kw = sum(change_by_tenant.values())
    if total_kw <= 0:
        return None
    tenant, tenant_kw = max(change_by_tenant.items(), key=lambda item: item[1])
    return tenant if tenant_kw / total_kw >= DOMINANT_TENANT_SHARE else None


def _abnormal_racks(a: RootCauseAnalysis) -> list[RackChange]:
    return [rack for rack in a.racks if rack.abnormal]


def _hot_racks(a: RootCauseAnalysis) -> list[RackChange]:
    return [rack for rack in a.racks if rack.current_pct_of_capacity > HOT_RACK_PCT]


def _tenant_of(rack: RackChange) -> str:
    return rack.client_name or "Unassigned"


def _names_or_count(names: list[str], plural: str) -> str:
    if not names:
        return "—"
    return _join_with_and(names) if len(names) <= MAX_NAMED else f"{len(names)} {plural}"


def _join_with_and(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} and {items[-1]}"


def _kw(kw: float) -> str:
    return f"{kw:,.1f} kW"


def _signed_kw(kw: float) -> str:
    sign = "+" if kw >= 0 else "−"
    return f"{sign}{abs(kw):,.1f} kW"
