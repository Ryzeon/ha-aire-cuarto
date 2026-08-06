"""Alta desde la UI: credenciales de Tuya, IDs del mando y sensor del cuarto."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import TuyaError, TuyaIR
from .const import (
    CONF_ACCESS_ID,
    CONF_ACCESS_SECRET,
    CONF_ENDPOINT,
    CONF_INFRARED_ID,
    CONF_REMOTE_ID,
    CONF_REMOTE_INDEX,
    CONF_SENSOR,
    DEFAULT_ENDPOINT,
    DOMAIN,
)

ESQUEMA = vol.Schema({
    vol.Required(CONF_ACCESS_ID): TextSelector(),
    vol.Required(CONF_ACCESS_SECRET): TextSelector(
        TextSelectorConfig(type=TextSelectorType.PASSWORD)
    ),
    vol.Required(CONF_ENDPOINT, default=DEFAULT_ENDPOINT): TextSelector(),
    vol.Required(CONF_INFRARED_ID): TextSelector(),
    vol.Required(CONF_REMOTE_ID): TextSelector(),
    vol.Required(CONF_REMOTE_INDEX): vol.Coerce(int),
    vol.Required(CONF_SENSOR): EntitySelector(
        EntitySelectorConfig(domain="sensor", device_class="temperature")
    ),
})


class AireConfigFlow(ConfigFlow, domain=DOMAIN):
    """Pide lo mínimo y lo comprueba antes de aceptarlo."""

    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        errores: dict[str, str] = {}

        if user_input is not None:
            api = TuyaIR(
                async_get_clientsession(self.hass),
                user_input[CONF_ACCESS_ID],
                user_input[CONF_ACCESS_SECRET],
                user_input[CONF_ENDPOINT],
                user_input[CONF_INFRARED_ID],
                user_input[CONF_REMOTE_ID],
                user_input[CONF_REMOTE_INDEX],
            )
            try:
                # Comprobar aquí evita el clásico "se configuró bien pero nada
                # responde": si las credenciales fallan o el hub está caído, es
                # ahora cuando hay que decirlo.
                nombre = await api.comprobar()
            except TuyaError as exc:
                errores["base"] = "cannot_connect"
                self.context["ultimo_error"] = str(exc)
            else:
                await self.async_set_unique_id(user_input[CONF_REMOTE_ID])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Aire cuarto ({nombre})", data=user_input
                )

        return self.async_show_form(
            step_id="user",
            data_schema=ESQUEMA,
            errors=errores,
            description_placeholders={"error": self.context.get("ultimo_error", "")},
        )
