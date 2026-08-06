# Aire cuarto — control proporcional de un aire IR para Home Assistant

Integración para aires acondicionados controlados por un **repetidor IR de
Tuya** que no tienen termostato propio, usando un **sensor de temperatura
externo** como única referencia real.

Le pides una temperatura a la **habitación**, no al aire. La integración
calcula en qué temperatura poner el aire para sostenerla, y la corrige sola
conforme cambian las condiciones.

## Para quién es esto

Si la integración oficial de Tuya te deja el aire con `entities` vacío, o si
los comandos a la API devuelven `success: true` pero `result: false`, o el
error `30100 / 没有查询到码库`, probablemente tienes el mismo montaje que
motivó este código.

**El diagnóstico:** el mando fue dado de alta por *aprendizaje*, no emparejado
contra la librería de códigos IR de Tuya. Sin codeset, Tuya no puede componer
una trama de estado completo, y todo lo que dependa de ello falla:

| Operación | Resultado |
|---|---|
| `power` | ✅ funciona — **pero suele ser un toggle** |
| `wind` | ✅ acepta — **pero suele ser cíclico**, el valor se ignora |
| `temp` absoluto | ❌ `30100` |
| `mode` | ❌ `30100` |
| `scenes/command` (estado completo) | ❌ `30100` |
| teclas aprendidas `raw` (±1°) | ✅ funciona |
| integración oficial `infrared_ac` | ❌ `entities` vacío — misma causa |

Y hay una segunda restricción, más incómoda: **el setpoint es inobservable**.
El IR no tiene canal de retorno, y `GET /ac/status` de Tuya devuelve un
placeholder congelado que no refleja la realidad. No se puede leer en qué
temperatura está el aire. Nunca.

## Cómo lo resuelve

**Riel primero.** Como el setpoint no se puede leer, cada ajuste topa contra un
extremo del rango (el más cercano al objetivo) y cuenta pulsaciones desde ahí.
Cuesta 15–22 pulsaciones, unos 20–30 segundos, pero cada operación es
autocorrectiva: da igual que alguien haya usado el mando físico entre medias.

**Toggle consciente.** Si `power` alterna en vez de fijar, mandarlo sobre un
aire ya encendido lo apaga y nadie se entera. La integración compara contra su
estado interno y no manda nada si ya coincide. Cuando ese estado se pierde
queda como *desconocido* y se niega a actuar, en vez de adivinar — porque el
power no tiene riel contra el cual topar.

**Control PI.** El setpoint del aire no es lo que pides: es una salida de
control.

```
setpoint_aire = objetivo − Kp·error + compensación
```

El término proporcional reacciona ya a errores grandes (cuarto 3° por encima →
el aire al piso en el primer ciclo). El integral acumula lento y absorbe el
sesgo permanente que el proporcional nunca elimina: si con el aire en 19 el
cuarto se queda en 21, va bajando hasta que se sostenga donde pediste. Eso es
lo que aguanta perturbaciones que el sistema no puede ver — sol en la ventana,
gente, una puerta abierta.

Detalles que importan más de lo que parecen:

- **Banda muerta de ±0.5° que congela toda la acción**, no sólo el integral. Si
  sólo frenara el integral, el proporcional seguiría moviendo el setpoint ante
  cada temblor del sensor, y cada movimiento son ~20 pulsaciones IR reales.
- **Anti-windup de verdad**: deja de acumular cuando la salida está saturada y
  el error sigue empujando en la misma dirección. Un simple recorte limita el
  integral pero no evita que crezca mientras el aire está topado, y luego tarda
  ciclos en soltar.
- **Un ciclo cada 10 minutos.** El sensor suele ir a pilas y reporta espaciado;
  la inercia térmica de una habitación se mide en minutos. Corregir más rápido
  que la respuesta del sistema produce oscilación, no precisión.

## Instalación

HACS → Integraciones → ⋮ → Repositorios personalizados → añadir este repo con
categoría **Integration**. Instalar, reiniciar Home Assistant, y luego
Ajustes → Dispositivos y servicios → Añadir integración → «Aire cuarto».

### Qué te va a pedir

| Dato | Dónde sale |
|---|---|
| Access ID / Secret | Tuya IoT Platform → tu proyecto cloud → Overview |
| Endpoint | El del centro de datos de tu cuenta (`apigw.tuyaus.com`, `apigw.tuyaeu.com`, …) |
| ID del repetidor IR | `GET /v2.0/infrareds/{id}/remotes` o el device list del proyecto |
| ID del mando | El mismo listado, es el mando del aire |
| Índice del mando | `remote_index` del listado de mandos |
| Sensor de temperatura | La entidad de tu termómetro del cuarto |

### Primer arranque

El estado de encendido aparece como **desconocido**, y es lo correcto: `power`
es una tecla de alternancia y adivinar invertiría el control. Míralo una vez y
declara la verdad:

```yaml
action: aire_cuarto.declarar_estado
data:
  power: 1        # 1 encendido, 0 apagado
  setpoint: 18    # lo que marca el display del aire
```

## Servicios

| Servicio | Para qué |
|---|---|
| `aire_cuarto.declarar_estado` | Declarar el estado real tras usar el mando físico |
| `aire_cuarto.resincronizar` | Topar contra el mínimo y recuperar certeza (~25 s) |
| `aire_cuarto.ciclar_ventilador` | Avanzar una velocidad (no se puede fijar un nivel) |

## La entidad

`climate.aire_cuarto`. Ojo con qué significa cada temperatura, porque no es lo
habitual:

| Campo | Qué es |
|---|---|
| `temperature` | Lo que le pides a la **habitación** |
| `current_temperature` | Lo que mide el sensor externo |
| `setpoint_aire` (atributo) | En qué temperatura está puesto el **aire** |
| `compensacion` (atributo) | Cuánto se desvía el aire para sostener el objetivo |

Alexa y Google la ven como un termostato corriente: «pon el cuarto a 20 grados»
ajusta el objetivo y el lazo hace el resto.

## Límites conocidos

**Si usas el mando físico para encender o apagar, el estado interno queda
invertido** y no hay forma de detectarlo. Se corrige con
`aire_cuarto.declarar_estado`. La temperatura no sufre este problema: se
autocorrige en el siguiente ajuste.

**El ventilador sólo avanza, no se puede fijar.** La tecla es cíclica y no hay
forma de leer en qué velocidad está. Un ciclo no tiene riel contra el cual
topar, así que automatizarlo metería una deriva indetectable en un sistema que
en temperatura es autocorrectivo. Queda como acción manual a propósito.

**El rango de temperatura está fijado en 18–32 °C** en `const.py`. Es el de mi
equipo, medido en su display, y difiere del 16–30 que Tuya documenta para la
categoría genérica. Manda el hardware: comprueba el tuyo y ajústalo si hace
falta, porque de ese rango depende la aritmética de la resincronización.

**El sensor marca el techo de velocidad.** Si va a pilas y reporta cada media
hora, el lazo no puede reaccionar más rápido que eso, por bien afinado que
esté.

## Licencia

MIT
