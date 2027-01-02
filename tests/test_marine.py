"""Avisos de mar: zonas marítimas como subentradas (docs/avisos.md).

RSS real del 2026-12-16 (07:23Z): viento en el mar amarillo («intervalos de fuerza
7») el 17/12 en las cuatro zonas marítimas, desde las 15:00 en Coruña Noroeste y
Costa da Morte y desde las 18:00 en la Mariña y las Rías Baixas, hasta las 00:00.
"""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import aiohttp
from homeassistant.config_entries import SOURCE_USER, ConfigSubentryData
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.meteogal.api.client import TIMEZONE, _parse_warning_texts
from custom_components.meteogal.const import DOMAIN
from custom_components.meteogal.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.meteogal.warnings import (
    MARINE_RSS_ZONES,
    MARINE_ZONES,
    load_marine_zones,
    marine_warnings,
)

from .api.conftest import DAILY, FIXTURES, SANTIAGO, WARNING_TEXTS, mock_meteogalicia

A_CORUNA = 15030
COSTA_DA_MORTE = 401
LEVEL = "sensor.costa_da_morte_mar_warning_level"
UPCOMING_LEVEL = "sensor.costa_da_morte_mar_upcoming_warning_level"
SANTIAGO_LEVEL = "sensor.santiago_de_compostela_warning_level"


def rss(locale: str = "es") -> str:
    return (FIXTURES / f"rssAdversos_mar_{locale}.xml").read_text(encoding="utf-8")


def at(day: int, hour: int) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=TIMEZONE)


def test_marine_warnings() -> None:
    texts = _parse_warning_texts(rss())

    (warning,) = marine_warnings(texts, COSTA_DA_MORTE)
    assert warning.type_id == 9
    assert warning.level == 1
    assert (warning.start, warning.end) == (at(17, 15), at(18, 0))
    assert warning.description == "Vientos del sudoeste con intervalos de fuerza 7."
    assert warning.zone == "Costa da Morte (mar)"
    assert warning.event == "Viento en el mar"
    (rias_baixas,) = marine_warnings(texts, 400)
    assert rias_baixas.start == at(17, 18)


def test_marine_warning_ids() -> None:
    """El id no depende del idioma ni del comentario, y es distinto en otra zona
    aunque el aviso sea igual (Coruña Noroeste: mismo tipo, nivel y horas)."""
    es = marine_warnings(_parse_warning_texts(rss("es")), COSTA_DA_MORTE)[0]
    gl = marine_warnings(_parse_warning_texts(rss("gl")), COSTA_DA_MORTE)[0]
    assert es.description != gl.description
    assert gl.event == "Vento no mar"
    assert es.id == gl.id
    (noroeste,) = marine_warnings(_parse_warning_texts(rss()), 338)
    assert (noroeste.start, noroeste.end) == (es.start, es.end)
    assert noroeste.id != es.id


def test_marine_warnings_wider_zones() -> None:
    """La zona mar+costa repite el aviso: cuenta una vez, con la zona de mar. Un
    aviso solo de la zona amplia también vale; los de tierra, no, aunque vengan
    en una zona mar+costa."""
    texts = [t for t in _parse_warning_texts(rss()) if t.zone_id == COSTA_DA_MORTE]
    (sea,) = texts
    coast = replace(sea, zone_id=403, zone_name="Costa da Morte (mar e costa)")
    waves = replace(
        sea, type_id=10, zone_id=348, zone_name="Litoral galego (mar e costa)"
    )
    land = replace(sea, type_id=8, zone_id=321, zone_name="Noroeste de A Coruña")
    coast_gust = replace(coast, type_id=8)
    no_level = replace(sea, type_id=10, level=0)

    warnings = marine_warnings(
        [coast, sea, waves, land, coast_gust, no_level], COSTA_DA_MORTE
    )

    assert [(w.type_id, w.zone) for w in warnings] == [
        (9, "Costa da Morte (mar)"),
        (10, "Litoral galego (mar e costa)"),
    ]


def test_marine_warnings_most_concrete_zone() -> None:
    """Sin la zona de mar, gana la mar+costa a Litoral galego, venga en el orden
    que venga."""
    (sea,) = [t for t in _parse_warning_texts(rss()) if t.zone_id == COSTA_DA_MORTE]
    coast = replace(sea, zone_id=403, zone_name="Costa da Morte (mar e costa)")
    wide = replace(sea, zone_id=348, zone_name="Litoral galego (mar e costa)")

    for texts in ([coast, wide], [wide, coast]):
        (warning,) = marine_warnings(texts, COSTA_DA_MORTE)
        assert warning.zone == "Costa da Morte (mar e costa)"


def test_not_the_warnings_rss() -> None:
    """Una página de error en XML no es un boletín sin avisos."""
    with pytest.raises(ValueError):
        _parse_warning_texts("<html><body>Mantenimiento</body></html>")


def test_marine_zones_tables() -> None:
    assert set(MARINE_RSS_ZONES) == set(MARINE_ZONES)
    concellos = load_marine_zones()
    assert len(concellos) == 76
    assert concellos[A_CORUNA] == [338]
    # Carnota mira a la Costa da Morte y a las Rías Baixas.
    assert sorted(concellos[15020]) == [400, 401]
    assert SANTIAGO not in concellos


async def setup(
    hass: HomeAssistant, aioclient_mock, *, rss_down: bool = False
) -> MockConfigEntry:
    # Primero, para que gane al RSS de septiembre que registra mock_meteogalicia.
    for locale in ("gl", "es"):
        if rss_down:
            aioclient_mock.get(
                WARNING_TEXTS,
                params={"request_locale": locale},
                exc=aiohttp.ClientConnectionError(),
            )
        else:
            aioclient_mock.get(
                WARNING_TEXTS, params={"request_locale": locale}, text=rss(locale)
            )
    mock_meteogalicia(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="MeteoGal",
        data={},
        subentries_data=[
            ConfigSubentryData(
                subentry_type="location",
                title="Santiago de Compostela",
                data={
                    "latitude": 42.8805,
                    "longitude": -8.5456,
                    "concello_id": SANTIAGO,
                    "station_id": None,
                },
                unique_id=None,
            ),
            ConfigSubentryData(
                subentry_type="marine_zone",
                title="Costa da Morte (mar)",
                data={"zone_id": COSTA_DA_MORTE},
                unique_id=str(COSTA_DA_MORTE),
            ),
        ],
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.mark.freeze_time("2026-12-17T16:00:00+01:00")
async def test_marine_zone_in_ha(hass: HomeAssistant, aioclient_mock) -> None:
    entry = await setup(hass, aioclient_mock)

    state = hass.states.get(LEVEL)
    assert state.state == "yellow"
    assert state.attributes["type"] == "wind_at_sea"
    assert state.attributes["zone"] == "Costa da Morte (mar)"
    assert state.attributes["end"] == "2026-12-18T00:00:00+01:00"
    assert "event" not in state.attributes
    assert hass.states.get(UPCOMING_LEVEL).state == "none"
    # La ubicación no recibe el aviso de mar.
    assert hass.states.get(SANTIAGO_LEVEL).state == "none"

    # Sus cuatro sensores, en el dispositivo de la zona y sin tiempo ni aire.
    registry = er.async_get(hass)
    marine_id = next(
        s.subentry_id
        for s in entry.subentries.values()
        if s.subentry_type == "marine_zone"
    )
    keys = sorted(
        e.translation_key
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.config_subentry_id == marine_id
    )
    assert keys == [
        "active_warnings",
        "upcoming_warning_level",
        "upcoming_warnings",
        "warning_level",
    ]

    response = await hass.services.async_call(
        DOMAIN,
        "get_warnings",
        target={"entity_id": LEVEL},
        blocking=True,
        return_response=True,
    )
    (warning,) = response[LEVEL]["warnings"]
    assert warning["active"] is True
    assert warning["description"] == "Vientos del sudoeste con intervalos de fuerza 7."
    assert warning["event"] == "Viento en el mar"


@pytest.mark.freeze_time("2026-12-17T16:00:00+01:00")
async def test_marine_zone_rss_down(
    hass: HomeAssistant, aioclient_mock, freezer
) -> None:
    """Sin RSS, la zona queda no disponible y lo demás arranca igual."""
    await setup(hass, aioclient_mock, rss_down=True)

    assert hass.states.get(LEVEL).state == "unavailable"
    assert hass.states.get(SANTIAGO_LEVEL).state == "none"

    # Vuelve el RSS: en la siguiente actualización, la zona tiene su aviso.
    aioclient_mock.clear_requests()
    for locale in ("gl", "es"):
        aioclient_mock.get(
            WARNING_TEXTS, params={"request_locale": locale}, text=rss(locale)
        )
    mock_meteogalicia(aioclient_mock)
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(LEVEL).state == "yellow"


# Flujo de configuración.


def suggested(result: dict[str, Any]) -> dict[str, Any]:
    return {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description and "suggested_value" in key.description
    }


async def entry_with(hass: HomeAssistant, aioclient_mock, concello: int, title: str):
    mock_meteogalicia(aioclient_mock)
    mock_meteogalicia(aioclient_mock, concello=concello)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="MeteoGal",
        data={},
        subentries_data=[
            ConfigSubentryData(
                subentry_type="location",
                title=title,
                data={
                    "latitude": 43.37,
                    "longitude": -8.40,
                    "concello_id": concello,
                    "station_id": None,
                },
                unique_id=None,
            )
        ],
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_zone_works_if_the_only_location_fails(
    hass: HomeAssistant, aioclient_mock
) -> None:
    """Los avisos de mar no dependen de la previsión de ninguna ubicación."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="MeteoGal",
        data={},
        subentries_data=[
            ConfigSubentryData(
                subentry_type="location",
                title="Santiago de Compostela",
                data={
                    "latitude": 42.8805,
                    "longitude": -8.5456,
                    "concello_id": SANTIAGO,
                    "station_id": None,
                },
                unique_id=None,
            ),
            ConfigSubentryData(
                subentry_type="marine_zone",
                title="Costa da Morte (mar)",
                data={"zone_id": COSTA_DA_MORTE},
                unique_id=str(COSTA_DA_MORTE),
            ),
        ],
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(DAILY, params={"idConc": SANTIAGO}, status=503)
    mock_meteogalicia(aioclient_mock)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(LEVEL).state != STATE_UNAVAILABLE
    assert hass.states.get(SANTIAGO_LEVEL).state == STATE_UNAVAILABLE


async def add_zone(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "marine_zone"), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_add_marine_zone(hass: HomeAssistant, aioclient_mock) -> None:
    entry = await entry_with(hass, aioclient_mock, A_CORUNA, "A Coruña")

    result = await add_zone(hass, entry)
    # A Coruña está en la costa de Coruña Noroeste: viene elegida.
    assert suggested(result) == {"zone_id": "338"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"zone_id": "338"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Coruña Noroeste (mar)"
    assert result["data"] == {"zone_id": 338}
    assert hass.states.get("sensor.coruna_noroeste_mar_warning_level")

    # Ya configurada: no se propone otra vez y no se puede repetir.
    result = await add_zone(hass, entry)
    assert suggested(result) == {}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"zone_id": "338"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_add_marine_zone_inland(hass: HomeAssistant, aioclient_mock) -> None:
    entry = await entry_with(hass, aioclient_mock, SANTIAGO, "Santiago")

    result = await add_zone(hass, entry)

    assert suggested(result) == {}
    assert [
        o["value"] for o in result["data_schema"].schema["zone_id"].config["options"]
    ] == ["337", "338", "401", "400"]


async def test_add_location_with_marine_zone(
    hass: HomeAssistant, aioclient_mock
) -> None:
    """Comprobar si una ubicación ya existe salta las zonas marítimas (no tienen
    coordenadas): la zona va primero para que se llegue a mirarla."""
    mock_meteogalicia(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="MeteoGal",
        data={},
        subentries_data=[
            ConfigSubentryData(
                subentry_type="marine_zone",
                title="Coruña Noroeste (mar)",
                data={"zone_id": 338},
                unique_id="338",
            )
        ],
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "location"), context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"location": {"latitude": 42.8805, "longitude": -8.5456}}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"


@pytest.mark.freeze_time("2026-12-17T16:00:00+01:00")
async def test_marine_zone_diagnostics(hass: HomeAssistant, aioclient_mock) -> None:
    entry = await setup(hass, aioclient_mock)

    result = await async_get_config_entry_diagnostics(hass, entry)

    (zone,) = result["marine_zones"]
    assert zone["title"] == "Costa da Morte (mar)"
    assert zone["zone_id"] == COSTA_DA_MORTE
    assert [w["type"] for w in zone["warnings"]] == ["wind_at_sea"]
