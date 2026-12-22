"""Language-agnostic API contract: the HTTP OGC API surface.

Drives the mounted OGC API over HTTP (Starlette TestClient) and asserts the
observable behaviour — endpoints, per-collection capability (CRUD vs 405), bbox,
links, PATCH partial update, declared processes. No geocomponents internals are
touched beyond building the app the way ``serve`` does, so any server exposing
the same HTTP contract passes.

Generic checks are derived from the fixture descriptions; a couple of fixed
golden assertions pin the simple fixture.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from http import HTTPStatus
from urllib.parse import quote

import psycopg
import pytest
from conftest import _schema_conn
from fixtures.collection_cases import (
    COLLECTION_CASES,
    DATASETS,
    PLAIN,
    SIMPLE_CASES,
    SIMPLE_DATASET,
    TOPOLOGY_CASES,
    CollectionCase,
)
from fixtures.description_cache import resolved_dataset
from fixtures.features import GEOM, sample_feature
from fixtures.schema_examples import (
    expected_geojson_schema,
    expected_logical_schema,
    schema_example_description,
)
from jsonschema import Draft202012Validator
from starlette.testclient import TestClient

from geocomponents.api.pygeoapi_provider import PygeoapiProvider
from geocomponents.descriptions.loader import resolve_dataset
from geocomponents.descriptions.models import DatasetDef
from geocomponents.gateway.mounter import build_gateway
from geocomponents.schema.build import build_schema_plan

BASE_URL = "http://localhost:8000"
PLAIN_PATH = f"/datasets/{SIMPLE_DATASET}/ogc_api/collections/{quote(PLAIN)}"


@pytest.fixture
def client(db, datasets):
    gw = build_gateway(datasets, PygeoapiProvider(dsn=db), base_url=BASE_URL)
    return TestClient(gw)


def _api(dataset_name: str) -> str:
    return f"/datasets/{dataset_name}/ogc_api"


# ===========================================================================
# Generic (derived from the descriptions)
# ===========================================================================
@pytest.mark.parametrize(
    "dataset",
    DATASETS,
    ids=[dataset.name.replace("_", "-") for dataset in DATASETS],
)
def test_gateway_cors_applies_to_mounted_dataset_routes(client, dataset):
    response = client.get(
        f"{_api(dataset.name)}/?f=json",
        headers={"origin": "https://example.no"},
    )

    assert response.status_code == HTTPStatus.OK
    assert response.headers["access-control-allow-origin"] == "*"


@pytest.mark.parametrize(
    "dataset",
    DATASETS,
    ids=[dataset.name.replace("_", "-") for dataset in DATASETS],
)
def test_landing_and_collections_listed_for_every_dataset(client, dataset):
    api = _api(dataset.name)
    assert client.get(f"{api}/?f=json").status_code == HTTPStatus.OK
    listed = client.get(f"{api}/collections?f=json").json()["collections"]
    assert {c["id"] for c in listed} == {c.name for c in dataset.collections}


@pytest.mark.parametrize(
    "dataset",
    DATASETS,
    ids=[dataset.name.replace("_", "-") for dataset in DATASETS],
)
def test_html_landing_is_isolated_per_dataset(db, dataset):
    # Regression: pygeoapi memoizes the translated config in a process-global
    # cache keyed only by locale, which leaked the first dataset's HTML chrome
    # (links/title/static) into every dataset's page. (Vacuous with a single dataset.)
    client = TestClient(
        build_gateway(DATASETS, PygeoapiProvider(dsn=db), base_url=BASE_URL)
    )
    html = client.get(f"{_api(dataset.name)}/?f=html").text
    assert f"/datasets/{dataset.name}/ogc_api" in html
    for other in DATASETS:
        if other.name != dataset.name:
            assert f"/datasets/{other.name}/ogc_api" not in html


@pytest.mark.parametrize(
    "case", COLLECTION_CASES, ids=[case.id for case in COLLECTION_CASES]
)
def test_items_return_featurecollection_with_links(client, case: CollectionCase):
    r = client.get(
        f"{_api(case.dataset)}/collections/{case.collection.name}/items?f=json"
    )
    assert r.status_code == HTTPStatus.OK
    fc = r.json()
    assert fc["type"] == "FeatureCollection"
    assert isinstance(fc["links"], list) and fc["links"]  # pygeoapi envelope


@pytest.mark.parametrize("case", SIMPLE_CASES, ids=[case.id for case in SIMPLE_CASES])
def test_simple_collection_capability_matches_feature_model(
    client, case: CollectionCase
):
    items = f"{_api(case.dataset)}/collections/{case.collection.name}/items"
    opts = client.options(items).headers.get("Allow", "")
    assert "POST" in opts


@pytest.mark.parametrize(
    "case", TOPOLOGY_CASES, ids=[case.id for case in TOPOLOGY_CASES]
)
def test_topology_collection_capability_matches_feature_model(
    client, case: CollectionCase
):
    """Simple collections are writable; topology collections reject writes (405)."""
    empty = json.dumps(
        {"type": "Feature", "geometry": GEOM["LineString"], "properties": {}}
    )
    items = f"{_api(case.dataset)}/collections/{case.collection.name}/items"
    opts = client.options(items).headers.get("Allow", "")
    assert "POST" not in opts
    # Every write verb is rejected with 405.
    assert (
        client.post(
            items,
            content=empty,
            headers={"content-type": "application/geo+json"},
        ).status_code
        == HTTPStatus.METHOD_NOT_ALLOWED
    )
    assert (
        client.put(
            f"{items}/x",
            content=empty,
            headers={"content-type": "application/geo+json"},
        ).status_code
        == HTTPStatus.METHOD_NOT_ALLOWED
    )
    assert (
        client.patch(
            f"{items}/x",
            content=empty,
            headers={"content-type": "application/geo+json"},
        ).status_code
        == HTTPStatus.METHOD_NOT_ALLOWED
    )
    assert client.delete(f"{items}/x").status_code == HTTPStatus.METHOD_NOT_ALLOWED
    # ...but reads still work.
    assert client.get(f"{items}?f=json").status_code == HTTPStatus.OK


@pytest.mark.parametrize(
    "case", TOPOLOGY_CASES, ids=[case.id for case in TOPOLOGY_CASES]
)
def test_405_on_non_editable_collection_advertises_all_allowed_methods(
    client, case: CollectionCase
):
    """RFC 9110 §15.5.6: a 405 must list every method the resource
    supports in Allow. Both /items and /items/{id} support GET, HEAD, OPTIONS
    regardless of editability."""
    empty = json.dumps(
        {"type": "Feature", "geometry": GEOM["LineString"], "properties": {}}
    )
    items = f"{_api(case.dataset)}/collections/{case.collection.name}/items"
    expected = {"GET", "HEAD", "OPTIONS"}
    # /items rejects POST for non-editable
    r = client.post(
        items,
        content=empty,
        headers={"content-type": "application/geo+json"},
    )
    assert r.status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert {v.strip() for v in r.headers.get("Allow", "").split(",")} == expected
    # /items/{id} rejects PUT for non-editable
    r = client.put(
        f"{items}/x",
        content=empty,
        headers={"content-type": "application/geo+json"},
    )
    assert r.status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert {v.strip() for v in r.headers.get("Allow", "").split(",")} == expected


@pytest.mark.parametrize(
    "dataset",
    DATASETS,
    ids=[dataset.name.replace("_", "-") for dataset in DATASETS],
)
def test_declared_processes_are_exactly_what_the_dataset_lists(client, dataset):
    listed = client.get(f"{_api(dataset.name)}/processes?f=json").json()["processes"]
    assert {p["id"] for p in listed} == set(dataset.processes)


# ===========================================================================
# OpenAPI / interface honesty (no DB): the advertised surface matches reality
# ===========================================================================
@pytest.mark.parametrize(
    "dataset",
    DATASETS,
    ids=[dataset.name.replace("_", "-") for dataset in DATASETS],
)
def test_openapi_omits_unimplemented_job_management(client, dataset):
    # Processes run synchronously with no job store; the async /jobs paths that
    # pygeoapi would advertise are pruned so nothing dangles.
    oas = client.get(f"{_api(dataset.name)}/openapi?f=json").json()
    assert not any(p.startswith("/jobs") for p in oas["paths"])


def test_openapi_post_items_documents_only_a_geojson_create(client):
    # The create example must describe a GeoJSON Feature with the collection's
    # exact geometry — not an empty schema, and not the CQL2 query-by-POST body
    # (application/json + a 200 FeatureCollection) that pygeoapi bundles in.
    oas = client.get(f"{_api(SIMPLE_DATASET)}/openapi?f=json").json()
    post = oas["paths"][f"/collections/{PLAIN}/items"]["post"]
    assert list(post["requestBody"]["content"]) == ["application/geo+json"]
    assert "200" not in post["responses"] and "201" in post["responses"]
    schema = post["requestBody"]["content"]["application/geo+json"]["schema"]
    assert schema["properties"]["type"]["enum"] == ["Feature"]
    assert schema["properties"]["geometry"]["properties"]["type"]["enum"] == [
        "LineString"
    ]
    # Swagger builds the request example; the geometry example supplies
    # coordinates it cannot generate.
    example = schema["properties"]["geometry"]["example"]
    assert example["type"] == "LineString"
    assert example["coordinates"]  # non-empty


@pytest.mark.parametrize(
    "dataset",
    DATASETS,
    ids=[dataset.name.replace("_", "-") for dataset in DATASETS],
)
def test_openapi_documents_both_schema_endpoints(client, dataset):
    paths = client.get(f"{_api(dataset.name)}/openapi?f=json").json()["paths"]
    for coll in dataset.collections:
        for suffix in ("schema", "schema-geojson"):
            content = paths[f"/collections/{coll.name}/{suffix}"]["get"]["responses"][
                "200"
            ]["content"]
            assert list(content) == ["application/schema+json"]


@pytest.mark.parametrize(
    "case", COLLECTION_CASES, ids=[case.id for case in COLLECTION_CASES]
)
def test_collection_schema_endpoint_describes_the_applied_collection(
    client, db, case: CollectionCase
):
    r = client.get(f"{_api(case.dataset)}/collections/{case.collection.name}/schema")
    assert r.status_code == HTTPStatus.OK
    schema = r.json()
    assert r.headers["content-type"] == "application/schema+json"
    with psycopg.connect(db) as conn:
        expected = conn.execute(
            "select ogc.schema(%s, %s)", (case.dataset, case.collection.name)
        ).fetchone()[0]
    expected["$id"] = (
        f"{BASE_URL}{_api(case.dataset)}/collections/"
        f"{quote(case.collection.name, safe='')}/schema"
    )
    assert schema == expected
    feature = client.get(
        f"{_api(case.dataset)}/collections/{case.collection.name}/schema-geojson"
    ).json()
    assert feature["properties"]["type"]["enum"] == ["Feature"]
    assert feature["properties"]["geometry"]["properties"]["type"]["enum"] == [
        case.collection.geometry(case.collection.primary_geometry).geometry_type
    ]


@pytest.mark.parametrize(
    "case", COLLECTION_CASES, ids=[case.id for case in COLLECTION_CASES]
)
def test_collections_link_to_logical_schema_without_unsupported_formats(
    client, case: CollectionCase
):
    # queryables belongs with real filtering (deferred to the DB dispatch); the
    # schema link, now routed, stays.
    links = client.get(
        f"{_api(case.dataset)}/collections/{case.collection.name}?f=json"
    ).json()["links"]
    rels = [ln["rel"] for ln in links]
    assert not any(r.rstrip("/").endswith("queryables") for r in rels)
    assert any(r.rstrip("/").endswith("schema") for r in rels)
    assert "describedby" not in rels
    assert not any(
        ln["type"] == "text/html" and ln["rel"].rstrip("/").endswith("schema")
        for ln in links
    )
    assert "items" in rels


@pytest.mark.parametrize("case", SIMPLE_CASES, ids=[case.id for case in SIMPLE_CASES])
def test_feature_response_validates_against_its_geojson_schema(
    client, case: CollectionCase
):
    # Only required properties are sent, so optional ones are unset in the reply.
    collection_path = f"{_api(case.dataset)}/collections/{case.collection.name}"
    created = client.post(
        f"{collection_path}/items",
        content=json.dumps(sample_feature(case.collection)),
        headers={"content-type": "application/geo+json"},
    )
    assert created.status_code == HTTPStatus.CREATED, created.text
    try:
        feature = client.get(f"{created.headers['Location']}?f=json").json()
        schema = client.get(f"{collection_path}/schema-geojson").json()
        Draft202012Validator(schema).validate(feature)
    finally:
        client.delete(created.headers["Location"])


def test_geojson_feature_response_links_to_its_schema(client):
    collection_path = PLAIN_PATH
    feature = {
        "type": "Feature",
        "geometry": GEOM["LineString"],
        "properties": {"feltØ": "schema-link"},
    }
    created = client.post(
        f"{collection_path}/items",
        content=json.dumps(feature),
        headers={"content-type": "application/geo+json"},
    )
    assert created.status_code == HTTPStatus.CREATED
    item_url = created.headers["Location"]
    try:
        response = client.get(f"{item_url}?f=json")
        assert response.status_code == HTTPStatus.OK
        assert response.json()["type"] == "Feature"
        assert response.json()["properties"]["feltØ"] == "schema-link"
        assert response.headers["Link"] == (
            f"<{BASE_URL}{collection_path}/schema-geojson>; "
            'rel="describedby"; type="application/schema+json"'
        )
        assert "Link" not in client.get(f"{item_url}?f=html").headers
        assert "Link" not in client.get(f"{collection_path}/items?f=json").headers
        assert (
            "Link"
            not in client.get(f"{collection_path}/items/{uuid.uuid4()}?f=json").headers
        )
    finally:
        client.delete(item_url)


def test_applied_schema_drives_both_endpoints_and_openapi_after_yaml_changes(
    db, simple_description
):
    simple_description = schema_example_description(simple_description)
    applied = resolve_dataset(DatasetDef.model_validate(simple_description))
    with _schema_conn(db, build_schema_plan(applied)):
        simple_description["collections"][0]["fields"][0]["max_length"] = 20
        simple_description["collections"][0]["geometries"][0]["type"] = "Point"
        simple_description["collections"][0]["fields"].append(
            {"name": "unapplied", "type": "integer", "required": True}
        )
        simple_description["codelists"][0]["values"] = [{"code": "unapplied"}]
        changed = resolve_dataset(DatasetDef.model_validate(simple_description))
        app = build_gateway([changed], PygeoapiProvider(dsn=db), base_url=BASE_URL)

    client = TestClient(app)
    path = f"{_api(applied.name)}/collections/with_id"
    logical = client.get(f"{path}/schema")
    assert logical.status_code == HTTPStatus.OK
    assert logical.headers["content-type"] == "application/schema+json"
    assert logical.json() == {
        **expected_logical_schema(),
        "$id": f"{BASE_URL}{path}/schema",
    }

    geojson = client.get(f"{path}/schema-geojson")
    assert geojson.status_code == HTTPStatus.OK
    assert geojson.headers["content-type"] == "application/schema+json"
    assert geojson.json() == expected_geojson_schema()
    oas = client.get(f"{_api(applied.name)}/openapi?f=json").json()
    post = oas["paths"]["/collections/with_id/items"]["post"]
    assert post["requestBody"]["content"]["application/geo+json"]["schema"] == (
        expected_geojson_schema()
    )

    links = client.get(f"{path}?f=json").json()["links"]
    assert not any(link["rel"] == "describedby" for link in links)
    assert not any(
        link["type"] == "text/html" and link["rel"].rstrip("/").endswith("schema")
        for link in links
    )


def test_missing_applied_collection_prevents_startup(db, simple_description):
    simple_description["name"] = "missing_schema"
    dataset = resolve_dataset(DatasetDef.model_validate(simple_description))
    with pytest.raises(RuntimeError, match=r"missing_schema\.with_id"):
        build_gateway([dataset], PygeoapiProvider(dsn=db), base_url=BASE_URL)


def test_cql_filter_is_refused_until_the_db_supports_it(client):
    # Better an honest 400 than silently returning unfiltered results.
    r = client.get(f"{PLAIN_PATH}/items?filter=feltØ='x'")
    assert r.status_code == HTTPStatus.BAD_REQUEST


# ===========================================================================
# Fixed golden (the simple fixture)
# ===========================================================================
def test_golden_crud_and_patch_roundtrip(client):
    feat = {
        "type": "Feature",
        "geometry": GEOM["LineString"],
        "properties": {"feltØ": "A", "egenskaper": {"verdiÅ": 1}},
    }

    r = client.post(
        f"{PLAIN_PATH}/items",
        content=json.dumps(feat),
        headers={"content-type": "application/geo+json"},
    )
    assert r.status_code == HTTPStatus.CREATED
    # The collection name is percent-encoded so the header stays ASCII.
    assert r.headers["Location"].startswith(f"{BASE_URL}{PLAIN_PATH}/items/")
    fid = r.headers["Location"].rstrip("/").split("/")[-1]

    # PATCH changes only 'feltØ'; 'egenskaper' is untouched.
    r = client.patch(
        f"{PLAIN_PATH}/items/{fid}",
        content=json.dumps({"properties": {"feltØ": "B"}}),
        headers={"content-type": "application/geo+json"},
    )
    assert r.status_code == HTTPStatus.NO_CONTENT
    props = client.get(f"{PLAIN_PATH}/items/{fid}?f=json").json()["properties"]
    assert props == {"feltØ": "B", "egenskaper": {"verdiÅ": 1}}

    assert client.delete(f"{PLAIN_PATH}/items/{fid}").status_code == HTTPStatus.OK
    assert (
        client.get(f"{PLAIN_PATH}/items/{fid}?f=json").status_code
        == HTTPStatus.NOT_FOUND
    )


def test_golden_bbox_filter(client):
    feat = {
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": [[40, 10], [41, 11]]},
        "properties": {"feltØ": "far"},
    }
    r = client.post(
        f"{PLAIN_PATH}/items",
        content=json.dumps(feat),
        headers={"content-type": "application/geo+json"},
    )
    fid = r.headers["Location"].rstrip("/").split("/")[-1]
    try:
        inside = client.get(f"{PLAIN_PATH}/items?bbox=39,9,42,12&f=json").json()
        assert any(f["id"] == fid for f in inside["features"])
        outside = client.get(f"{PLAIN_PATH}/items?bbox=0,0,1,1&f=json").json()
        assert all(f["id"] != fid for f in outside["features"])
    finally:
        client.delete(f"{PLAIN_PATH}/items/{fid}")


def test_golden_conformance_includes_part4_even_for_a_topology_dataset(client):
    # Per OGC a dataset may declare Part 4 although its topology collections
    # are non-editable (they return 405).
    classes = client.get(f"{_api('topology')}/conformance?f=json").json()["conformsTo"]
    assert any("ogcapi-features-4" in u for u in classes)


def test_golden_process_execution_echoes(db):
    dataset = replace(resolved_dataset(SIMPLE_DATASET), processes=("hello",))
    client = TestClient(
        build_gateway([dataset], PygeoapiProvider(dsn=db), base_url=BASE_URL)
    )
    r = client.post(
        f"{_api(SIMPLE_DATASET)}/processes/hello/execution",
        content=json.dumps({"inputs": {"name": "world"}}),
        headers={"content-type": "application/json"},
    )
    assert r.status_code == HTTPStatus.OK
    assert "Dataset echoes: world" in r.text


# ===========================================================================
# POST /items media-type discipline (Comment 6)
# ===========================================================================
def test_post_items_rejects_application_json_with_415(client):
    """application/json on POST /items is the Part 3/5 query-by-POST body
    (CQL2). Query-by-POST isn't implemented; reject rather than misroute the
    body into create."""
    r = client.post(
        f"{PLAIN_PATH}/items",
        content=json.dumps({"filter": "true"}),
        headers={"content-type": "application/json"},
    )
    assert r.status_code == HTTPStatus.UNSUPPORTED_MEDIA_TYPE
    assert r.headers.get("Accept-Post") == "application/geo+json"


def test_post_items_rejects_unknown_content_type_with_415(client):
    r = client.post(
        f"{PLAIN_PATH}/items",
        content="plain text",
        headers={"content-type": "text/plain"},
    )
    assert r.status_code == HTTPStatus.UNSUPPORTED_MEDIA_TYPE


def test_post_items_accepts_geojson_with_charset_parameter(client):
    """Guards against regressing the prefix-match to strict equality: real
    clients send ``application/geo+json; charset=utf-8``."""
    body = json.dumps(
        {
            "type": "Feature",
            "geometry": GEOM["LineString"],
            "properties": {"feltØ": "charset-test"},
        }
    )
    r = client.post(
        f"{PLAIN_PATH}/items",
        content=body,
        headers={"content-type": "application/geo+json; charset=utf-8"},
    )
    assert r.status_code == HTTPStatus.CREATED
    client.delete(r.headers["Location"])


def test_post_items_rejects_missing_content_type_with_415(client):
    r = client.post(
        f"{PLAIN_PATH}/items",
        content=b"",
    )
    assert r.status_code == HTTPStatus.UNSUPPORTED_MEDIA_TYPE
