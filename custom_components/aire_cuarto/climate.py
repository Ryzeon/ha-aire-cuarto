"""La entidad climate: lo que ves en la UI y lo que oye Alexa.

Cuidado con qué significa cada temperatura, porque no es lo habitual:

    target_temperature   -> lo que le pides a la HABITACIÓN
    current_temperature  -> lo que mide el sensor externo
    setpoint_aire        -> en qué temperatura está puesto el aire (atributo)

En un termostato normal los dos primeros bastan porque el equipo se regula solo.
Aquí el aire no mide nada, así que el tercero es una salida de control calculada
y merece exponerse: es la diferencia entre «pedí 20» y «para lograrlo el aire
tiene que estar en 18».
"""

from __future__ import annotations

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event

from .const import BANDA_MUERTA, DOMAIN, TEMP_MAX, TEMP_MIN
from .coordinator import AireCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: AireCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AireClimate(coordinator, entry)])


class AireClimate(ClimateEntity):
    """Termostato de habitación sobre un aire que no sabe dónde está."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_min_temp = TEMP_MIN
    _attr_max_temp = TEMP_MAX
    _attr_target_temperature_step = 1

    def __init__(self, coordinator: AireCoordinator, entry: ConfigEntry) -> None:
        self._c = coordinator
        self._attr_unique_id = f"{entry.entry_id}_climate"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.entry_id)},
            "name": entry.title,
            "manufacturer": "Tuya",
            "model": "Aire IR + sensor externo",
        }

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._c.añadir_listener(self._al_cambiar))
        # Sin esto, current_temperature solo se refrescaba cuando el lazo
        # guardaba algo: como mucho cada 10 minutos, y solo si había decidido
        # mover el setpoint. El resto del tiempo Home Assistant servía un valor
        # congelado, y Alexa mostraba lo último que le contamos.
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._c.sensor_entity], self._sensor_cambio
            )
        )

    @callback
    def _al_cambiar(self) -> None:
        self.async_write_ha_state()

    @callback
    def _sensor_cambio(self, _event) -> None:
        self.async_write_ha_state()

    # ------------------------------------------------------------- lecturas
    @property
    def current_temperature(self) -> float | None:
        return self._c.temperatura_cuarto()

    @property
    def target_temperature(self) -> float | None:
        return self._c.objetivo

    @property
    def hvac_mode(self) -> HVACMode:
        # power None (desconocido) se muestra como apagado, pero async_power se
        # negará a actuar: preferimos una UI conservadora a alternar a ciegas.
        return HVACMode.COOL if self._c.power == 1 else HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction:
        if self._c.power != 1:
            return HVACAction.OFF
        actual = self._c.temperatura_cuarto()
        if actual is None or self._c.objetivo is None:
            return HVACAction.IDLE
        # "Enfriando" significa que el lazo tiene trabajo pendiente, no que el
        # compresor esté girando: eso no lo podemos saber.
        return (
            HVACAction.COOLING
            if actual - self._c.objetivo > BANDA_MUERTA
            else HVACAction.IDLE
        )

    # Sin propiedad `available`: la entidad sigue operable aunque el sensor
    # falle. El lazo no podrá regular —y se salta los ciclos— pero encender y
    # apagar debe seguir funcionando, que es justo lo que hace falta cuando el
    # termómetro muere con el aire encendido. La avería se ve en
    # current_temperature, que queda en None.

    @property
    def extra_state_attributes(self) -> dict:
        return {
            # None es informativo, no un fallo: significa que la próxima orden
            # topará contra un riel para recuperar certeza.
            "setpoint_aire": self._c.setpoint,
            "compensacion": self._c.compensacion,
            "sensor": self._c.sensor_entity,
        }

    # ------------------------------------------------------------- acciones
    async def async_set_temperature(self, **kwargs) -> None:
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is not None:
            await self._c.async_fijar_objetivo(float(temp))

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self._c.async_power(hvac_mode == HVACMode.COOL)
        if hvac_mode == HVACMode.COOL:
            # En segundo plano: encender responde rápido, pero ajustar el
            # setpoint son ~25s de pulsaciones y Alexa corta a los 8.
            self._c.lanzar_tick()

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.COOL)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
