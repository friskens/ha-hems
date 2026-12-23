"""Declarative telemetry selection helpers.

The contract owns input keys and meaning.  This module only maps those keys to
options-flow storage and validates a user's selection of existing HA entities.
It never evaluates contract expressions, creates a helper, or changes an
automation or a device.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .contract import ContractInput, HemsContract


OPTION_PREFIX = "telemetry_"

# Sensors that belong to one charger: {uid: {"name": label, "sources": {input key: entity id}}}.
# The HEMS uid is the identity; the name is only a label for the options form.
CHARGER_OPTIONS_KEY = "charger_sources"
CHARGER_KEY = "ev_chargers[].uid"
# Repair for a listed charger that the total would leave out.
CHARGER_POWER_ISSUE = "charger_power"

# These aliases retain existing a9 selections during the move to contract input
# keys.  They are intentionally one-way: newly saved options use only the
# contract-derived names.
LEGACY_ENTITY_KEYS = {
    "battery_soc": "soc_entity",
    "grid_power": "grid_entity",
    "battery_power": "battery_entity",
    "solar_sources": "solar_entities",
    "ev_power": "ev_power_entity",
    "ev_soc": "ev_soc_entity",
    "grid_meter_current_l1": "phase_l1_current_entity",
    "grid_meter_current_l2": "phase_l2_current_entity",
    "grid_meter_current_l3": "phase_l3_current_entity",
}


def option_key(input_key: str) -> str:
    """Return the stable persisted key for one contract input."""
    return f"{OPTION_PREFIX}{input_key}"


def option_flag_key(input_key: str, option: str) -> str:
    """Return a stable persisted key for a declared input option."""
    return f"{option_key(input_key)}_{option}"


def is_selectable(input_spec: ContractInput) -> bool:
    """Whether this input is one user-selected HA source.

    Per-output-entry fields describe data tied to a HEMS-owned load entry, not
    a single household sensor.  Asking the user for one global entity there
    would silently change the contract's meaning.
    """
    return input_spec.definition.get("per_output_entry") is not True


def charger_inputs(contract: HemsContract) -> tuple[ContractInput, ...]:
    """Return the inputs that the contract keys by charger uid and the client sends."""
    return tuple(
        item
        for item in contract.inputs.values()
        if item.definition.get("per_output_entry") is True
        and item.definition.get("keyed_by") == CHARGER_KEY
        and item.definition.get("client_status") != "not_sent"
    )


def saved_chargers(options: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return well-formed saved charger selections, without entity lookup."""
    stored = options.get(CHARGER_OPTIONS_KEY)
    if not isinstance(stored, Mapping):
        return {}
    chargers: dict[str, dict[str, Any]] = {}
    for uid, item in stored.items():
        sources = item.get("sources") if isinstance(item, Mapping) else None
        if not isinstance(uid, str) or not uid or not isinstance(sources, Mapping):
            continue
        selected = {
            key: entity for key, entity in sources.items() if isinstance(entity, str) and entity
        }
        if selected:
            name = item.get("name")
            chargers[uid] = {"name": name if isinstance(name, str) and name else uid, "sources": selected}
    return chargers


def charger_sources(input_key: str, options: Mapping[str, Any]) -> dict[str, str]:
    """Return {uid: entity id} for one per-charger input."""
    return {
        uid: item["sources"][input_key]
        for uid, item in saved_chargers(options).items()
        if input_key in item["sources"]
    }


def charger_choices(
    listed: Iterable[Mapping[str, Any]] | None, options: Mapping[str, Any]
) -> dict[str, str]:
    """Return {uid: label} for the chargers to configure, or nothing for a single charger.

    One charger is covered by the ordinary EV selections.  A saved charger that
    HEMS does not list right now is kept, so a temporary absence never drops
    its sensors.
    """
    choices: dict[str, str] = {}
    for entry in listed or ():
        uid = entry.get("uid")
        if isinstance(uid, str) and uid.strip():
            labels = (entry.get("name"), entry.get("id"), uid)
            choices[uid] = next(text for text in labels if isinstance(text, str) and text.strip())
    saved = saved_chargers(options)
    if len(choices) < 2 and not saved:
        return {}
    for uid, item in saved.items():
        choices.setdefault(uid, item["name"])
    return choices


def total_rule(contract: HemsContract, input_key: str) -> Mapping[str, Any] | None:
    """Return the contract rule that totals a per-charger input, if it has one."""
    rules = contract.raw.get("rules", {})
    for rule in rules.values() if isinstance(rules, Mapping) else ():
        if (
            isinstance(rule, Mapping)
            and isinstance(rule.get("field"), str)
            and isinstance(rule.get("expression"), str)
            and isinstance(rule.get("applies_to"), tuple)
            and input_key in rule["applies_to"]
        ):
            return rule
    return None


def total_is_selected(contract: HemsContract, rule: Mapping[str, Any], options: Mapping[str, Any]) -> bool:
    """Whether the user selected a sensor for the total itself."""
    total = contract.input(rule.get("unless_selected", ""))
    return total is not None and bool(selected_entities(total, options))


def incomplete_charger_totals(
    contract: HemsContract, options: Mapping[str, Any], listed: Iterable[str]
) -> set[str]:
    """Return per-charger inputs whose total would leave out a listed charger."""
    listed = set(listed)
    incomplete = set()
    for input_spec in charger_inputs(contract):
        rule = total_rule(contract, input_spec.key)
        if rule is None or total_is_selected(contract, rule, options):
            continue
        selected = charger_sources(input_spec.key, options)
        if selected and listed - selected.keys():
            incomplete.add(input_spec.key)
    return incomplete


def charger_power_error(
    contract: HemsContract, options: Mapping[str, Any], listed: Iterable[str]
) -> str | None:
    """Return the form error for power sensors that cannot add up, if any."""
    listed = set(listed)
    if incomplete_charger_totals(contract, options, listed):
        return "incomplete_charger_power"
    for input_spec in charger_inputs(contract):
        rule = total_rule(contract, input_spec.key)
        if rule is None:
            continue
        sources = [
            entity for uid, entity in charger_sources(input_spec.key, options).items() if uid in listed
        ]
        total = contract.input(rule.get("unless_selected", ""))
        reused = total is not None and len(sources) > 1 and set(selected_entities(total, options)) & set(sources)
        if reused or len(set(sources)) < len(sources):
            return "duplicate_charger_power"
    return None


def defaults_for_contract(contract: HemsContract, existing: Mapping[str, Any]) -> dict[str, Any]:
    """Map current or a9 options to contract-derived option keys.

    Unknown options are ignored.  They may be owned by another version of the
    integration, and copying them would make a downloaded contract executable
    by accident.
    """
    defaults: dict[str, Any] = {}
    for input_spec in contract.inputs.values():
        if not is_selectable(input_spec):
            continue
        key = option_key(input_spec.key)
        value = existing.get(key, existing.get(LEGACY_ENTITY_KEYS.get(input_spec.key, "")))
        if input_spec.multiple:
            defaults[key] = list(value) if isinstance(value, (list, tuple)) else []
        elif isinstance(value, str) and value:
            defaults[key] = value
        for option in input_spec.options:
            flag = option_flag_key(input_spec.key, option)
            legacy = f"invert_{input_spec.field}"
            defaults[flag] = bool(existing.get(flag, existing.get(legacy, False)))
    return defaults


def selected_entities(input_spec: ContractInput, options: Mapping[str, Any]) -> tuple[str, ...]:
    """Return well-formed current or legacy entity IDs, without lookup.

    Existing installations retain their a9 selection until the user next saves
    Options.  Validation must see the same fallback as the collector; otherwise
    a working upgraded entry raises misleading Repairs on every exchange.
    """
    selected = options.get(
        option_key(input_spec.key), options.get(LEGACY_ENTITY_KEYS.get(input_spec.key, ""))
    )
    values = selected if input_spec.multiple else (selected,)
    if not isinstance(values, (tuple, list)):
        return ()
    return tuple(value for value in values if isinstance(value, str) and value)


def selection_errors(contract: HemsContract, options: Mapping[str, Any]) -> dict[str, str]:
    """Validate required/multiple/group shape before an entry is saved."""
    errors: dict[str, str] = {}
    groups: dict[str, list[ContractInput]] = {}
    for input_spec in contract.inputs.values():
        if not is_selectable(input_spec):
            continue
        selected = selected_entities(input_spec, options)
        if input_spec.required and not selected:
            errors[input_spec.key] = "required"
        if input_spec.group:
            groups.setdefault(input_spec.group, []).append(input_spec)
    for members in groups.values():
        configured = [bool(selected_entities(member, options)) for member in members]
        if any(configured) and not all(configured):
            for member in members:
                errors[member.key] = "incomplete_group"
    return errors


@dataclass(frozen=True)
class SelectedState:
    """The limited state metadata needed to validate a saved selection."""

    entity_id: str
    domain: str
    device_class: str | None
    unit: str | None


def invalid_configured_inputs(
    contract: HemsContract,
    options: Mapping[str, Any],
    lookup: Callable[[str], SelectedState | None],
) -> set[str]:
    """Find broken saved selections, never transient stale readings.

    A source reporting late is still structurally valid and must not create a
    Repair.  Freshness is handled by telemetry exchange, not this function.
    """
    invalid = set(selection_errors(contract, options))
    selected = [
        (input_spec, selected_entities(input_spec, options))
        for input_spec in contract.inputs.values()
        if is_selectable(input_spec)
    ] + [
        (input_spec, tuple(charger_sources(input_spec.key, options).values()))
        for input_spec in charger_inputs(contract)
    ]
    for input_spec, entities in selected:
        for entity_id in entities:
            state = lookup(entity_id)
            if state is None or state.domain != input_spec.domain:
                invalid.add(input_spec.key)
                break
            if input_spec.device_class and state.device_class != input_spec.device_class:
                invalid.add(input_spec.key)
                break
            if input_spec.units and state.unit not in input_spec.units:
                invalid.add(input_spec.key)
                break
    return invalid


def known_input_keys(contract: HemsContract) -> Iterable[str]:
    """Return only contract-validated keys for Repair cleanup."""
    return contract.inputs.keys()
