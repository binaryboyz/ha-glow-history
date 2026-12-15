"""Constants for Glow History Import."""

DOMAIN = "glow_history"

API_BASE = "https://api.glowmarkt.com/api/v0-1"
# Public application ID used by Hildebrand's Bright app.
APPLICATION_ID = "b0f1b774-a586-4f72-9edd-27ead8aa7a8d"

# fuel key -> Glowmarkt resource classifier
FUELS = {
    "electricity": "electricity.consumption",
    "gas": "gas.consumption",
}

# ---- options (v1.1.0) -------------------------------------------------------
CONF_TARIFFS = "tariffs"
CONF_INCLUDE_STANDING = "include_standing_charge"
CONF_SCAN_HOURS = "scan_interval_hours"
CONF_LOOKBACK_DAYS = "lookback_days"
CONF_BACKFILL_DAYS = "backfill_days"
CONF_EV_ENTITY = "ev_energy_entity"
CONF_EV_THRESHOLD = "ev_threshold_kwh"

# ---- tariff fields ----------------------------------------------------------
T_ID = "id"
T_NAME = "name"
T_START = "start"  # "YYYY-MM-DD", from local midnight
T_PEAK = "electricity_peak_rate"  # p/kWh
T_OFFPEAK = "electricity_offpeak_rate"  # p/kWh (same as peak = single rate)
T_OP_START = "offpeak_start"  # "HH:MM" or "HH:MM:SS"
T_OP_END = "offpeak_end"
T_CLOCK = "clock"  # "local" (UK clock time, follows BST) or "gmt" (GMT all year)
T_ELEC_STANDING = "electricity_standing_charge"  # p/day
T_GAS_RATE = "gas_unit_rate"  # p/kWh
T_GAS_STANDING = "gas_standing_charge"  # p/day
T_EV_OFFPEAK = "ev_hours_offpeak"  # hours with EV charging count as off-peak

CLOCK_LOCAL = "local"
CLOCK_GMT = "gmt"

# Fields that change prices (name and id do not).
PRICE_FIELDS = (
    T_START, T_PEAK, T_OFFPEAK, T_OP_START, T_OP_END, T_CLOCK,
    T_ELEC_STANDING, T_GAS_RATE, T_GAS_STANDING, T_EV_OFFPEAK,
)

# Start date used for the first tariff: it also covers everything before it.
EARLIEST_START = "2000-01-01"

DEFAULT_TARIFF = {
    T_NAME: "Tariff",
    T_START: EARLIEST_START,
    T_PEAK: 24.47,
    T_OFFPEAK: 24.47,
    T_OP_START: "00:00:00",
    T_OP_END: "06:00:00",
    T_CLOCK: CLOCK_LOCAL,
    T_ELEC_STANDING: 47.81,
    T_GAS_RATE: 7.64,
    T_GAS_STANDING: 29.16,
    T_EV_OFFPEAK: False,
}

DEFAULT_SETTINGS = {
    CONF_INCLUDE_STANDING: True,
    CONF_SCAN_HOURS: 3,
    CONF_LOOKBACK_DAYS: 7,
    CONF_BACKFILL_DAYS: 395,
    CONF_EV_THRESHOLD: 0.1,
}

# v1.0.x flat option keys (migrated into the first tariff)
OLD_ELEC_RATE = "electricity_unit_rate"
OLD_ELEC_STANDING = "electricity_standing_charge"
OLD_GAS_RATE = "gas_unit_rate"
OLD_GAS_STANDING = "gas_standing_charge"

# Glowmarkt allows at most ~10 days per PT30M request; stay well inside that.
CHUNK_DAYS = 7
