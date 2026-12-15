"""pygeoapi implementation of ``DatasetApiProvider``.

For one dataset it builds:
  * a pygeoapi config whose resources are the dataset's collections, each wired
    to :class:`DbFunctionProvider` (so data access goes through ``ogc.feature_*``),
  * a per-dataset ``API`` object (constructed directly, *not* from pygeoapi's
    env-global app), and
  * a thin Starlette sub-app whose routes only delegate to pygeoapi's OGC
    functions (``core_api.*`` / ``itemtypes_api.*`` / ``processes_api.*``).

All OGC behavior (GeoJSON, hypermedia links, paging envelope, conformance,
process execution) is pygeoapi's; we add only the per-dataset routing glue,
because pygeoapi's shipped Starlette app is a single env-driven global with no
``create_app(config)`` factory.

The provider is told the ``public_url`` it will be reachable at (for pygeoapi's
``server.url`` so links are correct) but knows nothing about the gateway's
mount-path convention. This is the *only* pygeoapi-aware code besides the
provider; the gateway never imports pygeoapi.
"""

from __future__ import annotations

import json
from http import HTTPStatus
from urllib.parse import quote

import psycopg
import pygeoapi.api as core_api
import pygeoapi.api.itemtypes as itemtypes_api
import pygeoapi.api.processes as processes_api
import pygeoapi.l10n as _l10n
from pygeoapi.api import API, APIRequest, apply_gzip
from pygeoapi.openapi import get_oas
from pygeoapi.plugin import load_plugin
from pygeoapi.provider.base import ProviderItemNotFoundError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp

from geocomponents.api.geojson_schema import geojson_feature_schema, primary_geometry
from geocomponents.config import database_dsn
from geocomponents.descriptions.models import (
    ResolvedCollection,
    ResolvedDataset,
)
from geocomponents.processes.registry import PROCESS_REGISTRY

PROVIDER_PATH = "geocomponents.api.db_function_provider.DbFunctionProvider"
CRS84 = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
WGS84_SRID = 4326


def _storage_crs_uri(srid: int) -> str | None:
    if srid == WGS84_SRID:
        return None
    return f"http://www.opengis.net/def/crs/EPSG/0/{srid}"


# pygeoapi's HTML rendering memoizes the *translated config* in the module-global
# ``l10n._cfg_cache`` keyed only by locale (see ``l10n.translate_struct``). That
# assumes a single global config per process — but we run one ``API`` per dataset
# in one process, so the first dataset's config would be cached and reused for
# every dataset's HTML chrome (links/title/static). Replace the cache with a
# no-op mapping so each render translates its own per-instance config. JSON never
# uses this path; the cost is only re-translating a small config on HTML renders.
class _NoConfigCache(dict):
    def get(self, key, default=None):
        return None

    def __setitem__(self, key, value):  # never retain
        pass


_l10n._cfg_cache = _NoConfigCache()


def _collection_url(public_url: str, collection: str) -> str:
    return f"{public_url}/collections/{quote(collection, safe='')}"


def _collection_resource(
    dataset: ResolvedDataset, coll: ResolvedCollection, dsn: str, schema: dict
) -> dict:
    storage_crs = _storage_crs_uri(dataset.srid)
    geojson_schema = geojson_feature_schema(schema)
    return {
        "type": "collection",
        "title": coll.title,
        "description": coll.description or coll.title,
        "keywords": [],
        "extents": {
            "spatial": {"bbox": [-180, -90, 180, 90], "crs": CRS84},
        },
        # Served at /schema and /schema-geojson.
        "logical_schema": schema,
        "geojson_schema": geojson_schema,
        "providers": [
            {
                "type": "feature",
                "name": PROVIDER_PATH,
                "data": dsn,
                "id_field": coll.id_field,
                "geom_field": primary_geometry(schema)[0],
                # Writes only for simple-feature collections (topology = reads only).
                "editable": coll.supports_crud,
                # OGC identifiers carried to the provider (no physical names):
                "dataset": dataset.name,
                "collection": coll.name,
                "upsert_field": coll.upsert_field,
                "geojson_schema": geojson_schema,
                **(
                    {
                        "storage_crs": storage_crs,
                        "crs": [CRS84, storage_crs],
                        "always_xy": True,
                    }
                    if storage_crs
                    else {}
                ),
            }
        ],
    }


def _process_resource(
    dataset: ResolvedDataset, process_id: str, dsn: str, schemas: dict[str, dict]
) -> dict:
    resource = {
        "type": "process",
        "processor": {
            "name": PROCESS_REGISTRY[process_id],
            "dataset": dataset.name,
            "dataset_title": dataset.title,
        },
    }
    if process_id == "upsert-batch":
        provider_defs = {
            coll.name: _collection_resource(dataset, coll, dsn, schemas[coll.name])[
                "providers"
            ][0]
            for coll in dataset.collections
            if coll.supports_upsert
        }
        resource["processor"]["provider_defs"] = provider_defs
    return resource


def build_config(
    dataset: ResolvedDataset, public_url: str, dsn: str, schemas: dict[str, dict]
) -> dict:
    """Build the pygeoapi config from a dataset and its applied logical schemas."""
    resources: dict[str, dict] = {
        coll.name: _collection_resource(dataset, coll, dsn, schemas[coll.name])
        for coll in dataset.collections
    }
    # OGC API - Processes: only the processes this dataset declares.
    for process_id in dataset.processes:
        resources[process_id] = _process_resource(dataset, process_id, dsn, schemas)

    return {
        "server": {
            # S104: intentional — pygeoapi listens inside the container; the
            # host firewall/reverse proxy controls external exposure.
            "bind": {"host": "0.0.0.0", "port": 8000},  # noqa: S104
            "url": public_url,
            "mimetype": "application/json",
            "encoding": "utf-8",
            "language": "en-US",
            "languages": ["en-US"],
            "gzip": False,
            "cors": True,
            "pretty_print": True,
            "limits": {"default_items": 10, "max_items": 10000},
            "map": {
                "url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                "attribution": "OpenStreetMap",
            },
        },
        "logging": {"level": "ERROR"},
        "metadata": {
            "identification": {
                "title": dataset.title,
                "description": dataset.description or dataset.title,
                "keywords": [],
                "keywords_type": "theme",
                "terms_of_service": "https://creativecommons.org/licenses/by/4.0/",
                "url": public_url,
            },
            "license": {
                "name": "CC-BY 4.0",
                "url": "https://creativecommons.org/licenses/by/4.0/",
            },
            "provider": {"name": "geocomponents", "url": public_url},
            "contact": {
                "name": "geocomponents",
                "position": "",
                "address": "",
                "city": "",
                "stateorprovince": "",
                "postalcode": "",
                "country": "",
                "phone": "",
                "fax": "",
                "email": "noreply@example.com",
                "url": public_url,
                "hours": "",
                "instructions": "",
                "role": "pointOfContact",
            },
        },
        "resources": resources,
    }


def _load_schemas(
    dataset: ResolvedDataset, dsn: str, public_url: str
) -> dict[str, dict]:
    """Load each collection's applied logical schema, with ``$id`` as its URL."""
    schemas = {}
    with psycopg.connect(dsn) as conn:
        for collection in dataset.collections:
            try:
                row = conn.execute(
                    "select ogc.schema(%s, %s)", (dataset.name, collection.name)
                ).fetchone()
            except psycopg.Error as err:
                raise RuntimeError(
                    f"could not load applied schema for {dataset.name}.{collection.name}"
                ) from err
            schemas[collection.name] = {
                **row[0],
                "$id": f"{_collection_url(public_url, collection.name)}/schema",
            }
    return schemas


# --------------------------------------------------------------------------
# Per-dataset Starlette app: routes delegate to pygeoapi's OGC functions.
# --------------------------------------------------------------------------
async def _execute(api_: API, fn, request: Request, *args, skip_valid_check=False):
    api_request = await APIRequest.from_starlette(request, api_.locales)
    if not skip_valid_check and not api_request.is_valid():
        headers, status, content = api_.get_format_exception(api_request)
    else:
        headers, status, content = fn(api_, api_request, *args)
        content = apply_gzip(headers, content)
    return Response(content, status_code=status, headers=headers)


def _not_editable() -> Response:
    """Uniform 405 for writes on non-editable (topology) collections.

    405 is the OGC-sanctioned response when a resource only supports GET
    (Features Part 4 §7 error codes). pygeoapi itself returns 400 for
    non-editable providers, so we intercept writes to give the honest 405. CRUD
    on shared geometry will later arrive via processes + Part 11 (Transactions).
    """
    return JSONResponse(
        {
            "code": "MethodNotAllowed",
            "description": "Collection is not editable (topology / shared geometry)",
        },
        status_code=405,
        # RFC 9110 §15.5.6: Allow must list every method the resource supports.
        headers={"Allow": "GET, HEAD, OPTIONS"},
    )


def _options(allow: str) -> Response:
    return Response(status_code=200, headers={"Allow": allow})


def _filtering_unsupported() -> Response:
    """400 for CQL filtering, which the DB dispatch doesn't implement yet.

    ``ogc.feature_items`` only honours bbox/limit/offset; a ``filter`` would be
    silently ignored, so we refuse it plainly. Real CQL will arrive when the DB
    dispatch grows a filter argument (then ``/queryables`` returns too).
    """
    return JSONResponse(
        {
            "code": "InvalidParameter",
            "description": "CQL filtering (filter/filter-lang) is not supported yet",
        },
        status_code=400,
    )


def _unsupported_media_type() -> Response:
    """415 for POST /items with a content-type other than application/geo+json.

    Part 4 create takes geo+json; Part 3/5 (draft) overloads the same endpoint
    for query-by-POST with a CQL2 ``application/json`` body. Since query-by-
    POST isn't implemented, reject anything else rather than misroute the body
    into create.
    """
    return JSONResponse(
        {
            "code": "UnsupportedMediaType",
            "description": "POST /items requires application/geo+json (create). "
            "Query-by-POST (application/json + CQL2 body) is not "
            "supported yet.",
        },
        status_code=415,
        headers={"Accept-Post": "application/geo+json"},
    )


def _schema_operation(coll: ResolvedCollection, summary: str) -> dict:
    return {
        "get": {
            "summary": summary,
            "tags": [coll.name],
            "responses": {
                "200": {
                    "description": summary,
                    "content": {
                        "application/schema+json": {"schema": {"type": "object"}}
                    },
                },
                "404": {"description": "Collection not found"},
            },
        }
    }


def _tailor_oas(oas: dict, dataset: ResolvedDataset) -> dict:
    """Align the generated OpenAPI with what this service actually serves.

    * pygeoapi advertises async job management (``/jobs``) whenever a process
      exists, but we execute processes synchronously with no job store, so those
      paths would 404. Drop them.
    * pygeoapi conflates OGC Features **Part 3** (query-by-POST with a CQL2 body,
      an ``application/json`` request body + a ``200`` FeatureCollection reply)
      into the **Part 4** create POST on ``/items``. We only implement create, so
      the docs showed a CQL2 filter as the create example. Keep the create half
      (``application/geo+json`` body + ``201``) and drop the query half.
    * pygeoapi documents ``/schema`` only for providers with fields, and knows
      nothing of ``/schema-geojson``. Add both.
    """
    paths = oas.get("paths", {})
    for path in ("/jobs", "/jobs/{jobId}", "/jobs/{jobId}/results"):
        paths.pop(path, None)
    for path, item in paths.items():
        if not path.endswith("/items"):
            continue
        post = item.get("post")
        if not post:
            continue
        # The create body is application/geo+json; the CQL2 query body is
        # application/json — remove it so the create example isn't a filter.
        post.get("requestBody", {}).get("content", {}).pop("application/json", None)
        # 200 is the query result; a create yields 201.
        post.get("responses", {}).pop("200", None)
    for coll in dataset.collections:
        collection_path = f"/collections/{coll.name}"
        paths[f"{collection_path}/schema"] = _schema_operation(
            coll, f"Get {coll.title} logical schema"
        )
        paths[f"{collection_path}/schema-geojson"] = _schema_operation(
            coll, f"Get {coll.title} GeoJSON Feature schema"
        )
    for coll in dataset.collections:
        if not coll.supports_upsert:
            continue
        feature_path = f"/collections/{coll.name}/items"
        feature_schema = (
            paths.get(feature_path, {})
            .get("post", {})
            .get("requestBody", {})
            .get("content", {})
            .get("application/geo+json", {})
            .get("schema", {"type": "object"})
        )
        paths[f"{feature_path}:upsert"] = {
            "post": {
                "operationId": f"upsert_{coll.name}",
                "summary": f"Upsert {coll.title} by business key",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/geo+json": {"schema": feature_schema},
                    },
                },
                "responses": {
                    "200": {
                        "description": "Feature inserted or replaced",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["id"],
                                    "properties": {
                                        "id": {"type": "string", "format": "uuid"}
                                    },
                                }
                            }
                        },
                    }
                },
            }
        }
    return oas


async def _describe_collections(api_: API, request: Request, cid) -> Response:
    """Keep JSON collection links aligned with supported schema resources."""
    api_request = await APIRequest.from_starlette(request, api_.locales)
    if not api_request.is_valid():
        headers, status, content = api_.get_format_exception(api_request)
    else:
        headers, status, content = core_api.describe_collections(api_, api_request, cid)
        if "json" in headers.get("Content-Type", "").lower():
            content = json.dumps(
                _strip_unsupported_links(json.loads(content)),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
            headers.pop("Content-Length", None)
        content = apply_gzip(headers, content)
    return Response(content, status_code=status, headers=headers)


def _collection_schema_endpoint(api_: API, schema_key: str):
    """Serve the cached collection schema stored under ``schema_key``."""

    async def endpoint(request: Request) -> Response:
        cid = request.path_params["collection_id"]
        res = api_.config["resources"].get(cid)
        if res is None or res["type"] != "collection":
            return JSONResponse(
                {"code": "NotFound", "description": f"collection {cid} not found"},
                status_code=404,
            )
        return JSONResponse(res[schema_key], media_type="application/schema+json")

    return endpoint


def _link_feature_schema(response: Response, public_url: str, cid: str) -> Response:
    """Link a successful GeoJSON Feature response to its GeoJSON schema."""
    media_type = response.headers.get("content-type", "").split(";")[0]
    if response.status_code == HTTPStatus.OK and media_type in (
        "application/json",
        "application/geo+json",
    ):
        schema_url = f"{_collection_url(public_url, cid)}/schema-geojson"
        response.headers.append(
            "Link",
            f'<{schema_url}>; rel="describedby"; type="application/schema+json"',
        )
    return response


def _strip_unsupported_links(obj):
    """Remove links to deferred queryables and unsupported HTML schemas."""
    if isinstance(obj, dict):
        links = obj.get("links")
        if isinstance(links, list):
            obj["links"] = [
                ln
                for ln in links
                if not str(ln.get("rel", "")).rstrip("/").endswith("queryables")
                and not (
                    str(ln.get("rel", "")).rstrip("/").endswith("schema")
                    and ln.get("type") == "text/html"
                )
            ]
        for value in obj.values():
            _strip_unsupported_links(value)
    elif isinstance(obj, list):
        for value in obj:
            _strip_unsupported_links(value)
    return obj


def _build_starlette_app(api_: API) -> Starlette:  # noqa: C901, refactoring starlette initialization was out of scope when rule was added
    def _resource(cid):
        return api_.config["resources"].get(cid)

    def _editable(cid) -> bool:
        res = _resource(cid)
        return bool(res and res["providers"][0].get("editable"))

    def _upsertable(cid) -> bool:
        res = _resource(cid)
        return bool(res and res["providers"][0].get("upsert_field"))

    async def landing(request: Request):
        return await _execute(api_, core_api.landing_page, request)

    async def openapi(request: Request):
        return await _execute(api_, core_api.openapi_, request)

    async def conformance(request: Request):
        # No dataset-wide suppression: a dataset may declare Part 4 conformance
        # even with topology collections, because those collections are marked
        # non-editable and return 405 on writes (per OGC Features Part 4).
        return await _execute(api_, core_api.conformance, request)

    async def collections(request: Request):
        return await _describe_collections(
            api_, request, request.path_params.get("collection_id")
        )

    # -- /items : one handler per verb, dispatched by a map (see routes) ----
    async def _list_items(request: Request, cid):
        # CQL filtering isn't in the DB dispatch yet; refuse rather than ignore.
        if (
            request.query_params.get("filter") is not None
            or request.query_params.get("filter-lang") is not None
        ):
            return _filtering_unsupported()
        return await _execute(
            api_,
            itemtypes_api.get_collection_items,
            request,
            cid,
            skip_valid_check=True,
        )

    async def _options_items(_request: Request, cid):
        # POST advertised only when editable.
        write_verbs = ", POST" if _editable(cid) else ""
        return _options("GET, HEAD, OPTIONS" + write_verbs)

    async def _post_items(request: Request, cid):
        # OGC Features Part 4 defines POST /items as *create* with a GeoJSON
        # Feature body (application/geo+json). Part 3/5 (draft) overloads the
        # same endpoint for query-by-POST with a CQL2 body (application/json).
        # We only implement create, so reject anything but geo+json rather than
        # misrouting a query body into create (or falling through to a
        # GET-like list handler that would then choke parsing the body as CQL).
        ct = request.headers.get("content-type", "")
        if not ct.lower().startswith("application/geo+json"):
            return _unsupported_media_type()
        if not _editable(cid):
            return _not_editable()
        return await _execute(
            api_,
            itemtypes_api.manage_collection_item,
            request,
            "create",
            cid,
            skip_valid_check=True,
        )

    items_handlers = {
        "OPTIONS": _options_items,
        "GET": _list_items,
        "HEAD": _list_items,
        "POST": _post_items,
    }

    async def collection_items(request: Request):
        cid = request.path_params["collection_id"]
        return await items_handlers[request.method](request, cid)

    async def upsert_item(request: Request):
        cid = request.path_params["collection_id"]
        if not _upsertable(cid):
            return _not_editable()
        ct = request.headers.get("content-type", "")
        if not ct.lower().startswith("application/geo+json"):
            return _unsupported_media_type()
        provider = load_plugin("provider", _resource(cid)["providers"][0])
        identifier = provider.upsert(await request.body())
        return JSONResponse({"id": identifier})

    # -- /items/{item_id} : one handler per verb, dispatched by a map -------
    async def _get_item(request: Request, cid, iid):
        response = await _execute(
            api_, itemtypes_api.get_collection_item, request, cid, iid
        )
        return _link_feature_schema(response, api_.config["server"]["url"], cid)

    async def _options_item(_request: Request, cid, _iid):
        # Writable verbs (PUT/PATCH/DELETE) advertised only when editable.
        write_verbs = ", PUT, PATCH, DELETE" if _editable(cid) else ""
        return _options("GET, HEAD, OPTIONS" + write_verbs)

    async def _put_item(request: Request, cid, iid):
        if not _editable(cid):
            return _not_editable()
        return await _execute(
            api_,
            itemtypes_api.manage_collection_item,
            request,
            "update",
            cid,
            iid,
            skip_valid_check=True,
        )

    async def _delete_item(request: Request, cid, iid):
        if not _editable(cid):
            return _not_editable()
        return await _execute(
            api_,
            itemtypes_api.manage_collection_item,
            request,
            "delete",
            cid,
            iid,
            skip_valid_check=True,
        )

    async def _patch_item(request: Request, cid, iid):
        if not _editable(cid):
            return _not_editable()
        # PATCH (partial update) isn't routed by pygeoapi's
        # manage_collection_item, so we call the provider's patch() directly.
        provider = load_plugin("provider", _resource(cid)["providers"][0])
        try:
            provider.patch(iid, await request.body())
        except ProviderItemNotFoundError:
            return JSONResponse(
                {"code": "NotFound", "description": f"item {iid} not found"},
                status_code=404,
            )
        return Response(status_code=204)

    item_handlers = {
        "OPTIONS": _options_item,
        "GET": _get_item,
        "HEAD": _get_item,
        "PUT": _put_item,
        "PATCH": _patch_item,
        "DELETE": _delete_item,
    }

    async def collection_item(request: Request):
        cid = request.path_params["collection_id"]
        iid = request.path_params["item_id"]
        return await item_handlers[request.method](request, cid, iid)

    async def processes(request: Request):
        pid = request.path_params.get("process_id")
        return await _execute(api_, processes_api.describe_processes, request, pid)

    async def execute_process(request: Request):
        pid = request.path_params["process_id"]
        return await _execute(
            api_, processes_api.execute_process, request, pid, skip_valid_check=True
        )

    routes = [
        Route("/", landing),
        Route("/openapi", openapi),
        Route("/conformance", conformance),
        Route("/collections", collections),
        Route("/collections/{collection_id}", collections),
        Route(
            "/collections/{collection_id}/schema",
            _collection_schema_endpoint(api_, "logical_schema"),
        ),
        Route(
            "/collections/{collection_id}/schema-geojson",
            _collection_schema_endpoint(api_, "geojson_schema"),
        ),
        Route(
            "/collections/{collection_id}/items",
            collection_items,
            methods=["GET", "POST", "OPTIONS"],
        ),
        Route(
            "/collections/{collection_id}/items/{item_id}",
            collection_item,
            methods=["GET", "PUT", "PATCH", "DELETE", "OPTIONS"],
        ),
        Route(
            "/collections/{collection_id}/items:upsert",
            upsert_item,
            methods=["POST"],
        ),
        Route("/processes", processes),
        Route("/processes/{process_id}", processes),
        Route("/processes/{process_id}/execution", execute_process, methods=["POST"]),
    ]
    return Starlette(routes=routes)


# --------------------------------------------------------------------------
# The DatasetApiProvider implementation
# --------------------------------------------------------------------------
class PygeoapiProvider:
    """Builds a mountable pygeoapi OGC API app for one dataset.

    Holds only the database connection; the public URL (and hence the mount
    location) is supplied per call by the gateway.
    """

    def __init__(self, dsn: str | None = None):
        self._dsn = dsn or database_dsn()

    def build_app(self, dataset: ResolvedDataset, public_url: str) -> ASGIApp:
        public_url = public_url.rstrip("/")
        schemas = _load_schemas(dataset, self._dsn, public_url)
        config = build_config(dataset, public_url, self._dsn, schemas)
        openapi = _tailor_oas(get_oas(config), dataset)
        api_ = API(config, openapi)
        return _build_starlette_app(api_)
