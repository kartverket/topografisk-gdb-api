"""Meta-schema for dataset descriptions.

Two layers live here:

* **Raw** Pydantic models (``DatasetDef``, ``CollectionDef`` ...) that validate the
  *shape of a description document* — names present, field types known, refs
  resolvable. They do **not** validate feature data.
* **Resolved** dataclasses (``ResolvedDataset`` ...) produced by the loader
  after resolving code-list references and turning type tokens into concrete
  SQL types. Everything downstream (schema generation, the API adapter) reads
  the resolved layer.

The resolved layer is intentionally DB-neutral: ``sql_type`` happens to be a
PostgreSQL type here, but the concept (a column with a type) is generic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    model_validator,
)

from geocomponents.descriptions.naming import (
    LegalDotName,
    LegalName,
    validate_unique_names,
)

# --------------------------------------------------------------------------
# Builtin scalar types -> PostgreSQL column types.
# --------------------------------------------------------------------------
BUILTIN_SQL_TYPES: dict[str, str] = {
    "string": "text",
    "integer": "integer",
    "number": "double precision",
    "boolean": "boolean",
    "date": "date",
    "timestamp": "timestamptz",
    "uuid": "uuid",
    # Nested object stored as JSONB; sub-fields live in FieldDef.fields.
    "object": "jsonb",
}

GeometryType = Literal[
    "Point",
    "MultiPoint",
    "LineString",
    "MultiLineString",
    "Polygon",
    "MultiPolygon",
    "GeometryCollection",
]


# --------------------------------------------------------------------------
# Raw description documents (validated structure, not data)
# --------------------------------------------------------------------------
class CodeListValue(BaseModel):
    code: str
    label: str | None = None


class CodeList(BaseModel):
    """A shared controlled vocabulary referenced by fields."""

    name: LegalName
    values: list[CodeListValue] = Field(default_factory=list)


_VALID_SERVER_MANAGED_TOKENS: frozenset[str] = frozenset({"timestamp_iso"})


class FieldDef(BaseModel):
    """One attribute of a collection.

    Exactly one of ``type`` (builtin token) or ``codelist`` (a ``CodeList``
    name) selects the column type.
    For ``type: object``, ``fields`` must be non-empty and defines the
    nested sub-fields (stored as JSONB at arbitrary depth).
    """

    model_config = ConfigDict(extra="forbid")

    name: LegalName
    type: str | None = None
    codelist: str | None = None
    max_length: int | None = Field(default=None, gt=0)
    required: bool = False
    description: str | None = None
    # Nested sub-fields for type:object columns (stored as JSONB).
    fields: list[FieldDef] = Field(default_factory=list)
    # When True, the schema builder emits an index for this field.
    indexable: bool = False

    @model_validator(mode="after")
    def _validate_field(self):
        if (self.type is None) == (self.codelist is None):
            raise ValueError("field must set exactly one of type / codelist")
        if self.type == "object" and not self.fields:
            raise ValueError(
                "field with type='object' must have at least one sub-field in 'fields'"
            )
        if self.max_length is not None and self.type != "string":
            raise ValueError("max_length is only supported for string fields")
        validate_unique_names(
            (field.name for field in self.fields), where="nested fields"
        )
        return self


# Self-referential model requires an explicit rebuild so Pydantic resolves
# the forward reference to FieldDef inside FieldDef.fields.
FieldDef.model_rebuild()


class GeometryDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: LegalName
    type: GeometryType
    has_z: bool = False
    required: bool = True


class RelationshipDef(BaseModel):
    """A declared link from a source collection to a target collection.

    ``property`` is property-name on the source feature; ``target`` names
    the collection this property points at. Property names are stored verbatim
    (UML spelling, including uppercase and ø/å); ``target`` must be a
    a legal name because it becomes a table reference.
    """

    property: str
    target: LegalName
    description: str | None = None


_RESERVED_PROPERTY_NAMES = frozenset(
    {
        "id",
        # The generated feature functions take the coordinate SRID as ``crs``.
        "crs",
    }
)


class CollectionDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: LegalName
    title: str | None = None
    description: str | None = None
    geometries: list[GeometryDef] = Field(min_length=1)
    primary_geometry: str | None = None
    fields: list[FieldDef] = Field(default_factory=list)
    relationships: list[RelationshipDef] = Field(default_factory=list)
    # Field path that carries the feature id (e.g. "identifikasjon.lokalid").
    id: str | None = None
    # Maps dot-paths to server-managed tokens; "timestamp_iso" injects now() on write.
    server_managed: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_collection(self):
        names = [
            *(geometry.name for geometry in self.geometries),
            *(field.name for field in self.fields),
            *(rel.property for rel in self.relationships),
        ]
        validate_unique_names(
            names,
            where=f"collection {self.name!r} geometries, fields and relationships",
        )
        for name in names:
            if name.casefold() in _RESERVED_PROPERTY_NAMES:
                raise ValueError(f"property {name!r} is reserved")
        if self.primary_geometry is None:
            if len(self.geometries) > 1:
                raise ValueError(
                    f"collection {self.name!r} has several geometries and must "
                    "name its primary_geometry"
                )
            self.primary_geometry = self.geometries[0].name
        elif self.geometry_named(self.primary_geometry) is None:
            raise ValueError(
                f"collection {self.name!r} primary_geometry "
                f"{self.primary_geometry!r} does not exist"
            )
        invalid_tokens = {
            v
            for v in self.server_managed.values()
            if v not in _VALID_SERVER_MANAGED_TOKENS
        }
        if invalid_tokens:
            raise ValueError(
                f"server_managed has invalid token(s): {sorted(invalid_tokens)}; "
                f"allowed: {sorted(_VALID_SERVER_MANAGED_TOKENS)}"
            )
        return self

    def geometry_named(self, name: str) -> GeometryDef | None:
        return next((g for g in self.geometries if g.name == name), None)


class DatasetDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: LegalName
    srid: int
    title: str | None = None
    description: str | None = None
    processes: list[str] = Field(default_factory=list)
    collections: list[CollectionDef] = Field(default_factory=list)
    # Named codelists defined within this dataset.  Fields reference them by
    # name via ``codelist: name``; values are used for DB-level validation.
    codelists: list[CodeList] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_names(self):
        validate_unique_names(
            [*(collection.name for collection in self.collections), *self.processes],
            where=f"dataset {self.name!r} collections and processes",
        )
        validate_unique_names(
            (codelist.name for codelist in self.codelists),
            where=f"dataset {self.name!r} codelists",
        )
        return self


class DomainGeneralDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    srid: StrictInt
    has_z: StrictBool
    id: LegalDotName | None = None
    server_managed: dict[LegalDotName, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_paths(self):
        validate_unique_names(
            self.server_managed, where="domain general server_managed"
        )
        return self


class DomainCollectionDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: LegalDotName | None = None
    primary_geometry: LegalName | None = None
    server_managed: dict[LegalDotName, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_paths(self):
        validate_unique_names(
            self.server_managed, where="domain collection server_managed"
        )
        return self


class DomainDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    general: DomainGeneralDef
    collections: dict[LegalName, DomainCollectionDef] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_conflicts(self):
        validate_unique_names(self.collections, where="domain collections")
        for name, collection in self.collections.items():
            if self.general.id is not None and collection.id is not None:
                raise ValueError(
                    f"collection {name!r}: id conflicts with domain.general"
                )
            validate_unique_names(
                [*self.general.server_managed, *collection.server_managed],
                where=f"collection {name!r} server_managed",
            )
        return self


# --------------------------------------------------------------------------
# Resolved, DB-neutral layer (produced by the loader)
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class ResolvedField:
    name: str
    sql_type: str
    required: bool = False
    codelist: str | None = None  # kept for future DB-side enforcement
    # Non-empty for type:object fields; contains the resolved sub-fields.
    sub_fields: tuple[ResolvedField, ...] = field(default_factory=tuple)
    # True when the schema builder should emit an index for this field.
    indexable: bool = False
    # Actual code values from the referenced CodeList (used for DB validation).
    codelist_values: tuple[str, ...] = field(default_factory=tuple)
    max_length: int | None = None


@dataclass(frozen=True)
class ResolvedRelationship:
    property: str  # property-rolename on source
    target: str  # target collection name


@dataclass(frozen=True)
class ResolvedGeometry:
    name: str
    geometry_type: str
    has_z: bool = False
    required: bool = True


@dataclass(frozen=True)
class ResolvedCollection:
    name: str
    title: str
    description: str
    geometries: tuple[ResolvedGeometry, ...]
    primary_geometry: str
    fields: tuple[ResolvedField, ...]
    relationships: tuple[ResolvedRelationship, ...]
    # Field path that carries the feature id, e.g. ("identifikasjon", "lokalid").
    id_path: tuple[str, ...] | None = None
    # Server-managed dot-paths -> token values (mirrors CollectionDef.server_managed).
    server_managed_paths: dict[str, str] = field(default_factory=dict)

    @property
    def id_field(self) -> str:
        return "id"

    def geometry(self, name: str) -> ResolvedGeometry:
        return next(g for g in self.geometries if g.name == name)


@dataclass(frozen=True)
class ResolvedDataset:
    name: str
    title: str
    description: str
    srid: int
    processes: tuple[str, ...] = field(default_factory=tuple)
    collections: tuple[ResolvedCollection, ...] = field(default_factory=tuple)
