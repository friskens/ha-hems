# HEMS Client for Home Assistant

A community Home Assistant integration for the HEMS service at
[PowerGravio](https://powergravio.se). HEMS Client collects selected local
measurements, exchanges them with HEMS, and exposes the returned decisions as
Home Assistant entities.

**0.2.0a2 is an experimental, breaking alpha.** It no longer calls scripts or
controls inverters, chargers or loads. Your own Home Assistant automation or
template consumes the HEMS decision and controls the equipment you choose.

[Svenska](docs/INSTALL_SV.md) · [Protocol](docs/PROTOCOL.md) ·
[Contract source](contract/hems-contract.json) · [Local automation migration](docs/LOCAL_AUTOMATION_MIGRATION.md) · [Roadmap](docs/ROADMAP.md)

## How it works

```text
HEMS contract and service → HEMS Client → HEMS decision sensors → your HA automation → your equipment
```

The co-maintainer owns `contract/hems-contract.json`. It defines the telemetry
fields, response fields and action meanings. `docs/PROTOCOL.md` is generated
from that file and CI prevents them from drifting apart.

HEMS Client lets you select existing Home Assistant sensors for the contract's
inputs. It validates those selections, sends telemetry to HEMS, and provides
decision, freshness, connection and informational load/charger entities from
the contract's safe declarative output fields. It
does not create, edit or execute your automations and never calls services that
operate equipment.

## Install through HACS

1. Add `https://github.com/friskens/ha-hems` to HACS as a custom **Integration** repository.
2. Enable prereleases, install a published HEMS Client release, and restart Home Assistant.
3. Add **HEMS Client** under Settings → Devices & services.
4. Enter the provider's HTTPS base address or complete endpoint and API key. A
   base address automatically uses `/battery`; an explicit path is preserved.
5. Select the existing sensors requested by the integration. Resolve any Repair
   that identifies a missing or incompatible source.
6. Create one local automation triggered by `sensor.hems_decision`. Require a
   fresh decision, use a `choose` branch per action and set `mode: restart`.

The default branch is intentionally unavailable in HACS: published GitHub
Releases supply the matching update announcement. This repository is not in the
HACS default catalogue.

## Chargers and loads

When HEMS lists a charger, the options show a step after the measurement
sources where you can select a sensor that is on while a car is connected to
that charger. For each deferrable load in HEMS there is a step with two optional
sensors: its power, and one reading such as a water temperature. The limits for
that reading are set in HEMS. The steps appear when HEMS has answered once.
If the charger only has a status in text, make a template binary sensor with an
availability template, so a lost connection is not read as a connected car.
[docs/INSTALL_SV.md](docs/INSTALL_SV.md) has an example. HEMS Client only reads these sensors; your
automations still operate the charger and the loads.

## Several chargers

When HEMS lists more than one charger, open the options of HEMS Client: after
the measurement sources there is one step per charger with three optional
sensors: charging power, the car's state of charge and whether a car is
connected. If several cars use the
same charger, select a sensor that follows the connected car and is `unknown`
when it is not known which car that is.

## Important migration from 0.1

0.1 adapter scripts are not run by 0.2. Before upgrading an active system,
build and test the automation that should perform each HEMS action. The client
continues to expose `action`, `power_kw`, `power_w`, loads and freshness, but it
does not verify or restore equipment settings.

Use the stable HEMS `uid` for a charger, otherwise `id`, when matching
informational load entities. A short name is display metadata only and may
change. Outputs that are temporarily absent remain registered rather than being
deleted.

## Freshness and diagnostics

HEMS Client sends the last valid value while a source is temporarily slow and
marks it in the request's `stale` list after the contract-defined limit. Missing
data is never fabricated as zero. The client raises Repairs for a missing or
structurally incompatible selected source, not merely because a source is old.

The informational command-followed status is deliberately non-actuating: it can
report following, not following, waiting or unable to tell, but never retries,
changes a decision or writes to an integration.

MIT licensed. No production Home Assistant configuration is migrated
automatically.
