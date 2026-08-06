"""Cliente asíncrono de la Tuya Cloud API.

Es el mismo esquema de firma que el cliente sincrónico del repo, portado a
aiohttp: dentro de Home Assistant, una llamada bloqueante congela el event loop
entero y con ella toda la instancia.

    stringToSign = METHOD \\n sha256(body) \\n <headers> \\n <url+query ordenado>
    sign         = HMAC-SHA256(client_id + [access_token] + t + nonce + stringToSign)
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from urllib.parse import urlencode

import aiohttp

from .const import CATEGORY_AC, PRESS_DELAY

_LOGGER = logging.getLogger(__name__)


class TuyaError(Exception):
    """Fallo hablando con Tuya."""


class TuyaIR:
    """Habla con un repetidor IR de Tuya y el mando de aire asociado."""

    def __init__(self, session, access_id, access_secret, endpoint,
                 infrared_id, remote_id, remote_index):
        self._session = session
        self._access_id = access_id
        self._access_secret = access_secret
        self._endpoint = endpoint.rstrip("/")
        self._infrared_id = infrared_id
        self._remote_id = remote_id
        self._remote_index = remote_index
        self._token = None
        self._token_exp = 0.0
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ firma
    def _firmar(self, method, path, body_str, token):
        t = str(int(time.time() * 1000))
        nonce = ""
        content_sha = hashlib.sha256(body_str.encode()).hexdigest()
        string_to_sign = f"{method}\n{content_sha}\n\n{path}"
        msg = self._access_id + (token or "") + t + nonce + string_to_sign
        sign = hmac.new(
            self._access_secret.encode(), msg.encode(), hashlib.sha256
        ).hexdigest().upper()
        return sign, t, nonce

    async def _peticion(self, method, path, body=None, query=None, token=""):
        url_path = path
        if query:
            url_path += "?" + urlencode(sorted(query.items()))
        body_str = "" if body is None else json.dumps(body, separators=(",", ":"))
        sign, t, nonce = self._firmar(method, url_path, body_str, token)

        headers = {
            "client_id": self._access_id,
            "sign": sign,
            "t": t,
            "sign_method": "HMAC-SHA256",
            "nonce": nonce,
            "Content-Type": "application/json",
        }
        if token:
            headers["access_token"] = token

        try:
            async with self._session.request(
                method,
                self._endpoint + url_path,
                data=body_str.encode() if body_str else None,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                return json.loads(await resp.text())
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise TuyaError(f"red: {exc}") from exc
        except ValueError as exc:
            raise TuyaError(f"respuesta no era JSON: {exc}") from exc

    async def _token_valido(self):
        async with self._lock:
            if self._token and time.time() < self._token_exp:
                return self._token
            res = await self._peticion("GET", "/v1.0/token",
                                       query={"grant_type": "1"}, token=None)
            if not res.get("success"):
                raise TuyaError(f"no se pudo obtener token: {res}")
            self._token = res["result"]["access_token"]
            self._token_exp = time.time() + int(res["result"].get("expire_time", 7200)) - 60
            return self._token

    async def _get(self, path):
        return await self._peticion("GET", path, token=await self._token_valido())

    async def _post(self, path, body):
        return await self._peticion("POST", path, body=body,
                                    token=await self._token_valido())

    # --------------------------------------------------------------- acciones
    async def pulsar(self, key_id):
        """Manda una tecla aprendida y espera el espaciado entre ráfagas IR."""
        res = await self._post(
            f"/v2.0/infrareds/{self._infrared_id}/remotes/{self._remote_id}/raw/command",
            {
                "category_id": CATEGORY_AC,
                "remote_index": self._remote_index,
                "key_id": key_id,
            },
        )
        if not res.get("success"):
            raise TuyaError(f"tecla {key_id} falló: {res}")
        await asyncio.sleep(PRESS_DELAY)

    async def alternar_power(self, deseado):
        """OJO: es un TOGGLE, no un comando absoluto (verificado en hardware).

        El value se ignora y la tecla alterna. Quien llame a esto ya debe haber
        comprobado que hace falta cambiar: mandarlo sobre un aire encendido lo
        apagaría, y sin canal de retorno nadie se enteraría.
        """
        res = await self._post(
            f"/v2.0/infrareds/{self._infrared_id}/air-conditioners/{self._remote_id}/command",
            {"code": "power", "value": deseado},
        )
        if not res.get("success"):
            raise TuyaError(f"power falló: {res}")

    async def ciclar_ventilador(self):
        """Avanza una velocidad. 'wind' es cíclico: no se puede fijar un nivel."""
        res = await self._post(
            f"/v2.0/infrareds/{self._infrared_id}/air-conditioners/{self._remote_id}/command",
            {"code": "wind", "value": 1},   # valor irrelevante, sólo avanza
        )
        if not res.get("success"):
            raise TuyaError(f"ventilador falló: {res}")

    async def comprobar(self):
        """Verifica credenciales y que el hub esté vivo. Para el config flow."""
        res = await self._get(f"/v1.0/devices/{self._infrared_id}")
        if not res.get("success"):
            raise TuyaError(f"no se pudo leer el hub: {res.get('msg') or res}")
        if not res["result"].get("online"):
            raise TuyaError("el repetidor IR está desconectado")
        return res["result"].get("name", "hub IR")
