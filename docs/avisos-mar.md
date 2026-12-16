# Avisos de mar en MeteoGal

**Propuesta de diseño del 2026-12-16, pendiente de decisión.** El comportamiento
actual se describe en [Avisos meteorológicos](avisos.md). La opción de partida
era B1, mostrar el mar como información adicional del concello. Este análisis
recomienda C, con alta asistida desde el concello. No autoriza la implementación.

## Recomendación

Dar a cada zona marítima elegida su propio dispositivo y reunir tierra y mar
en la tarjeta. Así una persona que vive en A Coruña puede ver ambos avisos
juntos, quien pesca en la Costa da Morte puede seguirla desde Santiago y
quien solo usa la previsión de interior conserva su configuración.

La pregunta que debe responder cada sensor es «¿cuál es el máximo de los
avisos de este ámbito y periodo?». La lista que devuelve la acción debe
permitir reconstruir ambos máximos, separando vigentes y futuros.

## Qué se ha observado y qué sigue sin saberse

En el boletín del 2026-12-16 a las 08:23 (Europe/Madrid), el RSS incluía
viento en el mar en 337, 338, 400 y 401. Para Coruña Noroeste (338) se
anunciaban intervalos de fuerza 7 el 2026-12-17. La consulta de los 313
concellos para los tres días no encontró tipos 9 ni 10. Los 219 avisos
municipales del 2026-12-17 eran terrestres.

Estos resultados proceden del muestreo aportado para el análisis. No se
repitió el barrido. Demuestran que el aviso de viento de la 338 no llegó a
A Coruña por el JSON municipal. Queda por comprobar qué ocurre en un episodio
de olas y cuándo se emplean las zonas mixtas. Conviene corregir la suposición
de asignación automática que figura en [avisos.md](avisos.md).

### Cómo delimitan los avisos los proveedores

- El [JSON de concellos][json] enumera 9 (viento en el mar) y 10 (olas),
  sin especificar el reparto. El [RSS][rss] identifica zona, tipo, tramo,
  nivel y comentario. Su ejemplo del 2014-11-18 incluye 339 y 400.
- [MeteoGalicia][zonas] distingue tierra, mar (20 millas náuticas desde
  la costa) y mar+costa (franja marítima y concellos costeros bañados por
  ella). Coruña Noroeste tiene códigos distintos para mar (338) y mar+costa
  (342). Extender 338 a tierra sería una inferencia de la integración.
- [Meteoalerta][plan] agrupa municipios. El [anexo CAP, página 10][cap]
  identifica el ámbito costero añadiendo una C al código de seis cifras.
  Para Noroeste de A Coruña, el [anexo de umbrales][aemet] da 711501 y
  de la regla se deduce 711501C. Esta relación de AEMET no proporciona
  una tabla de equivalencias para MeteoGalicia.
- La [tabla de MeteoGalicia][umbrales] distingue olas de más de 4, 5 y 8 m
  y viento F7, F8 y F10 para amarillo, naranja y rojo. Usar siempre el nivel
  publicado, sin recalcularlo a partir de previsiones.

### Qué aporta el cruce geográfico

El cruce de las capas 0 y 4 del [mapa de avisos][mapa] en EPSG:25829,
con distancia inferior a 200 m, dio 76 concellos. La capa 0 solo ofrecía
geometrías con aviso. Cuatro concellos tocaban dos zonas.

| Concello | Zonas candidatas |
| --- | --- |
| Carnota | 400 y 401 |
| Laxe y Vimianzo | 338 y 401 |
| O Vicedo | 337 y 338 |

El [anexo de la Ley gallega 6/2007][boe] incluye Neda, Fene, Dodro, Valga,
Catoira y Soutomaior. La Xunta también documenta [82 concellos del Plan de
ordenación do litoral][pol]. Son referencias territoriales útiles para revisar
el cruce. No se ha encontrado una relación oficial de concellos por zona
marítima de aviso ni un boletín histórico que confirme el uso de mar+costa.

En Dodro, los 96 m medidos bastan para entrar en la selección con ese margen.
La distancia no mide la exposición al oleaje. En una ría, incluso dos puntos
del mismo concello pueden tener exposiciones muy distintas. Usar el cruce
solo para sugerir zonas evita atribuir riesgo local a toda la población.
La selección manual debe seguir disponible si falta una sugerencia.

## Alternativas y costes

| Opción | Ventaja | Riesgo y mantenimiento |
| --- | --- | --- |
| A. Solo JSON municipal | Fiel a la fuente y coste mínimo | El residente puede perder un aviso relevante del litoral. No cubre navegación. |
| B1. Lista municipal con mar opcional sin elevar el nivel | Fácil de ver sin añadir entidades | Puede devolver olas naranjas con nivel vigente `none`. Duplica avisos entre viviendas y depende del cruce. |
| B2. Sensores marítimos opcionales en el concello | Dos máximos independientes y fáciles de automatizar | Hay que resolver varios mares por concello y varias viviendas por zona. Vincula la pesca a una ubicación terrestre. |
| C. Zona marítima independiente | Cobertura explícita, reutilizable desde cualquier vivienda | Mayor coste inicial de configuración. Mantener el catálogo y revisar las sugerencias cuando cambien las zonas. |

Orden propuesto para el modelo de datos: **C, B2, A, B1**. B2 con selección
manual sería la alternativa si el código presupone que todo dispositivo
necesita coordenadas, estación y concello. B1 resulta útil en la tarjeta.

### Precedentes de Home Assistant

La [discusión de arquitectura 1539][ha] admite una región elegida como
ubicación y contempla `coastal_event`. Propone un máximo conjunto de
vigentes y futuros y una acción para recuperar la lista. Sigue abierta.
Conservar por ahora los dos niveles de [GeoSphere Austria Warnings][geo]
y su patrón de [consulta de detalle][accion].

[DWD][dwd] y [MeteoAlarm][alarm] permiten elegir regiones identificadas.
[Météo-France][fr] resume el departamento y [NINA][nina] expone las áreas
afectadas. Ninguno de estos ejemplos acredita un reparto municipal de los
avisos del mar gallego. La integración personalizada [Weather Alerts][nws]
sí ofrece un precedente directo al permitir zonas marítimas adicionales o
independientes.

## Diseño propuesto

1. Ofrecer «Ubicación en el mapa» y «Zona marítima». Al añadir A Coruña,
   sugerir «Añadir Coruña Noroeste (mar)» sin marcar. En Laxe ofrecer ambas
   zonas. Permitir elegir cualquier zona desde el interior.
2. Identificar cada dispositivo marítimo por código oficial y evitar
   duplicados. Desvincular una vivienda no debe borrar una zona compartida.
3. Reutilizar «Nivel de aviso» y «Nivel de aviso próximo» con
   `none/yellow/orange/red`, los desempates, atributos del aviso principal
   y cambios horarios actuales. Dejar los contadores desactivados por defecto.
4. Mantener `meteogal.get_warnings` por dispositivo con todos sus vigentes y
   próximos. Conservar código y nombre de la zona de emisión. La tarjeta
   puede consultar ambos dispositivos y agrupar por ámbito.
5. Incluir viento y olas en ambos cálculos marítimos según su vigencia.
   Permitir filtrar por fenómeno en la presentación y las automatizaciones.
   Respetar cualquier tipo 9 o 10 que el JSON atribuya expresamente al
   concello. Ningún aviso inferido del RSS eleva el nivel municipal.

### Cobertura y disponibilidad

- Partir de 337 (Mariña luguesa), 338 (Coruña Noroeste), 400 (Rías Baixas)
  y 401 (Costa da Morte). Conservar en el catálogo 339, 340, 345 y 346,
  y las mixtas 341–344, 347, 348, 402 y 403.
- Incluir coincidencias directas y coberturas completas verificadas, como
  el litoral gallego (346). Validar las equivalencias de mar+costa antes de
  propagarlas. Rías Baixas (400) abarca dos provincias. Un aviso para el
  litoral coruñés (345) puede cubrirla solo en parte. En ese caso mostrar
  el ámbito original por separado y evitar elevar el máximo de toda la 400.
  Registrar códigos desconocidos para revisar posibles omisiones.
- Compartir el RSS por idioma entre ubicaciones. En el mar es la fuente
  primaria. Reservar `none` para consultas válidas sin avisos del periodo.
  Ante fallos, conservar datos recientes durante un margen que habrá que
  definir, respetar los vencimientos y pasar a `unavailable` si los datos
  caducan o nunca hubo una lectura válida.

## Casos que comprobar antes de darlo por bueno

- A Coruña sin avisos municipales y 338 con viento amarillo futuro. Solo
  cambia el nivel próximo marítimo y pasa a vigente a la hora publicada.
- Viento amarillo vigente al que se suman olas amarillas. La lista refleja
  ambos aunque el máximo no cambie. Verificar cómo detectar la incorporación
  en automatizaciones que solo siguen las olas.
- Dos viviendas comparten la 338 sin duplicar el dispositivo. Laxe permite
  seguir dos zonas por separado. Desde el interior se puede añadir solo mar.
- Probar una cobertura parcial, un código desconocido y un RSS caído.
  Distinguir pérdida de cobertura de ausencia de avisos.
- Contrastar un episodio real de oleaje y, cuando aparezca, uno de mar+costa
  con el JSON municipal antes de generalizar la correspondencia.

Quedan fuera de la primera versión la estimación de impacto local, las
consultas a ArcGIS en ejecución, los sensores por fenómeno y las mareas.
Para estas últimas conviene estudiar primero la relación con puertos o
puntos de referencia.

[json]: https://meteo-estaticos.xunta.gal/datosred/infoweb/meteo/docs/rss/JSON_Pred_AvisoConcello_gl.pdf
[rss]: https://www.meteogalicia.gal/datosred/infoweb/meteo/docs/rss/RSS_Adversos_es.pdf
[zonas]: https://www.meteogalicia.gal/datosred/infoweb/meteo/docs/adversos/DefinicionZonasAdversos_es.pdf
[plan]: https://www.aemet.es/documentos/es/eltiempo/prediccion/avisos/plan_meteoalerta/plan_meteoalerta.pdf
[cap]: https://www.aemet.es/documentos/es/eltiempo/prediccion/avisos/plan_meteoalerta/METEOALERTA_ANX3_CAP.pdf
[aemet]: https://www.aemet.es/documentos/es/eltiempo/prediccion/avisos/plan_meteoalerta/METEOALERTA_ANX1_Umbrales_y_niveles_de_aviso.pdf
[umbrales]: https://www.meteogalicia.gal/datosred/infoweb/meteo/docs/adversos/umbraisaviso_es.pdf
[mapa]: https://ideg.xunta.gal/meteogalicia/rest/services/Meteogalicia_Prediccion/AvisosExternos/MapServer
[boe]: https://www.boe.es/buscar/doc.php?id=BOE-A-2007-11325
[pol]: https://mapas.xunta.gal/gl/utilidades-e-publicacions/actualidade/siose5k-novo-visor-de-usos-e-coberturas-do-solo-nos-concellos
[ha]: https://github.com/home-assistant/architecture/discussions/1539
[geo]: https://www.home-assistant.io/integrations/geosphere_austria_warnings/
[accion]: https://www.home-assistant.io/actions/geosphere_austria_warnings.get_warnings/
[dwd]: https://www.home-assistant.io/integrations/dwd_weather_warnings/
[alarm]: https://www.home-assistant.io/integrations/meteoalarm/
[fr]: https://www.home-assistant.io/integrations/meteo_france/
[nina]: https://www.home-assistant.io/integrations/nina/
[nws]: https://github.com/custom-components/weatheralerts
