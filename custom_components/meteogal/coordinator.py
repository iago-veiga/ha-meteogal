"""Coordinadores: uno por ubicación (datos públicos) y uno de MeteoSIX por entrada."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
import logging
import re
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import (
    TimestampDataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .api import (
    AirDayForecast,
    AirMeasurements,
    AirModelHour,
    AirStation,
    AirStationIndex,
    Camera,
    ChimereClient,
    ConcelloObservation,
    DailyForecast,
    HourlyForecast,
    LightningStrike,
    MediumTermForecast,
    MeteoGalClient,
    MeteoGalError,
    MeteoSixAuthError,
    MeteoSixClient,
    MeteoSixHour,
    Station,
    StationDay,
    StationHour,
    StationReading,
    WarningText,
    WeatherWarning,
    WrfClient,
    WrfHour,
)
from .api.meteosix import MAX_POINTS
from .api.radar import RadarClient
from .const import (
    CONF_AIR_STATION_ID,
    CONF_CONCELLO_ID,
    CONF_LIGHTNING_RADIUS,
    CONF_RADAR_HOURS,
    CONF_RADAR_ZOOM,
    CONF_STATION_ID,
    CONF_ZONE_ID,
    DEFAULT_LIGHTNING_RADIUS,
    DEFAULT_RADAR_HOURS,
    DEFAULT_RADAR_ZOOM,
    DOMAIN,
    ZOOM_GALICIA,
)
from .geo import load_polygons
from .lightning import WINDOW
from .radar import (
    Area,
    Marker,
    RadarRenderer,
    animation,
    area_around,
    galicia_area,
    still,
)
from .repairs import async_check_air_station, async_check_station
from .station import MAX_AGE, SUMS, evening, local_day
from .warnings import concello_zones, describe, load_zones, marine_warnings

if TYPE_CHECKING:
    from . import MeteoGalConfigEntry

_LOGGER = logging.getLogger(__name__)

# MeteoGalicia actualiza la previsión unas pocas veces al día y la observación
# cada hora: 30 minutos es suficiente y respetuoso con su servicio.
UPDATE_INTERVAL = timedelta(minutes=30)

# El modelo de 1 km de MeteoSIX sale una vez al día (hacia las 09:30) y los de 4 km
# y más, dos: cada hora es de sobra.
METEOSIX_UPDATE_INTERVAL = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class LocationData:
    """Todo lo que se descarga para una ubicación."""

    observation: ConcelloObservation | None
    daily: list[DailyForecast]
    hourly: list[HourlyForecast]
    medium_term: list[MediumTermForecast]
    warnings: list[WeatherWarning] = field(default_factory=list)


class LocationCoordinator(TimestampDataUpdateCoordinator[LocationData]):
    """Descarga la previsión y la observación de un concello."""

    config_entry: MeteoGalConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MeteoGalConfigEntry,
        subentry: ConfigSubentry,
        client: MeteoGalClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {subentry.title}",
            update_interval=UPDATE_INTERVAL,
        )
        self.subentry = subentry
        self.concello_id: int = subentry.data[CONF_CONCELLO_ID]
        self._client = client
        # El RSS de avisos está en gallego y en castellano; en inglés, castellano.
        self._locale = "gl" if hass.config.language.startswith("gl") else "es"
        self._texts: list[WarningText] = []
        self._zones: dict[int, tuple[int, int]] | None = None

    async def _async_update_data(self) -> LocationData:
        concello = self.concello_id
        (
            daily,
            hourly,
            medium_term,
            observation,
            warnings,
            texts,
        ) = await asyncio.gather(
            self._client.get_daily_forecast(concello),
            self._client.get_hourly_forecast(concello),
            self._client.get_medium_term_forecast(concello),
            self._client.get_concello_observation(concello),
            self._client.get_warnings(concello),
            self._client.get_warning_texts(self._locale),
            return_exceptions=True,
        )
        # Sin previsión diaria u horaria no hay nada que mostrar.
        if isinstance(daily, BaseException):
            raise self._failed(daily) from daily
        if isinstance(hourly, BaseException):
            raise self._failed(hourly) from hourly

        # Lo demás es complemento: si falla, se sigue con lo último bueno.
        previous = self.data
        if isinstance(medium_term, BaseException):
            self._keep(medium_term, "medio plazo")
            medium_term = previous.medium_term if previous else []
        if isinstance(observation, BaseException):
            self._keep(observation, "observación")
            observation = previous.observation if previous else None
        if isinstance(warnings, BaseException):
            self._keep(warnings, "avisos")
            warnings = previous.warnings if previous else []
        # El comentario de cada aviso: del RSS por zonas (docs/avisos.md).
        if isinstance(texts, BaseException):
            self._keep(texts, "comentarios de los avisos")
            texts = self._texts
        self._texts = texts
        if self._zones is None:
            self._zones = await self.hass.async_add_executor_job(load_zones)
        warnings = describe(warnings, texts, concello_zones(concello, self._zones))

        return LocationData(
            observation=observation,
            daily=daily,
            hourly=hourly,
            medium_term=medium_term,
            warnings=warnings,
        )

    def _failed(self, err: BaseException) -> UpdateFailed:
        return UpdateFailed(
            translation_domain=DOMAIN,
            translation_key="forecast_update_failed",
            translation_placeholders={
                "location": self.subentry.title,
                "error": str(err),
            },
        )

    def _keep(self, err: BaseException, what: str) -> None:
        """Un error de la API se registra y se sigue; cualquier otro, se lanza."""
        if not isinstance(err, MeteoGalError):
            raise err
        _LOGGER.debug("Sin %s para %s: %s", what, self.concello_id, err)


@dataclass(frozen=True, slots=True)
class MarineData:
    """Los avisos de una zona marítima."""

    warnings: list[WeatherWarning]


class MarineCoordinator(TimestampDataUpdateCoordinator[MarineData]):
    """Avisos de una zona marítima, del RSS de avisos (docs/avisos.md).

    MeteoGalicia no asigna a ningún concello los avisos de viento en el mar y de
    olas: solo están en el RSS, por zona marítima.
    """

    config_entry: MeteoGalConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MeteoGalConfigEntry,
        subentry: ConfigSubentry,
        client: MeteoGalClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {subentry.title}",
            update_interval=UPDATE_INTERVAL,
        )
        self.subentry = subentry
        self.zone_id: int = subentry.data[CONF_ZONE_ID]
        self._client = client
        # Como en las ubicaciones: el comentario en gallego o en castellano.
        self._locale = "gl" if hass.config.language.startswith("gl") else "es"

    async def _async_update_data(self) -> MarineData:
        try:
            texts = await self._client.get_warning_texts(self._locale)
        except MeteoGalError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="warnings_update_failed",
                translation_placeholders={
                    "location": self.subentry.title,
                    "error": str(err),
                },
            ) from err
        return MarineData(warnings=marine_warnings(texts, self.zone_id))


class MeteoSixCoordinator(
    TimestampDataUpdateCoordinator[dict[str, list[MeteoSixHour]]]
):
    """Previsión por horas de MeteoSIX de todas las ubicaciones, por id de subentrada.

    Una petición para todas (MeteoSIX admite hasta 20 puntos en cada una). Una
    ubicación sin datos de MeteoSIX no aparece en el resultado.
    """

    config_entry: MeteoGalConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MeteoGalConfigEntry,
        subentries: list[ConfigSubentry],
        client: MeteoSixClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} MeteoSIX",
            update_interval=METEOSIX_UPDATE_INTERVAL,
        )
        self._points = {
            subentry.subentry_id: (
                subentry.data[CONF_LATITUDE],
                subentry.data[CONF_LONGITUDE],
            )
            for subentry in subentries
        }
        self._client = client

    async def _async_update_data(self) -> dict[str, list[MeteoSixHour]]:
        ids = list(self._points)
        data: dict[str, list[MeteoSixHour]] = {}
        try:
            for start in range(0, len(ids), MAX_POINTS):
                batch = ids[start : start + MAX_POINTS]
                forecasts = await self._client.get_forecast(
                    [self._points[subentry_id] for subentry_id in batch]
                )
                data.update(
                    (subentry_id, hours)
                    for subentry_id, hours in zip(batch, forecasts, strict=True)
                    if hours
                )
        except MeteoSixAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="meteosix_invalid_key"
            ) from err
        except MeteoGalError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="meteosix_update_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        for subentry_id, hours in data.items():
            _LOGGER.debug(
                "MeteoSIX %s: %d horas, de %s a %s, pasada %s",
                subentry_id,
                len(hours),
                hours[0].time,
                hours[-1].time,
                hours[0].model_run,
            )
        return data


# El radar publica una pasada cada 10 min, con ~10-15 min de retraso: mirar cada
# 5 min basta para no quedarse una pasada atrás.
RADAR_UPDATE_INTERVAL = timedelta(minutes=5)
# Separación entre fotogramas según el periodo, para que la animación no pase de
# ~13-19 fotogramas (~0,5-0,8 MB): 10 min hasta 2 h, luego 20 y 30 (docs/radar.md).
RADAR_STEP_MINUTES = {1: 10, 2: 10, 3: 20, 6: 30}


def zoom_area(zoom: str, lat: float, lon: float) -> Area:
    """Recuadro de las imágenes de una ubicación según el encuadre elegido."""
    if zoom == ZOOM_GALICIA:
        return galicia_area()
    return area_around(lat, lon, float(zoom))


@dataclass(frozen=True, slots=True)
class RadarImages:
    """Imágenes del radar de una ubicación."""

    animation: bytes
    latest: bytes
    time: datetime


class RadarCoordinator(TimestampDataUpdateCoordinator[dict[str, RadarImages]]):
    """Radar de todas las ubicaciones de la entrada, por id de subentrada.

    Guarda las pasadas ya descargadas (PNG en grises, ~20-40 KB) y solo pide las
    nuevas; las imágenes se rehacen cuando hay una pasada nueva.
    """

    config_entry: MeteoGalConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MeteoGalConfigEntry,
        subentries: list[ConfigSubentry],
        client: RadarClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} radar",
            update_interval=RADAR_UPDATE_INTERVAL,
        )
        self._subentries = subentries
        self._client = client
        hours = int(entry.options.get(CONF_RADAR_HOURS, DEFAULT_RADAR_HOURS))
        self.period = timedelta(hours=hours)
        self.step = timedelta(minutes=RADAR_STEP_MINUTES[hours])
        self.zoom = entry.options.get(CONF_RADAR_ZOOM, DEFAULT_RADAR_ZOOM)
        self._renderers: dict[str, RadarRenderer] = {}
        self._frames: dict[tuple[str, datetime], bytes] = {}

    async def _async_update_data(self) -> dict[str, RadarImages]:
        times = await self._published_times(dt_util.utcnow())
        selected = self.select_times(times)
        if self.data and selected[-1] == next(iter(self.data.values())).time:
            return self.data  # sin pasada nueva
        if not self._renderers:
            self._renderers = await self.hass.async_add_executor_job(
                self._make_renderers
            )

        wanted = {(s.subentry_id, t) for s in self._subentries for t in selected}
        for key in [key for key in self._frames if key not in wanted]:
            del self._frames[key]
        for subentry_id, when in sorted(wanted - self._frames.keys()):
            area = self._renderers[subentry_id].area
            try:
                self._frames[subentry_id, when] = await self._client.get_frame(
                    when, area.bbox, area.width, area.height
                )
            except MeteoGalError as err:
                _LOGGER.debug("Sin la pasada de radar de %s: %s", when, err)

        return await self.hass.async_add_executor_job(self._render, selected)

    async def _published_times(self, now: datetime) -> list[datetime]:
        """Pasadas de hoy y, si el periodo empieza ayer, también de ayer (UTC).

        El fichero de hoy no existe hasta la primera pasada del día: ese error se
        pasa por alto si hay pasadas de ayer.
        """
        days = sorted({(now - self.period - self.step).date(), now.date()})
        times: list[datetime] = []
        for day in days:
            try:
                times += await self._client.get_times(day)
            except MeteoGalError as err:
                if day != now.date() or len(days) == 1:
                    raise UpdateFailed(
                        translation_domain=DOMAIN,
                        translation_key="radar_update_failed",
                        translation_placeholders={"error": str(err)},
                    ) from err
                _LOGGER.debug("Aún no hay radar de hoy: %s", err)
        if not times:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="radar_no_scans"
            )
        return times

    def select_times(self, times: list[datetime]) -> list[datetime]:
        """Pasadas de la animación: la última y, hacia atrás, una cada `step`
        durante `period`."""
        latest = times[-1]
        return [
            t
            for t in times
            if latest - self.period <= t and (latest - t) % self.step == timedelta(0)
        ]

    def _make_renderers(self) -> dict[str, RadarRenderer]:
        polygons = load_polygons()
        markers = {
            s.subentry_id: (s.data[CONF_LATITUDE], s.data[CONF_LONGITUDE])
            for s in self._subentries
        }
        renderers = {}
        for subentry_id, (lat, lon) in markers.items():
            renderers[subentry_id] = RadarRenderer(
                zoom_area(self.zoom, lat, lon),
                polygons,
                [
                    Marker(mlat, mlon, main=other == subentry_id)
                    for other, (mlat, mlon) in markers.items()
                ],
                self.hass.config.language,
            )
        return renderers

    def _render(self, selected: list[datetime]) -> dict[str, RadarImages]:
        result = {}
        for subentry_id, renderer in self._renderers.items():
            frames = [
                renderer.frame(self._frames[subentry_id, t], dt_util.as_local(t))
                for t in selected
                if (subentry_id, t) in self._frames
            ]
            if not frames:
                continue
            last = max(t for t in selected if (subentry_id, t) in self._frames)
            result[subentry_id] = RadarImages(
                animation=animation(frames), latest=still(frames[-1]), time=last
            )
        if not result:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="radar_no_frames"
            )
        return result


# Las estaciones publican cada 10 min con ~5 min de retraso.
STATION_UPDATE_INTERVAL = timedelta(minutes=10)


# Las horas se publican con ~30 min de retraso: si a esta hora falta alguna de la
# tarde UTC, a la estación le falta ese dato y no se vuelven a pedir ese día.
EVENING_PATIENCE = timedelta(hours=2)


@dataclass(frozen=True, slots=True)
class StationData:
    """Lo medido en la estación: la última lectura y lo de hoy.

    `day` es el día UTC tal como lo da MeteoGalicia; `today`, el día local
    (`station.local_day`), del que salen los sensores de hoy.
    """

    reading: StationReading | None
    day: StationDay | None
    today: dict[str, float] | None = None
    today_date: date | None = None

    def fresh_reading(self, now: datetime) -> StationReading | None:
        reading = self.reading
        if reading is None or now - reading.time > MAX_AGE:
            return None
        return reading


class StationCoordinator(TimestampDataUpdateCoordinator[StationData]):
    """Lecturas de la estación de una ubicación (sin clave)."""

    config_entry: MeteoGalConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MeteoGalConfigEntry,
        subentry: ConfigSubentry,
        client: MeteoGalClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} estación {subentry.title}",
            update_interval=STATION_UPDATE_INTERVAL,
        )
        self.subentry = subentry
        self.station_id: int = subentry.data[CONF_STATION_ID]
        # Nombre y coordenadas de la estación (una vez; para el diagnóstico).
        self.station: Station | None = None
        self._client = client
        # Horas de la tarde UTC que ya son del día local, por día local; se dejan
        # de pedir cuando están todas.
        self._evening: tuple[date, list[StationHour]] | None = None

    @property
    def station_name(self) -> str:
        return self.station.name if self.station else str(self.station_id)

    async def _async_update_data(self) -> StationData:
        if self.station is None:
            try:
                stations = await self._client.get_stations()
            except MeteoGalError as err:
                _LOGGER.debug("Sin la lista de estaciones: %s", err)
            else:
                self.station = next(
                    (s for s in stations if s.id == self.station_id), None
                )
        reading, day = await asyncio.gather(
            self._client.get_station_reading(self.station_id),
            self._client.get_station_day(self.station_id),
            return_exceptions=True,
        )
        if isinstance(reading, BaseException):
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="station_update_failed",
                translation_placeholders={
                    "station": self.station.name
                    if self.station
                    else str(self.station_id),
                    "error": str(reading),
                },
            ) from reading
        if isinstance(day, MeteoGalError):
            _LOGGER.debug("Sin datos de hoy de %s: %s", self.station_id, day)
            day = self.data.day if self.data else None
        elif isinstance(day, BaseException):
            raise day
        now = dt_util.utcnow()
        async_check_station(
            self.hass,
            self.config_entry,
            self.subentry,
            self.station_name,
            reading,
            now,
        )
        start = dt_util.start_of_local_day()
        today = local_day(day, await self._evening_hours(start, now), start, now)
        previous = self.data
        if (
            today
            and previous
            and previous.today
            and previous.today_date == start.date()
        ):
            # Los acumulados no bajan dentro del día (si falta una fuente un rato,
            # las estadísticas de HA lo tomarían como un reinicio).
            for code in SUMS & today.keys() & previous.today.keys():
                today[code] = max(today[code], previous.today[code])
        return StationData(
            reading=reading, day=day, today=today, today_date=start.date()
        )

    async def _evening_hours(
        self, start: datetime, now: datetime
    ) -> list[StationHour] | None:
        """Las horas de la tarde UTC anterior que ya son del día local (`evening`),
        o None si no se pudieron pedir."""
        first, end = evening(start)
        if first >= end:
            return []  # el día local empieza a medianoche UTC
        cached = self._evening
        if cached and cached[0] == start.date():
            hours = cached[1]
            if (hours and hours[-1].time >= end) or now > end + EVENING_PATIENCE:
                return hours  # ya están todas, o ya no van a llegar
        # Desde un poco antes del principio de la tarde hasta ahora.
        count = min(48, int((now - first).total_seconds() // 3600) + 2)
        try:
            fetched = await self._client.get_station_hours(self.station_id, count)
        except MeteoGalError as err:
            _LOGGER.debug("Sin las horas de %s: %s", self.station_id, err)
            return cached[1] if cached and cached[0] == start.date() else None
        hours = [hour for hour in fetched if first < hour.time <= end]
        self._evening = (start.date(), hours)
        return hours


# Las cámaras cambian de imagen cada ~5 min.
CAMERA_UPDATE_INTERVAL = timedelta(minutes=5)


class CameraCoordinator(TimestampDataUpdateCoordinator[dict[str, Camera]]):
    """Cámaras de MeteoGalicia, por su clave. Una petición para todas."""

    config_entry: MeteoGalConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: MeteoGalConfigEntry, client: MeteoGalClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} cámaras",
            update_interval=CAMERA_UPDATE_INTERVAL,
        )
        self._client = client

    async def _async_update_data(self) -> dict[str, Camera]:
        try:
            cameras = await self._client.get_cameras()
        except MeteoGalError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cameras_update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        return {camera.key: camera for camera in cameras}

    def find(self, camera_id: str | int | None) -> Camera | None:
        """La cámara elegida en una ubicación.

        Acepta también el identificador numérico con el que se guardaba antes (si
        hay dos cámaras con ese identificador, la primera).
        """
        cameras = self.data or {}
        if camera_id is None:
            return None
        if camera := cameras.get(str(camera_id)):
            return camera
        return next((c for c in cameras.values() if str(c.id) == str(camera_id)), None)


# La red detecta los rayos en tiempo real; no se sabe cuánto tarda en publicarlos
# este servicio (docs/rayos.md).
LIGHTNING_UPDATE_INTERVAL = timedelta(minutes=5)


class LightningCoordinator(TimestampDataUpdateCoordinator[list[LightningStrike]]):
    """Rayos de la última hora en toda la red. Una petición para todas las
    ubicaciones, sin coordenadas."""

    config_entry: MeteoGalConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: MeteoGalConfigEntry, client: MeteoGalClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} rayos",
            update_interval=LIGHTNING_UPDATE_INTERVAL,
        )
        self.radius = int(
            entry.options.get(CONF_LIGHTNING_RADIUS, DEFAULT_LIGHTNING_RADIUS)
        )
        self._client = client

    async def _async_update_data(self) -> list[LightningStrike]:
        now = dt_util.utcnow()
        # Una petición por día UTC: justo después de medianoche hacen falta dos.
        starts = [now - WINDOW]
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if starts[0] < midnight:
            starts.append(midnight)
        try:
            days = await asyncio.gather(*map(self._client.get_lightning, starts))
        except MeteoGalError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="lightning_update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        strikes = [strike for day in days for strike in day]
        if new := set(strikes) - set(self.data or []):
            # Para medir con cuánto retraso se publican.
            newest = max(strike.time for strike in new)
            _LOGGER.debug(
                "%d rayos nuevos; el último, de hace %s", len(new), now - newest
            )
        return strikes


# CHIMERE sale una vez al día y la predicción diaria de aire también: cada hora se
# mira si hay pasada nueva (el catálogo pesa ~3 KB) y solo entonces se piden los
# puntos.
AIR_MODEL_UPDATE_INTERVAL = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class AirModelData:
    """Modelo CHIMERE en el punto de cada ubicación y predicción diaria del concello,
    por id de subentrada."""

    run: str | None
    hours: dict[str, list[AirModelHour]]
    forecasts: dict[str, list[AirDayForecast]]


class AirModelCoordinator(TimestampDataUpdateCoordinator[AirModelData]):
    """Calidad del aire prevista de todas las ubicaciones (sin clave).

    Cada parte falla por su cuenta: si CHIMERE o la predicción de un concello no
    responden, se sigue con lo último bueno.
    """

    config_entry: MeteoGalConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MeteoGalConfigEntry,
        subentries: list[ConfigSubentry],
        client: MeteoGalClient,
        chimere: ChimereClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} calidad del aire",
            update_interval=AIR_MODEL_UPDATE_INTERVAL,
        )
        self._subentries = subentries
        self._client = client
        self._chimere = chimere

    async def _async_update_data(self) -> AirModelData:
        previous = self.data or AirModelData(None, {}, {})
        forecasts = await self._forecasts(previous)
        run, hours = await self._model(previous)
        if not any(forecasts.values()) and not hours:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="air_update_failed"
            )
        return AirModelData(run, hours, forecasts)

    async def _forecasts(
        self, previous: AirModelData
    ) -> dict[str, list[AirDayForecast]]:
        concellos = sorted({int(s.data[CONF_CONCELLO_ID]) for s in self._subentries})
        results = await asyncio.gather(
            *(self._client.get_air_forecast(c) for c in concellos),
            return_exceptions=True,
        )
        by_concello: dict[int, list[AirDayForecast]] = {}
        for concello, result in zip(concellos, results, strict=True):
            if isinstance(result, MeteoGalError):
                _LOGGER.debug("Sin predicción de aire de %s: %s", concello, result)
            elif isinstance(result, BaseException):
                raise result
            else:
                by_concello[concello] = result
        return {
            s.subentry_id: by_concello.get(
                int(s.data[CONF_CONCELLO_ID]),
                previous.forecasts.get(s.subentry_id, []),
            )
            for s in self._subentries
        }

    async def _model(
        self, previous: AirModelData
    ) -> tuple[str | None, dict[str, list[AirModelHour]]]:
        try:
            run = await self._chimere.get_latest_run()
        except MeteoGalError as err:
            _LOGGER.debug("Sin catálogo de CHIMERE: %s", err)
            return previous.run, previous.hours
        wanted = {s.subentry_id for s in self._subentries}
        if run == previous.run and wanted <= previous.hours.keys():
            return run, previous.hours
        hours: dict[str, list[AirModelHour]] = {}
        for subentry in self._subentries:
            try:
                hours[subentry.subentry_id] = await self._chimere.get_point(
                    run, subentry.data[CONF_LATITUDE], subentry.data[CONF_LONGITUDE]
                )
            except MeteoGalError as err:
                _LOGGER.debug("Sin CHIMERE en %s: %s", subentry.title, err)
                if subentry.subentry_id in previous.hours:
                    hours[subentry.subentry_id] = previous.hours[subentry.subentry_id]
        # Si falló algún punto, se vuelve a intentar en la siguiente actualización.
        return (run if hours.keys() == wanted else previous.run), hours


# El WRF sale dos veces al día (00 y 12 UTC): basta mirar el catálogo cada hora.
WRF_UPDATE_INTERVAL = timedelta(hours=1)
# Una pasada completa llega a unas 80 h. Si la última hora está a menos de esto de
# su inicio, el fichero se estaba escribiendo: se vuelve a pedir en la siguiente.
WRF_COMPLETE_AFTER = timedelta(hours=60)

_WRF_RUN_TIME = re.compile(r"_(\d{8})_(\d{2})00\.nc4$")


@dataclass(frozen=True, slots=True)
class WrfData:
    """Última pasada del WRF y sus horas en el punto de cada ubicación, por id de
    subentrada."""

    run: str | None
    hours: dict[str, list[WrfHour]]


def wrf_run_start(run: str) -> datetime | None:
    """Inicio (UTC) de una pasada a partir del nombre de su fichero."""
    match = _WRF_RUN_TIME.search(run)
    if match is None:
        return None
    return datetime.strptime("".join(match.groups()), "%Y%m%d%H").replace(tzinfo=UTC)


class WrfCoordinator(TimestampDataUpdateCoordinator[WrfData]):
    """Previsión del WRF de 4 km en todas las ubicaciones (sin clave).

    Complemento como el radar y el CHIMERE: si el THREDDS falla se sigue con la última
    pasada buena, y MeteoGal funciona igual sin ella.
    """

    config_entry: MeteoGalConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MeteoGalConfigEntry,
        subentries: list[ConfigSubentry],
        client: WrfClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} WRF",
            update_interval=WRF_UPDATE_INTERVAL,
        )
        self._subentries = subentries
        self._client = client

    async def _async_update_data(self) -> WrfData:
        previous = self.data or WrfData(None, {})
        try:
            run = await self._client.get_latest_run()
        except MeteoGalError as err:
            _LOGGER.debug("Sin catálogo del WRF: %s", err)
            if not previous.hours:
                raise UpdateFailed(
                    translation_domain=DOMAIN, translation_key="wrf_update_failed"
                ) from err
            return previous
        wanted = {s.subentry_id for s in self._subentries}
        start = wrf_run_start(run)
        if run == previous.run and wanted <= previous.hours.keys():
            return previous
        hours: dict[str, list[WrfHour]] = {}
        complete = True
        for subentry in self._subentries:
            try:
                point = await self._client.get_point(
                    run, subentry.data[CONF_LATITUDE], subentry.data[CONF_LONGITUDE]
                )
            except MeteoGalError as err:
                _LOGGER.debug("Sin WRF en %s: %s", subentry.title, err)
                complete = False
                if subentry.subentry_id in previous.hours:
                    hours[subentry.subentry_id] = previous.hours[subentry.subentry_id]
                continue
            hours[subentry.subentry_id] = point
            if (
                start is None
                or not point
                or point[-1].time < start + WRF_COMPLETE_AFTER
            ):
                complete = False
        if not hours:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="wrf_update_failed"
            )
        # Si falló o está a medias algún punto, se vuelve a pedir la próxima vez.
        return WrfData(run if complete else previous.run, hours)


# Horas por delante que muestra la imagen de lluvia prevista.
RAIN_FORECAST_HOURS = 6


@dataclass(frozen=True, slots=True)
class RainForecastImages:
    """Animación de la lluvia prevista de una ubicación."""

    animation: bytes
    time: datetime


class RainForecastCoordinator(
    TimestampDataUpdateCoordinator[dict[str, RainForecastImages]]
):
    """Lluvia prevista por el WRF de 4 km en las próximas horas, por ubicación.

    Complemento como el radar: si el THREDDS falla se sigue con la última animación
    buena. Cada hora se rehace con la ventana que avanza; los mapas de la pasada ya
    descargados se guardan y solo se piden los nuevos.
    """

    config_entry: MeteoGalConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MeteoGalConfigEntry,
        subentries: list[ConfigSubentry],
        client: WrfClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} rain forecast",
            update_interval=WRF_UPDATE_INTERVAL,
        )
        self._subentries = subentries
        self._client = client
        self.zoom = entry.options.get(CONF_RADAR_ZOOM, DEFAULT_RADAR_ZOOM)
        self._renderers: dict[str, RadarRenderer] = {}
        self._frames: dict[tuple[str, str, datetime], bytes] = {}
        self._key: tuple[str, datetime] | None = None

    async def _async_update_data(self) -> dict[str, RainForecastImages]:
        try:
            run = await self._client.get_latest_run()
        except MeteoGalError as err:
            _LOGGER.debug("Sin catálogo del WRF para la lluvia prevista: %s", err)
            if self.data:
                return self.data
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="wrf_update_failed"
            ) from err
        now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
        if self.data and self._key == (run, now):
            return self.data
        hours = [now + timedelta(hours=h) for h in range(1, RAIN_FORECAST_HOURS + 1)]
        if not self._renderers:
            self._renderers = await self.hass.async_add_executor_job(
                self._make_renderers
            )

        wanted = {(s.subentry_id, run, t) for s in self._subentries for t in hours}
        for key in [key for key in self._frames if key not in wanted]:
            del self._frames[key]
        for subentry_id, _, when in sorted(wanted - self._frames.keys()):
            area = self._renderers[subentry_id].area
            try:
                self._frames[
                    subentry_id, run, when
                ] = await self._client.get_rain_frame(
                    run, when, area.bbox, area.width, area.height
                )
            except MeteoGalError as err:
                _LOGGER.debug("Sin la lluvia prevista de %s: %s", when, err)

        result = await self.hass.async_add_executor_job(self._render, run, hours, now)
        self._key = (run, now)
        return result

    def _make_renderers(self) -> dict[str, RadarRenderer]:
        polygons = load_polygons()
        markers = {
            s.subentry_id: (s.data[CONF_LATITUDE], s.data[CONF_LONGITUDE])
            for s in self._subentries
        }
        return {
            subentry_id: RadarRenderer(
                zoom_area(self.zoom, lat, lon),
                polygons,
                [
                    Marker(mlat, mlon, main=other == subentry_id)
                    for other, (mlat, mlon) in markers.items()
                ],
                self.hass.config.language,
                far_zone=False,
            )
            for subentry_id, (lat, lon) in markers.items()
        }

    def _render(
        self, run: str, hours: list[datetime], now: datetime
    ) -> dict[str, RainForecastImages]:
        result = {}
        for subentry_id, renderer in self._renderers.items():
            frames = [
                renderer.rain_frame(
                    self._frames[subentry_id, run, t],
                    dt_util.as_local(t - timedelta(hours=1)),
                    dt_util.as_local(t),
                )
                for t in hours
                if (subentry_id, run, t) in self._frames
            ]
            if frames:
                result[subentry_id] = RainForecastImages(
                    animation=animation(frames, frame_ms=800), time=now
                )
        if not result:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="rain_forecast_no_frames"
            )
        return result


# Las estaciones de aire publican cada hora, con retraso variable.
AIR_STATION_UPDATE_INTERVAL = timedelta(minutes=30)


@dataclass(frozen=True, slots=True)
class AirStationData:
    """ICA actual de todas las estaciones y medidas de las elegidas, por id."""

    indexes: dict[int, AirStationIndex]
    measurements: dict[int, AirMeasurements]


class AirStationCoordinator(TimestampDataUpdateCoordinator[AirStationData]):
    """Estaciones de aire de las ubicaciones que tienen una (sin clave)."""

    config_entry: MeteoGalConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MeteoGalConfigEntry,
        subentries: list[ConfigSubentry],
        client: MeteoGalClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} estaciones de aire",
            update_interval=AIR_STATION_UPDATE_INTERVAL,
        )
        self.station_ids: set[int] = {
            int(s.data[CONF_AIR_STATION_ID])
            for s in subentries
            if s.data.get(CONF_AIR_STATION_ID)
        }
        self._subentries = [s for s in subentries if s.data.get(CONF_AIR_STATION_ID)]
        # Nombre, tipo y coordenadas (una vez; para los atributos y el diagnóstico).
        self.stations: dict[int, AirStation] = {}
        self._client = client

    async def _async_update_data(self) -> AirStationData:
        if not self.stations:
            try:
                stations = await self._client.get_air_stations()
            except MeteoGalError as err:
                _LOGGER.debug("Sin la lista de estaciones de aire: %s", err)
            else:
                self.stations = {s.id: s for s in stations}
        try:
            indexes = await self._client.get_air_indexes()
        except MeteoGalError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="air_stations_update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        ids = sorted(self.station_ids)
        results = await asyncio.gather(
            *(self._client.get_air_measurements(i) for i in ids),
            return_exceptions=True,
        )
        previous = self.data.measurements if self.data else {}
        measurements: dict[int, AirMeasurements] = {}
        for station_id, result in zip(ids, results, strict=True):
            if isinstance(result, MeteoGalError):
                _LOGGER.debug("Sin medidas de la estación %s: %s", station_id, result)
                if station_id in previous:
                    measurements[station_id] = previous[station_id]
            elif isinstance(result, BaseException):
                raise result
            elif result is not None:
                measurements[station_id] = result
        by_id = {i.station_id: i for i in indexes}
        now = dt_util.utcnow()
        for subentry in self._subentries:
            station_id = int(subentry.data[CONF_AIR_STATION_ID])
            station = self.stations.get(station_id)
            async_check_air_station(
                self.hass,
                self.config_entry,
                subentry,
                station.name if station else str(station_id),
                by_id.get(station_id),
                now,
            )
        return AirStationData(indexes=by_id, measurements=measurements)
