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

# Sensors that belong to one charger or load: {id: {"name": label, "sources": {input key: entity id}}}.
# The HEMS id is the identity; the name is only a label for the options form.
CHARGER_OPTIONS_KEY = "charger_sources"
CHARGER_KEY = "ev_chargers[].uid"
LOAD_OPTIONS_KEY = "load_sources"
LOAD_KEY = "loads[].id where kind = deferrable"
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


def _entry_inputs(contract: HemsContract, keyed_by: str) -> tuple[ContractInput, ...]:
    return tuple(
        item
        for item in contract.inputs.values()
        if item.definition.get("per_output_entry") is True
        and item.definition.get("keyed_by") == keyed_by
        and item.definition.get("client_status") != "not_sent"
    )


def charger_inputs(contract: HemsContract) -> tuple[ContractInput, ...]:
    """Return the inputs that the contract keys by charger uid and the client sends."""
    return _entry_inputs(contract, CHARGER_KEY)


def load_inputs(contract: HemsContract) -> tuple[ContractInput, ...]:
    """Return the inputs that the contract keys by load id and the client sends."""
    return _entry_inputs(contract, LOAD_KEY)


def _saved_entries(options: Mapping[str, Any], options_key: str) -> dict[str, dict[str, Any]]:
    stored = options.get(options_key)
    if not isinstance(stored, Mapping):
        return {}
    entries: dict[str, dict[str, Any]] = {}
    for entry_id, item in stored.items():
        sources = item.get("sources") if isinstance(item, Mapping) else None
        if not isinstance(entry_id, str) or not entry_id or not isinstance(sources, Mapping):
            continue
        selected = {
            key: entity for key, entity in sources.items() if isinstance(entity, str) and entity
        }
        if selected:
            name = item.get("name")
            entries[entry_id] = {
                "name": name if isinstance(name, str) and name else entry_id,
                "sources": selected,
            }
    return entries


def saved_chargers(options: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return well-formed saved charger selections, without entity lookup."""
    return _saved_entries(options, CHARGER_OPTIONS_KEY)


def saved_loads(options: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return well-formed saved load selections, without entity lookup."""
    return _saved_entries(options, LOAD_OPTIONS_KEY)


def _sources(saved: Mapping[str, Mapping[str, Any]], input_key: str) -> dict[str, str]:
    return {
        entry_id: item["sources"][input_key]
        for entry_id, item in saved.items()
        if input_key in item["sources"]
    }


def charger_sources(input_key: str, options: Mapping[str, Any]) -> dict[str, str]:
    """Return {uid: entity id} for one per-charger input."""
    return _sources(saved_chargers(options), input_key)


def load_sources(input_key: str, options: Mapping[str, Any]) -> dict[str, str]:
    """Return {load id: entity id} for one per-load input."""
    return _sources(saved_loads(options), input_key)


def _choices(
    listed: Iterable[Mapping[str, Any]] | None, id_field: str, saved: Mapping[str, Mapping[str, Any]]
) -> dict[str, str]:
    """Return {id: label} for listed entries and for saved ones that HEMS does not list right now.

    A temporary absence must never drop the sensors of a charger or load.
    """
    choices: dict[str, str] = {}
    for entry in listed or ():
        entry_id = entry.get(id_field)
        if isinstance(entry_id, str) and entry_id.strip():
            labels = (entry.get("name"), entry.get("id"), entry_id)
            choices[entry_id] = next(text for text in labels if isinstance(text, str) and text.strip())
    for entry_id, item in saved.items():
        choices.setdefault(entry_id, item["name"])
    return choices


def charger_choices(
    listed: Iterable[Mapping[str, Any]] | None, options: Mapping[str, Any]
) -> dict[str, str]:
    """Return {uid: label} for the chargers to configure."""
    return _choices(listed, "uid", saved_chargers(options))


def load_choices(
    listed: Iterable[Mapping[str, Any]] | None, options: Mapping[str, Any]
) -> dict[str, str]:
    """Return {load id: label} for the deferrable loads to configure."""
    return _choices(listed, "id", saved_loads(options))


def has_own_sensor(contract: HemsContract, uid: str, options: Mapping[str, Any]) -> bool:
    """Whether a sensor is saved for this charger that no household sensor stands in for."""
    return any(
        uid in charger_sources(item.key, options)
        for item in charger_inputs(contract)
        if "one_charger_input" not in item.definition
    )


def one_charger_source(
    contract: HemsContract, input_spec: ContractInput, options: Mapping[str, Any]
) -> str | None:
    """Return the household sensor that is this input's sensor in a home with one charger."""
    household = contract.input(input_spec.definition.get("one_charger_input", ""))
    return next(iter(selected_entities(household, options)), None) if household else None


def charger_form_inputs(
    contract: HemsContract, chargers: Mapping[str, str], sources: Mapping[str, str]
) -> tuple[ContractInput, ...]:
    """Return the inputs to ask for, without those that the first step covers for a single charger."""
    inputs = charger_inputs(contract)
    if len(chargers) > 1 or any(
        item.key in sources and "one_charger_input" in item.definition for item in inputs
    ):
        return inputs
    return tuple(item for item in inputs if "one_charger_input" not in item.definition)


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


def shared_sensor_error(
    options: Mapping[str, Any], chargers: Iterable[str], loads: Iterable[str]
) -> str | None:
    """Return the form error when two listed chargers or loads share a sensor that belongs to one."""
    for sources, listed, error in (
        (charger_sources("ev_cable_by_charger", options), set(chargers), "duplicate_charger_cable"),
        (load_sources("load_power", options), set(loads), "duplicate_load_power"),
    ):
        selected = [entity for entry_id, entity in sources.items() if entry_id in listed]
        if len(set(selected)) < len(selected):
            return error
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
    ] + [
        (input_spec, tuple(load_sources(input_spec.key, options).values()))
        for input_spec in load_inputs(contract)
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
