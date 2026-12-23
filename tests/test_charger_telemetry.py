"""Optional power and state of charge per charger, keyed by the HEMS uid."""

import json

import pytest

from custom_components.hems.contract import bundled_contract_path, load_bundled_contract
from custom_components.hems.measurements import (
    ChargerState,
    MeasurementCache,
    Observation,
    collect_contract_with_sources,
    collect_per_charger,
)
from custom_components.hems.protocol import due
from custom_components.hems.telemetry_config import (
    CHARGER_OPTIONS_KEY,
    SelectedState,
    charger_choices,
    charger_inputs,
    charger_power_error,
    incomplete_charger_totals,
    invalid_configured_inputs,
    option_key,
)
from custom_components.hems.transport import Client, TransportError

POWER, SOC = "ev_power_by_charger", "ev_soc_by_charger"
BASE = {
    option_key("battery_soc"): "sensor.soc",
    option_key("grid_power"): "sensor.grid",
    option_key("battery_power"): "sensor.battery",
    option_key("solar_sources"): ["sensor.pv"],
}


def with_chargers(**chargers):
    return {**BASE, CHARGER_OPTIONS_KEY: {uid: {"name": uid, "sources": s} for uid, s in chargers.items()}}


TWO = with_chargers(
    aaa={POWER: "sensor.power_a", SOC: "sensor.soc_a"},
    bbb={POWER: "sensor.power_b", SOC: "sensor.soc_b"},
)


def observations(**changes):
    values = {
        "sensor.soc": Observation(50, "%", 100),
        "sensor.grid": Observation(0, "W", 100),
        "sensor.battery": Observation(0, "W", 100),
        "sensor.pv": Observation(0, "W", 100),
        "sensor.power_a": Observation("3.5", "kW", 990, 900, "my_charger"),
        "sensor.power_b": Observation("0", "W", 980, 800, "my_charger"),
        "sensor.soc_a": Observation("63.04", "%", 960, 280, "my_car"),
        "sensor.soc_b": Observation("41", "%", 990, 990, None),
    }
    values.update({f"sensor.{name}": value for name, value in changes.items()})
    return values


def test_contract_declares_which_inputs_belong_to_a_charger():
    contract = load_bundled_contract()
    assert [item.key for item in charger_inputs(contract)] == [POWER, SOC]


def test_two_chargers_are_sent_by_uid_in_watts_and_percent():
    sent = collect_per_charger(TWO, observations().get, 1000, load_bundled_contract())
    assert sent == {
        "ev_power_by_uid": {"aaa": 3500, "bbb": 0},
        "ev_soc_by_uid": {
            "aaa": {"pct": 63.04, "age_s": 720, "app_age_s": 40, "src": "my_car"},
            # An unknown integration is left out, never guessed.
            "bbb": {"pct": 41, "age_s": 10, "app_age_s": 10},
        },
    }


def test_sent_soc_entry_uses_only_fields_declared_in_the_contract():
    contract = load_bundled_contract()
    entry = collect_per_charger(TWO, observations().get, 1000, contract)["ev_soc_by_uid"]["aaa"]
    assert set(entry) == set(contract.input(SOC).definition["entry"])


@pytest.mark.parametrize("value", ["unknown", "unavailable", "-1", "101", "nan", True])
def test_a_charger_without_a_valid_level_is_omitted_not_zero(value):
    sent = collect_per_charger(
        TWO, observations(soc_a=Observation(value, "%", 1000, 1000)).get, 1000, load_bundled_contract()
    )
    assert set(sent["ev_soc_by_uid"]) == {"bbb"}


def test_field_is_omitted_when_no_charger_has_a_valid_value():
    unknown = Observation("unknown", "%", 1000, 1000)
    sent = collect_per_charger(
        TWO, observations(soc_a=unknown, soc_b=unknown).get, 1000, load_bundled_contract()
    )
    assert "ev_soc_by_uid" not in sent


@pytest.mark.parametrize("value", ["unavailable", "-500", "nan"])
def test_a_charger_without_valid_power_is_omitted_not_zero(value):
    sent = collect_per_charger(
        TWO, observations(power_a=Observation(value, "W", 1000, 1000)).get, 1000, load_bundled_contract()
    )
    assert sent["ev_power_by_uid"] == {"bbb": 0}


def test_a_source_ahead_of_the_clock_has_age_zero():
    ahead = observations(soc_a=Observation("63", "%", 1003, 1003, "my_car"))
    sent = collect_per_charger(TWO, ahead.get, 1000, load_bundled_contract())
    assert sent["ev_soc_by_uid"]["aaa"]["age_s"] == 0


def test_never_more_entries_than_the_contract_allows():
    many = with_chargers(**{f"u{i}": {SOC: "sensor.soc_a"} for i in range(9)})
    sent = collect_per_charger(many, observations().get, 1000, load_bundled_contract())
    assert len(sent["ev_soc_by_uid"]) == 8


def test_total_is_the_sum_when_no_total_sensor_is_selected():
    sample, invalid, _reported = collect_contract_with_sources(
        TWO, observations().get, 1000, load_bundled_contract()
    )
    assert sample["ev_power_w"] == 3500
    assert not invalid


def test_a_selected_total_sensor_is_used_instead_of_the_sum():
    options = {**TWO, option_key("ev_power"): "sensor.total"}
    sample, _invalid, _reported = collect_contract_with_sources(
        options, observations(total=Observation("4", "kW", 990)).get, 1000, load_bundled_contract()
    )
    assert sample["ev_power_w"] == 4000


def test_one_sensor_kept_for_a_replaced_charger_is_not_counted_twice():
    options = with_chargers(old={POWER: "sensor.power_a"}, new={POWER: "sensor.power_a"})
    sample, _invalid, _reported = collect_contract_with_sources(
        options, observations().get, 1000, load_bundled_contract()
    )
    assert sample["ev_power_w"] == 3500


def test_total_follows_the_other_charger_and_is_stale_while_one_is_unavailable():
    contract, cache, state = load_bundled_contract(), MeasurementCache(), ChargerState()

    def payload(now, **changes):
        sample, invalid, reported = collect_contract_with_sources(
            TWO, observations(**changes).get, now, contract, state
        )
        cache.update(sample, reported)
        return cache.payload(now, {}, invalid)

    charging = Observation("6000", "W", 995, 995)
    lost = Observation("unavailable", None, 1010, 1010)
    assert payload(1000, power_b=charging)["ev_power_w"] == 9500
    # The last known power of the unavailable charger is kept, the other one is current.
    stopped = payload(1020, power_a=Observation("0", "W", 1015, 1015), power_b=lost)
    assert stopped["ev_power_w"] == 6000
    assert stopped["stale"] == ["ev_power_w"]
    back = payload(1040, power_a=Observation("0", "W", 1035), power_b=Observation("0", "W", 1035))
    assert back["ev_power_w"] == 0
    assert "stale" not in back


def test_total_is_not_sent_before_every_charger_has_had_a_value():
    lost = observations(power_b=Observation("unavailable", None, 1000, 1000))
    sample, invalid, _reported = collect_contract_with_sources(TWO, lost.get, 1000, load_bundled_contract())
    assert "ev_power_w" not in sample
    assert invalid == ["ev_power_w"]


LISTED_A = ({"id": "ev_1", "uid": "aaa", "name": "Garage"},)


def test_a_charger_hems_no_longer_lists_counts_only_while_its_sensor_has_a_value():
    contract, state = load_bundled_contract(), ChargerState(entries=LISTED_A)

    def total(power_b):
        sample, invalid, _reported = collect_contract_with_sources(
            TWO, observations(power_b=power_b).get, 1000, contract, state
        )
        return sample.get("ev_power_w"), invalid

    lost = Observation("unavailable", None, 1000)
    assert total(lost) == (3500, [])  # Removed or replaced: never blocks the total.
    assert total(Observation("6000", "W", 1000)) == (9500, [])  # Only turned off in HEMS, still charging.
    assert total(lost) == (3500, [])  # And its last value is not kept.


def test_an_old_total_is_stale_when_no_remaining_charger_has_a_value():
    options = with_chargers(bbb={POWER: "sensor.power_b"})
    lost = observations(power_b=Observation("unavailable", None, 1000))
    sample, invalid, _reported = collect_contract_with_sources(
        options, lost.get, 1000, load_bundled_contract(), ChargerState(entries=LISTED_A)
    )
    assert "ev_power_w" not in sample
    assert invalid == ["ev_power_w"]


def test_a_total_is_updated_when_an_unavailable_charger_is_listed_again():
    contract, cache, state = load_bundled_contract(), MeasurementCache(), ChargerState()
    lost = Observation("unavailable", None, 1000)
    for now, entries, changes, expected in (
        (1000, None, {"power_b": Observation("100", "W", 500)}, 3600),
        (1020, LISTED_A, {"power_b": lost}, 3500),
        (1040, None, {"power_a": Observation("0", "W", 1035), "power_b": lost}, 100),
    ):
        state.entries = entries
        sample, invalid, reported = collect_contract_with_sources(
            TWO, observations(**changes).get, now, contract, state
        )
        cache.update(sample, reported)
        assert cache.payload(now, {}, invalid)["ev_power_w"] == expected


def test_meter_noise_below_zero_is_no_charging_but_a_wrong_sign_is_invalid():
    contract, state = load_bundled_contract(), ChargerState()

    def sent(value):
        read = observations(power_b=Observation(value, "W", 1000)).get
        sample, invalid, _reported = collect_contract_with_sources(TWO, read, 1000, contract, state)
        return sample["ev_power_w"], collect_per_charger(TWO, read, 1000, contract)["ev_power_by_uid"], invalid

    assert sent("6000") == (9500, {"aaa": 3500, "bbb": 6000}, [])
    assert sent("-0.4") == (3500, {"aaa": 3500, "bbb": 0}, [])
    assert sent("-6000") == (3500, {"aaa": 3500}, ["ev_power_w"])


def test_an_impossible_sum_is_invalid_and_does_not_stop_the_exchange():
    huge = Observation("1.7e308", "W", 1000)
    sample, invalid, _reported = collect_contract_with_sources(
        TWO, observations(power_a=huge, power_b=huge).get, 1000, load_bundled_contract()
    )
    assert "ev_power_w" not in sample and sample["soc"] == 50
    assert invalid == ["ev_power_w"]


def test_soc_only_selection_does_not_invent_a_total():
    options = with_chargers(aaa={SOC: "sensor.soc_a"}, bbb={SOC: "sensor.soc_b"})
    sample, invalid, _reported = collect_contract_with_sources(
        options, observations().get, 1000, load_bundled_contract()
    )
    assert "ev_power_w" not in sample
    assert not invalid


def test_homes_without_per_charger_sensors_send_what_they_did_before():
    contract = load_bundled_contract()
    sample, invalid, _reported = collect_contract_with_sources(BASE, observations().get, 1000, contract)
    assert set(sample) == {"soc", "grid_power", "battery_power", "solar_power"}
    assert not invalid
    assert collect_per_charger(BASE, observations().get, 1000, contract) == {}


@pytest.mark.parametrize("stored", [None, [], "x", {"aaa": None}, {"aaa": {"sources": []}}, {"aaa": {}}])
def test_malformed_saved_options_are_ignored(stored):
    options = {**BASE, CHARGER_OPTIONS_KEY: stored}
    assert collect_per_charger(options, observations().get, 1000, load_bundled_contract()) == {}


def test_charger_form_is_offered_only_for_several_chargers():
    one = ({"id": "ev_1", "uid": "aaa", "name": "Garage"},)
    two = (*one, {"id": "ev_2", "uid": "bbb", "name": "Driveway"})
    assert charger_choices(None, BASE) == {}
    assert charger_choices(one, BASE) == {}
    assert charger_choices(two, BASE) == {"aaa": "Garage", "bbb": "Driveway"}


def test_a_charger_missing_from_the_response_keeps_its_saved_sensors():
    listed = ({"id": "ev_1", "uid": "aaa", "name": "New name"},)
    assert charger_choices(listed, TWO) == {"aaa": "New name", "bbb": "bbb"}
    assert charger_choices(None, TWO) == {"aaa": "aaa", "bbb": "bbb"}


def test_a_charger_without_uid_cannot_be_selected_and_a_missing_name_falls_back():
    listed = (
        {"id": "ev_1"},
        {"id": "", "uid": " "},
        {"id": "ev_2", "uid": "bbb"},
        {"id": "ev_3", "uid": "ccc", "name": " "},
    )
    assert charger_choices(listed, BASE) == {"bbb": "ev_2", "ccc": "ev_3"}


def test_power_must_cover_every_listed_charger_or_a_total_must_be_selected():
    contract = load_bundled_contract()
    partial = with_chargers(aaa={POWER: "sensor.power_a"}, bbb={SOC: "sensor.soc_b"})
    assert incomplete_charger_totals(contract, partial, ["aaa", "bbb"]) == {POWER}
    assert not incomplete_charger_totals(contract, partial, ["aaa"])
    assert not incomplete_charger_totals(contract, TWO, ["aaa", "bbb"])
    assert not incomplete_charger_totals(contract, {**partial, option_key("ev_power"): "sensor.t"}, ["aaa", "bbb"])
    assert not incomplete_charger_totals(contract, with_chargers(aaa={SOC: "sensor.soc_a"}), ["aaa", "bbb"])


def test_contradicting_power_selections_are_refused():
    contract, both = load_bundled_contract(), ["aaa", "bbb"]
    total = option_key("ev_power")
    one = with_chargers(aaa={POWER: "sensor.power_a"})
    same = with_chargers(aaa={POWER: "sensor.power_a"}, bbb={POWER: "sensor.power_a"})
    assert charger_power_error(contract, TWO, both) is None
    assert charger_power_error(contract, {**TWO, total: "sensor.total"}, both) is None
    assert charger_power_error(contract, one, both) == "incomplete_charger_power"
    assert charger_power_error(contract, same, both) == "duplicate_charger_power"
    assert charger_power_error(contract, {**same, total: "sensor.total"}, both) == "duplicate_charger_power"
    # One charger's sensor left as the total from before is smaller than its parts.
    assert charger_power_error(contract, {**TWO, total: "sensor.power_a"}, both) == "duplicate_charger_power"
    # The only measured charger may still be the best total there is.
    assert charger_power_error(contract, {**one, total: "sensor.power_a"}, both) is None
    # A replaced charger may keep the sensor that its successor uses.
    assert charger_power_error(contract, same, ["aaa"]) is None


def test_a_broken_charger_sensor_raises_a_repair_but_an_unavailable_one_does_not():
    contract = load_bundled_contract()
    states = {
        "sensor.soc": SelectedState("sensor.soc", "sensor", "battery", "%"),
        "sensor.grid": SelectedState("sensor.grid", "sensor", "power", "W"),
        "sensor.battery": SelectedState("sensor.battery", "sensor", "power", "W"),
        "sensor.pv": SelectedState("sensor.pv", "sensor", "power", "W"),
        "sensor.power_a": SelectedState("sensor.power_a", "sensor", "power", "kW"),
        "sensor.power_b": SelectedState("sensor.power_b", "sensor", "power", "W"),
        "sensor.soc_a": SelectedState("sensor.soc_a", "sensor", "battery", "%"),
        "sensor.soc_b": SelectedState("sensor.soc_b", "sensor", "battery", "%"),
    }
    assert not invalid_configured_inputs(contract, TWO, states.get)
    states["sensor.soc_b"] = SelectedState("sensor.soc_b", "sensor", "distance", "km")
    assert invalid_configured_inputs(contract, TWO, states.get) == {SOC}
    del states["sensor.power_a"]
    assert invalid_configured_inputs(contract, TWO, states.get) == {POWER, SOC}


def test_change_detection_reads_values_per_charger_and_ignores_ages():
    def is_due(current, previous):
        return due(1030, 1000, 1025, 20, current, previous)

    power = {"ev_power_by_uid": {"aaa": 0, "bbb": 3000}}
    assert not is_due(power, {"ev_power_by_uid": {"aaa": 100, "bbb": 3000}})
    assert is_due(power, {"ev_power_by_uid": {"aaa": 3000, "bbb": 0}})
    assert is_due(power, {"ev_power_by_uid": {"bbb": 3000}})

    level = {"ev_soc_by_uid": {"aaa": {"pct": 63, "age_s": 700, "app_age_s": 40, "src": "my_car"}}}
    assert not is_due(level, {"ev_soc_by_uid": {"aaa": {"pct": 63, "age_s": 10, "app_age_s": 1}}})
    assert is_due(level, {"ev_soc_by_uid": {"aaa": {"pct": 61, "age_s": 700}}})


async def test_both_fields_cross_the_transport_boundary():
    sent = {}

    class Session:
        def post(self, url, **kwargs):
            sent.update(kwargs["json"])
            raise TimeoutError

    contract = load_bundled_contract()
    fields = collect_per_charger(TWO, observations().get, 1000, contract)
    with pytest.raises(TransportError):
        await Client(Session(), "https://example.com/battery", "test-secret", contract).exchange(fields, lambda: 100)
    assert sent["ev_power_by_uid"] == fields["ev_power_by_uid"]
    assert sent["ev_soc_by_uid"] == fields["ev_soc_by_uid"]


def test_contract_no_longer_marks_the_charger_fields_as_not_sent():
    inputs = json.loads(bundled_contract_path().read_text(encoding="utf-8"))["inputs"]
    assert "client_status" not in inputs[POWER]
    assert "client_status" not in inputs[SOC]
    assert inputs["load_power"]["client_status"] == "not_sent"
