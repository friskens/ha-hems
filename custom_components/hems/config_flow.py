"""UI-only configuration. Creating an entry never sends fabricated measurements."""

import hashlib
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import DOMAIN
from .contract import load_bundled_contract
from .protocol import ProtocolError, endpoint
from .telemetry_config import (
    CHARGER_OPTIONS_KEY,
    charger_choices,
    charger_inputs,
    charger_power_error,
    defaults_for_contract,
    is_selectable,
    option_flag_key,
    option_key,
    saved_chargers,
    selection_errors,
)


def entity_selector(input_spec):
    """Build the entity selector for one contract input."""
    config = {"domain": input_spec.domain, "multiple": input_spec.multiple}
    if input_spec.device_class:
        config["device_class"] = input_spec.device_class
    return selector.EntitySelector(selector.EntitySelectorConfig(**config))


def optional_field(key, value):
    """Suggest a saved optional value; a default would return when the user clears it."""
    return vol.Optional(key, description={"suggested_value": value})


def measurement_schema(contract, defaults):
    """Build selectors from validated contract inputs, never rule expressions.

    Home Assistant's entity selector supports domain and device class filters.
    Units remain a runtime/configuration validation because the selector API has
    no unit filter; a wrong saved source produces a Repair, not a stale-data
    warning.
    """
    schema = {}
    for input_spec in contract.inputs.values():
        if not is_selectable(input_spec):
            continue
        key = option_key(input_spec.key)
        default = defaults.get(key, [] if input_spec.multiple else None)
        if not input_spec.required:
            field = optional_field(key, default)
        elif default is not None:
            field = vol.Required(key, default=default)
        else:
            field = vol.Required(key)
        schema[field] = entity_selector(input_spec)
        for option in input_spec.options:
            flag = option_flag_key(input_spec.key, option)
            schema[vol.Optional(flag, default=defaults.get(flag, False))] = bool
    return vol.Schema(schema)


def charger_schema(contract, sources):
    """Build the selectors for one charger from the contract's per-charger inputs."""
    return vol.Schema(
        {
            optional_field(option_key(item.key), sources.get(item.key)): entity_selector(item)
            for item in charger_inputs(contract)
        }
    )


def measurement_errors(contract, data):
    """Return one translated form error for a malformed selection shape."""
    return {"base": "invalid_measurements"} if selection_errors(contract, data) else {}



class HemsConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                user_input["endpoint"] = endpoint(user_input["endpoint"])
                if not user_input["api_key"].strip():
                    raise ProtocolError("invalid_key")
            except ProtocolError as err:
                errors["base"] = str(err)
            else:
                # One controller per endpoint. Avoid two writers using different keys.
                await self.async_set_unique_id(hashlib.sha256(user_input["endpoint"].encode()).hexdigest())
                self._abort_if_unique_id_configured()
                self.connection = user_input
                return await self.async_step_measurements()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("name", default="HEMS"): str,
                    vol.Required("endpoint"): str,
                    vol.Required("api_key"): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_measurements(self, user_input=None):
        contract = load_bundled_contract()
        if user_input is not None and not measurement_errors(contract, user_input):
            return self.async_create_entry(
                title=self.connection["name"], data=self.connection, options=user_input
            )
        return self.async_show_form(
            step_id="measurements",
            data_schema=measurement_schema(contract, defaults_for_contract(contract, {})),
            errors=measurement_errors(contract, user_input) if user_input is not None else {},
        )
    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        if user_input and user_input.get("api_key", "").strip():
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=user_input)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required("api_key"): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
        )
    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return HemsOptionsFlow()


class HemsOptionsFlow(config_entries.OptionsFlow):
    def __init__(self):
        self.selection = None
        # {uid: label}, {uid: {input key: entity id}} and the uids still to show.
        self.chargers, self.sources, self.pending = {}, None, []
        self.listed = None

    async def async_step_init(self, user_input=None):
        contract = load_bundled_contract()
        if user_input is not None and not measurement_errors(contract, user_input):
            # Saving migrates legacy a9 names to contract-derived keys.  The
            # client only reads selected sources and publishes HEMS decisions.
            if self.sources is None:
                runtime = getattr(self.config_entry, "runtime_data", None)
                state = runtime.chargers if runtime else None
                self.chargers = charger_choices(state and state.entries, self.config_entry.options)
                self.listed = state.listed if state and state.entries is not None else None
                self.sources = {
                    uid: item["sources"] for uid, item in saved_chargers(self.config_entry.options).items()
                }
            if not self.chargers:
                return self.async_create_entry(title="", data=user_input)
            self.selection = user_input
            self.pending = list(self.chargers)
            return await self.async_step_charger()
        return self._show_sources(
            contract, measurement_errors(contract, user_input) if user_input is not None else {}
        )

    def _show_sources(self, contract, errors):
        """Show the first step, with what the user entered if a later step sends them back."""
        current = self.config_entry.options if self.selection is None else self.selection
        return self.async_show_form(
            step_id="init",
            data_schema=measurement_schema(contract, defaults_for_contract(contract, current)),
            errors=errors,
        )

    async def async_step_charger(self, user_input=None):
        """Select the sensors of one charger at a time, stored by HEMS uid."""
        contract = load_bundled_contract()
        if user_input is not None:
            self.sources[self.pending.pop(0)] = {
                item.key: user_input[option_key(item.key)]
                for item in charger_inputs(contract)
                if user_input.get(option_key(item.key))
            }
            if not self.pending:
                options = {
                    **self.selection,
                    CHARGER_OPTIONS_KEY: {
                        uid: {"name": self.chargers[uid], "sources": sources}
                        for uid, sources in self.sources.items()
                        if sources
                    },
                }
                if error := charger_power_error(contract, options, self.listed or ()):
                    # Either step can hold the sensor to change, so start over with everything kept.
                    return self._show_sources(contract, {"base": error})
                return self.async_create_entry(title="", data=options)
        uid = self.pending[0]
        unlisted = self.listed is not None and uid not in self.listed
        return self.async_show_form(
            step_id="unlisted_charger" if unlisted else "charger",
            data_schema=charger_schema(contract, self.sources.get(uid, {})),
            description_placeholders={
                "charger": self.chargers[uid],
                "number": str(len(self.chargers) - len(self.pending) + 1),
                "count": str(len(self.chargers)),
            },
            last_step=len(self.pending) == 1,
        )

    async def async_step_unlisted_charger(self, user_input=None):
        """The same selection for a saved charger that HEMS does not list right now."""
        return await self.async_step_charger(user_input)

    # This flow deliberately has no adapter/options step: local automations
    # consume the exposed decision and are solely responsible for execution.
