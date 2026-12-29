"""Mide si proyectar el radar acierta la lluvia de la próxima media hora y hora.

Repasa días pasados (el THREDDS guarda el radar desde febrero de 2024). En cada
pasada estima hacia dónde se mueve la lluvia comparándola con la de 30 minutos antes,
la desplaza y mira si llueve en cada estación. Compara cuatro formas de predecir:

- proyección: la lluvia sigue moviéndose igual;
- proyección 3 km: lo mismo, contando también la que pasaría a 3 km o menos;
- quieta: si llueve ahora, lloverá; si no, no;
- quieta 10 km: lloverá si ahora llueve a 10 km o menos (avisar por cercanía);
- WRF: el modelo prevé 0,1 mm o más en esa hora (solo ~2 semanas atrás, y solo en
  la próxima hora, que es su paso).

La verdad es el propio radar de después (20 dBZ o más, el umbral de MeteoGal), en las
estaciones a menos de 100 km del radar, donde ve bien la lluvia. Los pluviómetros
solo se pueden pedir 72 horas atrás. Las predicciones se hacen con el retraso real:
una pasada se conoce unos 15 minutos después, así que «los próximos 30 minutos» son
las pasadas de +20, +30 y +40 y «los próximos 60», de +20 a +70.

De cada forma: detección (de las veces que llueve, cuántas avisa), precisión (de las
que avisa, cuántas llueve) y CSI (aciertos entre aciertos, fallos y falsas alarmas).
«Empieza» son solo los casos en que ahora no llueve: los que importan para avisar.

Necesita el entorno de los tests (requirements_test.txt). Las pasadas se guardan en
`--cache`: repetir con los mismos días no descarga nada.

Uso: python scripts/measure_radar_projection.py 2026-12-19 2026-12-21

Con `--save-wrf N` no mide: guarda en `--cache` el WRF de los últimos N días completos,
para poder comparar más adelante, cuando MeteoGalicia ya no lo tenga.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime, timedelta
import io
import math
from pathlib import Path
import sys

import aiohttp
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent))

from custom_components.meteogal.api import MeteoGalClient, MeteoGalError, WrfClient
from custom_components.meteogal.api.radar import DBZ_MAX, DBZ_MIN, BBox, RadarClient
from custom_components.meteogal.radar import RELIABLE_KM, distance_km

# Más ancho que Galicia: con viento fuerte, la lluvia de dentro de una hora está
# ahora a 80 km. Un píxel, ~1 km (la malla del radar).
BOX = BBox(south=41.0, west=-10.9, north=44.6, east=-5.9)
KM_PER_DEGREE = 111.2
HEIGHT = round((BOX.north - BOX.south) * KM_PER_DEGREE)
WIDTH = round((BOX.east - BOX.west) * KM_PER_DEGREE * math.cos(math.radians(42.8)))

RAIN_DBZ = 20.0
STEP = timedelta(minutes=10)
PAST = 3  # pasadas hacia atrás para medir el movimiento
LEADS = {30: (2, 3, 4), 60: (2, 3, 4, 5, 6, 7)}  # pasadas de cada plazo
NEAR_KM = 10  # «quieta 10 km»
MARGIN_KM = 3  # «proyección 3 km»
MAX_SPEED = 120  # km/h
HALF = 80  # km a cada lado de la estación para medir el movimiento
MIN_ECHO = 150  # píxeles con lluvia para fiarse del movimiento local
WRF_DELAY = timedelta(hours=8)  # cuándo se da por publicada una pasada del WRF
CONCURRENCY = 4

type Field = np.ndarray
type Shift = tuple[float, float]


def decode(png: bytes) -> Field:
    """dBZ de cada píxel; 0 sin eco."""
    gray, alpha = Image.open(io.BytesIO(png)).convert("LA").split()
    dbz = DBZ_MIN + np.asarray(gray, dtype=np.float32) / 255 * (DBZ_MAX - DBZ_MIN)
    return np.where(np.asarray(alpha) > 0, dbz, 0.0).astype(np.float32)


def motion(before: Field, now: Field) -> Shift | None:
    """Píxeles (filas, columnas) que se ha movido la lluvia: el desplazamiento con
    más correlación, sin pasar de `MAX_SPEED`. None si hay poca lluvia."""
    if min((before >= RAIN_DBZ).sum(), (now >= RAIN_DBZ).sum()) < MIN_ECHO:
        return None
    a, b = np.maximum(before - DBZ_MIN, 0), np.maximum(now - DBZ_MIN, 0)
    limit = int(MAX_SPEED * PAST * STEP / timedelta(hours=1))
    # Con margen, para que lo que sale por un lado no entre por el otro.
    size = (a.shape[0] + limit, a.shape[1] + limit)
    spectrum = np.conj(np.fft.rfft2(a - a.mean(), size)) * np.fft.rfft2(
        b - b.mean(), size
    )
    corr = np.fft.irfft2(spectrum, size)
    shifts = np.arange(-limit, limit + 1)
    window = corr[np.ix_(shifts, shifts)]
    window[np.hypot(*np.meshgrid(shifts, shifts)) > limit] = -np.inf
    row, col = np.unravel_index(np.argmax(window), window.shape)
    return float(shifts[row]), float(shifts[col])


def crop(field: Field, row: int, col: int) -> Field:
    return field[max(0, row - HALF) : row + HALF, max(0, col - HALF) : col + HALF]


def rains(field: Field, row: float, col: float) -> bool:
    r, c = round(row), round(col)
    inside = 0 <= r < field.shape[0] and 0 <= c < field.shape[1]
    return bool(inside and field[r, c] >= RAIN_DBZ)


def rains_near(field: Field, row: float, col: float, km: int) -> bool:
    """Si llueve a `km` o menos del punto."""
    r, c = round(row), round(col)
    top, left = max(0, r - km), max(0, c - km)
    part = field[top : max(0, r + km + 1), left : max(0, c + km + 1)]
    rows, cols = np.nonzero(part >= RAIN_DBZ)
    return bool((np.hypot(rows + top - r, cols + left - c) <= km).any())


class Source:
    """Radar y WRF, con lo descargado guardado en disco."""

    def __init__(self, session: aiohttp.ClientSession, cache: Path) -> None:
        self._radar, self._wrf = RadarClient(session), WrfClient(session)
        self._cache = cache
        self._limit = asyncio.Semaphore(CONCURRENCY)
        self.missing: Counter[str] = Counter()

    async def radar(self, when: datetime) -> Field | None:
        path = self._cache / f"radar_{when:%Y%m%d_%H%M}.png"
        if not path.exists():
            async with self._limit:
                try:
                    png = await self._radar.get_frame(when, BOX, WIDTH, HEIGHT)
                except MeteoGalError:
                    self.missing["radar"] += 1
                    return None
            path.write_bytes(png)
        return decode(path.read_bytes())

    async def wrf(self, start: datetime) -> Field | None:
        """Dónde prevé lluvia el WRF en la hora que empieza en `start`, con la última
        pasada que ya estaría publicada."""
        known = start - WRF_DELAY
        run = known.replace(hour=known.hour // 12 * 12)
        end = start + timedelta(hours=1)
        path = self._cache / f"wrf_{run:%Y%m%d_%H}_{end:%Y%m%d_%H}.png"
        if not path.exists():
            name = (
                f"wrf_2d_04km/fmrc/files/{run:%Y%m%d}/"
                f"wrf_arw_det_history_d03_{run:%Y%m%d_%H}00.nc4"
            )
            async with self._limit:
                try:
                    png = await self._wrf.get_rain_frame(name, end, BOX, WIDTH, HEIGHT)
                except MeteoGalError:
                    self.missing["wrf"] += 1
                    return None
            path.write_bytes(png)
        alpha = Image.open(io.BytesIO(path.read_bytes())).convert("LA").getchannel("A")
        return np.asarray(alpha) > 0


type Key = tuple[int, str, str]  # plazo, casos («todos», «empieza»), forma


def measure(
    frames: dict[datetime, Field],
    wrf: dict[datetime, Field],
    pixels: list[tuple[int, int]],
) -> tuple[Counter[tuple[Key, str]], list[float]]:
    """Cuenta aciertos, fallos y falsas alarmas de cada forma de predecir."""
    counts: Counter[tuple[Key, str]] = Counter()
    speeds: list[float] = []
    for now, field in frames.items():
        before = frames.get(now - PAST * STEP)
        if before is None:
            continue
        overall = motion(before, field)
        shifts = [
            motion(crop(before, *pixel), crop(field, *pixel)) or overall
            for pixel in pixels
        ]
        if overall:
            speeds.append(math.hypot(*overall) / (PAST * STEP / timedelta(hours=1)))
        for minutes, leads in LEADS.items():
            later = [frames.get(now + lead * STEP) for lead in leads]
            if any(frame is None for frame in later):
                continue
            # El WRF va por horas: solo se compara a la hora en punto (pasada :05).
            model = wrf.get(now.replace(minute=0)) if now.minute < 10 else None
            for (row, col), shift in zip(pixels, shifts, strict=True):
                truth = any(rains(frame, row, col) for frame in later)
                raining = rains(field, row, col)
                down, right = shift or (0.0, 0.0)
                # De dónde viene lo que estará aquí en cada pasada.
                origins = [
                    (row - down * n / PAST, col - right * n / PAST) for n in leads
                ]
                forecasts = {
                    "proyección": any(rains(field, *o) for o in origins),
                    f"proyección {MARGIN_KM} km": any(
                        rains_near(field, *o, MARGIN_KM) for o in origins
                    ),
                    "quieta": raining,
                    f"quieta {NEAR_KM} km": rains_near(field, row, col, NEAR_KM),
                }
                kinds = ["todos"] if raining else ["todos", "empieza"]
                names = [(name, f) for name, f in forecasts.items()]
                if model is not None and minutes == 60:
                    # Las mismas horas para el WRF y la proyección.
                    names.append(("WRF", bool(model[row, col])))
                    names += [
                        (f"{name}, horas del WRF", forecast)
                        for name, forecast in forecasts.items()
                        if name.startswith("proyección")
                    ]
                for name, forecast in names:
                    if not truth and not forecast:
                        continue
                    result = (
                        "hit" if truth and forecast else "miss" if truth else "false"
                    )
                    for kind in kinds:
                        counts[(minutes, kind, name), result] += 1
    return counts, speeds


def report(counts: Counter[tuple[Key, str]]) -> None:
    print("| Plazo | Casos | Forma | Lluvias | Detección | Precisión | CSI |")
    print("|---|---|---|---|---|---|---|")
    keys = {key for key, _ in counts}
    for key in sorted(keys, key=lambda k: (k[0], k[1] != "todos", k[2])):
        hit, miss, false = (counts[key, r] for r in ("hit", "miss", "false"))
        cells = [
            f"{100 * hit / total:.0f} %" if total else "—"
            for total in (hit + miss, hit + false)
        ]
        csi = hit / (hit + miss + false)
        minutes, kind, name = key
        print(
            f"| {minutes} min | {kind} | {name} | {hit + miss} | "
            f"{cells[0]} | {cells[1]} | {csi:.2f} |"
        )


async def load(
    source: Source, day: date
) -> tuple[dict[datetime, Field], dict[datetime, Field]]:
    start = datetime(day.year, day.month, day.day, 0, 5, tzinfo=UTC)
    times = [start + n * STEP for n in range(144)]
    hours = [start.replace(minute=0) + timedelta(hours=n) for n in range(24)]
    frames = await asyncio.gather(*map(source.radar, times))
    # Un error por hora sería lo normal en días antiguos: se prueba con la primera.
    model = [await source.wrf(hours[0])]
    if model[0] is not None:
        model += await asyncio.gather(*map(source.wrf, hours[1:]))
    return (
        {t: f for t, f in zip(times, frames, strict=True) if f is not None},
        {t: f for t, f in zip(hours, model, strict=False) if f is not None},
    )


async def save_wrf(days: int, cache: Path) -> int:
    """Guarda el WRF de los últimos días completos. Devuelve cuántas horas faltan."""
    cache.mkdir(parents=True, exist_ok=True)
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    hours = [today - timedelta(hours=n) for n in range(24 * days, 0, -1)]
    async with aiohttp.ClientSession() as session:
        source = Source(session, cache)
        got = await asyncio.gather(*map(source.wrf, hours))
    missing = [h for h, field in zip(hours, got, strict=True) if field is None]
    print(f"WRF: {len(hours) - len(missing)} de {len(hours)} horas guardadas")
    for day in sorted({hour.date() for hour in missing}):
        print(f"  {day}: faltan {sum(hour.date() == day for hour in missing)}")
    return len(missing)


async def main(days: list[date], cache: Path) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    total: Counter[tuple[Key, str]] = Counter()
    async with aiohttp.ClientSession() as session:
        pixels = [
            (
                round((BOX.north - s.latitude) / (BOX.north - BOX.south) * HEIGHT),
                round((s.longitude - BOX.west) / (BOX.east - BOX.west) * WIDTH),
            )
            for s in await MeteoGalClient(session).get_stations()
            if distance_km(s.latitude, s.longitude) <= RELIABLE_KM
        ]
        loop = asyncio.get_running_loop()
        # Medir es lo que tarda: un proceso por día. La descarga, de día en día.
        with ProcessPoolExecutor(max_workers=3) as pool:
            jobs = []
            for day in days:
                source = Source(session, cache)
                frames, wrf = await load(source, day)
                note = (
                    f"{day}: {len(frames)} pasadas, WRF {len(wrf)} horas, sin "
                    f"descargar: {dict(source.missing) or 'nada'}"
                )
                jobs.append(
                    (note, loop.run_in_executor(pool, measure, frames, wrf, pixels))
                )
            for note, job in jobs:
                counts, speeds = await job
                total += counts
                wet = sum(counts[(60, "todos", "quieta"), r] for r in ("hit", "miss"))
                speed = f"{np.median(speeds):.0f} km/h" if speeds else "—"
                print(f"{note}; {wet} casos con lluvia, velocidad mediana {speed}")
        print(f"{len(pixels)} estaciones")
    print()
    report(total)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("days", nargs="*", type=date.fromisoformat, help="AAAA-MM-DD")
    parser.add_argument(
        "--cache", type=Path, default=Path.home() / ".cache" / "meteogal-radar"
    )
    parser.add_argument("--save-wrf", type=int, metavar="N", help="días; no mide")
    args = parser.parse_args()
    if args.save_wrf:
        asyncio.run(save_wrf(args.save_wrf, args.cache))
        sys.exit()
    if not args.days:
        parser.error("faltan los días que medir")
    asyncio.run(main(args.days, args.cache))
