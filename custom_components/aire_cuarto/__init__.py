"""Integración «Aire cuarto»: control proporcional de un aire IR sin termostato."""

from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
import datetime as dt

from .api import TuyaIR
from .const import (
    CONF_ACCESS_ID,
    CONF_ACCESS_SECRET,
    CONF_ENDPOINT,
    CONF_INFRARED_ID,
    CONF_REMOTE_ID,
    CONF_REMOTE_INDEX,
    CONF_SENSOR,
    DOMAIN,
    INTERVALO_CONTROL,
    TEMP_MAX,
    TEMP_MIN,
)
from .coordinator import AireCoordinator

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.CLIMATE]

ESQUEMA_DECLARAR = vol.Schema({
    vol.Optional("power"): vol.In([0, 1]),
    vol.Optional("setpoint"): vol.All(vol.Coerce(int), vol.Range(TEMP_MIN, TEMP_MAX)),
})


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    api = TuyaIR(
        async_get_clientsession(hass),
        entry.data[CONF_ACCESS_ID],
        entry.data[CONF_ACCESS_SECRET],
        entry.data[CONF_ENDPOINT],
        entry.data[CONF_INFRARED_ID],
        entry.data[CONF_REMOTE_ID],
        entry.data[CONF_REMOTE_INDEX],
    )
    coordinator = AireCoordinator(hass, api, entry.data[CONF_SENSOR], entry.entry_id)
    await coordinator.async_cargar()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # El lazo corre por reloj y no con cada lectura del sensor: cada corrección
    # cuesta ~20 pulsaciones IR (~25s), y corregir más rápido que la respuesta
    # térmica del cuarto produce oscilación, no precisión.
    async def _tick(_now):
        await coordinator.async_tick()

    entry.async_on_unload(
        async_track_time_interval(hass, _tick, dt.timedelta(seconds=INTERVALO_CONTROL))
    )

    _registrar_servicios(hass)
    return True


def _registrar_servicios(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, "declarar_estado"):
        return

    def _coordinadores() -> list[AireCoordinator]:
        return list(hass.data.get(DOMAIN, {}).values())

    async def _declarar(call: ServiceCall) -> None:
        for c in _coordinadores():
            await c.async_declarar(
                power=call.data.get("power"), setpoint=call.data.get("setpoint")
            )

    async def _resincronizar(_call: ServiceCall) -> None:
        for c in _coordinadores():
            await c.async_resincronizar()

    async def _ventilador(_call: ServiceCall) -> None:
        for c in _coordinadores():
            await c.async_ciclar_ventilador()

    # Existe porque 'power' es un toggle y no tiene riel contra el cual topar:
    # si el estado se pierde o alguien usa el mando físico, la única forma de
    # recuperarlo es que un humano mire el aire y lo declare.
    hass.services.async_register(DOMAIN, "declarar_estado", _declarar, ESQUEMA_DECLARAR)
    hass.services.async_register(DOMAIN, "resincronizar", _resincronizar, vol.Schema({}))
    hass.services.async_register(DOMAIN, "ciclar_ventilador", _ventilador, vol.Schema({}))


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id)
        if not hass.data[DOMAIN]:
            for servicio in ("declarar_estado", "resincronizar", "ciclar_ventilador"):
                hass.services.async_remove(DOMAIN, servicio)
    return ok
