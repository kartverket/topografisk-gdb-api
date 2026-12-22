"""A collection with several geometries, end to end.

The simple fixture's ``multi_geometry`` collection has a primary surface, a
required line and an optional point. GeoJSON carries the primary in
``geometry`` and the others in ``properties``. Reprojection of every geometry is
tested in ``test_crs.py``.
"""

from __future__ import annotations

import json
from http import HTTPStatus

import pytest
from fixtures.collection_cases import SIMPLE_DATASET
from pytest import approx
from starlette.testclient import TestClient

from geocomponents.api.pygeoapi_provider import PygeoapiProvider
from geocomponents.gateway.mounter import build_gateway

COLLECTION = f"/datasets/{SIMPLE_DATASET}/ogc_api/collections/multi_geometry"
ITEMS = f"{COLLECTION}/items"

AREA = {
    "type": "MultiPolygon",
    "coordinates": [[[[10.0, 60.0], [10.002, 60.0], [10.002, 60.001], [10.0, 60.0]]]],
}
LINE = {"type": "MultiLineString", "coordinates": [[[10.0, 60.0], [10.002, 60.0]]]}
POSITION = {"type": "Point", "coordinates": [10.001, 60.0005]}
MOVED_POSITION = {"type": "Point", "coordinates": [10.0015, 60.0005]}


def _in_crs84(geometry: dict) -> dict:
    def close(value):
        if isinstance(value[0], (int, float)):
            return approx(value, abs=1e-8)
        return [close(part) for part in value]

    return {"type": geometry["type"], "coordinates": close(geometry["coordinates"])}


@pytest.fixture(scope="module")
def client(db, datasets):
    return TestClient(
        build_gateway(
            datasets, PygeoapiProvider(dsn=db), base_url="http://localhost:8000"
        )
    )


def _write(client, method, url, feature):
    return client.request(
        method,
        url,
        content=json.dumps(feature),
        headers={"content-type": "application/geo+json"},
    )


def _feature(**geometries) -> dict:
    return {
        "type": "Feature",
        "geometry": geometries.pop("area", AREA),
        "properties": geometries,
    }


def _create(client, feature) -> str:
    response = _write(client, "POST", ITEMS, feature)
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.headers["Location"].rsplit("/", 1)[-1]


def _get(client, fid) -> dict:
    return client.get(f"{ITEMS}/{fid}?f=json").json()


def _geojson_geometry(geometry_type: str, coordinates: list) -> dict:
    return {
        "type": "object",
        "required": ["type", "coordinates"],
        "properties": {
            "type": {"type": "string", "enum": [geometry_type]},
            "coordinates": {"type": "array"},
        },
        "example": {"type": geometry_type, "coordinates": coordinates},
        "description": f"{geometry_type} geometry",
    }


def test_logical_schema_lists_every_geometry_and_marks_the_primary(client):
    assert client.get(f"{COLLECTION}/schema").json() == {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"http://localhost:8000{COLLECTION}/schema",
        "type": "object",
        "properties": {
            "id": {"type": "string", "format": "uuid", "x-ogc-role": "id"},
            "area": {
                "format": "geometry-multipolygon",
                "x-ogc-role": "primary-geometry",
            },
            "line": {"format": "geometry-multilinestring"},
            "position": {"format": "geometry-point"},
        },
        "required": ["area", "line"],
    }


def test_geojson_schema_puts_secondary_geometries_in_properties(client):
    assert client.get(f"{COLLECTION}/schema-geojson").json() == {
        "type": "object",
        "required": ["type", "properties", "geometry"],
        "properties": {
            "type": {"type": "string", "enum": ["Feature"]},
            "id": {"type": "string", "format": "uuid"},
            "geometry": _geojson_geometry(
                "MultiPolygon",
                [[[[10.0, 60.0], [10.5, 60.0], [10.5, 60.5], [10.0, 60.0]]]],
            ),
            "properties": {
                "type": "object",
                "properties": {
                    "line": _geojson_geometry(
                        "MultiLineString", [[[10.0, 60.0], [10.5, 60.5]]]
                    ),
                    "position": _geojson_geometry("Point", [10.0, 60.0]),
                },
                "required": ["line"],
            },
        },
    }


def test_create_stores_every_geometry(client):
    fid = _create(client, _feature(line=LINE, position=POSITION))

    item = _get(client, fid)

    assert (
        item["geometry"],
        item["properties"]["line"],
        item["properties"]["position"],
    ) == (_in_crs84(AREA), _in_crs84(LINE), _in_crs84(POSITION))


def test_optional_geometry_may_be_left_out(client):
    fid = _create(client, _feature(line=LINE))

    assert "position" not in _get(client, fid)["properties"]


def test_required_secondary_geometry_is_enforced(client):
    response = _write(client, "POST", ITEMS, _feature(position=POSITION))

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["description"] == "missing geometry line"


def test_patch_changes_only_the_geometries_it_names(client):
    fid = _create(client, _feature(line=LINE, position=POSITION))

    response = _write(
        client,
        "PATCH",
        f"{ITEMS}/{fid}",
        {"properties": {"position": MOVED_POSITION}},
    )

    assert response.status_code == HTTPStatus.NO_CONTENT
    item = _get(client, fid)
    assert (
        item["geometry"],
        item["properties"]["line"],
        item["properties"]["position"],
    ) == (_in_crs84(AREA), _in_crs84(LINE), _in_crs84(MOVED_POSITION))


def test_put_replaces_every_geometry(client):
    fid = _create(client, _feature(line=LINE, position=POSITION))

    response = _write(client, "PUT", f"{ITEMS}/{fid}", _feature(line=LINE))

    assert response.status_code == HTTPStatus.NO_CONTENT
    assert "position" not in _get(client, fid)["properties"]


def test_non_simple_secondary_geometry_is_rejected(client):
    crossing = {
        "type": "MultiLineString",
        "coordinates": [
            [[10.0, 60.0], [10.002, 60.001], [10.0, 60.001], [10.002, 60.0]]
        ],
    }
    response = _write(client, "POST", ITEMS, _feature(line=crossing))

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["description"] == "non-simple geometry line"
