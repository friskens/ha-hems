"""Optional cable state per charger, and power and one reading per deferrable load."""

import json

import pytest

from custom_components.hems.contract import ContractError, bundled_contract_path, load_bundled_contract, parse_contract
from custom_components.hems.measurements import (
    ChargerState,
    Observation,
    collect_per_charger,
    collect_per_load,
)
from custom_components.hems.protocol import due
from custom_components.hems.telemetry_config import (
    CHARGER_OPTIONS_KEY,
    LOAD_OPTIONS_KEY,
    SelectedState,
    charger_form_inputs,
    invalid_configured_inputs,
    load_choices,
    load_inputs,
    option_key,
    shared_sensor_error,
)
from custom_components.hems.transport import Client, TransportError

POWER, SOC, CABLE = "ev_power_by_charger", "ev_soc_by_charger", "ev_cable_by_charger"
LOAD_POWER, LOAD_SENSOR = "load_power", "load_sensor"
LISTED = ({"id": "ev_1", "uid": "aaa", "name": "Garage"},)


def saved(key, **entries):
    return {key: {entry_id: {"name": entry_id, "sources": sources} for entry_id, sources in entries.items()}}


def cable(value, changed_at=280):
    return {"binary_sensor.cable": Observation(value, None, 990, changed_at, "my_charger", "plug")}


ONE = saved(CHARGER_OPTIONS_KEY, aaa={CABLE: "binary_sensor.cable"})
HOUSEHOLD = {**ONE, option_key("ev_soc"): "sensor.car", option_key("ev_power"): "sensor.ev"}
HOUSEHOLD_STATES = {
    **cable("on"),
    "sensor.car": Observation("63", "%", 960, 280, "my_car", "battery"),
    "sensor.ev": Observation("3.5", "kW", 990, 900, "my_charger", "power"),
}


def per_charger(options, states, chargers=None):
    return collect_per_charger(options, states.get, 1000, load_bundled_contract(), chargers)


def per_load(options, states, listed=()):
    return collect_per_load(options, states.get, 1000, load_bundled_contract(), listed)


@pytest.mark.parametrize(("value", "state"), [("on", "plugged_in"), ("off", "plugged_out")])
def test_cable_state_is_sent_by_uid_with_its_age(value, state):
    assert per_charger(ONE, cable(value)) == {
        "ev_state_by_uid": {"aaa": {"state": state, "src": "charger", "age_s": 720}}
    }


@pytest.mark.parametrize("value", ["unavailable", "unknown", "", "charging"])
def test_an_unknown_cable_state_is_omitted_and_never_unplugged(value):
    assert per_charger(ONE, cable(value)) == {}
    assert per_charger(ONE, {}) == {}


def test_one_charger_with_a_cable_sensor_also_sends_the_household_ev_sensors_by_uid():
    sent = per_charger(HOUSEHOLD, HOUSEHOLD_STATES, ChargerState(entries=LISTED))
    assert sent["ev_soc_by_uid"] == {"aaa": {"pct": 63, "age_s": 720, "app_age_s": 40, "src": "my_car"}}
    assert sent["ev_power_by_uid"] == {"aaa": 3500}


@pytest.mark.parametrize(
    "entries",
    [
        None,
        (),
        ({"id": "ev_1", "uid": "new"},),
        ({"id": "ev_1"},),
        (*LISTED, {"id": "ev_2", "uid": "bbb"}),
        (*LISTED, {"id": "ev_2"}),
    ],
)
def test_household_ev_sensors_are_never_given_to_a_charger_that_may_not_be_the_only_one(entries):
    assert set(per_charger(HOUSEHOLD, HOUSEHOLD_STATES, ChargerState(entries=entries))) == {"ev_state_by_uid"}


def test_household_ev_sensors_are_not_given_to_the_listed_charger_while_another_has_saved_sensors():
    # HEMS does not list a charger that is turned off, but its car can still be part of the household sensors.
    options = {**HOUSEHOLD, **saved(CHARGER_OPTIONS_KEY, aaa={CABLE: "binary_sensor.cable"}, bbb={POWER: "sensor.b"})}
    states = {**HOUSEHOLD_STATES, "sensor.b": Observation("5500", "W", 990, 900)}
    sent = per_charger(options, states, ChargerState(entries=LISTED))
    assert sent["ev_power_by_uid"] == {"bbb": 5500}
    assert "ev_soc_by_uid" not in sent


@pytest.mark.parametrize("sources", [{POWER: "sensor.b"}, {SOC: "sensor.car"}])
def test_selections_from_the_previous_version_send_the_same_as_before(sources):
    options = {**HOUSEHOLD, **saved(CHARGER_OPTIONS_KEY, aaa=sources)}
    states = {**HOUSEHOLD_STATES, "sensor.b": Observation("5500", "W", 990, 900)}
    sent = per_charger(options, states, ChargerState(entries=LISTED))
    assert set(sent) == {"ev_power_by_uid" if POWER in sources else "ev_soc_by_uid"}
    assert sent == per_charger(options, states)


def test_one_charger_without_its_own_sensor_sends_nothing_by_uid():
    options = {key: value for key, value in HOUSEHOLD.items() if key != CHARGER_OPTIONS_KEY}
    assert per_charger(options, HOUSEHOLD_STATES, ChargerState(entries=LISTED)) == {}


def test_a_single_charger_is_only_asked_for_what_the_first_step_does_not_cover():
    contract = load_bundled_contract()

    def keys(chargers, sources):
        return [item.key for item in charger_form_inputs(contract, chargers, sources)]

    one, two = {"aaa": "Garage"}, {"aaa": "Garage", "bbb": "Driveway"}
    assert keys(one, {}) == [CABLE]
    assert keys(one, {CABLE: "binary_sensor.cable"}) == [CABLE]
    assert keys(two, {}) == [POWER, SOC, CABLE]
    # A sensor saved while there were several chargers must stay possible to see and clear.
    assert keys(one, {POWER: "sensor.a"}) == [POWER, SOC, CABLE]


LOADS = saved(LOAD_OPTIONS_KEY, tank={LOAD_POWER: "sensor.power", LOAD_SENSOR: "sensor.temp"})
TEMP = Observation("52.5", "°C", 980, 700, "my_tank", "temperature")
DRAW = Observation("1.8", "kW", 990, 900, "my_plug", "power")


def test_load_power_and_reading_are_sent_by_load_id():
    assert per_load(LOADS, {"sensor.power": DRAW, "sensor.temp": TEMP}) == {
        "load_power_w": {"tank": 1800},
        "load_sensor_by_id": {
            "tank": {"value": 52.5, "kind": "temperature", "unit": "°C", "age_s": 300, "app_age_s": 20}
        },
    }


@pytest.mark.parametrize(
    ("value", "unit", "sent"),
    [
        ("0", "W", 0),
        ("50", "kW", 50000),
        ("-0.4", "W", 0),
        ("-500", "W", None),
        ("50001", "W", None),
        ("nan", "W", None),
        ("inf", "W", None),
        ("unavailable", "W", None),
        ("unknown", None, None),
        ("5", "A", None),
    ],
)
def test_load_power_that_the_service_would_reject_is_left_out(value, unit, sent):
    states = {"sensor.power": Observation(value, unit, 990, 900)}
    assert per_load(LOADS, states).get("load_power_w") == (None if sent is None else {"tank": sent})


@pytest.mark.parametrize(
    ("device_class", "unit", "expected"),
    [
        ("temperature", "°F", {"kind": "temperature", "unit": "°F"}),
        ("humidity", "%", {"kind": "humidity", "unit": "%"}),
        ("moisture", "%", {"kind": "humidity", "unit": "%"}),
        ("pressure", "bar", {"kind": "other", "unit": "bar"}),
        (None, None, {"kind": "other"}),
        (None, "", {"kind": "other"}),
        (None, "a unit that is too long", {"kind": "other"}),
        (None, 5, {"kind": "other"}),
        (["temperature"], ["°C"], {"kind": "other"}),
    ],
)
def test_kind_and_unit_of_a_reading(device_class, unit, expected):
    states = {"sensor.temp": Observation("7", unit, 1000, 1000, "x", device_class)}
    entry = per_load(LOADS, states)["load_sensor_by_id"]["tank"]
    assert entry == {"value": 7, **expected, "age_s": 0, "app_age_s": 0}


@pytest.mark.parametrize("value", ["unavailable", "unknown", "heating", "nan", "1000001", "-1000001", True])
def test_a_reading_that_is_not_a_valid_number_is_omitted(value):
    assert per_load(LOADS, {"sensor.temp": Observation(value, "°C", 1000, 1000)}) == {}


def test_never_more_loads_than_allowed_and_listed_loads_come_first():
    options = saved(LOAD_OPTIONS_KEY, **{f"load{i}": {LOAD_POWER: "sensor.power"} for i in range(12)})
    sent = per_load(options, {"sensor.power": DRAW}, {"load10", "load11"})["load_power_w"]
    assert len(sent) == 10
    assert list(sent)[:3] == ["load10", "load11", "load0"]


@pytest.mark.parametrize("stored", [None, [], "x", {"tank": None}, {"tank": {"sources": []}}, {"tank": {}}])
def test_malformed_saved_loads_are_ignored(stored):
    assert per_load({LOAD_OPTIONS_KEY: stored}, {"sensor.power": DRAW}) == {}


def test_a_load_that_hems_does_not_list_keeps_its_sensors_in_the_form():
    listed = ({"id": "pump", "kind": "deferrable", "name": "Pool pump"},)
    assert load_choices(listed, LOADS) == {"pump": "Pool pump", "tank": "tank"}
    assert load_choices((), LOADS) == {"tank": "tank"}
    assert load_choices((), {}) == {}


def test_two_listed_loads_cannot_share_a_power_sensor():
    same = saved(LOAD_OPTIONS_KEY, a={LOAD_POWER: "sensor.power"}, b={LOAD_POWER: "sensor.power"})
    assert shared_sensor_error(same, [], ["a", "b"]) == "duplicate_load_power"
    # A replaced load may keep the sensor that its successor uses.
    assert shared_sensor_error(same, [], ["b"]) is None
    assert shared_sensor_error(LOADS, [], ["tank"]) is None


def test_two_listed_chargers_cannot_share_a_sensor_for_the_connected_car():
    sources = {CABLE: "binary_sensor.cable"}
    same = saved(CHARGER_OPTIONS_KEY, aaa=sources, bbb=sources)
    assert shared_sensor_error(same, ["aaa", "bbb"], []) == "duplicate_charger_cable"
    assert shared_sensor_error(same, ["bbb"], []) is None
    assert shared_sensor_error(ONE, ["aaa"], []) is None


def test_a_broken_selection_raises_a_repair_and_any_unit_is_accepted_for_a_reading():
    contract = load_bundled_contract()
    states = {
        "binary_sensor.cable": SelectedState("binary_sensor.cable", "binary_sensor", None, None),
        "sensor.power": SelectedState("sensor.power", "sensor", "power", "W"),
        "sensor.temp": SelectedState("sensor.temp", "sensor", None, "bar"),
    }

    def broken():
        return invalid_configured_inputs(contract, {**ONE, **LOADS}, states.get) & {CABLE, LOAD_POWER, LOAD_SENSOR}

    assert broken() == set()
    states["sensor.power"] = SelectedState("sensor.power", "sensor", "energy", "kWh")
    del states["binary_sensor.cable"], states["sensor.temp"]
    assert broken() == {CABLE, LOAD_POWER, LOAD_SENSOR}


def test_only_a_changed_value_makes_an_exchange_due_early():
    def is_due(current, previous):
        return due(1030, 1000, 1025, 20, current, previous)

    plugged = {"ev_state_by_uid": {"aaa": {"state": "plugged_in", "src": "charger", "age_s": 700}}}
    assert not is_due(plugged, {"ev_state_by_uid": {"aaa": {"state": "plugged_in", "src": "charger", "age_s": 5}}})
    assert is_due(plugged, {"ev_state_by_uid": {"aaa": {"state": "plugged_out", "src": "charger", "age_s": 5}}})
    reading = {"load_sensor_by_id": {"tank": {"value": 52.5, "kind": "temperature", "age_s": 700}}}
    assert not is_due(reading, {"load_sensor_by_id": {"tank": {"value": 52, "kind": "temperature"}}})
    assert is_due(reading, {"load_sensor_by_id": {"tank": {"value": 50, "kind": "temperature"}}})


async def test_the_fields_cross_the_transport_boundary():
    sent = {}

    class Session:
        def post(self, url, **kwargs):
            sent.update(kwargs["json"])
            raise TimeoutError

    contract = load_bundled_contract()
    fields = {**per_charger(ONE, cable("on")), **per_load(LOADS, {"sensor.power": DRAW, "sensor.temp": TEMP})}
    with pytest.raises(TransportError):
        await Client(Session(), "https://example.com/battery", "test-secret", contract).exchange(fields, lambda: 100)
    assert set(fields) == {"ev_state_by_uid", "load_power_w", "load_sensor_by_id"}
    assert fields.items() <= sent.items()


def test_every_per_entry_input_is_sent_and_only_those_may_leave_the_unit_out():
    raw = json.loads(bundled_contract_path().read_text(encoding="utf-8"))
    assert not [key for key, item in raw["inputs"].items() if "client_status" in item]
    assert [item.key for item in load_inputs(load_bundled_contract())] == [LOAD_POWER, LOAD_SENSOR]
    assert load_bundled_contract().input(LOAD_SENSOR).units == ()
    del raw["inputs"]["grid_power"]["units"]
    with pytest.raises(ContractError, match="invalid_input_grid_power_units"):
        parse_contract(raw)


@pytest.mark.parametrize("units", [[], None, "W", [""]])
def test_a_declared_but_invalid_unit_is_refused(units):
    raw = json.loads(bundled_contract_path().read_text(encoding="utf-8"))
    raw["inputs"][LOAD_POWER]["units"] = units
    with pytest.raises(ContractError, match="invalid_input_load_power_units"):
        parse_contract(raw)
