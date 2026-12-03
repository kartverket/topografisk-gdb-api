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
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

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

# A collection's feature model decides which operations are generated/exposed:
#  - "simple"   : independent features -> OGC Features + Part 4 CRUD.
#  - "topology" : features share geometry -> reads only for now. Per-feature CRUD
#                 is unsafe here and will arrive later via processes + the OGC
#                 Features Part 11 (Transactions) draft.
FeatureModel = Literal["simple", "topology"]
BoundsValue = Literal[1, 2]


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


_VALID_SERVER_MANAGED_TOKENS: frozenset[str] = frozenset(
    {"outward_identifier", "timestamp_iso"}
)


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
    auto_increment: bool = False
    description: str | None = None
    # Nested sub-fields for type:object columns (stored as JSONB).
    fields: list[FieldDef] = Field(default_factory=list)
    # Documentation-only enum values; not enforced at the DB level.
    enum: list[str] = Field(default_factory=list)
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
        if self.auto_increment and self.type != "integer":
            raise ValueError("auto_increment is only supported for integer fields")
        validate_unique_names(
            (field.name for field in self.fields), where="nested fields"
        )
        return self


# Self-referential model requires an explicit rebuild so Pydantic resolves
# the forward reference to FieldDef inside FieldDef.fields.
FieldDef.model_rebuild()


DerivedRule = Literal["footprint"]
RelationshipPropertyName = Annotated[str, StringConstraints(min_length=1)]


class DerivedAreas(StrEnum):
    ONE = "one"
    MANY = "many"


class DerivedHoles(StrEnum):
    ALLOWED = "allowed"
    FORBIDDEN = "forbidden"


class DerivedRoleDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: RelationshipPropertyName
    when: LegalName | None = None

    @model_validator(mode="before")
    @classmethod
    def _coerce_bare_name(cls, value):
        if isinstance(value, str):
            return {"name": value}
        return value


class DerivedDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule: DerivedRule
    areas: DerivedAreas
    holes: DerivedHoles
    one_of: list[list[DerivedRoleDef]]

    @model_validator(mode="after")
    def _validate_one_of(self):
        if not self.one_of:
            raise ValueError("derived.one_of must contain at least one alternative")
        if any(not alternative for alternative in self.one_of):
            raise ValueError(
                "derived.one_of alternatives must contain at least one role"
            )
        return self


class GeometryDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: GeometryType = "Point"
    has_z: bool = False
    required: bool = True
    derived: DerivedDef | None = None

    @model_validator(mode="after")
    def _validate_derived_geometry_type(self):
        if (
            self.derived is not None
            and self.derived.rule == "footprint"
            and self.type != "MultiPolygon"
        ):
            raise ValueError(
                "geometry.derived rule 'footprint' requires type 'MultiPolygon'"
            )
        return self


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


class CollectionDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: LegalName
    title: str | None = None
    description: str | None = None
    feature_model: FeatureModel = "simple"
    bounds: BoundsValue | None = None
    geometry: GeometryDef = Field(default_factory=GeometryDef)
    fields: list[FieldDef] = Field(default_factory=list)
    relationships: list[RelationshipDef] = Field(default_factory=list)
    # Dot-path to the JSONB sub-field whose value is injected from the feature
    # id on read and stripped on write (e.g. "identifikasjon.lokalid").
    outward_identifier: str | None = None
    # Maps dot-paths to server-managed token values.  Allowed tokens:
    # "outward_identifier" — for JSONB targets, inject id::text on read and
    #                         strip on write; for scalar targets, copy the
    #                         referenced outward_identifier value on write.
    # "timestamp_iso"      — inject now()::text on write.
    server_managed: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_collection(self):
        names = [field.name for field in self.fields]
        validate_unique_names(
            [*names, *(rel.property for rel in self.relationships)],
            where=f"collection {self.name!r} fields and relationships",
        )
        for name in names:
            if name.casefold() in {"id", "geometry"}:
                raise ValueError(f"field {name!r} is reserved for a generated column")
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


# --------------------------------------------------------------------------
# Domain document definitions
# --------------------------------------------------------------------------


class DomainGeneralDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    srid: int
    has_z: bool
    outward_identifier: LegalDotName | None = None
    server_managed: dict[LegalDotName, str] | None = None

    @model_validator(mode="after")
    def _validate_server_managed(self):
        if self.server_managed:
            for key1 in self.server_managed:
                for key2 in self.server_managed:
                    if key1.casefold() == key2.casefold() and key1 != key2:
                        raise ValueError(
                            f"server_managed contains conflicting keys: {key1!r} and {key2!r}"
                        )
        return self


class DomainCollectionDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outward_identifier: LegalDotName | None = None
    server_managed: dict[LegalDotName, str] | None = None

    @model_validator(mode="after")
    def _validate_server_managed(self):
        if self.server_managed:
            for key1 in self.server_managed:
                for key2 in self.server_managed:
                    if key1.casefold() == key2.casefold() and key1 != key2:
                        raise ValueError(
                            f"server_managed contains conflicting keys: {key1!r} and {key2!r}"
                        )
        return self


class DomainDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    general: DomainGeneralDef
    collections: dict[LegalName, DomainCollectionDef] | None = None

    @model_validator(mode="after")
    def _validate_conflicts(self):
        if self.collections:
            validate_unique_names(
                (name for name in self.collections),
                where="domain collections",
            )

        if self.general.outward_identifier and self.collections:
            for name, coll in self.collections.items():
                if coll.outward_identifier:
                    raise ValueError(
                        f"Conflict: domain general outward_identifier is set, "
                        f"but collection {name!r} also has an outward_identifier."
                    )

        if self.general.server_managed and self.collections:
            for name, coll in self.collections.items():
                if coll.server_managed:
                    for key in coll.server_managed:
                        if key.casefold() in {
                            key.casefold(): value
                            for key, value in self.general.server_managed.items()
                        }:
                            raise ValueError(
                                f"Conflict: domain general server_managed has key {key!r}, "
                                f"but collection {name!r} also has server_managed for the same key."
                            )
        return self


# --------------------------------------------------------------------------
# Parsed UML
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ParsedUML:
    """Source-independent collection and code-list descriptions, before domain settings."""

    name: str
    collections: list[dict]
    codelists: list[dict]
    title: str
    description: str


# --------------------------------------------------------------------------
# Resolved, DB-neutral layer (produced by the loader)
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class ResolvedField:
    name: str
    sql_type: str
    required: bool = False
    codelist: str | None = None  # kept for future DB-side enforcement
    auto_increment: bool = False
    # Non-empty for type:object fields; contains the resolved sub-fields.
    sub_fields: tuple[ResolvedField, ...] = field(default_factory=tuple)
    # Documentation-only enum values (not DB-enforced).
    enum: tuple[str, ...] = field(default_factory=tuple)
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
class ResolvedDerivedRole:
    property: str
    target: str
    when_field: str | None = None


@dataclass(frozen=True)
class ResolvedDerivedDef:
    rule: str
    areas: DerivedAreas
    holes: DerivedHoles
    one_of: tuple[tuple[ResolvedDerivedRole, ...], ...]


@dataclass(frozen=True)
class ResolvedCollection:
    name: str
    title: str
    description: str
    feature_model: str
    geometry_type: str
    fields: tuple[ResolvedField, ...]
    relationships: tuple[ResolvedRelationship, ...]
    derived: ResolvedDerivedDef | None = None
    upsert_field: str | None = None
    upsert_path: str | None = None
    has_z: bool = False
    geometry_required: bool = True
    bounds: BoundsValue | None = None
    # Dot-path to the outward-identifier sub-field (e.g. "identifikasjon.lokalid").
    outward_identifier_path: str | None = None
    # Server-managed dot-paths -> token values (mirrors CollectionDef.server_managed).
    server_managed_paths: dict[str, str] = field(default_factory=dict)

    @property
    def id_field(self) -> str:
        return "id"

    @property
    def geometry_field(self) -> str:
        return "geometry"

    @property
    def supports_crud(self) -> bool:
        """Simple features get per-feature Part 4 CRUD; topology does not (yet)."""
        return self.feature_model == "simple"

    @property
    def supports_upsert(self) -> bool:
        return self.supports_crud and self.upsert_field is not None


@dataclass(frozen=True)
class ResolvedDataset:
    name: str
    title: str
    description: str
    srid: int
    processes: tuple[str, ...] = field(default_factory=tuple)
    collections: tuple[ResolvedCollection, ...] = field(default_factory=tuple)
