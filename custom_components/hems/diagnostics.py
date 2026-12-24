"""Intentionally small diagnostics: no keys, URL, entity IDs or raw responses."""

from .const import VERSION
from .telemetry_config import saved_chargers, saved_loads


async def async_get_config_entry_diagnostics(hass, entry):
    runtime = entry.runtime_data
    return {
        "version": VERSION,
        "execution": runtime.status,
        "error": runtime.error,
        "telemetry_enabled": runtime.telemetry_enabled,
        "invalid_fields": runtime.invalid,
        "decision_action": runtime.decision.action if runtime.decision else None,
        "last_success": runtime.last_success,
        "configured_fields": sorted(
            key.removeprefix("telemetry_")
            for key in runtime.options
            if key.startswith("telemetry_") and not key.endswith("_invert")
        ),
        "configured_charger_fields": [
            sorted(item["sources"]) for item in saved_chargers(runtime.options).values()
        ],
        "configured_load_fields": [
            sorted(item["sources"]) for item in saved_loads(runtime.options).values()
        ],
    }
