"""Genera `data/zonas_mar.json`: las zonas marítimas de avisos y los concellos que
toca cada una (docs/avisos.md, «Avisos de mar»).

MeteoGalicia no asigna los avisos de viento en el mar y olas a los concellos: solo
están en el RSS, por zona marítima. La tabla sirve para **sugerir** la zona de mar
al configurar un concello de costa; no decide qué avisos tiene nadie.

Fuente: el servicio de mapas del visor de avisos de MeteoGalicia,
https://ideg.xunta.gal/meteogalicia/rest/services/Meteogalicia_Prediccion/AvisosExternos/MapServer
La capa 0 (`AdversoVariable`) tiene la geometría de cada zona **solo mientras tiene
aviso**; la capa 4, la de los 313 concellos. Hay que guardar las dos respuestas un
día en que las cuatro zonas de mar tengan aviso (así se hizo el 2026-12-16):

    S=https://ideg.xunta.gal/meteogalicia/rest/services
    S=$S/Meteogalicia_Prediccion/AvisosExternos/MapServer
    G="outFields=*&returnGeometry=true&outSR=4326&f=json"
    curl -o mar.json "$S/0/query?where=idzona%20in%20(337,338,400,401)&$G"
    curl -o concellos.json "$S/4/query?where=1%3D1&$G"
    pip install shapely pyproj
    python3 scripts/generate_marine_zones.py mar.json concellos.json

Un concello toca una zona si está a menos de 200 m de ella (en EPSG:25829). Sale
lo mismo que la definición oficial de las zonas mar+costa («los municipios
costeros bañados por esa franja»), que MeteoGalicia solo publica como mapa.
En 2026-12-16 salieron 76 concellos, todos en el anexo de la Ley 6/2007 de
Galicia (87 municipios costeros; derogada, pero es la última lista oficial): si
cambia, comprobarlo a mano.
"""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys
from typing import Any

from pyproj import Transformer
from shapely import transform
from shapely.geometry import Polygon
from shapely.ops import unary_union

OUT = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "meteogal"
    / "data"
    / "zonas_mar.json"
)
ZONES = (337, 338, 400, 401)
NEAR_METERS = 200


def polygon(geometry: dict[str, Any]) -> Any:
    project = Transformer.from_crs(4326, 25829, always_xy=True).transform

    def to_meters(coords: Any) -> Any:
        x, y = project(coords[:, 0], coords[:, 1])
        coords[:, 0], coords[:, 1] = x, y
        return coords

    rings = [Polygon(ring).buffer(0) for ring in geometry["rings"] if len(ring) > 3]
    return transform(unary_union(rings), to_meters)


def main(sea_path: str, concellos_path: str) -> None:
    sea = json.loads(Path(sea_path).read_text(encoding="utf-8"))
    concellos = json.loads(Path(concellos_path).read_text(encoding="utf-8"))

    parts: dict[int, list[Any]] = {}
    for feature in sea["features"]:
        zone = int(feature["attributes"]["idzona"])
        parts.setdefault(zone, []).append(polygon(feature["geometry"]))
    if sorted(parts) != list(ZONES):
        sys.exit(f"Faltan zonas de mar: {sorted(set(ZONES) - set(parts))}")
    zones = {zone: unary_union(shapes) for zone, shapes in parts.items()}

    result: dict[str, list[int]] = {}
    for feature in concellos["features"]:
        code = int(feature["attributes"]["cdconc"])
        shape = polygon(feature["geometry"])
        near = [z for z in ZONES if zones[z].distance(shape) < NEAR_METERS]
        if near:
            result[str(code)] = near
    if len(concellos["features"]) != 313:
        sys.exit(f"Se esperaban 313 concellos, hay {len(concellos['features'])}")

    lines = ",\n".join(
        f'  "{code}": {json.dumps(near)}' for code, near in sorted(result.items())
    )
    OUT.write_text(
        "{\n"
        f'"source": "MeteoGalicia, AvisosExternos/MapServer (capas 0 y 4)",\n'
        f'"date": "{date.today().isoformat()}",\n'
        f'"concellos": {{\n{lines}\n}}\n'
        "}\n",
        encoding="utf-8",
    )
    print(f"{len(result)} concellos con mar -> {OUT}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
