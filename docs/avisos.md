# Avisos meteorológicos

Fecha: 2026-09-27. Avisos de MeteoGalicia por concello, sin clave, en cada ubicación. Diseño basado en la revisión de GeoSphere Austria Warnings en el núcleo de HA, en la que los revisores fijaron cómo exponer los avisos ([PR #173563](https://github.com/home-assistant/core/pull/173563) y [PR #178358](https://github.com/home-assistant/core/pull/178358)).

## Fuente

`predicion/adversos/jsonAvisosConcellos.action?idConcello=<INE>&dia=-1`: avisos de hoy, mañana y pasado con nivel (1 amarillo, 2 naranja, 3 rojo), tipo, inicio y fin (hora local). Sin avisos, o con un concello inexistente, listas vacías. Un aviso que apareciera en dos días cuenta una vez (por `id`). Se descarga con el resto de datos públicos, cada 30 minutos; si falla, se mantienen los últimos avisos buenos.

Son los avisos de MeteoGalicia tal como los publica: MeteoGal no los combina con los de otros servicios ni cambia sus niveles, zonas ni horas.

Tipos (anexo II de la documentación de `jsonAvisosConcellos`, con su nombre en gallego):

| Código | `type` | Nombre en el anexo II |
|---|---|---|
| 1 | `high_temperature` | Temperatura máxima |
| 2 | `low_temperature` | Temperatura mínima |
| 3 | `rain_1h` | Precipitación 1 hora |
| 4 | `rain_12h` | Precipitación 12 horas |
| 5 | `fog` | Néboa |
| 6 | `snow` | Neve |
| 7 | `thunderstorm` | Tormenta |
| 8 | `wind_gust` | Refacho máximo de vento |
| 9 | `wind_at_sea` | Vento no mar |
| 10 | `waves` | Ondas |

Un código que no esté en la tabla sale como `unknown`. Los dos últimos (9 y 10) son avisos de mar. La documentación los incluye, pero en la práctica MeteoGalicia no los asigna a ningún concello: el 2026-12-16 había aviso de viento en el mar en sus cuatro zonas marítimas y ningún concello lo tenía. Esos avisos solo están en el RSS, por zona de mar: MeteoGal los da en las [zonas marítimas](#avisos-de-mar).

## Entidades por ubicación

| Entidad | Estado | Notas |
|---|---|---|
| Nivel de aviso | enum `none`/`yellow`/`orange`/`red`, el más alto de los **vigentes ahora** | Atributos del aviso principal: `type`, `level`, `start`, `end`, `warning_id`, `description` (comentario de MeteoGalicia) y `zone` (su zona) |
| Nivel de aviso próximo | Ídem, de los **emitidos que aún no han empezado** (hasta pasado mañana, sin ventana inventada) | Ídem |
| Avisos vigentes / próximos | Número | Desactivados por defecto |

- **Aviso principal:** el de nivel más alto; a igual nivel, el que acaba antes, luego el que empieza antes y por último el `id`, para que el orden no cambie entre actualizaciones.
- **Atributos fuera del recorder** (`_unrecorded_attributes`), para no llenar la base de datos.
- **Cambio de estado exacto:** cada entidad programa el siguiente inicio o fin de un aviso y se actualiza en ese momento, sin pedir datos.
- Valores de `type` y `level` como slugs estables, no textos. Los atributos tienen traducción (`state_attributes` en las traducciones): en **⋮ → Atributos** se ve «Tipo: Racha máxima de viento», «Nivel: Amarillo», «Inicio», «Fin».

## Comentario de cada aviso

`jsonAvisosConcellos` no trae el texto del aviso. Lo tiene el RSS de avisos (`predicion/rssAdversos.action?request_locale=gl|es`), pero **por zonas**: cada tipo de aviso lleva zonas y, en cada una, tramos con inicio, fin, nivel y comentario. Las zonas (documento «Definición de zonas de adverso meteorolóxico» de MeteoGalicia) son el concello, una de las **16 agrupaciones** («Noroeste de A Coruña»…), la provincia, toda Galicia y zonas de mar.

- `data/zonas_avisos.json`: por código INE, la zona del concello y la de su agrupación (`scripts/generate_warning_zones.py`, que comprueba que salen los 313 y que cada agrupación tiene los concellos que dice el documento). La provincia sale del código INE y Galicia es la 320.
- A cada aviso del concello se le une el tramo del **mismo tipo, nivel, inicio y fin** de una zona que incluya al concello; si hay varios, el de la zona más concreta. Los avisos de mar (viento en el mar y olas) van en zonas marítimo-costeras, que no están en la tabla: valen si todos los tramos iguales dicen lo mismo.
- Sin tramo, el aviso queda sin comentario (por ejemplo, uno que ya terminó: el RSS solo trae los vigentes y próximos).
- En gallego o en castellano según el idioma de HA; en inglés, en castellano (MeteoGalicia no lo publica en inglés).
- Una petición más cada 30 minutos por ubicación (~13 KB). Si falla, se usan los últimos comentarios buenos; los avisos no dependen de ella.

Ejemplo real (2026-09-29): en A Coruña, «Racha máxima de viento» amarilla de 09:00 a 21:00 → «Rachas superando los 80 km/h.» (zona «A Coruña (provincia)»). En Cee, la lluvia en 1 hora amarilla y naranja a la misma hora salen de la provincia («más de 15 l/m2») y de «Oeste de A Coruña» («más de 30 litros/m2»).

## Acción `meteogal.get_warnings`

Sobre un sensor de nivel de aviso (solo acepta los enum de MeteoGal). Devuelve todos los avisos de la ubicación, vigentes primero y después los próximos, cada grupo ordenado como arriba:

```yaml
action: meteogal.get_warnings
target:
  entity_id: sensor.a_coruna_nivel_de_aviso
response_variable: avisos
```

```json
{"sensor.a_coruna_nivel_de_aviso": {"warnings": [
  {"type": "wind_gust", "level": "yellow", "start": "2026-09-29T09:00:00+02:00",
   "end": "2026-09-29T21:00:00+02:00", "warning_id": 1077489894,
   "description": "Rachas superando los 80 km/h.", "zone": "A Coruña (provincia)",
   "event": "Racha máxima de viento", "active": true}
]}}
```

`event` es el nombre del tipo tal como lo escribe MeteoGalicia en el RSS, en gallego o castellano como la descripción: para tarjetas de avisos y plantillas que no traducen `type`. Vacío (`null`) si el RSS ya no trae ese tipo. No va en los atributos de los sensores, que traduce la interfaz.

Home Assistant no pasa la acción a los sensores no disponibles (por ejemplo, una zona marítima cuyo RSS no se pudo descargar); si no queda ninguno disponible, responde con un error. En una ubicación, un fallo al descargar los avisos no deja el sensor no disponible: sigue con los últimos avisos buenos o, si aún no hubo una descarga buena, sin avisos.

## Avisos de mar

MeteoGalicia da los avisos de viento en el mar (fuerza 7 o más) y de olas (más de 4 m) por **zona marítima**: la franja de 20 millas frente a la costa. No los asigna a ningún concello, así que no aparecen en los avisos de una ubicación. Por eso cada zona marítima se configura **como una ubicación más** (**Añadir zona marítima** en la integración), con sus propios avisos:

- Zonas: Mariña luguesa (337), Coruña Noroeste (338), Costa da Morte (401) y Rías Baixas (400), las cuatro que usa MeteoGalicia ahora. El dispositivo se llama como en sus avisos: «Costa da Morte (mar)».
- Entidades: las cuatro de avisos de una ubicación (nivel vigente y próximo, con los mismos atributos, y los dos contadores), y la acción `meteogal.get_warnings`. Sin previsión, radar ni calidad del aire.
- Fuente: el RSS de avisos, el mismo de los comentarios. Cuentan los tramos de viento en el mar y olas (no los de tierra) de la zona y de las zonas del catálogo que la incluyen, aunque sea en parte: su zona «mar e costa» (341, 342, 402 y 403), Litoral A Coruña (345, 347), Litoral galego (346, 348) y las antiguas Coruña Oeste (339, 343) y Litoral Pontevedra (340, 344). Hoy solo se usan las cuatro de mar; las demás, por si vuelven. Un tramo repetido en dos de ellas es un solo aviso, con la zona más concreta.
- El id del aviso sale de la zona, el tipo, el nivel y las horas (el RSS no trae id), así que no cambia entre descargas.
- Se descarga cada 30 minutos. Si falla, o MeteoGalicia responde algo que no es el RSS, los sensores de la zona quedan no disponibles; las ubicaciones no se ven afectadas.
- **No cambia el nivel de aviso de las ubicaciones.** Quien vive en la costa ve el de tierra en su ubicación y, si navega, pesca o vigila el temporal, el del mar en la zona.

Al añadir una zona marítima viene elegida la que baña el concello de alguna de tus ubicaciones. Sale de `data/zonas_mar.json`: los 76 concellos que tocan alguna zona, calculado con `scripts/generate_marine_zones.py` a partir de los mapas del visor de avisos de MeteoGalicia (un concello toca una zona si está a menos de 200 m). Carnota, Laxe, O Vicedo y Vimianzo tocan dos. Es la definición oficial de las zonas «mar e costa» («los municipios costeros bañados por esa franja»), que MeteoGalicia solo publica como mapa. Los 76 están en el anexo de concellos costeros de la Ley 6/2007 de Galicia, la última lista oficial (derogada en 2021); los 11 de esa lista que no salen (Betanzos, Padrón, Tui…) están al fondo de una ría o junto a un río, fuera de la franja.

## Qué no se hizo (y por qué)

- **Atributos numerados** (`warning_1_*`, como DWD): los índices cambian cuando acaba un aviso y una plantilla lee otro sin dar error. Los revisores de HA lo rechazan.
- **Toda la lista en atributos**: se guarda en la base de datos en cada cambio y puede pasar de 16 KB. Para eso está la acción.
- **Nivel por día** (hoy, mañana, pasado): MeteoGalicia lo da así, pero el patrón de HA es vigentes y próximos. El detalle por día sale de la acción.
- **Avisos de mar dentro de la ubicación** (por ejemplo, con una casilla en los concellos de costa): MeteoGalicia no asigna el mar a concellos, una zona baña a decenas de ellos y cuatro concellos tocan dos zonas; y quien navega no quiere el aviso de su casa sino el de su zona.
- **Crear la zona marítima automáticamente** al añadir un concello de costa: no todo el que vive en la costa la quiere. Se propone al añadirla.

## Pendiente

- Adaptador `meteogal` para `weather_alerts_card`.
