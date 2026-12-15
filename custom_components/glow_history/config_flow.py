"""Config flow (Bright login) and options menu (tariff history and import settings)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any
from uuid import uuid4

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector as sel
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import GlowApi, GlowApiError, GlowAuthError
from .const import (
    CLOCK_GMT,
    CLOCK_LOCAL,
    CONF_BACKFILL_DAYS,
    CONF_EV_ENTITY,
    CONF_EV_THRESHOLD,
    CONF_INCLUDE_STANDING,
    CONF_LOOKBACK_DAYS,
    CONF_SCAN_HOURS,
    CONF_TARIFFS,
    DEFAULT_SETTINGS,
    DEFAULT_TARIFF,
    DOMAIN,
    EARLIEST_START,
    T_CLOCK,
    T_ELEC_STANDING,
    T_EV_OFFPEAK,
    T_GAS_RATE,
    T_GAS_STANDING,
    T_ID,
    T_NAME,
    T_OFFPEAK,
    T_OP_END,
    T_OP_START,
    T_PEAK,
    T_START,
)


async def _validate(hass, username: str, password: str) -> str | None:
    """Return an error key, or None if the login works."""
    api = GlowApi(async_get_clientsession(hass), username, password)
    try:
        await api.authenticate()
    except GlowAuthError:
        return "invalid_auth"
    except GlowApiError:
        return "cannot_connect"
    return None


def _new_tariff(**values) -> dict:
    return {**DEFAULT_TARIFF, T_ID: uuid4().hex[:8], **values}


class GlowHistoryConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for the Bright login."""

    VERSION = 1
    MINOR_VERSION = 2

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            await self.async_set_unique_id(username.lower())
            self._abort_if_unique_id_configured()
            error = await _validate(self.hass, username, user_input[CONF_PASSWORD])
            if error:
                errors["base"] = error
            else:
                return self.async_create_entry(
                    title=f"Glow ({username})",
                    data={CONF_USERNAME: username, CONF_PASSWORD: user_input[CONF_PASSWORD]},
                    options={**DEFAULT_SETTINGS, CONF_TARIFFS: [_new_tariff()]},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_USERNAME): str, vol.Required(CONF_PASSWORD): str}
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            error = await _validate(
                self.hass, entry.data[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return GlowHistoryOptionsFlow()


def _money(unit: str) -> sel.NumberSelector:
    return sel.NumberSelector(
        sel.NumberSelectorConfig(min=0, max=1000, step="any", mode=sel.NumberSelectorMode.BOX,
                                 unit_of_measurement=unit)
    )


def _fmt_date(s: str) -> str:
    if str(s)[:10] <= EARLIEST_START:
        return "the start"
    d = date.fromisoformat(str(s)[:10])
    return f"{d.day} {d.strftime('%b %Y')}"


def _hm(v: str) -> str:
    return str(v)[:5]


def _summary(t: dict) -> str:
    t = {**DEFAULT_TARIFF, **t}
    if float(t[T_PEAK]) != float(t[T_OFFPEAK]):
        clock = "GMT" if t[T_CLOCK] == CLOCK_GMT else "UK clock"
        elec = (f"day {t[T_PEAK]}p, night {t[T_OFFPEAK]}p "
                f"({_hm(t[T_OP_START])}–{_hm(t[T_OP_END])} {clock})")
        if t[T_EV_OFFPEAK]:
            elec += ", EV hours off-peak"
    else:
        elec = f"{t[T_PEAK]}p"
    return (f"{t[T_NAME]} · from {_fmt_date(t[T_START])} · electricity {elec}, "
            f"{t[T_ELEC_STANDING]}p/day · gas {t[T_GAS_RATE]}p, {t[T_GAS_STANDING]}p/day")


class GlowHistoryOptionsFlow(OptionsFlow):
    """Menu: add / edit / remove a tariff, or change import settings."""

    def __init__(self) -> None:
        self._edit_id: str | None = None

    @property
    def _opts(self) -> dict[str, Any]:
        return {**DEFAULT_SETTINGS, **self.config_entry.options}

    def _tariffs(self) -> list[dict]:
        rows = [dict(t) for t in (self._opts.get(CONF_TARIFFS) or [])]
        for t in rows:
            t.setdefault(T_ID, f"s{str(t.get(T_START, EARLIEST_START))[:10]}")
        return sorted(rows, key=lambda t: str(t.get(T_START, EARLIEST_START)))

    def _save(self, tariffs: list[dict] | None = None, **settings) -> ConfigFlowResult:
        data = {**self._opts, **settings}
        if tariffs is not None:
            data[CONF_TARIFFS] = sorted(tariffs, key=lambda t: str(t[T_START]))
        return self.async_create_entry(data=data)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        lines = "\n".join(f"- {_summary(t)}" for t in self._tariffs())
        return self.async_show_menu(
            step_id="init",
            menu_options=["add_tariff", "pick_edit", "pick_remove", "settings"],
            description_placeholders={"tariffs": lines},
        )

    # ---------------------------------------------------------------- tariff form
    def _tariff_schema(self, d: dict) -> vol.Schema:
        d = {**DEFAULT_TARIFF, **d}
        return vol.Schema(
            {
                vol.Required(T_NAME, default=d[T_NAME]): sel.TextSelector(),
                vol.Required(T_START, default=str(d[T_START])[:10]): sel.DateSelector(),
                vol.Required(T_PEAK, default=float(d[T_PEAK])): _money("p/kWh"),
                vol.Required(T_OFFPEAK, default=float(d[T_OFFPEAK])): _money("p/kWh"),
                vol.Required(T_OP_START, default=str(d[T_OP_START])): sel.TimeSelector(),
                vol.Required(T_OP_END, default=str(d[T_OP_END])): sel.TimeSelector(),
                vol.Required(T_CLOCK, default=d[T_CLOCK]): sel.SelectSelector(
                    sel.SelectSelectorConfig(
                        options=[CLOCK_LOCAL, CLOCK_GMT], translation_key="clock",
                        mode=sel.SelectSelectorMode.LIST,
                    )
                ),
                vol.Required(T_ELEC_STANDING, default=float(d[T_ELEC_STANDING])): _money("p/day"),
                vol.Required(T_GAS_RATE, default=float(d[T_GAS_RATE])): _money("p/kWh"),
                vol.Required(T_GAS_STANDING, default=float(d[T_GAS_STANDING])): _money("p/day"),
                vol.Required(T_EV_OFFPEAK, default=bool(d[T_EV_OFFPEAK])): sel.BooleanSelector(),
            }
        )

    def _check(self, user_input: dict, exclude_id: str | None) -> dict[str, str]:
        start = str(user_input[T_START])[:10]
        try:
            date.fromisoformat(start)
        except ValueError:
            return {T_START: "bad_date"}
        for t in self._tariffs():
            if t[T_ID] != exclude_id and str(t[T_START])[:10] == start:
                return {T_START: "duplicate_start"}
        return {}

    def _clean(self, user_input: dict) -> dict:
        out = dict(user_input)
        out[T_START] = str(out[T_START])[:10]
        for k in (T_PEAK, T_OFFPEAK, T_ELEC_STANDING, T_GAS_RATE, T_GAS_STANDING):
            out[k] = round(float(out[k]), 4)
        out[T_EV_OFFPEAK] = bool(out[T_EV_OFFPEAK])
        return out

    async def async_step_add_tariff(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._check(user_input, None)
            if not errors:
                return self._save(self._tariffs() + [_new_tariff(**self._clean(user_input))])
        latest = self._tariffs()[-1] if self._tariffs() else DEFAULT_TARIFF
        defaults = {**latest, T_NAME: "New tariff", T_START: date.today().isoformat()}
        return self.async_show_form(
            step_id="add_tariff",
            data_schema=self.add_suggested_values_to_schema(self._tariff_schema(defaults), user_input or {}),
            errors=errors,
        )

    def _pick_schema(self) -> vol.Schema:
        return vol.Schema(
            {
                vol.Required("tariff"): sel.SelectSelector(
                    sel.SelectSelectorConfig(
                        options=[sel.SelectOptionDict(value=t[T_ID], label=_summary(t)) for t in self._tariffs()],
                        mode=sel.SelectSelectorMode.LIST,
                    )
                )
            }
        )

    async def async_step_pick_edit(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._edit_id = user_input["tariff"]
            return await self.async_step_edit_tariff()
        return self.async_show_form(step_id="pick_edit", data_schema=self._pick_schema())

    async def async_step_edit_tariff(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        tariffs = self._tariffs()
        current = next((t for t in tariffs if t[T_ID] == self._edit_id), None)
        if current is None:
            return self.async_abort(reason="not_found")
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._check(user_input, self._edit_id)
            if not errors:
                updated = [
                    {**t, **self._clean(user_input)} if t[T_ID] == self._edit_id else t for t in tariffs
                ]
                return self._save(updated)
        return self.async_show_form(
            step_id="edit_tariff",
            data_schema=self.add_suggested_values_to_schema(self._tariff_schema(current), user_input or {}),
            errors=errors,
        )

    async def async_step_pick_remove(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        tariffs = self._tariffs()
        if len(tariffs) < 2:
            return self.async_abort(reason="last_tariff")
        if user_input is not None:
            return self._save([t for t in tariffs if t[T_ID] != user_input["tariff"]])
        return self.async_show_form(step_id="pick_remove", data_schema=self._pick_schema())

    # ---------------------------------------------------------------- settings
    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        cur = self._opts
        if user_input is not None:
            settings = {
                CONF_INCLUDE_STANDING: bool(user_input[CONF_INCLUDE_STANDING]),
                CONF_SCAN_HOURS: int(user_input[CONF_SCAN_HOURS]),
                CONF_LOOKBACK_DAYS: int(user_input[CONF_LOOKBACK_DAYS]),
                CONF_BACKFILL_DAYS: int(user_input[CONF_BACKFILL_DAYS]),
                CONF_EV_ENTITY: user_input.get(CONF_EV_ENTITY) or None,
                CONF_EV_THRESHOLD: float(user_input[CONF_EV_THRESHOLD]),
            }
            return self._save(None, **settings)
        schema = vol.Schema(
            {
                vol.Required(CONF_INCLUDE_STANDING, default=cur[CONF_INCLUDE_STANDING]): sel.BooleanSelector(),
                vol.Required(CONF_SCAN_HOURS, default=cur[CONF_SCAN_HOURS]): sel.NumberSelector(
                    sel.NumberSelectorConfig(min=1, max=24, step=1, mode=sel.NumberSelectorMode.SLIDER)
                ),
                vol.Required(CONF_LOOKBACK_DAYS, default=cur[CONF_LOOKBACK_DAYS]): sel.NumberSelector(
                    sel.NumberSelectorConfig(min=2, max=30, step=1, mode=sel.NumberSelectorMode.SLIDER)
                ),
                vol.Required(CONF_BACKFILL_DAYS, default=cur[CONF_BACKFILL_DAYS]): sel.NumberSelector(
                    sel.NumberSelectorConfig(min=1, max=1100, step=1, mode=sel.NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    CONF_EV_ENTITY, description={"suggested_value": cur.get(CONF_EV_ENTITY)}
                ): sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor")),
                vol.Required(CONF_EV_THRESHOLD, default=cur[CONF_EV_THRESHOLD]): sel.NumberSelector(
                    sel.NumberSelectorConfig(min=0.01, max=5, step=0.01, mode=sel.NumberSelectorMode.BOX,
                                             unit_of_measurement="kWh")
                ),
            }
        )
        return self.async_show_form(step_id="settings", data_schema=schema)
