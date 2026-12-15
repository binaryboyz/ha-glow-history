<p align="center">
  <img src="custom_components/glow_history/brand/icon@2x.png" alt="Glow History Import icon" width="120">
</p>

# Glow History Import for Home Assistant
Brings your UK smart meter data from **Hildebrand Glow** (the service behind the free **Bright** app) into Home Assistant's **Energy Dashboard**, with accurate daily, weekly, monthly and yearly usage and cost, including **day/night (time-of-use) tariffs**.

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz/docs/faq/custom_repositories)

## Why this exists
Smart meter data reaches Glowmarkt through the national DCC network, usually **one to two days late**. Integrations built around "usage today" sensors miss that data entirely, so the Energy Dashboard stays empty or shows zero.

This integration works differently. It re-reads the last few days every run and writes each half-hour of usage into **long-term statistics** at the time it actually happened. Late data simply fills in when it arrives.

## Features
- Electricity and gas consumption (kWh) and cost (GBP) for the Energy Dashboard
- **Tariff history:** every hour is priced by the tariff in force at that time, so a tariff change never re-prices the past
- **Day and night rates** (e.g. EV tariffs), with the off-peak window in UK clock time or GMT all year
- Optional **smart-charging hours**: hours when your EV charged can count as off-peak for the whole home (as E.ON Next Drive Smart bills them)
- **Peak and off-peak** consumption and cost, ready for the Energy Dashboard, back-filled for your whole history
- Imports up to about 13 months of history on first setup
- Automatically picks up late or corrected readings
- Tariff sensors (rate now, day/night rates, standing charges) and an **Off-peak now** sensor for automations
- Actions: `glow_history.import_now`, `glow_history.reprice_history`
- No extra hardware needed

## Requirements
- Home Assistant **2026.3** or newer
- A SMETS2 (or DCC-connected SMETS1) smart meter
- A free [Bright](https://glowmarkt.com) account with your meter linked and data visible in the app

## Installation

### HACS (recommended)
1. HACS → three-dot menu → **Custom repositories**
2. Add `https://github.com/binaryboyz/ha-glow-history` with category **Integration**
3. Search for **Glow History Import**, download it, and restart Home Assistant

### Manual
Copy `custom_components/glow_history` into your Home Assistant `config/custom_components/` folder and restart.

## Setup
1. **Settings → Devices & services → Add integration → Glow History Import**
2. Sign in with your **Bright** email and password
3. Click **Configure → Edit a tariff** and enter your rates (pence per kWh and pence per day, from your bill)

The first import runs in the background and can take 5 to 10 minutes. The **Last import** sensor shows a time when it's done.

> **Important:** the default rates are only an example. Set your own, or your costs will be wrong.

## Tariffs
**Configure** opens a menu: **Add a tariff change**, **Edit a tariff**, **Remove a tariff**, **Import settings**.

Each tariff applies from its start date (midnight) until the next one starts; the first one also covers everything before it. When your tariff changes, **add a tariff change** with the new start date rather than editing the old one. Adding, editing or removing a tariff re-prices your history **from that tariff's start date only**, within seconds, using data already stored in Home Assistant.

| Field | Notes |
|---|---|
| Electricity day rate / night rate | p/kWh. For a single-rate tariff, make them the same |
| Off-peak starts / ends | e.g. 00:00 – 06:00. Windows over midnight (23:30 – 05:30) and half hours work |
| Off-peak times follow | **UK clock time** (moves with British Summer Time) or **GMT all year**. Check with your supplier if unsure |
| Standing charges | p/day, electricity and gas |
| Gas rate | p/kWh |
| Hours when the EV charged count as off-peak | For tariffs that bill the whole home at the off-peak rate during smart-charging slots. Needs an EV sensor (below) |

### EV smart-charging hours
In **Import settings**, choose an **EV charging energy sensor**: any sensor with long-term statistics that totals EV charging kWh (for example from TeslaMate or your charger's integration). On tariffs with *Hours when the EV charged count as off-peak* switched on, any hour in which that sensor rose by at least the threshold (default 0.1 kWh) is priced at the night rate for the whole home. Prices are worked out per hour, so a 30-minute slot counts the whole hour. Charging you start manually during the day may be billed at the day rate by your supplier but will show as off-peak here.

## Energy Dashboard
**Settings → Dashboards → Energy**

**Single total (simplest):**

| Section | Consumption | Cost ("Use an entity tracking the total costs") |
|---|---|---|
| Electricity grid | Glow Electricity consumption | Glow Electricity cost |
| Gas | Glow Gas consumption | Glow Gas cost |

**Day/night split:** add two electricity grid sources instead of the single one:

| Electricity grid source | Consumption | Cost |
|---|---|---|
| Peak | Glow Electricity peak consumption | Glow Electricity peak cost |
| Off-peak | Glow Electricity off-peak consumption | Glow Electricity off-peak cost |

The two together equal the single total. The standing charge is spread across the hours, so each part carries its share. Use one set or the other, not both, or usage is counted twice.

These are statistics rather than entities, so they appear in the Energy Dashboard pickers and under **Developer tools → Statistics**, not in your entity list.

### All statistics
| Statistic | Meaning |
|---|---|
| `glow_history:electricity_consumption`, `gas_consumption` | kWh |
| `glow_history:electricity_cost`, `gas_cost` | £ including standing charges (if switched on) |
| `glow_history:electricity_usage_cost`, `gas_usage_cost` | £ without standing charges |
| `glow_history:electricity_peak_consumption` / `offpeak_consumption` | kWh outside / inside the off-peak window (plus EV hours, if enabled) |
| `glow_history:electricity_peak_cost` / `offpeak_cost` | £ for each, with its share of the standing charge |

Before a two-rate tariff starts, the peak/off-peak split still follows the clock window, so you can see how much you used overnight in the past.

## Sensors
| Entity | Meaning |
|---|---|
| Electricity rate | Rate in force now (£/kWh), changes at the window edges |
| Electricity day rate / night rate | £/kWh |
| Electricity / gas standing charge | £/day |
| Gas rate | £/kWh |
| Tariff | Name of the tariff in force, with start date and window as attributes |
| Off-peak now | On inside the clock window. Daytime smart-charging slots can't be known in advance, so they don't turn it on |
| Electricity / gas data available up to, Last import | How fresh the data is |

## Import settings
| Option | Default | Notes |
|---|---|---|
| Include standing charges in cost | On | Turn off to see usage cost only |
| Check for new data every | 3 hours | |
| Re-check the last | 7 days | Late data within this window is picked up |
| History to import on first run | 395 days | Only used once |
| EV charging energy sensor | none | See above |
| EV counts as charging from | 0.1 kWh | Per hour |

## Upgrading from 1.0.x
Nothing to do: your rates become the first tariff ("Original tariff"), your settings are kept, and the new statistics are back-filled from your existing history on first start. Existing statistic names don't change, so the Energy Dashboard keeps working. Then add your next tariff with **Add a tariff change** if it has changed.

## Troubleshooting
- **Latest day or two missing:** normal. The data hasn't reached Glowmarkt yet and will fill in.
- **"Data available up to" shows Unknown:** check **Settings → System → Logs** for `glow_history`, then run the **Import now** action.
- **Costs look out of step:** run the **Re-price history** action. It works everything out again from the stored readings.
- **Debug logging:**
  ```yaml
  logger:
    logs:
      custom_components.glow_history: debug
  ```
- **Start over:** remove the integration, delete the `glow_history:` entries in **Developer tools → Statistics**, then add it again.

## Disclaimer
This is an unofficial community project. It is not affiliated with or endorsed by Hildebrand Technology, Glowmarkt, or any energy supplier. It uses the Glowmarkt API with your own Bright credentials, which are stored only in your Home Assistant configuration.

## Licence
[MIT](LICENSE)
