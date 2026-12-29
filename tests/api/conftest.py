"""MeteoGalicia simulado con respuestas reales guardadas (Santiago, 2026-09-26).

El entorno de tests de Home Assistant bloquea la red, así que las peticiones se
simulan con `aioclient_mock`.
"""

import asyncio
from collections.abc import AsyncIterator
import json
from pathlib import Path
import re
from typing import Any

import aiohttp
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.meteogal.api import MeteoGalClient
from custom_components.meteogal.api.chimere import BASE_URL as CHIMERE_URL
from custom_components.meteogal.api.client import BASE_URL
from custom_components.meteogal.api.meteosix import BASE_URL as METEOSIX_URL
from custom_components.meteogal.api.wrf import BASE_URL as WRF_URL

FIXTURES = Path(__file__).parent / "fixtures"

SANTIAGO = 15078
UNKNOWN = 99999

DAILY = f"{BASE_URL}/predicion/jsonPredConcellos.action"
HOURLY = f"{BASE_URL}/predicion/jsonPredHorariaConcellos.action"
MEDIUM_TERM = f"{BASE_URL}/predicion/jsonPredMedioPrazo.action"
CONCELLOS = f"{BASE_URL}/predicion/adversos/jsonConcellosNivelMax.action"
STATIONS = f"{BASE_URL}/observacion/listaEstacionsMeteo.action"
OBSERVATION = f"{BASE_URL}/observacion/observacionConcellos.action"
CAMERAS = f"{BASE_URL}/observacion/jsonCamaras.action"
LIGHTNING = f"{BASE_URL}/observacion/jsonRaios.action"
STATION_NOW = f"{BASE_URL}/observacion/ultimos10minEstacionsMeteo.action"
STATION_DAY = f"{BASE_URL}/observacion/datosDiariosEstacionsMeteo.action"
STATION_HOURS = f"{BASE_URL}/observacion/ultimosHorariosEstacions.action"
WARNINGS = f"{BASE_URL}/predicion/adversos/jsonAvisosConcellos.action"
WARNING_TEXTS = f"{BASE_URL}/predicion/rssAdversos.action"
AIR_STATIONS = f"{BASE_URL}/caire/jsonEstacionesCaire.action"
AIR_INDEXES = f"{BASE_URL}/caire/jsonICAActual.action"
AIR_MEASUREMENTS = f"{BASE_URL}/caire/jsonDatosActualesEstacion.action"
AIR_FORECAST = f"{BASE_URL}/caire/jsonPrediccionIcaDiarioConcello.action"
CHIMERE_CATALOG = f"{CHIMERE_URL}/catalog/chimere_2d_gal/fmrc/files/catalog.xml"
CHIMERE_POINT = re.compile(re.escape(f"{CHIMERE_URL}/ncss/grid/chimere_2d_gal/") + ".*")
WRF_CATALOG = f"{WRF_URL}/catalog/wrf_2d_04km/fmrc/files/catalog.xml"
WRF_POINT = re.compile(re.escape(f"{WRF_URL}/ncss/grid/wrf_2d_04km/") + ".*")
WRF_RAIN = re.compile(re.escape(f"{WRF_URL}/wms/wrf_2d_04km/") + ".*")
WRF_RAIN_FRAME = FIXTURES / "wrf_rain_frame_20261102.png"


def mock_air(aioclient_mock: AiohttpClientMocker) -> None:
    """Calidad del aire (2026-09-29, ~08:00 hora local): estaciones, ICA actual,
    medidas de Torre Hércules (14) para cualquier estación, predicción de Santiago
    para cualquier concello y el CHIMERE del 2026-09-28 en Santiago para cualquier
    punto."""
    aioclient_mock.get(AIR_STATIONS, json=load("caire_jsonEstacionesCaire.json"))
    aioclient_mock.get(AIR_INDEXES, json=load("caire_jsonICAActual.json"))
    aioclient_mock.get(
        AIR_MEASUREMENTS, json=load("caire_jsonDatosActualesEstacion_14.json")
    )
    aioclient_mock.get(
        AIR_FORECAST, json=load("caire_jsonPrediccionIcaDiarioConcello_15078.json")
    )
    aioclient_mock.get(
        CHIMERE_CATALOG, text=(FIXTURES / "chimere_catalog.xml").read_text()
    )
    aioclient_mock.get(
        CHIMERE_POINT, text=(FIXTURES / "chimere_point_santiago.csv").read_text()
    )


def mock_wrf(aioclient_mock: AiohttpClientMocker) -> None:
    """WRF de 4 km: catálogo con la pasada de las 00 UTC del 2026-09-27 y, para
    cualquier punto, la de Santiago (96 horas, del 27/09 a la 01:00Z al 01/10 a las
    00:00Z)."""
    aioclient_mock.get(WRF_CATALOG, text=(FIXTURES / "wrf_catalog.xml").read_text())
    aioclient_mock.get(
        WRF_POINT, text=(FIXTURES / "wrf_point_santiago.csv").read_text()
    )


def mock_wrf_rain(aioclient_mock: AiohttpClientMocker, status: int = 200) -> None:
    """Mapa de la lluvia prevista del WRF (WMS): para cualquier hora, una imagen real
    en grises (100 km alrededor de Santiago, 2026-11-02) o un código de error."""
    if status != 200:
        aioclient_mock.get(WRF_RAIN, status=status, text="<html>Error</html>")
        return
    aioclient_mock.get(
        WRF_RAIN,
        content=WRF_RAIN_FRAME.read_bytes(),
        headers={"Content-Type": "image/png"},
    )


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def mock_meteogalicia(
    aioclient_mock: AiohttpClientMocker, concello: int | None = None
) -> None:
    """Registra las respuestas guardadas.

    Sin `concello`: todos los endpoints, con Santiago y un concello inexistente.
    Con `concello`: los endpoints por concello de ese código, con datos de Santiago.
    """
    pairs = (
        [(concello, SANTIAGO)]
        if concello
        else [(SANTIAGO, SANTIAGO), (UNKNOWN, "unknown")]
    )
    for code, suffix in pairs:
        aioclient_mock.get(
            DAILY,
            params={"idConc": code},
            json=load(f"jsonPredConcellos_{suffix}.json"),
        )
        aioclient_mock.get(
            HOURLY,
            params={"idConc": code},
            json=load(f"jsonPredHorariaConcellos_{suffix}.json"),
        )
        aioclient_mock.get(
            MEDIUM_TERM,
            params={"idConc": code, "dia": -1},
            json=load(f"jsonPredMedioPrazo_{suffix}.json"),
        )
        aioclient_mock.get(
            WARNINGS,
            params={"idConcello": code, "dia": -1},
            json=load(f"jsonAvisosConcellos_{suffix}.json"),
        )
        aioclient_mock.get(
            OBSERVATION,
            params={"idConcello": code},
            json=(
                load("observacionConcellos_15078.json")
                if suffix == SANTIAGO
                else {"listaObservacionConcellos": []}
            ),
        )
    if concello:
        return
    aioclient_mock.get(
        CONCELLOS, params={"dia": 0}, json=load("jsonConcellosNivelMax.json")
    )
    aioclient_mock.get(STATIONS, json=load("listaEstacionsMeteo.json"))
    aioclient_mock.get(CAMERAS, json=load("jsonCamaras.json"))
    # Un día sin rayos.
    aioclient_mock.get(
        re.compile(re.escape(LIGHTNING) + r"\?"),
        json={"raios": [{"listaRaios": [], "numRaiosGalicia": 0, "numRaiosTotal": 0}]},
    )
    # Cualquier estación: lecturas reales de Coruña-Dique (2026-09-27, 21:40Z).
    aioclient_mock.get(
        re.compile(re.escape(STATION_NOW) + r"\?idEst="),
        json=load("ultimos10minEstacionsMeteo_14000.json"),
    )
    # Todas a la vez (2026-09-28, 15:30Z).
    aioclient_mock.get(STATION_NOW, json=load("ultimos10minEstacionsMeteo.json"))
    mock_air(aioclient_mock)
    # RSS de avisos real del 2026-09-29 (~21:00 hora local), en los dos idiomas.
    for locale in ("gl", "es"):
        aioclient_mock.get(
            WARNING_TEXTS,
            params={"request_locale": locale},
            text=(FIXTURES / f"rssAdversos_{locale}.xml").read_text(encoding="utf-8"),
        )
    aioclient_mock.get(STATION_DAY, json=load("datosDiariosEstacionsMeteo_14000.json"))
    # Horas reales de Coruña-Dique (2026-10-06 03:00Z a 2026-10-07 08:00Z): llovió
    # de 01:30Z a 03:40Z.
    aioclient_mock.get(
        re.compile(re.escape(STATION_HOURS) + r"\?"),
        json=load("ultimosHorariosEstacions_14000.json"),
    )


@pytest.fixture
async def client(
    aioclient_mock: AiohttpClientMocker,
) -> AsyncIterator[MeteoGalClient]:
    mock_meteogalicia(aioclient_mock)
    session = aioclient_mock.create_session(asyncio.get_running_loop())
    yield MeteoGalClient(session)
    await session.close()


METEOSIX_FORECAST = f"{METEOSIX_URL}/getNumericForecastInfo"
# Claves de prueba: válida, rechazada por MeteoSIX y sin conexión.
METEOSIX_KEY = "clave-valida"
METEOSIX_BAD_KEY = "clave-mala"
METEOSIX_DOWN_KEY = "clave-sin-conexion"


def mock_meteosix(aioclient_mock: AiohttpClientMocker) -> None:
    """MeteoSIX responde según la clave, con respuestas reales de un solo punto."""
    forecast = load("meteosix_forecast.json")
    forecast["features"] = forecast["features"][:1]
    aioclient_mock.get(
        METEOSIX_FORECAST, params={"API_KEY": METEOSIX_KEY}, json=forecast
    )
    aioclient_mock.get(
        METEOSIX_FORECAST,
        params={"API_KEY": METEOSIX_BAD_KEY},
        json=load("meteosix_invalid_key.json"),
    )
    aioclient_mock.get(
        METEOSIX_FORECAST,
        params={"API_KEY": METEOSIX_DOWN_KEY},
        exc=aiohttp.ClientConnectionError(),
    )


RADAR_FRAME = FIXTURES / "radar_frame_20260927T2005.png"


def mock_radar(
    aioclient_mock: AiohttpClientMocker,
    days: dict[str, list[str] | int],
) -> None:
    """THREDDS del radar: por día UTC (`AAAAMMDD`), su lista de pasadas
    (`"HH:MM:SS.000Z"`) o un código HTTP de error. Todas las pasadas devuelven la
    misma imagen real en grises (A Coruña, 2026-09-27 20:05Z)."""
    for day, steps in days.items():
        base = re.escape(f"PPI_{day}_10m.nc") + r"\?"
        if isinstance(steps, int):
            aioclient_mock.get(
                re.compile(base), status=steps, text="<html>Error</html>"
            )
            continue
        aioclient_mock.get(
            re.compile(base + r".*item=timesteps"), json={"timesteps": steps}
        )
        aioclient_mock.get(
            re.compile(base + r".*request=GetMap"),
            content=RADAR_FRAME.read_bytes(),
            headers={"Content-Type": "image/png"},
        )


def radar_steps(start: str, end: str) -> list[str]:
    """Pasadas cada 10 min entre dos horas UTC (`HH:MM`), ambas incluidas."""
    h, m = map(int, start.split(":"))
    last = tuple(map(int, end.split(":")))
    steps = []
    while (h, m) <= last:
        steps.append(f"{h:02d}:{m:02d}:00.000Z")
        m += 10
        h, m = h + m // 60, m % 60
    return steps
