"""DB-neutral schema plan.

A ``SchemaPlan`` is the intermediate between a description and a concrete
database. It says *what* must exist (a namespace, tables, columns, geometry
columns, foreign keys, and the set of read/CRUD operations) without saying *how*
any particular database realises it. The PostGIS adapter (``postgis.py`` +
``functions.py``) is one consumer; a future migration emitter or a different
database backend would be another, reusing this same plan.
"""

from __future__ import annotations

from dataclasses import dataclass

from geocomponents.descriptions.models import BoundsValue, DerivedAreas, DerivedHoles

# Operations split by capability: reads exist for every collection; the
# generator emits write functions for every collection, while the public
# dispatch layer decides which collections expose direct Part 4 CRUD.
READ_OPS = ("items", "item")
WRITE_OPS = ("create", "replace", "update", "delete")
OPERATIONS = READ_OPS + WRITE_OPS

# The API only ever calls this fixed dispatch layer, with OGC identifiers
# (dataset, collection) as *arguments* — never a physical table or per-collection
# function name. The dispatcher routes (by convention) to the internal,
# generated per-collection functions. This keeps the description + OGC as the
# contract and lets the physical layout change underneath without touching the API.
#
# The schema name is deliberately *product-neutral* (``ogc``, the standard this
# surface implements) rather than the package name, so the wire contract is
# decoupled from any future rebrand of the tool. The ``feature_`` prefix is kept
# because bare verbs like ``create`` collide with SQL reserved words.
DISPATCH_SCHEMA = "ogc"


def dispatch_function(operation: str) -> str:
    """Public, stable entrypoint the API calls, e.g. ``ogc.feature_items``."""
    return f"{DISPATCH_SCHEMA}.feature_{operation}"


def internal_function(schema: str, collection: str, operation: str) -> str:
    """Generated, private per-collection implementation the dispatcher routes to.

    Naming convention (``<schema>._<collection>_<op>``) is the contract between
    the dispatcher and the generator — both internal to the DB seam.
    """
    return f"{schema}._{collection}_{operation}"


@dataclass(frozen=True)
class AssociationRoleRow:
    """One row in the per-dataset association_role catalogue."""

    source_collection: str
    property: str
    target_collection: str


@dataclass(frozen=True)
class CollectionRolePlan:
    """Everything the write-function generator needs for one link property."""

    property: str  # verbatim UML role name, e.g. 'boundedByOuter'
    target_collection: str  # bare collection name, e.g. 'border1'
    target_table: str  # schema-qualified, e.g. 'topology.border1'
    id_leaf: str  # expected identifier key in the wire element, e.g. 'lokalid' or 'id'
    id_lookup_cond: str  # SQL WHERE predicate matching the wire value to the row id


@dataclass(frozen=True)
class DerivedRolePlan:
    """One derived-footprint role baked into generated SQL constants."""

    property: str
    target_collection: str
    target_table: str
    target_geometry: str
    when_field: str | None = None


@dataclass(frozen=True)
class DerivedPlan:
    """Everything the footprint-verdict generator needs for one collection."""

    rule: str
    geometry: str  # the column the derived geometry is stored in
    required: bool
    areas: DerivedAreas
    holes: DerivedHoles
    one_of: tuple[tuple[DerivedRolePlan, ...], ...]


@dataclass(frozen=True)
class FootprintOwnerRolePlan:
    """One source-side role that counts as a footprint owner for bounds."""

    source_collection: str
    property: str
    target_collection: str
    target_table: str
    when_field: str | None = None


@dataclass(frozen=True)
class IndexPlan:
    """One index to emit after the table DDL."""

    expression: str  # column name or functional expression, without outer parens
    unique: bool = False
    method: str = "btree"


@dataclass(frozen=True)
class NestedFieldPlan:
    name: str
    sql_type: str
    required: bool = False
    server_supplied: bool = False
    codelist_values: tuple[str, ...] = ()
    fields: tuple[NestedFieldPlan, ...] = ()
    max_length: int | None = None


@dataclass(frozen=True)
class ColumnPlan:
    name: str
    sql_type: str
    nullable: bool = True
    primary_key: bool = False
    default: str | None = None
    max_length: int | None = None
    # JSONB-only: keys stripped from incoming feature properties before storing.
    strip_keys: tuple[str, ...] = ()
    # JSONB-only: (key, sql_expr) pairs injected when writing to the DB.
    write_inject: tuple[tuple[str, str], ...] = ()
    # Permitted code values for DB-level validation (empty = no validation).
    codelist_values: tuple[str, ...] = ()
    # JSONB-only: complete declaration of fields inside the stored object.
    nested_fields: tuple[NestedFieldPlan, ...] = ()
    # Scalar server-managed: SQL expression substituted for client input on write.
    # When set, the column is excluded from the writable set entirely.
    server_write_expr: str | None = None


@dataclass(frozen=True)
class GeometryColumnPlan:
    name: str
    geometry_type: str
    srid: int
    has_z: bool = False
    nullable: bool = False
    # Derived geometries are computed by the server, never read from a feature.
    writable: bool = True

    @property
    def postgis_type(self) -> str:
        """PostGIS typmod geometry type (``LineStringZ`` when height is enabled)."""
        if self.has_z and not self.geometry_type.endswith(("Z", "M")):
            return f"{self.geometry_type}Z"
        return self.geometry_type


@dataclass(frozen=True)
class ForeignKeyPlan:
    column: str
    ref_table: str  # schema-qualified
    ref_column: str = "id"


@dataclass(frozen=True)
class TablePlan:
    schema: str
    name: str
    columns: tuple[ColumnPlan, ...]
    geometries: tuple[GeometryColumnPlan, ...]
    primary_geometry: str
    foreign_keys: tuple[ForeignKeyPlan, ...] = ()
    indexes: tuple[IndexPlan, ...] = ()
    # Property path that projects the row id; a top-level one has no column.
    id_path: tuple[str, ...] | None = None

    @property
    def qualified(self) -> str:
        return f"{self.schema}.{self.name}"

    def geometry(self, name: str) -> GeometryColumnPlan:
        return next(g for g in self.geometries if g.name == name)

    @property
    def secondary_geometries(self) -> tuple[GeometryColumnPlan, ...]:
        """Geometries GeoJSON carries in ``properties``."""
        return tuple(g for g in self.geometries if g.name != self.primary_geometry)

    @property
    def id_column(self) -> str:
        for col in self.columns:
            if col.primary_key:
                return col.name
        return "id"

    @property
    def property_columns(self) -> tuple[ColumnPlan, ...]:
        """Columns surfaced as GeoJSON ``properties`` (everything but the id)."""
        return tuple(c for c in self.columns if not c.primary_key)

    @property
    def writable_columns(self) -> list[ColumnPlan]:
        return [c for c in self.property_columns if not c.server_write_expr]


@dataclass(frozen=True)
class CollectionPlan:
    collection_name: str
    feature_model: str
    table: TablePlan
    functions: dict[str, str]  # operation -> internal function name (private)
    bounds: BoundsValue | None = None
    roles: tuple[CollectionRolePlan, ...] = ()
    derived: DerivedPlan | None = None
    footprint_owner_roles: tuple[FootprintOwnerRolePlan, ...] = ()

    @property
    def id_field(self) -> str:
        return self.table.id_column


@dataclass(frozen=True)
class SchemaPlan:
    """One dataset's plan: a PostgreSQL schema holding one table per collection."""

    schema_name: str
    collections: tuple[CollectionPlan, ...]
    association_role_rows: tuple[AssociationRoleRow, ...] = ()
