# /// script
# requires-python = ">=3.12"
# dependencies = ["osmium==4.3.2", "shapely==2.2.0"]
# ///
"""Build the offline street catalog with the same district boundaries as the map.

Download a dated North Caucasus .osm.pbf extract from Geofabrik. For example:
curl -fLO https://download.geofabrik.de/russia/north-caucasus-fed-district-261129.osm.pbf
uv run scripts/build_grozny_streets.py north-caucasus-fed-district-261129.osm.pbf

The output includes the input digest and OSM replication timestamp. Each record
represents one named, connected street, clipped to one district. Identical names
in disconnected networks remain separate candidates for the address matcher.
"""

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import osmium
from shapely import STRtree
from shapely.geometry import LineString, MultiLineString, shape
from shapely.ops import linemerge

ROOT = Path(__file__).resolve().parents[1]
DISTRICTS = ROOT / "miniapp/src/geo/districts.json"
OUTPUT = ROOT / "app/data/grozny_streets.json"
STREET_TYPES = {
    "motorway", "trunk", "primary", "secondary", "tertiary", "unclassified",
    "residential", "living_street", "service", "pedestrian", "footway",
    "path", "steps", "cycleway", "road", "track",
}


def line_parts(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == "LineString":
        yield geometry
    elif geometry.geom_type in {"GeometryCollection", "MultiLineString"}:
        for part in geometry.geoms:
            yield from line_parts(part)


def street_components(ways):
    # OSM node IDs distinguish actual junctions from bridges crossing at
    # identical coordinates. A named road may be split into many OSM ways.
    by_node = defaultdict(list)
    for way_id, (nodes, _) in ways.items():
        for node in nodes:
            by_node[node].append(way_id)
    remaining = set(ways)
    for way_id in ways:
        if way_id not in remaining:
            continue
        pending = [way_id]
        remaining.remove(way_id)
        parts = defaultdict(list)
        while pending:
            nodes, clipped = ways[pending.pop()]
            for district, lines in clipped.items():
                parts[district].extend(lines)
            for node in nodes:
                for neighbor in by_node.pop(node, ()):
                    if neighbor in remaining:
                        remaining.remove(neighbor)
                        pending.append(neighbor)
        yield parts


def build_catalog(pbf):
    districts = json.loads(DISTRICTS.read_bytes())["features"]
    polygons = [shape(district["geometry"]) for district in districts]
    tree = STRtree(polygons)
    by_name = defaultdict(dict)
    reader = osmium.FileProcessor(str(pbf)).with_locations().with_filter(osmium.filter.KeyFilter("highway"))
    for way in reader:
        if not way.is_way() or way.tags["highway"] not in STREET_TYPES or way.tags.get("area") == "yes":
            continue
        name = way.tags.get("name:ru") or way.tags.get("name")
        if not name or len(way.nodes) < 2:
            continue
        line = LineString([(node.lon, node.lat) for node in way.nodes])
        clipped = {}
        for index in tree.query(line, predicate="intersects"):
            pieces = list(line_parts(line.intersection(polygons[index])))
            if pieces:
                clipped[districts[index]["id"]] = pieces
        if clipped:
            by_name[name][way.id] = ([node.ref for node in way.nodes], clipped)

    streets = []
    for name in sorted(by_name):
        for parts in street_components(by_name[name]):
            for district, pieces in sorted(parts.items()):
                merged = linemerge(MultiLineString(pieces))
                lines = []
                for part in line_parts(merged):
                    coords = [[round(lon, 7), round(lat, 7)] for lon, lat in part.coords]
                    if len({tuple(point) for point in coords}) >= 2:
                        lines.append(coords)
                if lines:
                    streets.append({"name": name, "districtId": district, "lines": lines})
    return reader.header.get("osmosis_replication_timestamp"), streets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pbf", type=Path)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    timestamp, streets = build_catalog(args.pbf)
    with args.pbf.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    metadata = {
        "source": "https://download.geofabrik.de/russia/north-caucasus-fed-district.html",
        "snapshot": timestamp,
        "inputSha256": digest,
        "attribution": "© OpenStreetMap contributors",
        "license": "https://www.openstreetmap.org/copyright",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as file:
        file.write(json.dumps(metadata, ensure_ascii=False, indent=2)[:-2] + ',\n  "streets": [\n')
        file.write(",\n".join("    " + json.dumps(s, ensure_ascii=False, separators=(",", ":")) for s in streets))
        file.write("\n  ]\n}\n")
    print(f"{timestamp}: {len(streets)} district street records")


if __name__ == "__main__":
    main()
