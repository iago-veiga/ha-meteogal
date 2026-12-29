"""Mide con cuánto retraso publica MeteoGalicia los rayos (docs/rayos.md).

Hay que dejarlo en marcha durante una tormenta: pregunta cada minuto y apunta cada
rayo la primera vez que aparece, con lo que ha tardado. Los que ya estaban al empezar
no cuentan. El retraso medido incluye hasta un intervalo de espera. No necesita Home
Assistant en marcha, solo el entorno de los tests (requirements_test.txt).

Al terminar (o con Ctrl+C) resume: si casi todos tardan bastante menos de una hora, la
ventana de los sensores sirve como está.

Uso: python scripts/measure_lightning_delay.py --hours 6 --csv retraso.csv
Con `--summary` no pregunta nada: resume lo que ya hay en el CSV.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
from datetime import UTC, datetime, timedelta
from pathlib import Path
import statistics
import sys

import aiohttp

sys.path.insert(0, str(Path(__file__).parent.parent))

import contextlib

from custom_components.meteogal.api import (
    LightningStrike,
    MeteoGalClient,
    MeteoGalError,
)

# Se mira más atrás que la ventana de los sensores, para ver también los que tarden
# más de una hora.
LOOK_BACK = timedelta(hours=6)


async def fetch(client: MeteoGalClient, now: datetime) -> set[LightningStrike]:
    since = now - LOOK_BACK
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    starts = [since, midnight] if since < midnight else [since]
    return {s for start in starts for s in await client.get_lightning(start)}


async def main(hours: float, interval: float, path: Path, delays: list[float]) -> None:
    seen: set[LightningStrike] | None = None
    end = datetime.now(UTC) + timedelta(hours=hours)
    new_file = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        if new_file:
            writer.writerow(["rayo_utc", "visto_utc", "retraso_min", "lat", "lon"])
        async with aiohttp.ClientSession() as session:
            client = MeteoGalClient(session)
            while datetime.now(UTC) < end:
                try:
                    strikes = await fetch(client, datetime.now(UTC))
                except MeteoGalError as err:
                    print(f"Sin respuesta: {err}", flush=True)
                else:
                    now = datetime.now(UTC)
                    if seen is None:
                        print(f"Al empezar ya había {len(strikes)} rayos", flush=True)
                        seen = set(strikes)
                    new = sorted(strikes - seen, key=lambda strike: strike.time)
                    seen |= strikes
                    for strike in new:
                        delay = (now - strike.time) / timedelta(minutes=1)
                        delays.append(delay)
                        writer.writerow(
                            [
                                strike.time.isoformat(),
                                now.isoformat(timespec="seconds"),
                                f"{delay:.1f}",
                                strike.latitude,
                                strike.longitude,
                            ]
                        )
                    file.flush()
                    if new:
                        print(
                            f"{now:%H:%M}Z: {len(new)} nuevos; el último, de hace "
                            f"{delays[-1]:.0f} min",
                            flush=True,
                        )
                await asyncio.sleep(interval)


def summary(delays: list[float]) -> str:
    if not delays:
        return "Ningún rayo nuevo: no se puede medir."
    ordered = sorted(delays)
    late = sum(delay > 60 for delay in ordered)
    return (
        f"{len(ordered)} rayos. Retraso: mínimo {ordered[0]:.0f} min, mediana "
        f"{statistics.median(ordered):.0f}, percentil 90 "
        f"{ordered[int(0.9 * (len(ordered) - 1))]:.0f}, máximo {ordered[-1]:.0f}. "
        f"A más de una hora: {late}."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--hours", type=float, default=6)
    parser.add_argument("--interval", type=float, default=60, help="segundos")
    parser.add_argument("--csv", type=Path, default=Path("retraso-rayos.csv"))
    parser.add_argument("--summary", action="store_true", help="solo resumir el CSV")
    args = parser.parse_args()
    if args.summary:
        with args.csv.open(encoding="utf-8") as saved:
            print(summary([float(r["retraso_min"]) for r in csv.DictReader(saved)]))
        sys.exit()
    found: list[float] = []
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main(args.hours, args.interval, args.csv, found))
    print(summary(found))
