"""Constantes de la integración.

Los valores de temperatura son los REALES del equipo, medidos en su display, no
los que documenta Tuya para la categoría 5 (16..30). La doc describe la
categoría genérica; manda el hardware.
"""

DOMAIN = "aire_cuarto"

# Configuración (config flow)
CONF_ACCESS_ID = "access_id"
CONF_ACCESS_SECRET = "access_secret"
CONF_ENDPOINT = "endpoint"
CONF_INFRARED_ID = "infrared_id"
CONF_REMOTE_ID = "remote_id"
CONF_REMOTE_INDEX = "remote_index"
CONF_SENSOR = "sensor_entity"

DEFAULT_ENDPOINT = "https://apigw.tuyaus.com"
CATEGORY_AC = 5

# Rango real del equipo.
TEMP_MIN = 18
TEMP_MAX = 32

# Objetivo inicial para la habitación mientras el usuario no elija uno. No
# puede quedar en None: la tarjeta climate no dibuja el dial sin objetivo y la
# entidad se vuelve inoperable.
OBJETIVO_POR_DEFECTO = 24

# Pulsaciones para topar contra un riel desde cualquier punto del rango.
RESYNC_PRESSES = (TEMP_MAX - TEMP_MIN) + 1

# Teclas aprendidas. Son la única vía para mover la temperatura: el comando
# 'temp' absoluto responde 30100 porque el mando no tiene codeset en la
# librería de Tuya.
KEY_POWER = 1
KEY_TEMP_UP = 3
KEY_TEMP_DOWN = 4
KEY_WIND = 5

# Espaciado entre pulsaciones IR. Bajarlo acelera el recorrido del riel pero
# arriesga que el aire pierda pulsaciones, y una pulsación perdida desincroniza
# el estado sombra en silencio.
PRESS_DELAY = 0.45

# Lazo de control PI.
#   P reacciona ya a errores grandes: si el cuarto está 3° por encima, el aire
#     se va al piso en el primer ciclo en vez de bajar de uno en uno.
#   I acumula lento y absorbe el sesgo permanente que P nunca elimina.
KP = 1.0
BANDA_MUERTA = 0.5     # dentro de ±0.5° no se toca nada: es ruido, no señal
COMP_LIMITE = 8        # anti-windup
INTERVALO_CONTROL = 600  # 10 min; más rápido que la respuesta térmica oscila

STORAGE_KEY = f"{DOMAIN}.estado"
STORAGE_VERSION = 1
