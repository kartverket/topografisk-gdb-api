from dataclasses import replace
from pathlib import Path

import pytest
from fixtures.collection_cases import PLAIN, SIMPLE_DATASET, WITH_ID
from fixtures.description_cache import resolved_dataset
from fixtures.simple_description import expected_simple_description

from geocomponents import cli
from geocomponents.descriptions.loader import load_dataset, resolve_dataset
from geocomponents.descriptions.models import (
    DatasetDef,
    DerivedAreas,
    DerivedHoles,
    ResolvedDataset,
    ResolvedField,
)
from geocomponents.schema import postgis
from geocomponents.schema.build import build_schema_plan
from geocomponents.schema.functions import function_statements
from geocomponents.schema.plan import (
    OPERATIONS,
    READ_OPS,
    DerivedPlan,
    DerivedRolePlan,
    GeometryColumnPlan,
)
from geocomponents.schema.sql_identifiers import identifier

WGS84_SRID = 4326
TOPOLOGY_FIXTURE = Path(__file__).parent / "fixtures" / "topology_fixture.yaml"


def _make_dataset(
    *,
    fields: list[ResolvedField] | None = None,
    server_managed_paths: dict[str, str] | None = None,
    id_path: tuple[str, ...] | None = None,
) -> ResolvedDataset:
    """The simple fixture's plain collection as ``x.c`` with the given fields."""
    simple = resolve_dataset(DatasetDef.model_validate(expected_simple_description()))
    collection = replace(
        simple.collections[1],
        name="c",
        fields=tuple(fields or []),
        server_managed_paths=server_managed_paths or {},
        id_path=id_path,
    )
    return replace(simple, name="x", collections=(collection,))


def _topology_plan():
    return build_schema_plan(resolve_dataset(load_dataset(TOPOLOGY_FIXTURE)))


def test_derived_plan_names_its_geometry_and_target_geometries():
    surface2 = next(
        c for c in _topology_plan().collections if c.collection_name == "surface2"
    )
    assert surface2.derived == DerivedPlan(
        rule="footprint",
        geometry="area",
        required=False,
        areas=DerivedAreas.MANY,
        holes=DerivedHoles.FORBIDDEN,
        one_of=(
            (
                DerivedRolePlan(
                    property="boundedByOuter",
                    target_collection="border1",
                    target_table="topology.border1",
                    target_geometry="line",
                ),
            ),
        ),
    )


def test_derived_geometry_column_is_nullable_and_read_only_even_when_required():
    surface = _topology_plan().collections[0]
    assert surface.derived.required is True
    assert surface.table.geometries == (
        GeometryColumnPlan("area", "MultiPolygon", 4326, nullable=True, writable=False),
    )


def _simple_plan():
    return build_schema_plan(resolved_dataset(SIMPLE_DATASET))


def _plain(plan):
    return next(c for c in plan.collections if c.collection_name == PLAIN)


def test_dataset_maps_to_schema_and_collections_to_tables():
    plan = _simple_plan()
    assert (
        plan.schema_name,
        [(c.collection_name, c.table.qualified) for c in plan.collections],
    ) == (
        SIMPLE_DATASET,
        [
            (WITH_ID, f"{SIMPLE_DATASET}.{WITH_ID}"),
            (PLAIN, f"{SIMPLE_DATASET}.{PLAIN}"),
            ("multi_geometry", f"{SIMPLE_DATASET}.multi_geometry"),
        ],
    )


def test_topology_collection_plans_write_operations_too():
    note = next(
        c for c in _topology_plan().collections if c.collection_name == "NotatÅ"
    )
    # Topology collections still need public dispatch gating.
    # Internal functions exists for use in transactions
    assert note.feature_model == "topology"
    assert set(note.functions) == set(READ_OPS) | {
        "create",
        "replace",
        "update",
        "delete",
    }


def test_standard_columns_and_geometry_present():
    table = _plain(_simple_plan()).table
    assert (
        [col.name for col in table.columns],
        table.id_column,
        table.geometries,
    ) == (
        ["id", "feltØ", "egenskaper"],
        "id",
        (GeometryColumnPlan("line", "LineString", WGS84_SRID),),
    )


def test_relationships_become_association_role_rows():
    rows = [
        (r.source_collection, r.property, r.target_collection)
        for r in _topology_plan().association_role_rows
    ]
    assert rows == [
        ("surface", "boundedByOuter", "border1"),
        ("surface", "boundedByShared", "border2"),
        ("surface", "describedByNote", "NotatÅ"),
        ("surface", "boundedByConditional", "border4"),
        ("surface2", "boundedByOuter", "border1"),
    ]


def test_internal_function_names_are_private_and_per_operation():
    plain = _plain(_simple_plan())
    assert set(plain.functions) == set(OPERATIONS)
    # Internal (private) names live in the dataset schema, prefixed with '_'.
    assert plain.functions["items"] == f"{SIMPLE_DATASET}._{PLAIN}_items"


def test_pgcrypto_extension_declared_for_gen_random_uuid():
    """PG <= 12 lacks ``gen_random_uuid()`` in core; declaring pgcrypto keeps
    the id column default portable across PG versions."""
    stmts = postgis.table_statements(_simple_plan())
    assert any("create extension if not exists pgcrypto" in s for s in stmts)


def test_every_geometry_gets_its_own_column_and_gist_index(simple_description):
    simple_description["srid"] = 25832
    simple_description["collections"][0]["primary_geometry"] = "area"
    simple_description["collections"][0]["geometries"] = [
        {"name": "area", "type": "MultiPolygon", "has_z": True},
        {"name": "line", "type": "MultiLineString", "has_z": True},
        {"name": "position", "type": "Point", "required": False},
    ]
    plan = build_schema_plan(
        resolve_dataset(DatasetDef.model_validate(simple_description))
    )
    stmts = postgis.table_statements(plan)
    table = next(
        s
        for s in stmts
        if s.startswith('create table if not exists "EksempelDatasett"."with_id"')
    )
    assert table.splitlines()[-4:] == [
        '  "area" geometry(MultiPolygonZ, 25832) not null,',
        '  "line" geometry(MultiLineStringZ, 25832) not null,',
        '  "position" geometry(Point, 25832)',
        ")",
    ]
    assert [s for s in stmts if "using gist" in s and '"with_id"' in s] == [
        'create index if not exists "with_id_geometry_0_idx" '
        'on "EksempelDatasett"."with_id" using gist ("area")',
        'create index if not exists "with_id_geometry_1_idx" '
        'on "EksempelDatasett"."with_id" using gist ("line")',
        'create index if not exists "with_id_geometry_2_idx" '
        'on "EksempelDatasett"."with_id" using gist ("position")',
    ]


# --------------------------------------------------------------------------
# FK constraint names must fit PG's 63-char NAMEDATALEN
# --------------------------------------------------------------------------
def test_fk_constraint_name_natural_when_short():
    """Common case: the human-readable ``<t>_<c>_fkey`` form is used verbatim
    so existing databases keep recognizing pre-applied constraints."""
    assert postgis._fk_constraint_name("source", "target_id") == "source_target_id_fkey"


def test_fk_constraint_name_raises_when_over_63():
    """Worst-case SafeIdentifier lengths (40 + 43) produce an 89-char natural
    name that PG would silently truncate to 63, risking collisions across
    distinct FKs. Fail loudly with an actionable message so the author shortens
    the source names rather than getting an opaque server-side collision."""
    long_table = "t" * 40
    long_column = "c" * 40 + "_id"  # 43 chars
    with pytest.raises(ValueError, match=r"63"):
        postgis._fk_constraint_name(long_table, long_column)


# --------------------------------------------------------------------------
# JSONB column injection metadata (Commit 3)
# --------------------------------------------------------------------------


def test_jsonb_field_with_server_managed_timestamp_iso_sets_write_inject():
    """server_managed timestamp_iso → ColumnPlan.write_inject populated."""
    ds = _make_dataset(
        fields=[
            ResolvedField(
                "identifikasjon",
                "jsonb",
                sub_fields=(
                    ResolvedField("lokalid", "text"),
                    ResolvedField("versjonid", "text"),
                ),
            )
        ],
        server_managed_paths={"identifikasjon.versjonid": "timestamp_iso"},
    )
    plan = build_schema_plan(ds)
    col = next(
        c for c in plan.collections[0].table.columns if c.name == "identifikasjon"
    )
    assert ("versjonid", "now()::text") in col.write_inject
    assert "versjonid" in col.strip_keys


def test_nested_id_path_is_stripped_on_write_and_server_supplied():
    ds = _make_dataset(
        fields=[
            ResolvedField(
                "identifikasjon",
                "jsonb",
                sub_fields=(
                    ResolvedField("lokalid", "text"),
                    ResolvedField("versjonid", "text"),
                ),
            )
        ],
        id_path=("identifikasjon", "lokalid"),
        server_managed_paths={"identifikasjon.versjonid": "timestamp_iso"},
    )
    table = build_schema_plan(ds).collections[0].table
    col = next(c for c in table.columns if c.name == "identifikasjon")
    assert (
        table.id_path,
        col.strip_keys,
        [(f.name, f.server_supplied) for f in col.nested_fields],
    ) == (
        ("identifikasjon", "lokalid"),
        ("versjonid", "lokalid"),
        [("lokalid", True), ("versjonid", True)],
    )


def test_top_level_id_path_has_no_column():
    ds = _make_dataset(
        fields=[ResolvedField("lokalid", "text"), ResolvedField("medium", "text")],
        id_path=("lokalid",),
    )
    table = build_schema_plan(ds).collections[0].table
    assert (table.id_path, [c.name for c in table.columns]) == (
        ("lokalid",),
        ["id", "medium"],
    )


def test_non_jsonb_field_has_no_injection_metadata():
    """A plain scalar field must not accidentally pick up injection metadata."""
    ds = _make_dataset(
        fields=[ResolvedField("medium", "text")],
    )
    plan = build_schema_plan(ds)
    col = next(c for c in plan.collections[0].table.columns if c.name == "medium")
    assert col.strip_keys == ()
    assert col.write_inject == ()


# --------------------------------------------------------------------------
# IndexPlan generation (Commit 3)
# --------------------------------------------------------------------------


def test_indexable_sub_field_of_jsonb_produces_functional_index():
    """indexable:True on a JSONB sub-field → functional IndexPlan in TablePlan.indexes."""
    ds = _make_dataset(
        fields=[
            ResolvedField(
                "identifikasjon",
                "jsonb",
                sub_fields=(ResolvedField("lokalid", "text", indexable=True),),
            )
        ],
    )
    plan = build_schema_plan(ds)
    exprs = [idx.expression for idx in plan.collections[0].table.indexes]
    assert any("identifikasjon" in e and "lokalid" in e for e in exprs)


def test_indexable_scalar_field_produces_regular_index():
    """indexable:True on a scalar field → IndexPlan with the column name."""
    ds = _make_dataset(
        fields=[ResolvedField("medium", "text", indexable=True)],
    )
    plan = build_schema_plan(ds)
    exprs = [idx.expression for idx in plan.collections[0].table.indexes]
    assert any("medium" in e for e in exprs)


def test_non_indexable_scalar_field_produces_no_extra_index():
    """indexable:False (default) on a scalar field → no IndexPlan."""
    ds = _make_dataset(
        fields=[ResolvedField("medium", "text", indexable=False)],
    )
    plan = build_schema_plan(ds)
    exprs = [idx.expression for idx in plan.collections[0].table.indexes]
    assert not any("medium" in e for e in exprs)


def test_parent_level_indexable_on_jsonb_does_not_produce_index():
    """indexable on the parent object field itself is ignored; only sub-fields matter."""
    ds = _make_dataset(
        fields=[
            ResolvedField(
                "identifikasjon",
                "jsonb",
                indexable=True,  # parent marked, not the sub-field
                sub_fields=(ResolvedField("lokalid", "text", indexable=False),),
            )
        ],
    )
    plan = build_schema_plan(ds)
    exprs = [idx.expression for idx in plan.collections[0].table.indexes]
    assert not any("identifikasjon" in e for e in exprs)


# --------------------------------------------------------------------------
# codelist_values flow to ColumnPlan (Commit 5 prerequisite)
# --------------------------------------------------------------------------


def test_codelist_values_flow_from_resolved_field_to_column_plan():
    """Suspect: codelist_values on ResolvedField must reach ColumnPlan unchanged
    so the SQL generator can emit validation without re-reading descriptions."""
    ds = _make_dataset(
        fields=[ResolvedField("medium", "text", codelist_values=("ASFALT", "GRUS"))],
    )
    plan = build_schema_plan(ds)
    col = next(c for c in plan.collections[0].table.columns if c.name == "medium")
    assert col.codelist_values == ("ASFALT", "GRUS")


# --------------------------------------------------------------------------
# Scalar server_managed → server_write_expr on ColumnPlan (Commit 8a)
# --------------------------------------------------------------------------


def test_scalar_server_managed_timestamp_iso_sets_server_write_expr():
    """Pre-code suspect: a single-segment server_managed path with token
    timestamp_iso must produce server_write_expr='now()' on the ColumnPlan,
    indicating the column is server-computed and must not use client input."""
    ds = _make_dataset(
        fields=[ResolvedField("oppdateringsdato", "timestamp", required=True)],
        server_managed_paths={"oppdateringsdato": "timestamp_iso"},
    )
    plan = build_schema_plan(ds)
    col = next(
        c for c in plan.collections[0].table.columns if c.name == "oppdateringsdato"
    )
    assert col.server_write_expr == "now()"


def test_scalar_without_server_managed_has_no_server_write_expr():
    """Suspect: a plain scalar field not in server_managed must have
    server_write_expr=None so it stays in the writable set."""
    ds = _make_dataset(
        fields=[ResolvedField("datafangstdato", "date", required=True)],
    )
    plan = build_schema_plan(ds)
    col = next(
        c for c in plan.collections[0].table.columns if c.name == "datafangstdato"
    )
    assert col.server_write_expr is None


# --------------------------------------------------------------------------
# postgis: extra index DDL from IndexPlan (Commit 4)
# --------------------------------------------------------------------------


def _stmts_for_indexable_dataset() -> list[str]:
    ds = _make_dataset(
        fields=[
            ResolvedField("medium", "text", indexable=True),
            ResolvedField(
                "identifikasjon",
                "jsonb",
                sub_fields=(ResolvedField("lokalid", "text", indexable=True),),
            ),
        ],
    )
    return postgis.table_statements(build_schema_plan(ds))


def test_indexable_scalar_produces_index_statement_in_ddl():
    stmts = _stmts_for_indexable_dataset()
    assert any('"medium"' in s and "create" in s and "index" in s for s in stmts)


def test_indexable_jsonb_sub_field_produces_functional_index_statement():
    stmts = _stmts_for_indexable_dataset()
    assert any("identifikasjon" in s and "lokalid" in s and "index" in s for s in stmts)


def test_extra_index_statement_uses_if_not_exists():
    stmts = _stmts_for_indexable_dataset()
    extra = [s for s in stmts if "medium" in s and "index" in s]
    assert extra, "expected at least one index statement for 'medium'"
    assert all("if not exists" in s for s in extra)


def test_extra_index_statement_uses_qualified_table_name():
    stmts = _stmts_for_indexable_dataset()
    extra = [s for s in stmts if "medium" in s and "index" in s]
    assert all('"x"."c"' in s for s in extra)


def _long_derived_dataset():
    dataset = resolve_dataset(load_dataset(TOPOLOGY_FIXTURE))
    surface = dataset.collections[0]
    long_surface = replace(surface, name="x" * 40)
    assert len(long_surface.name.encode("utf-8")) == 40
    return replace(dataset, collections=(long_surface, *dataset.collections[1:]))


def test_generated_topology_function_names_fit_postgresql_byte_limit():
    plan = build_schema_plan(_long_derived_dataset())
    with pytest.raises(ValueError, match="63 bytes"):
        function_statements(plan)


def test_apply_schema_checks_function_names_before_database_changes(monkeypatch):
    monkeypatch.setattr(cli, "_load_datasets", lambda: [_long_derived_dataset()])
    monkeypatch.setattr(
        cli.config,
        "database_dsn",
        lambda: pytest.fail("attempted database connection before name validation"),
    )
    with pytest.raises(ValueError, match="63 bytes"):
        cli.apply_schema()


def test_sql_identifier_renderer_enforces_postgresql_byte_limit():
    assert identifier("æ" * 31 + "a") == f'"{"æ" * 31}a"'
    with pytest.raises(ValueError, match="63 bytes"):
        identifier("æ" * 32)


def test_no_extra_index_statements_when_indexes_empty():
    ds = _make_dataset(fields=[ResolvedField("medium", "text")])
    stmts = postgis.table_statements(build_schema_plan(ds))
    # Only the always-present geometry index should appear; no extra ones.
    extra = [s for s in stmts if "medium" in s and "index" in s]
    assert not extra
