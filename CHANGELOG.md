# Changelog

## 0.2.0a6

- Select a sensor per charger that tells whether a car is connected. It is sent
  in the new optional field `ev_state_by_uid`. Homes with one charger get one
  short step for it.
- Select a power sensor per deferrable load, sent in `load_power_w`. A value
  outside the limits of the contract is left out, because the service would
  otherwise reject the whole request.
- Select one sensor per deferrable load, for example a water temperature, sent
  in the new optional field `load_sensor_by_id`. The limits are set in HEMS.
- In a home with one charger that has a sensor for a connected car, the ordinary
  EV sensors are also sent by the charger's `uid`, so the age of the car's state
  of charge is included. This never happens while sensors are saved for another
  charger.
- Contract: `ev_cable_by_charger` and `load_sensor` are new, and `load_power` is
  no longer `not_sent`. A per-entry input may leave out its unit. The rule
  `charger_noise` is now `meter_noise` and also applies to loads.

## 0.2.0a5

- Select a power sensor and a car state of charge sensor per charger. When HEMS
  lists more than one charger, the options show one step per charger. The
  selection is stored by the charger's `uid`, so a new name or order keeps it.
- Send `ev_power_by_uid` and `ev_soc_by_uid`. A charger whose sensor has no
  valid value is left out; an old level or 0 is never sent instead.
- Without a sensor for all chargers, `ev_power_w` is the sum of the chargers.
  Every listed charger must then have a power sensor. The form refuses a
  missing or repeated power sensor, and a Repair tells when HEMS lists a new
  charger without one.
- An optional sensor can now be cleared in the options. Before, the saved
  sensor came back when the form was submitted.
- Contract: the two per-charger fields are no longer `not_sent`. The new rules
  `sum_chargers` and `charger_noise` describe the total and treat a small
  negative power as no charging. Homes with one charger are unchanged.

## 0.2.0a4

- Contract: restore the optional `ev_power_by_uid` request field (measured
  power per charger). It was documented in 0.1.0a6 but was left out when the
  contract file became the source of `PROTOCOL.md`.
- Contract: add the optional `ev_soc_by_uid` request field, the state of charge
  of the car at each charger. `ev_soc_pct` still works and is used only when
  exactly one charger is enabled in the service.
- Contract: restore the limits of `load_power_w` (0 to 50 000 W, at most 10
  entries). An invalid value there rejects the whole request with status 422.
- No client change: the per-charger and per-load fields are still marked
  `client_status: not_sent`. Proposal 8 describes one way to select the sensors.

## 0.2.0a3

- Contract: `stale` follows Home Assistant's validity model instead of age.
  A request field is stale while its selected source is `unavailable`,
  `unknown` or not a valid number (for a multi-source field, while any source
  is). An unchanged valid state, such as a battery at `0 W` for a day, is
  current. Every input now has `stale_after_s: null`; the last known value is
  still sent and a missing value is never sent as 0.
- With this contract the client no longer marks contract inputs stale by
  age. Marking `unavailable` and `unknown` sources is a client follow-up.

## 0.2.0a2

- Build the HEMS decision, declared extra entities and connection presentation
  from the bundled HEMS contract's safe declarative output grammar rather than
  a client-side list. Contract expressions are evaluated only by a restricted,
  non-executable grammar.
- Preserve the contract's informational `power`, `power_unit`, `soc` and
  `ev_chargers` response data on the decision entity. The client still does
  not actuate a charger or any other load.
- Restrict each dynamic load entity to the contract-declared
  `attributes_from_entry` fields while retaining its stable HEMS identity and
  marking it unavailable when absent.

## 0.2.0a1

> **Breaking change:** HEMS Client no longer runs adapter scripts or controls
> equipment. Before upgrading an installation that used adapter control, create
> and test one Home Assistant automation that reacts to the HEMS decision
> sensor. Use a `choose` branch per action and `mode: restart` so a later
> decision cancels an earlier sequence.

- Make the co-maintainer-owned `contract/hems-contract.json` the source for
  generated protocol documentation. CI rejects a generated `PROTOCOL.md` or
  packaged contract that differs from the authoritative contract.
- Configure existing telemetry entities from the contract, validate their
  structure locally and raise Repairs for missing or incompatible selections.
- Send last valid telemetry values while marking fields stale after the
  contract-defined limit. A required field prevents an exchange only until it
  has supplied one valid value since startup.
- Expose decisions and informational load/charger entities without actuating
  any device. Stable HEMS `uid`/`id` values keep entities stable across name
  changes; temporarily absent outputs are not deleted.
- Add an informational command-followed foundation. It never writes, retries
  or reports execution back to HEMS.

## 0.1.0a11

- Add `contract/hems-contract.json`, a machine-readable form of the protocol:
  inputs, local rules and outputs with entity names and the meaning of each
  action. Add proposal 7 on a generic engine, user automations and a
  command-followed check. Documentation only; no client code changes.

## 0.1.0a10

- Document `enabled: false` on deferrable `loads[]` entries: the customer has
  turned off the service's control of the load. The entry stays in the list
  with `action: "off"`, and `load_power_w` is still accepted for it. Add the
  matching note to proposal 5. Documentation only; the client ignores the
  field.

## 0.1.0a9

- Send optional `phase_current_a` telemetry when all three configured main-fuse
  phase-current sensors are fresh and valid. Values use `A` or `mA`, are sent
  as L1–L3 magnitudes, and the whole field is omitted if any phase is missing,
  stale or invalid.

## 0.1.0a8

> **Breaking change for local load automations:** `loads` changes from an
> `{id: action}` mapping to an ordered list of load entries. Replace, for
> example, `state_attr('sensor.hems_decision', 'loads')['ev_1']` with
> `((state_attr('sensor.hems_decision', 'loads') or []) | selectattr('id',
> 'eq', 'ev_1') | map(attribute='action') | first | default('none'))`.

- Expose the complete validated `loads[]` entries as the Decision sensor's
  ordered `loads` attribute for local automations and adapters. This replaces
  the previous `id`-to-`action` mapping; a8 still performs no EV or deferrable
  load actuation. Informational fields with an invalid type are omitted without
  discarding the battery decision; `loads` is not stored in Recorder history.

## 0.1.0a7

> **Breaking change for active a4 control:** automatic return to `Auto` has
> been removed. Existing `auto_script`, `owned` and `restore_pending` data is
> ignored and no migration write is made. Before upgrading an actively
> controlled installation, add and test an explicit local adapter/automation
> policy for manual stop, HEMS outage and stale decisions.

- Document the optional `load_power_w` request field and the fields of `loads[]` entries, including `on`/`off` for deferrable loads and `reports_power`; add proposal 5 on deferrable-load actuation and measured power. This alpha does not actuate loads and does not send `load_power_w`.
- Keep HEMS Client hardware-neutral: adapter failures retain the HEMS desired state and report receipt status locally; the client no longer issues an automatic `auto` fallback or retry command.
- Add a documented Fronius GEN24 adapter example with a public apply/verify-script shape and no site-specific entities, registers or limits.
- Resolve a selected script entity through the Home Assistant entity registry so a customized entity ID can still call its YAML script service and return a receipt.
- Accept a provider HTTPS base address in setup and automatically use `/battery`; an explicitly supplied endpoint path remains unchanged.
- Keep a verified adapter write running across a transient observation failure, clear stale verification when a write is cancelled, and restore `settings_verified` after a successful exchange confirms the already verified effective decision.

## 0.1.0a6

- Document the optional `ev_power_by_uid` request field and the service's charger check in the protocol; add proposal 4 on charger current control. No client change; this alpha does not actuate loads.

## 0.1.0a5

- Document the optional charger identifier `uid` on charger loads and the optional `ev_chargers` list in the response. No client change is required; this alpha ignores both.

## 0.1.0a4

- Schedule healthy telemetry every 20 seconds independently of command interval metadata.
- Expose adapter capabilities and retain an explicit unsupported-command error through Auto recovery without repeated unsupported writes.
- Preserve self-consumption discharge ceilings independently of EV telemetry. Device-specific mode selection remains in adapter scripts; existing adapters must implement the ceiling contract.
- Document nighttime measurement requirements without fabricating zero solar production.

## 0.1.0a3

EV SOC freshness is now owned by the source integration. Removed the EV SOC timeout and timestamp selectors, added English/Swedish guidance, and retained numeric/range validation. Existing timeout/timestamp options are ignored. Scheduled sampling is explicitly marked as an HA event-loop callback.

## 0.1.0a2

Swedish and English config/options, entity names, decision/execution/connection states, command selectors and user-facing adapter errors. Added HACS validation, translation/package consistency checks and a dedicated workspace file.

## 0.1.0a1

First public alpha: UI configuration, HEMS telemetry/decisions, header-only authentication, measurement validation, EV SOC telemetry, script adapter contract, persistent requested operation, verified Auto recovery and regression tests.

No turnkey inverter driver or EV/load actuation yet. No production HA configuration is migrated automatically.
