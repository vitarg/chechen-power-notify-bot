#!/usr/bin/env python3
"""Rebuild app/data/places.json from Mini App GeoJSON layers.

Usage:
    python scripts/build_places.py          # regenerate app/data/places.json
    python scripts/build_places.py --check  # exit 1 if app/data/places.json is out of date
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GEO_DIR = ROOT / "miniapp/src/geo"
DEFAULT_OUTPUT = ROOT / "app/data/places.json"
SETTLEMENT_FIELDS = ("name", "kind", "district", "registeredType", "aliases")


def _load_features(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    features = payload.get("features")
    if not isinstance(features, list):
        raise ValueError(f"{path} does not contain a GeoJSON features list")
    return features


def build_places_payload(geo_dir: Path = DEFAULT_GEO_DIR) -> dict[str, list[dict[str, Any]]]:
    """Build the canonical places reference dictionary from Mini App GeoJSON layers."""
    city_districts = [
        {"id": feature["properties"]["id"], "name": feature["properties"]["name"]}
        for feature in _load_features(geo_dir / "districts.json")
    ]
    municipal_districts = [
        {"id": feature["properties"]["id"], "name": feature["properties"]["name"]}
        for feature in _load_features(geo_dir / "municipal-districts.json")
    ]
    settlements: list[dict[str, Any]] = []
    for feature in _load_features(geo_dir / "settlements.json"):
        props = feature["properties"]
        entry: dict[str, Any] = {}
        for field in SETTLEMENT_FIELDS:
            value = props.get(field)
            if value:
                entry[field] = value
        settlements.append(entry)

    return {
        "cityDistricts": city_districts,
        "municipalDistricts": municipal_districts,
        "settlements": settlements,
    }


def render_places_json(payload: dict[str, list[dict[str, Any]]]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geo-dir", type=Path, default=DEFAULT_GEO_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check whether output is up to date without modifying it.",
    )
    args = parser.parse_args(argv)

    payload = build_places_payload(args.geo_dir)
    rendered = render_places_json(payload)

    if args.check:
        if not args.output.exists():
            print(f"OUT OF DATE: {args.output} does not exist", file=sys.stderr)
            return 1
        current = args.output.read_text(encoding="utf-8")
        if current != rendered:
            print(
                f"OUT OF DATE: {args.output} differs from {args.geo_dir}. "
                "Run `python scripts/build_places.py` to sync.",
                file=sys.stderr,
            )
            return 1
        print(
            f"OK: {args.output} matches {args.geo_dir} "
            f"({len(payload['cityDistricts'])} city districts, "
            f"{len(payload['municipalDistricts'])} municipal districts, "
            f"{len(payload['settlements'])} settlements)"
        )
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    print(
        f"Wrote {args.output}: "
        f"{len(payload['cityDistricts'])} city districts, "
        f"{len(payload['municipalDistricts'])} municipal districts, "
        f"{len(payload['settlements'])} settlements"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
