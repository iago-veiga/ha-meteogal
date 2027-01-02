"""Mide si la probabilidad de lluvia por horas del WRF por conjuntos es fiable.

El WRF por conjuntos (`wrf_ens_2d_04km`, THREDDS, sin clave) son 21 previsiones de la
misma pasada con pequeñas diferencias. La probabilidad de lluvia de una hora es en
cuántas llueve (0,1 mm o más, lo mínimo que mide un pluviómetro). Se compara con lo que
midieron las estaciones: cuando dice 70 %, debería llover unas 7 de cada 10 veces.

MeteoGalicia solo guarda las tres últimas pasadas (una al día, 00 UTC), así que primero
hay que ir guardándolas, a diario:

    python scripts/measure_rain_probability.py --save

Guarda en `--data` cada pasada (Galicia, 96 horas; una sola petición) y la lluvia por
horas de todas las estaciones de los días UTC completos. Lo que ya está no se repite.

Con unos días guardados:

    python scripts/measure_rain_probability.py

Compara tres formas: el punto de malla de la estación («punto»), ese y sus 8 vecinos
(«3x3», ~12 km) y una sola previsión, la primera de las 21, que dice sí o no («una
sola»). El Brier es el error medio al cuadrado (0 es perfecto); la mejora, cuánto se
reduce frente a decir siempre la frecuencia media de lluvia de esos días.

Necesita solo aiohttp y numpy, además de este repositorio.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
import csv
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
import re
import sys

import aiohttp
import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))

from custom_components.meteogal.api import MeteoGalClient

THREDDS = "https://thredds.meteogalicia.gal/thredds"
CATALOG = f"{THREDDS}/catalog/wrf_ens_2d_04km/fmrc/files/catalog.xml"
HOURLY = "https://servizos.meteogalicia.gal/mgrss/observacion/ultimosHorariosEstacions.action"
RAIN = "PP_SUM_1.5m"
VALID = {0, 1, 5}  # códigos de validación buenos (docs/api.md)
MEMBERS, HOURS = 21, 96
SOUTH, NORTH, WEST, EAST = 41.75, 43.85, -9.35, -6.65
WET = 0.1  # mm
LEADS = ((1, 24), (25, 48), (49, 72), (73, 96))
TIMEOUT = aiohttp.ClientTimeout(total=300)


async def dap(
    session: aiohttp.ClientSession, path: str, query: str
) -> dict[str, np.ndarray]:
    """Variables de una respuesta OPeNDAP (DAP2) de matrices simples.

    Por nombre: llegan en el orden del fichero, no en el pedido."""
    url = f"{THREDDS}/dodsC/{path}.dods?{query}".replace("[", "%5B").replace("]", "%5D")
    async with session.get(url, timeout=TIMEOUT) as response:
        response.raise_for_status()
        body = await response.read()
    head, _, data = body.partition(b"\nData:\n")
    arrays = {}
    for size, name in re.findall(rb"(Float32|Float64) (\w+)", head):
        count = int.from_bytes(data[:4])
        length = count * (4 if size == b"Float32" else 8)
        if len(data) < 8 + length:
            raise ValueError("respuesta a medias")
        kind = ">f4" if size == b"Float32" else ">f8"
        arrays[name.decode()] = np.frombuffer(data[8 : 8 + length], kind)
        data = data[8 + length :]
    return arrays


async def save_runs(session: aiohttp.ClientSession, folder: Path) -> bool:
    """Guarda las pasadas que falten. Devuelve si están todas."""
    complete = True
    async with session.get(CATALOG, timeout=TIMEOUT) as response:
        response.raise_for_status()
        catalog = await response.text()
    paths = sorted(re.findall(r'urlPath="(wrf_ens_2d_04km/[^"]+\.nc4)"', catalog))
    print(f"Pasadas publicadas: {len(paths)}")
    for path in paths:
        run = path.rsplit("_", 2)[1]
        target = folder / f"conjuntos_{run}.npz"
        if target.exists():
            continue
        try:
            axes = await dap(session, path, "lat.lat,lon.lon")
            shape = await grid_shape(session, path)
            lat = axes["lat"].reshape(shape)
            lon = axes["lon"].reshape(shape)
            inside = (lat > SOUTH) & (lat < NORTH) & (lon > WEST) & (lon < EAST)
            rows, cols = np.nonzero(inside)
            r0, r1, c0, c1 = rows.min(), rows.max(), cols.min(), cols.max()
            found = await dap(
                session,
                path,
                f"prec[0:{MEMBERS - 1}][0:{HOURS - 1}][{r0}:{r1}][{c0}:{c1}]",
            )
            box = np.s_[r0 : r1 + 1, c0 : c1 + 1]
            rain = found["prec"].reshape(MEMBERS, HOURS, *lat[box].shape)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            # Puede estar a medio publicar: mañana se vuelve a intentar.
            print(f"  {run}: no se pudo guardar ({err!r})")
            complete = False
            continue
        # Restar acumulados deja restos de redondeo de hasta -0,1 mm: son «seco».
        if not np.isfinite(rain).all() or rain.min() < -0.5 or rain.max() > 500:
            print(f"  {run}: valores imposibles, no se guarda")
            complete = False
            continue
        partial = target.with_suffix(".tmp.npz")
        np.savez_compressed(
            partial, rain=rain.astype(np.float16), lat=lat[box], lon=lon[box]
        )
        partial.rename(target)
        print(f"  {run}: guardada, {target.stat().st_size / 1e6:.1f} MB")
    return complete


async def grid_shape(session: aiohttp.ClientSession, path: str) -> tuple[int, int]:
    async with session.get(f"{THREDDS}/dodsC/{path}.dds", timeout=TIMEOUT) as response:
        response.raise_for_status()
        text = await response.text()
    match = re.search(
        r"prec\[ensemble = (\d+)\]\[time = (\d+)\]\[y = (\d+)\]\[x = (\d+)\]", text
    )
    if not match or int(match[1]) != MEMBERS or int(match[2]) < HOURS:
        raise ValueError("la pasada no tiene la forma esperada")
    return int(match[3]), int(match[4])


async def save_rain(session: aiohttp.ClientSession, folder: Path) -> bool:
    """Lluvia de cada hora (la hora es la del final) de los días UTC completos."""
    params = {"numHoras": "72", "idParam": RAIN}
    async with session.get(HOURLY, params=params, timeout=TIMEOUT) as response:
        response.raise_for_status()
        data = await response.json(content_type=None)
    days: dict[str, list[tuple[int, str, float]]] = defaultdict(list)
    hours: dict[str, set[str]] = defaultdict(set)
    for station in data["listHorarios"]:
        for moment in station["listaInstantes"]:
            when = moment["instanteLecturaUTC"]
            hours[when[:10]].add(when)
            for value in moment["listaMedidas"]:
                if (
                    value["codigoParametro"] == RAIN
                    and value["lnCodigoValidacion"] in VALID
                    and value["valor"] is not None
                    and value["valor"] >= 0
                ):
                    row = (station["idEstacion"], when, value["valor"])
                    days[when[:10]].append(row)
    today = f"{datetime.now(UTC):%Y-%m-%d}"
    for day, rows in sorted(days.items()):
        target = folder / f"lluvia_{day.replace('-', '')}.csv"
        if day == today or len(hours[day]) < 24 or target.exists():
            continue
        with target.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(["idEstacion", "utc", "mm"])
            writer.writerows(sorted(rows))
        print(f"Lluvia del {day}: {len(rows)} horas de {len({r[0] for r in rows})}")
    return True


async def save(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    async with aiohttp.ClientSession() as session:
        stations = folder / "estaciones.csv"
        if not stations.exists():
            found = await MeteoGalClient(session).get_stations()
            with stations.open("w", newline="", encoding="utf-8") as file:
                writer = csv.writer(file)
                writer.writerow(["id", "lat", "lon"])
                writer.writerows((s.id, s.latitude, s.longitude) for s in found)
        # Cada cosa por su lado: si falla la lluvia, no se pierden las pasadas, que
        # MeteoGalicia borra a los tres días (pasó del 31-12-2026 al 2-1-2027).
        failed = False
        for job in (save_runs, save_rain):
            try:
                failed |= not await job(session, folder)
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                print(f"{job.__name__}: {err!r}")
                failed = True
    if failed:
        sys.exit("Algo no se pudo guardar: repetir más tarde.")


def pairs(folder: Path, shift: int = 0) -> dict[str, np.ndarray]:
    """Cada hora con previsión y medida: plazo, lo que dice cada forma y si llovió."""
    with (folder / "estaciones.csv").open(encoding="utf-8") as file:
        places = {
            r["id"]: (float(r["lat"]), float(r["lon"])) for r in csv.DictReader(file)
        }
    measured: dict[datetime, dict[str, float]] = defaultdict(dict)
    for path in sorted(folder.glob("lluvia_*.csv")):
        with path.open(encoding="utf-8") as file:
            for row in csv.DictReader(file):
                when = datetime.fromisoformat(row["utc"]).replace(tzinfo=UTC)
                measured[when][row["idEstacion"]] = float(row["mm"])
    out: dict[str, list[float]] = defaultdict(list)
    for path in sorted(folder.glob("conjuntos_????????.npz")):
        start = datetime.strptime(path.stem[-8:], "%Y%m%d").replace(tzinfo=UTC)
        with np.load(path) as saved:
            wet, lat, lon = saved["rain"] >= WET - 0.001, saved["lat"], saved["lon"]
        for station, (y, x) in places.items():
            distance = np.hypot(lat - y, (lon - x) * np.cos(np.radians(43)))
            r, c = np.unravel_index(distance.argmin(), distance.shape)
            if not (0 < r < lat.shape[0] - 1 and 0 < c < lat.shape[1] - 1):
                continue
            point = wet[:, :, r, c]
            around = wet[:, :, r - 1 : r + 2, c - 1 : c + 2].mean(axis=(0, 2, 3))
            for step in range(HOURS):
                when = start + timedelta(hours=step + 1 + shift)
                rain = measured.get(when, {}).get(station)
                if rain is None:
                    continue
                out["plazo"].append(step + 1)
                out["dia"].append(when.toordinal())
                out["llovió"].append(rain >= WET - 0.001)
                out["punto"].append(point[:, step].mean())
                out["3x3"].append(around[step])
                out["una sola"].append(point[0, step])
    return {name: np.array(values, dtype=float) for name, values in out.items()}


def report(folder: Path) -> None:
    data = pairs(folder)
    if not data:
        sys.exit("Todavía no hay horas con previsión y lluvia medida.")
    truth, lead = data["llovió"], data["plazo"]
    print(
        f"{len(truth)} horas de estación en {len(set(data['dia']))} días; "
        f"llovió en el {100 * truth.mean():.0f} %\n"
    )
    print("| Plazo | Forma | Dice de media | Llovió | Brier | Mejora |")
    print("|---|---|---|---|---|---|")
    for first, last in LEADS:
        rows = (lead >= first) & (lead <= last)
        if not rows.any():
            continue
        real = truth[rows]
        base = ((real.mean() - real) ** 2).mean()
        for name in ("punto", "3x3", "una sola"):
            said = data[name][rows]
            brier = ((said - real) ** 2).mean()
            gain = f"{100 * (1 - brier / base):.0f} %" if base else "—"
            print(
                f"| {first}-{last} h | {name} | {100 * said.mean():.0f} % | "
                f"{100 * real.mean():.0f} % | {brier:.3f} | {gain} |"
            )
    print("\nPrimeras 48 horas: cuando dice…, llueve…\n")
    print("| Dice | Punto | Horas | 3x3 | Horas |")
    print("|---|---|---|---|---|")
    near = lead <= 48
    edges = [0, 0.001, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.001]
    for low, high in pairwise(edges):
        label = "0 %" if high == edges[1] else f"{100 * low:.0f}-{100 * high:.0f} %"
        cells = [label]
        for name in ("punto", "3x3"):
            rows = near & (data[name] >= low) & (data[name] < high)
            cells.append(f"{100 * truth[rows].mean():.0f} %" if rows.any() else "—")
            cells.append(str(rows.sum()))
        print(f"| {' | '.join(cells)} |")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--save", action="store_true", help="guardar; no mide")
    parser.add_argument(
        "--data", type=Path, default=Path.home() / ".cache" / "meteogal-lluvia"
    )
    args = parser.parse_args()
    if args.save:
        asyncio.run(save(args.data))
    else:
        report(args.data)
