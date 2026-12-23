"""A pygeoapi feature provider that calls *only* the generic DB dispatch layer.

pygeoapi loads this by dotted path (see ``pygeoapi_provider.py``). Every method
forwards to ``ogc.feature_*(dataset, collection, ...)`` — the provider never
references a table name or a per-collection function name. It passes OGC
identifiers (dataset, collection) it was configured with, and returns the
GeoJSON the database produced. pygeoapi then adds the OGC links/paging envelope.

This is the realisation of the contract: **dataset description + OGC identifiers,
not physical names.**
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from http import HTTPStatus
from typing import NoReturn

import psycopg
import psycopg.errors
from pygeoapi.crs import CrsTransformSpec
from pygeoapi.provider.base import (
    BaseProvider,
    ProviderInvalidDataError,
    ProviderItemNotFoundError,
    ProviderQueryError,
    SchemaType,
)

from geocomponents.api.crs import srid


class ProviderValidationError(ProviderInvalidDataError):
    """Feature rejected by a DB validation rule (P0001); signals HTTP 422."""

    http_status_code = HTTPStatus.UNPROCESSABLE_ENTITY


@contextmanager
def _rethrow_pg_raise():
    """Convert a P0001 DB RAISE EXCEPTION to ProviderValidationError."""
    try:
        yield
    except psycopg.errors.RaiseException as exc:
        if exc.sqlstate == "P0001":
            msg = (exc.diag.message_primary if exc.diag is not None else None) or str(
                exc
            )
            raise ProviderValidationError(user_msg=msg) from exc
        raise


def _reject_json_constant(value: str) -> NoReturn:
    raise ValueError(f"invalid JSON constant: {value}")


def _json_text(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _as_feature_dict(item) -> dict:
    if isinstance(item, (bytes, bytearray, str)):
        if isinstance(item, (bytes, bytearray)):
            item = item.decode("utf-8")
        return json.loads(item, parse_constant=_reject_json_constant)
    return item


def _response_srid(crs_transform_spec: CrsTransformSpec | None) -> int | None:
    """The SRID to return geometries in; None keeps the storage CRS."""
    if crs_transform_spec is None:
        return None
    return srid(crs_transform_spec.target_crs_uri)


class DbFunctionProvider(BaseProvider):
    """Forwarder onto ``ogc.feature_*``; holds no SQL of its own beyond the call."""

    def __init__(self, provider_def):
        super().__init__(provider_def)
        # OGC-level identifiers from the description — the only "names" we hold.
        self.dataset = provider_def["dataset"]
        self.collection = provider_def["collection"]
        self.geom_field = provider_def.get("geom_field", "geometry")
        # numberMatched is optional (a full count); default on, configurable.
        self.with_matched = provider_def.get("with_matched", True)
        # pygeoapi's `fields` stays empty, so it advertises no property filters,
        # which the DB dispatch does not support.
        self._geojson_schema = provider_def["geojson_schema"]

    # -- connection -------------------------------------------------------
    def _connect(self) -> psycopg.Connection:
        try:
            return psycopg.connect(self.data, autocommit=True)
        except psycopg.Error as err:  # pragma: no cover - infra failure
            raise ProviderQueryError(f"DB connection failed: {err}") from err

    # -- metadata ---------------------------------------------------------
    def get_schema(self, schema_type: SchemaType = SchemaType.item) -> tuple[str, dict]:
        """The GeoJSON Feature schema used by OpenAPI and /schema-geojson."""
        return ("application/geo+json", self._geojson_schema)

    # -- read -------------------------------------------------------------
    # The database reprojects every geometry, so pygeoapi's crs_transform
    # (which only reprojects the GeoJSON ``geometry`` member) is not used.
    def query(  # noqa: PLR0913, PLR0917 - signature dictated by pygeoapi's BaseProvider.query
        self,
        offset=0,
        limit=10,
        resulttype="results",
        bbox=None,
        datetime_=None,
        properties=None,
        sortby=None,
        select_properties=None,
        skip_geometry=False,
        q=None,
        language=None,
        filterq=None,
        crs_transform_spec=None,
        **kwargs,
    ) -> dict:
        bbox_arg = list(bbox) if bbox else None
        # 'hits' wants only the count: ask for zero features, keep numberMatched.
        eff_limit = 0 if resulttype == "hits" else limit
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select ogc.feature_items(%s, %s, %s, %s, %s, %s, %s)",
                (
                    self.dataset,
                    self.collection,
                    bbox_arg,
                    eff_limit,
                    offset,
                    self.with_matched,
                    _response_srid(crs_transform_spec),
                ),
            )
            return cur.fetchone()[0]

    def get(self, identifier, crs_transform_spec=None, **kwargs) -> dict:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select ogc.feature_item(%s, %s, %s, %s)",
                (
                    self.dataset,
                    self.collection,
                    identifier,
                    _response_srid(crs_transform_spec),
                ),
            )
            feature = cur.fetchone()[0]
        if feature is None:
            raise ProviderItemNotFoundError(f"item {identifier} not found")
        return feature

    # -- write (OGC API Features Part 4) ----------------------------------
    # ``content_crs`` is the SRID of the item's coordinates; None means storage.
    def create(self, item, content_crs: int | None = None) -> str:
        feature = _as_feature_dict(item)
        with _rethrow_pg_raise(), self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select ogc.feature_create(%s, %s, %s, %s)",
                (self.dataset, self.collection, _json_text(feature), content_crs),
            )
            return str(cur.fetchone()[0])

    def update(self, identifier, item, content_crs: int | None = None) -> bool:
        # OGC PUT == full replace.
        feature = _as_feature_dict(item)
        with _rethrow_pg_raise(), self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select ogc.feature_replace(%s, %s, %s, %s, %s)",
                (
                    self.dataset,
                    self.collection,
                    identifier,
                    _json_text(feature),
                    content_crs,
                ),
            )
            ok = cur.fetchone()[0]
        if not ok:
            raise ProviderItemNotFoundError(f"item {identifier} not found")
        return True

    def patch(self, identifier, item, content_crs: int | None = None) -> bool:
        # OGC PATCH == partial update: only keys present in `item` change.
        feature = _as_feature_dict(item)
        with _rethrow_pg_raise(), self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select ogc.feature_update(%s, %s, %s, %s, %s)",
                (
                    self.dataset,
                    self.collection,
                    identifier,
                    _json_text(feature),
                    content_crs,
                ),
            )
            ok = cur.fetchone()[0]
        if not ok:
            raise ProviderItemNotFoundError(f"item {identifier} not found")
        return True

    def delete(self, identifier) -> bool:
        with _rethrow_pg_raise(), self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select ogc.feature_delete(%s, %s, %s)",
                (self.dataset, self.collection, identifier),
            )
            ok = cur.fetchone()[0]
        if not ok:
            raise ProviderItemNotFoundError(f"item {identifier} not found")
        return True

    def __repr__(self):
        return f"<DbFunctionProvider {self.dataset}/{self.collection}>"
