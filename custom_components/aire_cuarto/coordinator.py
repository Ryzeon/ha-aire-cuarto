"""Estado sombra y lazo de control.

Dos hechos del hardware mandan sobre todo el diseño de este módulo:

  1. El setpoint del aire es INOBSERVABLE. El IR no tiene canal de retorno y el
     /ac/status de Tuya devuelve un placeholder congelado. Nadie puede leer en
     qué temperatura está el aire; sólo se puede deducir contando pulsaciones.

  2. 'power' es un TOGGLE. Mandarlo sobre un aire ya encendido lo apaga, y no
     hay forma de detectarlo.

De (1) sale la estrategia de riel: antes de fijar una temperatura se topa
contra un extremo del rango, así cada ajuste es autocorrectivo y da igual que
alguien haya tocado el mando físico.

De (2) sale que el power NO se puede recuperar solo. Si se pierde el estado,
queda en None y hay que declararlo a mano — nunca adivinarlo.
"""

from __future__ import annotations

import asyncio
import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .api import TuyaError, TuyaIR
from .const import (
    BANDA_MUERTA,
    COMP_LIMITE,
    KEY_TEMP_DOWN,
    KEY_TEMP_UP,
    KP,
    OBJETIVO_POR_DEFECTO,
    RESYNC_PRESSES,
    STORAGE_KEY,
    STORAGE_VERSION,
    TEMP_MAX,
    TEMP_MIN,
)

_LOGGER = logging.getLogger(__name__)


class AireCoordinator:
    """Traduce «quiero el cuarto a 20°» en pulsaciones IR."""

    def __init__(self, hass: HomeAssistant, api: TuyaIR, sensor_entity: str,
                 entry_id: str):
        self.hass = hass
        self.api = api
        self.sensor_entity = sensor_entity

        # Estado sombra. setpoint None = desconocido, y es un valor legítimo:
        # se recupera solo en la próxima orden. power None también es
        # desconocido, pero ese NO se recupera solo (ver docstring del módulo).
        self.power: int | None = None
        self.setpoint: int | None = None
        self.compensacion: int = 0
        self.objetivo: float | None = None   # lo que se le pide a la habitación

        # Por entrada, no global: dos aires configurados compartirían archivo y
        # se pisarían el estado sombra el uno al otro.
        self._store = Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry_id}")
        # El IR es serie: dos secuencias solapadas se intercalan y corrompen el
        # estado sombra. Una a la vez, siempre.
        self._lock = asyncio.Lock()
        self._listeners: list = []
        self._tick_task: asyncio.Task | None = None

    # --------------------------------------------------------- persistencia
    async def async_cargar(self):
        datos = await self._store.async_load() or {}
        self.power = datos.get("power")
        self.setpoint = datos.get("setpoint")
        self.compensacion = datos.get("compensacion", 0)
        # El objetivo SÍ necesita un valor por defecto, a diferencia de power y
        # setpoint. Sin él la tarjeta climate no puede dibujar el dial y se
        # queda inerte: no deja encender ni ajustar nada.
        self.objetivo = datos.get("objetivo") or OBJETIVO_POR_DEFECTO

    async def _guardar(self):
        await self._store.async_save({
            "power": self.power,
            "setpoint": self.setpoint,
            "compensacion": self.compensacion,
            "objetivo": self.objetivo,
        })
        self._avisar()

    def añadir_listener(self, cb):
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    def _avisar(self):
        for cb in self._listeners:
            cb()

    # ------------------------------------------------------------- lecturas
    def temperatura_cuarto(self) -> float | None:
        """Lo que mide el sensor externo. El aire no mide nada."""
        estado = self.hass.states.get(self.sensor_entity)
        if estado is None or estado.state in ("unknown", "unavailable", None):
            return None
        try:
            return float(estado.state)
        except (TypeError, ValueError):
            return None

    # ------------------------------------------------------------- acciones
    async def _topar(self, hacia_max: bool):
        """Topa contra un riel: al terminar el aire está ahí, viniera de donde viniera."""
        tecla = KEY_TEMP_UP if hacia_max else KEY_TEMP_DOWN
        riel = TEMP_MAX if hacia_max else TEMP_MIN

        # Desconocido ANTES de empezar: si la secuencia se corta a la mitad, el
        # estado guardado no miente, sólo admite que no sabe.
        self.setpoint = None
        await self._guardar()

        for _ in range(RESYNC_PRESSES):
            await self.api.pulsar(tecla)

        self.setpoint = riel
        await self._guardar()

    async def async_fijar_setpoint(self, objetivo_aire: int):
        """Riel primero, siempre — incluso cuando creemos saber dónde está.

        Confiar en el valor previo sería confiar en que nadie tocó el mando
        físico, y eso no se puede verificar. El riel se elige por cercanía para
        no gastar pulsaciones de más.
        """
        objetivo_aire = max(TEMP_MIN, min(TEMP_MAX, int(objetivo_aire)))

        async with self._lock:
            medio = (TEMP_MIN + TEMP_MAX) / 2
            hacia_max = objetivo_aire > medio
            await self._topar(hacia_max)

            delta = objetivo_aire - self.setpoint
            if delta:
                tecla = KEY_TEMP_UP if delta > 0 else KEY_TEMP_DOWN
                self.setpoint = None
                await self._guardar()
                for _ in range(abs(delta)):
                    await self.api.pulsar(tecla)

            self.setpoint = objetivo_aire
            await self._guardar()

    async def async_resincronizar(self):
        async with self._lock:
            await self._topar(hacia_max=False)

    async def async_power(self, encender: bool):
        deseado = 1 if encender else 0

        if self.power is None:
            raise TuyaError(
                "El estado de encendido es desconocido y 'power' es un toggle: "
                "alternarlo a ciegas podría apagar el aire creyendo que lo "
                "enciende. Usa el servicio aire_cuarto.declarar_estado."
            )
        if self.power == deseado:
            return  # ya está así; mandar el toggle lo invertiría

        async with self._lock:
            await self.api.alternar_power(deseado)
            self.power = deseado
            if not encender:
                # La compensación acumulada no debe heredarse: cuando vuelva a
                # encenderse las condiciones serán otras y arrancar con una
                # corrección vieja hace sobreactuar al lazo.
                self.compensacion = 0
            await self._guardar()

    async def async_ciclar_ventilador(self):
        async with self._lock:
            await self.api.ciclar_ventilador()

    async def async_declarar(self, power=None, setpoint=None):
        """Un humano mira el aire y declara la verdad.

        Es la única forma de recuperar el power, que no tiene riel contra el
        cual topar.
        """
        if power is not None:
            self.power = int(power)
        if setpoint is not None:
            self.setpoint = max(TEMP_MIN, min(TEMP_MAX, int(setpoint)))
        await self._guardar()

    async def async_fijar_objetivo(self, objetivo: float):
        """Cambia lo que se le pide a la HABITACIÓN y recalcula en segundo plano."""
        self.objetivo = float(objetivo)
        self.compensacion = 0   # objetivo nuevo, corrección vieja no sirve
        await self._guardar()
        self.lanzar_tick()

    def lanzar_tick(self):
        """Corrige en segundo plano, sin hacer esperar a quien dio la orden.

        Mover el setpoint son ~20 pulsaciones IR, unos 25 segundos. Esperar a
        que terminen haría que Alexa —que corta a los 8— diera el dispositivo
        por no disponible aunque el aire sí se esté ajustando, y dejaría la
        interfaz girando medio minuto.

        Si ya hay una corrección en vuelo no se encola otra: el candado las
        serializaría igualmente, y apilarlas sólo repetiría ráfagas IR sobre el
        mismo aparato. Un objetivo cambiado durante esos segundos lo recoge el
        ciclo periódico.
        """
        if self._tick_task and not self._tick_task.done():
            return
        self._tick_task = self.hass.async_create_task(self.async_tick(forzar=True))

    # ----------------------------------------------------------- lazo de control
    def _setpoint_deseado(self, error: float) -> int:
        """setpoint = objetivo - P·error + I, recortado al rango del equipo."""
        crudo = self.objetivo - KP * error + self.compensacion
        return max(TEMP_MIN, min(TEMP_MAX, int(round(crudo))))

    async def async_tick(self, forzar: bool = False):
        """Un ciclo del lazo. Lo llama un temporizador cada INTERVALO_CONTROL."""
        if self.power != 1 or self.objetivo is None:
            return

        actual = self.temperatura_cuarto()
        if actual is None:
            _LOGGER.debug("sensor %s sin lectura válida, se salta el ciclo",
                          self.sensor_entity)
            return

        error = actual - self.objetivo

        # La banda muerta congela TODA la acción, no sólo el integral. Si sólo
        # frenara el integral, el proporcional seguiría moviendo el setpoint
        # ante cada temblor del sensor, y cada movimiento son ~20 pulsaciones
        # IR reales.
        if abs(error) <= BANDA_MUERTA and not forzar and self.setpoint is not None:
            return

        deseado = self._setpoint_deseado(error)

        # Anti-windup de verdad: no acumular cuando la salida ya está saturada.
        # Un simple recorte a ±8 limita el integral pero no evita que crezca
        # mientras el aire está topado, y luego tarda ciclos en soltar.
        saturado = deseado in (TEMP_MIN, TEMP_MAX)
        empuja_mas_alla = (
            (deseado == TEMP_MIN and error > BANDA_MUERTA)
            or (deseado == TEMP_MAX and error < -BANDA_MUERTA)
        )
        if not (saturado and empuja_mas_alla):
            ajuste = -1 if error > BANDA_MUERTA else (1 if error < -BANDA_MUERTA else 0)
            self.compensacion = max(-COMP_LIMITE,
                                    min(COMP_LIMITE, self.compensacion + ajuste))
            deseado = self._setpoint_deseado(error)

        if deseado == self.setpoint:
            await self._guardar()
            return

        _LOGGER.info("cuarto %.1f° objetivo %.1f° error %+.1f° P %+.1f I %+d -> aire %d°",
                     actual, self.objetivo, error, -KP * error, self.compensacion, deseado)
        await self.async_fijar_setpoint(deseado)
