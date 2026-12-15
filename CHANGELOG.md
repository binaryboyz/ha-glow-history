# Changelog

## 1.1.0 (December 2026)
- Tariff history: each tariff has a start date; every hour is priced by the tariff in force.
  Adding, editing or removing a tariff re-prices from its start date only, using statistics
  already in Home Assistant (no Glowmarkt calls).
- Day and night (time-of-use) electricity rates with an off-peak window in UK clock time or GMT all year.
- Optional EV smart-charging hours priced at the off-peak rate (per tariff), from any EV energy sensor.
- New statistics: electricity peak/off-peak consumption and cost; electricity and gas usage cost
  (without standing charge). Back-filled from existing history on first start.
- New sensors: electricity rate now, day/night rates, standing charges, gas rate, tariff name;
  binary sensor "Off-peak now".
- New action `glow_history.reprice_history`.
- Configure is now a menu (add / edit / remove tariff, import settings).
- Standing charge on 23- and 25-hour clock-change days now adds up to exactly one day.
- Upgrade from 1.0.x is automatic: existing rates become the first tariff; statistic names unchanged.

## 1.0.1
- Treat Glowmarkt 404s for periods before your history begins as empty, not as a failure.
- Own brand icon.

## 1.0.0
- First release.
