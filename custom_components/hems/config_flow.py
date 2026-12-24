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
    LOAD_OPTIONS_KEY,
    charger_choices,
    charger_form_inputs,
    charger_inputs,
    charger_power_error,
    defaults_for_contract,
    is_selectable,
    load_choices,
    load_inputs,
    option_flag_key,
    option_key,
    saved_chargers,
    saved_loads,
    selection_errors,
    shared_sensor_error,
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


def entry_schema(inputs, sources):
    """Build the selectors for one charger or load from its contract inputs."""
    return vol.Schema(
        {
            optional_field(option_key(item.key), sources.get(item.key)): entity_selector(item)
            for item in inputs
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
        # Per options key: {id: label}, {id: {input key: entity id}} and the ids HEMS lists, None if unknown.
        self.names, self.sources, self.listed = {}, {}, {}
        # The (options key, id) of each charger and load still to show.
        self.pending = []

    async def async_step_init(self, user_input=None):
        contract = load_bundled_contract()
        if user_input is not None and not measurement_errors(contract, user_input):
            # Saving migrates legacy a9 names to contract-derived keys.  The
            # client only reads selected sources and publishes HEMS decisions.
            if not self.names:
                self._read_entries()
            self.selection = user_input
            self.pending = [(key, entry_id) for key, names in self.names.items() for entry_id in names]
            return self._next_entry(contract)
        return self._show_sources(
            contract, measurement_errors(contract, user_input) if user_input is not None else {}
        )

    def _read_entries(self):
        """Read the chargers and loads that HEMS lists and the sensors that are already saved for them."""
        options = self.config_entry.options
        runtime = getattr(self.config_entry, "runtime_data", None)
        chargers = runtime.chargers if runtime else None
        loads = runtime.loads if runtime else ()
        self.names = {
            CHARGER_OPTIONS_KEY: charger_choices(chargers and chargers.entries, options),
            LOAD_OPTIONS_KEY: load_choices(loads, options),
        }
        self.listed = {
            CHARGER_OPTIONS_KEY: chargers.listed if chargers and chargers.entries is not None else None,
            LOAD_OPTIONS_KEY: {load["id"] for load in loads} or None,
        }
        self.sources = {
            key: {entry_id: item["sources"] for entry_id, item in saved(options).items()}
            for key, saved in ((CHARGER_OPTIONS_KEY, saved_chargers), (LOAD_OPTIONS_KEY, saved_loads))
        }

    def _show_sources(self, contract, errors):
        """Show the first step, with what the user entered if a later step sends them back."""
        current = self.config_entry.options if self.selection is None else self.selection
        return self.async_show_form(
            step_id="init",
            data_schema=measurement_schema(contract, defaults_for_contract(contract, current)),
            errors=errors,
        )

    def _entry_form(self, contract, key, entry_id):
        """Return the step id and the inputs to ask for one charger or load."""
        listed = self.listed[key]
        unlisted = listed is not None and entry_id not in listed
        if key == LOAD_OPTIONS_KEY:
            return "unlisted_load" if unlisted else "load", load_inputs(contract)
        inputs = charger_form_inputs(contract, self.names[key], self.sources[key].get(entry_id, {}))
        if unlisted:
            return "unlisted_charger", inputs
        return "charger" if inputs == charger_inputs(contract) else "single_charger", inputs

    def _next_entry(self, contract):
        """Show the next charger or load, or save when there are none left."""
        if not self.pending:
            return self._save(contract)
        key, entry_id = self.pending[0]
        step_id, inputs = self._entry_form(contract, key, entry_id)
        names = self.names[key]
        return self.async_show_form(
            step_id=step_id,
            data_schema=entry_schema(inputs, self.sources[key].get(entry_id, {})),
            description_placeholders={
                "name": names[entry_id],
                "number": str(list(names).index(entry_id) + 1),
                "count": str(len(names)),
            },
            last_step=len(self.pending) == 1,
        )

    def _save(self, contract):
        options = dict(self.selection)
        for key, sources in self.sources.items():
            selected = {
                entry_id: {"name": self.names[key][entry_id], "sources": item}
                for entry_id, item in sources.items()
                if item
            }
            if selected:
                options[key] = selected
        chargers, loads = (self.listed[key] or () for key in (CHARGER_OPTIONS_KEY, LOAD_OPTIONS_KEY))
        error = charger_power_error(contract, options, chargers) or shared_sensor_error(
            options, chargers, loads
        )
        if error:
            # Any step can hold the sensor to change, so start over with everything kept.
            return self._show_sources(contract, {"base": error})
        return self.async_create_entry(title="", data=options)

    async def async_step_charger(self, user_input=None):
        """Store the sensors of one charger or load by its HEMS id and continue with the next."""
        contract = load_bundled_contract()
        if user_input is not None:
            key, entry_id = self.pending[0]
            _step_id, inputs = self._entry_form(contract, key, entry_id)
            self.sources[key][entry_id] = {
                item.key: user_input[option_key(item.key)]
                for item in inputs
                if user_input.get(option_key(item.key))
            }
            self.pending.pop(0)
        return self._next_entry(contract)

    # Home Assistant finds the texts and the handler of a step by its id.
    async_step_single_charger = async_step_charger
    async_step_unlisted_charger = async_step_charger
    async_step_load = async_step_charger
    async_step_unlisted_load = async_step_charger

    # This flow deliberately has no adapter/options step: local automations
    # consume the exposed decision and are solely responsible for execution.
