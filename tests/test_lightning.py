"""Rayos cercanos (docs/rayos.md).

Rayos reales del 2026-12-19: 183 a tierra en toda la red. De 17:00Z a 18:00Z cayeron
nueve a 50 km o menos del centro de Santiago, el último a las 17:48:48Z.
"""

from datetime import UTC, datetime
import re

import aiohttp
from homeassistant.config_entries import ConfigEntryState, ConfigSubentryData
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.meteogal.api import MeteoGalClient, MeteoGalResponseError
from custom_components.meteogal.api.client import _parse_lightning
from custom_components.meteogal.const import DOMAIN
from custom_components.meteogal.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.meteogal.geo import bearing
from custom_components.meteogal.lightning import nearby

from .api.conftest import LIGHTNING, SANTIAGO, load, mock_meteogalicia

LATITUDE, LONGITUDE = 42.8782, -8.5448
COUNT = "sensor.santiago_de_compostela_nearby_lightning_strikes"
DISTANCE = "sensor.santiago_de_compostela_last_lightning_strike_distance"
STORM = "jsonRaios_20261219.json"
NOW = datetime(2026, 12, 19, 18, tzinfo=UTC)
ANY = re.compile(re.escape(LIGHTNING) + r"\?")


async def setup(
    hass: HomeAssistant, aioclient_mock, options: dict[str, str] | None = None, **kwargs
) -> MockConfigEntry:
    aioclient_mock.get(ANY, **(kwargs or {"json": load(STORM)}))
    mock_meteogalicia(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="MeteoGal",
        data={},
        options=options or {},
        subentries_data=[
            ConfigSubentryData(
                subentry_type="location",
                title="Santiago de Compostela",
                data={
                    "latitude": LATITUDE,
                    "longitude": LONGITUDE,
                    "concello_id": SANTIAGO,
                },
                unique_id=None,
            )
        ],
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def requested(aioclient_mock) -> list[str]:
    """El parámetro `data` de cada petición de rayos."""
    return [
        url.query["data"]
        for _, url, *_ in aioclient_mock.mock_calls
        if str(url).startswith(LIGHTNING)
    ]


@pytest.mark.parametrize(
    ("latitude", "longitude", "expected"),
    [(43, -8, 0), (42, -7, 90), (41, -8, 180), (42, -9, 270)],
)
def test_bearing(latitude: float, longitude: float, expected: float) -> None:
    assert bearing(42, -8, latitude, longitude) == pytest.approx(expected, abs=0.5)


def test_nearby() -> None:
    strikes = _parse_lightning(load(STORM))
    assert len(strikes) == 183
    assert strikes[0].time == datetime(2026, 12, 19, 3, 5, 31, tzinfo=UTC)

    found = nearby(strikes, LATITUDE, LONGITUDE, 50, NOW)

    assert len(found) == 9
    # Dos a la misma hora (47,7 y 47,6 km): el más cercano, el último.
    assert found[-1].time == datetime(2026, 12, 19, 17, 48, 48, tzinfo=UTC)
    assert found[-1].time == found[-2].time
    assert found[-1].distance < found[-2].distance
    # Ni los de después de «ahora» ni los de hace más de una hora.
    assert len(nearby(strikes, LATITUDE, LONGITUDE, 25, NOW)) == 0


@pytest.mark.freeze_time(NOW)
async def test_sensors(hass: HomeAssistant, aioclient_mock) -> None:
    await setup(hass, aioclient_mock)

    assert requested(aioclient_mock) == ["19/12/2026 17:00"]
    assert hass.states.get(COUNT).state == "9"
    distance = hass.states.get(DISTANCE)
    assert distance.state == "47.6"
    assert datetime.fromisoformat(distance.attributes["time"]) == datetime(
        2026, 12, 19, 17, 48, 48, tzinfo=UTC
    )
    assert distance.attributes["azimuth"] == 190


@pytest.mark.freeze_time(NOW)
async def test_radius_option(hass: HomeAssistant, aioclient_mock) -> None:
    entry = await setup(hass, aioclient_mock, {"lightning_radius": "25"})

    assert hass.states.get(COUNT).state == "0"
    distance = hass.states.get(DISTANCE)
    assert distance.state == "unknown"
    assert "azimuth" not in distance.attributes
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["lightning"]["radius"] == 25
    assert diagnostics["lightning"]["last_update_success"] is True


async def test_strikes_expire(hass: HomeAssistant, aioclient_mock, freezer) -> None:
    """Con la misma respuesta, los rayos salen de la cuenta al pasar una hora."""
    freezer.move_to(NOW)
    await setup(hass, aioclient_mock)
    assert hass.states.get(COUNT).state == "9"

    freezer.move_to(datetime(2026, 12, 19, 21, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.states.get(COUNT).state == "0"
    assert hass.states.get(DISTANCE).state == "unknown"


@pytest.mark.freeze_time("2026-12-20T00:20:00+00:00")
async def test_two_days_after_midnight(hass: HomeAssistant, aioclient_mock) -> None:
    """La hora empieza el día UTC anterior: se piden los dos."""
    await setup(hass, aioclient_mock)

    assert requested(aioclient_mock) == ["19/12/2026 23:20", "20/12/2026 00:00"]


@pytest.mark.freeze_time(NOW)
async def test_service_down(hass: HomeAssistant, aioclient_mock) -> None:
    """Sin el servicio, «no disponible» y no cero rayos; lo demás sigue."""
    entry = await setup(hass, aioclient_mock, exc=aiohttp.ClientConnectionError())

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(COUNT).state == "unavailable"
    assert hass.states.get(DISTANCE).state == "unavailable"
    assert hass.states.get("weather.santiago_de_compostela").state != "unavailable"


async def test_unexpected_format(aioclient_mock, hass: HomeAssistant) -> None:
    aioclient_mock.get(ANY, json={"raios": None})
    session = aioclient_mock.create_session(hass.loop)
    with pytest.raises(MeteoGalResponseError):
        await MeteoGalClient(session).get_lightning(NOW)
    await session.close()
