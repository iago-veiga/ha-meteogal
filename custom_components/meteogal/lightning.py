"""Rayos cerca de un punto (docs/rayos.md). Sin dependencias de Home Assistant."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from .api.models import LightningStrike
from .geo import bearing, distance_km

# Lo que cuenta como «ahora»: los rayos de la última hora.
WINDOW = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class NearbyStrike:
    """Un rayo visto desde un punto: hora (UTC), distancia (km) y rumbo (grados)."""

    time: datetime
    distance: float
    azimuth: float


def nearby(
    strikes: Iterable[LightningStrike],
    latitude: float,
    longitude: float,
    radius: float,
    now: datetime,
) -> list[NearbyStrike]:
    """Los rayos de la última hora a `radius` km o menos, del más antiguo al más
    reciente. Una descarga suele traer varios a la misma hora: el más cercano, el
    último."""
    found = [
        NearbyStrike(
            strike.time,
            distance,
            bearing(latitude, longitude, strike.latitude, strike.longitude),
        )
        for strike in strikes
        if now - WINDOW <= strike.time <= now
        and (
            distance := distance_km(
                latitude, longitude, strike.latitude, strike.longitude
            )
        )
        <= radius
    ]
    return sorted(found, key=lambda strike: (strike.time, -strike.distance))
