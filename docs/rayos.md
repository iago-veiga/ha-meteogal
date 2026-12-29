# Rayos

Dos sensores por ubicación, sin clave: cuántos rayos han caído cerca en la última hora y a qué distancia cayó el último. Código en `lightning.py` (qué cuenta como cercano) y `LightningCoordinator`.

## Fuente

`https://servizos.meteogalicia.gal/mgrss/observacion/jsonRaios.action`, de la [red de detección de rayos](https://www.meteogalicia.gal/web/observacion/raios) de MeteoGalicia. Da cada rayo de un día UTC con su hora, coordenadas e intensidad (`peakCurrent`, con signo). No hemos encontrado su documentación: esto sale de probarlo el 2026-12-29.

| Qué | Comprobado |
|---|---|
| Hora (`fecha`) | En **UTC**. Los 347 rayos del 2026-12-19 (los dos tipos) repartidos en franjas de 2 horas dan exactamente las de `franxasHorariasRaios`, que su documentación da en UTC |
| `data=19/12/2026 12:30` | Los rayos desde esa hora UTC hasta el final de ese día. Con solo la fecha, el día entero; sin `data`, hoy |
| `tipo` | `0`: 183 rayos ese día; `1`: 164. Sin el parámetro, solo los de tipo 0. MeteoGalicia anunció el atributo para distinguir los rayos **intranube**, que tomamos como el tipo 1 |
| Ámbito | Toda la red, no solo Galicia: ese día, 76 de los 183 cayeron en Galicia |
| Día sin rayos, futuro o imposible | Lista vacía, sin error |

Según MeteoGalicia, la red sitúa los rayos a tierra con 500 m de precisión media y detecta más del 90 %; de los rayos entre nubes, solo entre el 5 y el 30 %. Por eso MeteoGal usa **solo los rayos a tierra**.

## Sensores

| Sensor | Estado | Atributos |
|---|---|---|
| `lightning_count` | Rayos en la última hora dentro del radio | — |
| `lightning_distance` | Distancia (km) del más reciente; desconocido si no hay | `time` (hora local) y `azimuth` (rumbo desde la ubicación, 0 norte, 90 este) |

- **Radio:** 10, 25, 50 (por defecto) o 100 km, en **Configurar**, igual para todas las ubicaciones.
- **Varios a la misma hora:** una descarga suele dar varios en el mismo segundo; el «último» es el más cercano de ellos.
- **Una petición cada 5 minutos** para todas las ubicaciones, desde hace una hora. No lleva coordenadas: la distancia se calcula en Home Assistant. La primera hora tras la medianoche UTC son dos, una por día.
- **Si el servicio falla**, los dos quedan «no disponible»: nunca «0 rayos».

## Pendiente de validar

**Con cuánto retraso se publican.** La red los detecta en tiempo real, pero no se ha podido medir cuánto tarda este servicio (el 2026-12-29 no hubo rayos). Si fuese más de una hora, los sensores no servirían como están. Para medirlo hay que dejar en marcha durante una tormenta `scripts/measure_lightning_delay.py`, que pregunta cada minuto, apunta lo que tarda en aparecer cada rayo y al final da la mediana, el percentil 90 y cuántos pasan de una hora. No hace falta instalar nada en Home Assistant.

Con MeteoGal instalado, el registro de depuración también dice en cada consulta con rayos nuevos de hace cuánto es el último («3 rayos nuevos; el último, de hace 0:07:12»); incluye hasta 5 minutos de espera entre consultas.

Hasta entonces, **no es un aviso de seguridad**: puede llegar tarde y no ve todos los rayos.
