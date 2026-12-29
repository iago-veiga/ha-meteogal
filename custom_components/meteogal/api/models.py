"""Datos devueltos por el cliente.

Los códigos de cielo y viento se devuelven tal cual los da MeteoGalicia; traducirlos
a conceptos de Home Assistant es cosa de la integración. Los valores "no disponible"
(-9999) llegan como None.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True, slots=True)
class Concello:
    """Concello de Galicia, con su código INE."""

    id: int
    name: str


@dataclass(frozen=True, slots=True)
class Station:
    """Estación meteorológica.

    `partner`: de la red de colaboradores (`rede: COLAB`), no de MeteoGalicia.
    """

    id: int
    name: str
    concello: str
    province: str
    latitude: float
    longitude: float
    altitude: float | None
    partner: bool = False


@dataclass(frozen=True, slots=True)
class DayParts[T]:
    """Un valor por franja del día: mañana, tarde y noche."""

    morning: T
    afternoon: T
    night: T


@dataclass(frozen=True, slots=True)
class DailyForecast:
    """Previsión de un día a corto plazo (`jsonPredConcellos`)."""

    date: date
    sky: int | None
    sky_parts: DayParts[int | None]
    precipitation_probability: DayParts[int | None]
    wind: DayParts[int | None]
    temperature_max: int | None
    temperature_min: int | None
    temperature_max_parts: DayParts[int | None]
    temperature_min_parts: DayParts[int | None]
    uv_max: int | None
    alert_level: int | None


@dataclass(frozen=True, slots=True)
class HourlyForecast:
    """Previsión de una hora (`jsonPredHorariaConcellos`)."""

    time: datetime
    sky: int | None
    wind: int | None
    temperature: int | None


@dataclass(frozen=True, slots=True)
class SkyProbability:
    """Un estado de cielo posible y su probabilidad en %."""

    sky: int
    probability: int | None


@dataclass(frozen=True, slots=True)
class MediumTermForecast:
    """Previsión de un día a medio plazo (`jsonPredMedioPrazo`).

    Las temperaturas traen un margen: `*_low` y `*_high` son los límites inferior y
    superior de la máxima y de la mínima.
    """

    date: date
    day: int
    sky: tuple[SkyProbability, ...]
    wind: int | None
    temperature_max: int | None
    temperature_max_low: int | None
    temperature_max_high: int | None
    temperature_min: int | None
    temperature_min_low: int | None
    temperature_min_high: int | None


@dataclass(frozen=True, slots=True)
class ConcelloObservation:
    """Estado actual de un concello (`observacionConcellos`)."""

    concello_id: int
    time: datetime
    sky: int | None
    wind: int | None
    temperature: float | None
    apparent_temperature: float | None


@dataclass(frozen=True, slots=True)
class MeteoSixHour:
    """Previsión numérica de una hora en un punto (MeteoSIX, `getNumericForecastInfo`).

    La lluvia es la acumulada en la hora anterior. El cielo es el nombre que da
    MeteoSIX (`SUNNY`, `RAIN`…) y `night` dice si su icono es el de noche. Cada campo
    puede faltar si esa variable no tiene dato en esa hora o no se pidió.
    """

    time: datetime
    model_run: datetime | None
    sky: str | None = None
    night: bool | None = None
    temperature: float | None = None
    precipitation: float | None = None
    wind_speed: float | None = None
    wind_bearing: float | None = None
    humidity: float | None = None
    cloud_coverage: float | None = None
    pressure: float | None = None
    snow_level: float | None = None


@dataclass(frozen=True, slots=True)
class WrfHour:
    """Previsión del modelo WRF de 4 km de MeteoGalicia en un punto, para una hora.

    `time` en UTC. Todo instantáneo en esa hora: viento medio y racha en km/h, rumbo
    del que viene el viento en grados (la misma convención que MeteoSIX), humedad en
    % y presión reducida al nivel del mar en hPa. Cada campo puede faltar.
    """

    time: datetime
    gust: float | None = None
    wind_speed: float | None = None
    wind_bearing: float | None = None
    humidity: float | None = None
    pressure: float | None = None


@dataclass(frozen=True, slots=True)
class WeatherWarning:
    """Aviso meteorológico de un concello (`jsonAvisosConcellos`).

    `level`: 1 amarillo, 2 naranja, 3 rojo. `type_id`: tipo de fenómeno (anexo II
    de la documentación: 1 temperatura máxima … 9 viento en el mar, 10 olas).
    """

    id: int
    type_id: int
    level: int
    start: datetime
    end: datetime
    # Comentario de MeteoGalicia («Rachas superando los 80 km/h») y la zona a la
    # que lo asigna, sacados del RSS de avisos (docs/avisos.md). None si no está.
    description: str | None = None
    zone: str | None = None
    # Nombre del tipo de aviso que usa MeteoGalicia en el RSS («Vento no mar»), en
    # el idioma del RSS. None si el RSS no trae ese tipo.
    event: str | None = None


@dataclass(frozen=True, slots=True)
class WarningText:
    """Un tramo del RSS de avisos (`rssAdversos`): tipo, zona, nivel, horas locales
    y el comentario de MeteoGalicia."""

    type_id: int
    zone_id: int
    zone_name: str
    level: int
    start: datetime
    end: datetime
    comment: str
    # Nombre del tipo en el RSS («Racha máxima de viento»).
    type_name: str = ""


@dataclass(frozen=True, slots=True)
class StationReading:
    """Última lectura de una estación (`ultimos10minEstacionsMeteo`).

    `values`: por código de MeteoGalicia (`TA_AVG_1.5m`, `PP_SUM_1.5m`…), solo los
    datos válidos (sin validar, válidos o interpolados). Cada estación mide cosas
    distintas: lo que no mide no aparece.
    """

    station_id: int
    time: datetime
    values: dict[str, float]


@dataclass(frozen=True, slots=True)
class StationDay:
    """Acumulados y extremos del día de una estación (`datosDiariosEstacionsMeteo`)."""

    station_id: int
    date: date
    values: dict[str, float]


@dataclass(frozen=True, slots=True)
class StationHour:
    """Una hora de una estación (`ultimosHorariosEstacions`).

    `time`: final de la hora, en UTC (la de las 02:00 va de 01:00 a 02:00).
    """

    time: datetime
    values: dict[str, float]


@dataclass(frozen=True, slots=True)
class Camera:
    """Cámara de MeteoGalicia (`jsonCamaras`). Muchas están en una estación y
    comparten su identificador.

    `key` identifica la cámara: el identificador no basta, porque hay sitios con
    dos cámaras que lo comparten (Ons playa y puerto, Cíes faro norte y sur). Es
    la carpeta de su foto en la web de MeteoGalicia (`Corunha`, `Onsplaya`…).
    """

    key: str
    id: int
    name: str
    concello_id: int
    latitude: float
    longitude: float
    image_url: str
    time: datetime


@dataclass(frozen=True, slots=True)
class LightningStrike:
    """Un rayo a tierra (`jsonRaios`). `time` en UTC; `peak_current`, la intensidad
    con su signo, tal cual la da la API (sin unidad en la respuesta)."""

    time: datetime
    latitude: float
    longitude: float
    peak_current: float | None


@dataclass(frozen=True, slots=True)
class AirStation:
    """Estación de la Rede de Calidade do Aire (`jsonEstacionesCaire`).

    `kind`: tipo de estación (`Tráfico`, `Industrial`, `Fondo`) y `area`: tipo de
    área (`Urbana`, `Suburbana`, `Rural`), tal cual los da la API.
    """

    id: int
    name: str
    concello_id: int
    latitude: float
    longitude: float
    kind: str
    area: str


@dataclass(frozen=True, slots=True, kw_only=True)
class AirIndex:
    """Índice de Calidad del Aire (ICA) de una estación, un concello o un punto.

    `index`: de 0 a 6 (0-1 bueno … 5-6 el peor), o None sin datos (la API da -1).
    `pollutant`: el contaminante con el peor índice (`NO2`, `O3`, `PM25`, `PM10`,
    `SO2`), tal cual lo da la API; None si no se sabe (el modelo no lo da).
    """

    index: float | None
    pollutant: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AirStationIndex(AirIndex):
    """ICA actual de una estación (`jsonICAActual`), con la hora local del dato.

    `label`: el nivel en inglés que da MeteoGalicia (`Good`, `Fair`, `Moderate`…).
    En el límite exacto manda sobre el número, que llega redondeado: el mismo 2,0
    sale unas veces `Fair` y otras `Moderate`.
    """

    station_id: int
    time: datetime
    label: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AirDayForecast(AirIndex):
    """ICA previsto para un día en un concello (`jsonPrediccionIcaDiarioConcello`).

    `peak`: hora local del peor momento del día.
    """

    date: date
    peak: datetime | None


@dataclass(frozen=True, slots=True, kw_only=True)
class AirModelHour(AirIndex):
    """ICA previsto por el modelo CHIMERE en un punto, para una hora (en UTC)."""

    time: datetime


@dataclass(frozen=True, slots=True)
class AirMeasurements:
    """Medidas actuales de una estación (`jsonDatosActualesEstacion`).

    `values`: por contaminante de la API (`PM25`, `NO2`, `CO`…), solo las medidas
    con dato y sin marca de canal desactivado (`D`) o equipo en mantenimiento
    (`M`). CO en mg/m³; el resto, en µg/m³. `time`: hora local de la medida más
    reciente. `channels`: lo que mide la estación, aunque ahora no haya dato
    válido (todo menos los canales desactivados, `D`).
    """

    station_id: int
    time: datetime | None
    values: dict[str, float]
    channels: frozenset[str] = frozenset()
