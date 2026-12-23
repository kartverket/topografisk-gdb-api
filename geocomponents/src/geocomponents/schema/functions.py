"""Generate + apply the database functions.

Two layers, mirroring the DB/API contract decision:

* **Dispatch layer** (``ogc.feature_*``) — a *fixed*, generic set of functions
  the API calls with OGC identifiers ``(dataset, collection)`` as arguments. It
  is written once, lists no datasets, and routes by naming convention to the
  internal functions via dynamic SQL. **This is the only thing the API names.**
* **Internal functions** (``<dataset>._<collection>_<op>``) — generated per
  collection from the description. They do the actual reading/writing and shape
  feature content to/from GeoJSON. Their names are a DB-internal detail and
  never reach the API.

Feature shaping lives here; OGC hypermedia links / paging envelopes do not
(those depend on the API mount path and are added by pygeoapi).
"""
# ruff: noqa: S608 - This module *generates* SQL DDL; every interpolated value is
# an identifier from the SchemaPlan (schema/table/column/function names + SRID),
# derived from the validated dataset descriptions. Not subject to SQL-injection

from __future__ import annotations

from pathlib import Path

import psycopg

from geocomponents.schema import schema_rules
from geocomponents.schema.plan import (
    DISPATCH_SCHEMA,
    CollectionPlan,
    CollectionRolePlan,
    ColumnPlan,
    GeometryColumnPlan,
    NestedFieldPlan,
    SchemaPlan,
    TablePlan,
)
from geocomponents.schema.sql_identifiers import identifier, qualified

_SCHEMA_DIR = Path(__file__).resolve().parent


def _quote_key(name: str) -> str:
    """Escape single quotes so ``name`` can be embedded in a SQL literal.

    Defense-in-depth: description names cannot contain quotes, but hand-built
    plans (e.g. tests) can bypass validation.
    """
    return name.replace("'", "''")


# ==========================================================================
# Dispatch layer (fixed; generated once, independent of any dataset)
# ==========================================================================
def topogdb_statements() -> list[str]:
    """The fixed PostGIS helper objects under ``topogdb`` applied once per DB."""
    return [(_SCHEMA_DIR / "topogdb_functions.sql").read_text(encoding="utf-8")]


def apply_topogdb(conn: psycopg.Connection) -> None:
    """Create the fixed ``topogdb`` schema objects used by dataset functions."""
    conn.execute("drop schema if exists topogdb cascade")
    for stmt in topogdb_statements():
        conn.execute(stmt)
    conn.commit()


def dispatch_statements() -> list[str]:
    """The stable ``ogc.feature_*`` entrypoints the API calls.

    Each routes to ``<dataset>._<collection>_<op>`` by convention using dynamic
    SQL, so adding a dataset never requires changing the dispatcher.
    """

    s = DISPATCH_SCHEMA

    def _write_dispatch_statement(
        operation: str,
        *,
        args: tuple[tuple[str, str], ...],
        result_type: str,
        takes_content: bool = True,
    ) -> str:
        if takes_content:
            # The SRID of the feature's coordinates; null means the storage CRS.
            args = (*args, ("content_crs", "integer"))
        args_sql = ", ".join(
            f"{name} {sql_type}" + (" default null" if name == "content_crs" else "")
            for name, sql_type in args
        )
        call_sql = ", ".join(f"${idx}" for idx, _ in enumerate(args, start=1))
        using_sql = ", ".join(name for name, _ in args)
        return f"""\
create or replace function {s}.feature_{operation}(dataset text, collection text, {args_sql})
returns {result_type} language plpgsql as $disp$
declare result {result_type};
begin
    execute format('select %I.%I({call_sql})', dataset, '_' || collection || '_{operation}')
        into result using {using_sql};
    return result;
end;
$disp$"""

    def _comment_statement(signature: str, text: str) -> str:
        return f"comment on function {s}.{signature} is $$" + text + "$$"

    return [
        f"create schema if not exists {s}",
        f"""\
create or replace function {s}.feature_items(
    dataset text, collection text,
    bbox float8[] default null, lim int default 10, off int default 0,
    with_matched boolean default true, crs integer default null)
returns jsonb language plpgsql stable as $disp$
declare result jsonb;
begin
  execute format('select %I.%I($1, $2, $3, $4, $5)', dataset, '_' || collection || '_items')
    into result using bbox, lim, off, with_matched, crs;
  return result;
end;
$disp$""",
        f"""\
create or replace function {s}.feature_item(
    dataset text, collection text, fid uuid, crs integer default null)
returns jsonb language plpgsql stable as $disp$
declare result jsonb;
begin
  execute format('select %I.%I($1, $2)', dataset, '_' || collection || '_item')
    into result using fid, crs;
  return result;
end;
$disp$""",
        _write_dispatch_statement(
            "create",
            args=(("feature", "jsonb"),),
            result_type="uuid",
        ),
        _write_dispatch_statement(
            "replace",
            args=(("fid", "uuid"), ("feature", "jsonb")),
            result_type="boolean",
        ),
        _write_dispatch_statement(
            "update",
            args=(("fid", "uuid"), ("feature", "jsonb")),
            result_type="boolean",
        ),
        _write_dispatch_statement(
            "delete",
            args=(("fid", "uuid"),),
            result_type="boolean",
            takes_content=False,
        ),
        _comment_statement(
            "feature_items(text, text, float8[], integer, integer, boolean, integer)",
            "Return a GeoJSON FeatureCollection for one dataset collection. "
            "bbox is in the storage CRS; geometries are returned in the crs SRID, or the storage CRS when crs is NULL. "
            "Precondition: dataset and collection must resolve to generated read functions. "
            "Returns a jsonb FeatureCollection. "
            "Raises if the generated read function is missing.",
        ),
        _comment_statement(
            "feature_item(text, text, uuid, integer)",
            "Return one GeoJSON Feature for a dataset collection id. "
            "Geometries are returned in the crs SRID, or the storage CRS when crs is NULL. "
            "Precondition: dataset and collection must resolve to generated read functions. "
            "Returns a jsonb Feature, or NULL when the id is absent. "
            "Raises if the generated read function is missing.",
        ),
        _comment_statement(
            "feature_create(text, text, jsonb, integer)",
            "Create one feature through the generated per-collection writer. "
            "Geometries are read in the content_crs SRID, or the storage CRS when content_crs is NULL. "
            "Precondition: dataset and collection must resolve to a collection with a generated create function. "
            "Returns the new uuid. "
            "Raises class 42 for unknown dataset or broken deployment.",
        ),
        _comment_statement(
            "feature_replace(text, text, uuid, jsonb, integer)",
            "Replace one feature through the generated per-collection writer. "
            "Geometries are read in the content_crs SRID, or the storage CRS when content_crs is NULL. "
            "Precondition: dataset and collection must resolve to a collection with a generated replace function. "
            "Returns true when a matching feature was replaced. "
            "Raises class 42 for unknown dataset or broken deployment.",
        ),
        _comment_statement(
            "feature_update(text, text, uuid, jsonb, integer)",
            "Patch one feature through the generated per-collection writer. "
            "Geometries are read in the content_crs SRID, or the storage CRS when content_crs is NULL. "
            "Precondition: dataset and collection must resolve to a collection with a generated update function. "
            "Returns true when a matching feature was updated. "
            "Raises class 42 for unknown dataset or broken deployment.",
        ),
        _comment_statement(
            "feature_delete(text, text, uuid)",
            "Delete one feature through the generated per-collection writer. "
            "Precondition: dataset and collection must resolve to a collection with a generated delete function. "
            "Returns true when a matching feature was deleted. "
            "Raises P0001 while other features still link to it; update those sources first. "
            "Raises class 42 for unknown dataset or broken deployment.",
        ),
        (_SCHEMA_DIR / "collection_schemas.sql").read_text(encoding="utf-8"),
    ]


def apply_dispatch(conn: psycopg.Connection) -> None:
    """Create the ``ogc.feature_*`` dispatch functions the API calls into."""
    conn.execute("drop schema if exists ogc cascade")
    for stmt in dispatch_statements():
        conn.execute(stmt)
    conn.commit()


# ==========================================================================
# Internal per-collection functions (generated from the description)
# ==========================================================================
def _server_write_columns(table: TablePlan) -> list[ColumnPlan]:
    """Columns whose values are computed by the server, not read from the feature."""
    return [c for c in table.property_columns if c.server_write_expr]


def _scalar_properties_object(table: TablePlan, alias: str) -> str:
    row_id = f'{alias}."{table.id_column}"::text'
    id_path = table.id_path or ()
    pairs = []
    if len(id_path) == 1:
        pairs.append(f"'{_quote_key(id_path[0])}', {row_id}")
    for col in table.property_columns:
        val = f'{alias}."{col.name}"'
        if id_path[:-1] == (col.name,):
            val = (
                f"({val} || jsonb_build_object('{_quote_key(id_path[-1])}', {row_id}))"
            )
        pairs.append(f"'{_quote_key(col.name)}', {val}")
    pairs.extend(
        f"'{_quote_key(geom.name)}', {_geometry_to_geojson(geom, alias)}"
        for geom in table.secondary_geometries
    )
    return (
        "jsonb_strip_nulls(jsonb_build_object(\n      "
        + ",\n      ".join(pairs)
        + "\n    ))"
    )


def _association_element_object(role: CollectionRolePlan, target_id_sql: str) -> str:
    return (
        "jsonb_build_object("
        f"'featuretype', '{_quote_key(role.target_collection)}', "
        f"'{_quote_key(role.id_leaf)}', {target_id_sql}::text)"
    )


def _association_properties_object(plan: CollectionPlan, source_id_sql: str) -> str:
    if not plan.roles:
        return "'{}'::jsonb"

    selects = []
    for role in plan.roles:
        selects.append(
            "      select "
            f"'{_quote_key(role.property)}'::text as property, "
            "jsonb_agg("
            + _association_element_object(role, "a.target_id")
            + " order by a.target_id) as refs\n"
            f"      from {identifier(plan.table.schema)}.association a\n"
            f"      where a.source_collection = '{_quote_key(plan.collection_name)}'\n"
            f"        and a.source_id = {source_id_sql}\n"
            f"        and a.property = '{_quote_key(role.property)}'\n"
            "      having count(*) > 0"
        )
    union_sql = "\n      union all\n".join(selects)
    return (
        "coalesce((\n"
        "      select jsonb_object_agg(property, refs)\n"
        "      from (\n"
        f"{union_sql}\n"
        "      ) link_props\n"
        "    ), '{}'::jsonb)"
    )


def _properties_object(
    plan: CollectionPlan | TablePlan, alias: str, assoc_expr: str | None = None
) -> str:
    if isinstance(plan, TablePlan):
        return _scalar_properties_object(plan, alias)

    props = _scalar_properties_object(plan.table, alias)
    if assoc_expr is None:
        assoc_expr = _association_properties_object(plan, f'{alias}."{plan.id_field}"')
    return f"({props} || coalesce({assoc_expr}, '{{}}'::jsonb))"


def _feature_object(
    plan: CollectionPlan, alias: str, assoc_expr: str | None = None
) -> str:
    table = plan.table
    return (
        "jsonb_build_object(\n"
        "    'type', 'Feature',\n"
        f"    'id', {alias}.\"{table.id_column}\",\n"
        f"    'geometry', {_geometry_to_geojson(table.geometry(table.primary_geometry), alias)},\n"
        f"    'properties', {_properties_object(plan, alias, assoc_expr)}\n"
        "  )"
    )


def _requested_srid(geom: GeometryColumnPlan) -> str:
    """The SRID named by the function's ``crs`` argument; null means storage."""
    return f"coalesce(crs, {geom.srid})"


def _geometry_to_geojson(geom: GeometryColumnPlan, alias: str) -> str:
    # options 0: no legacy GeoJSON "crs" member; Content-Crs names the CRS.
    return (
        f'ST_AsGeoJSON(ST_Transform({alias}."{geom.name}", '
        f"{_requested_srid(geom)}), 9, 0)::jsonb"
    )


def _geometry_input(geom: GeometryColumnPlan, primary_geometry: str) -> str:
    """Where a geometry sits in an incoming GeoJSON feature."""
    if geom.name == primary_geometry:
        return "feature->'geometry'"
    return f"feature->'properties'->'{_quote_key(geom.name)}'"


def _geometry_supplied(geom: GeometryColumnPlan, primary_geometry: str) -> str:
    """True when the incoming feature has the geometry's member, even if null."""
    if geom.name == primary_geometry:
        return "feature ? 'geometry'"
    return f"coalesce(feature->'properties' ? '{_quote_key(geom.name)}', false)"


def _geom_from_feature(geom: GeometryColumnPlan, primary_geometry: str) -> str:
    value = _geometry_input(geom, primary_geometry)
    stored = (
        f"case when jsonb_typeof({value}) = 'object' "
        f"then topogdb.geometry_from_geojson({value}, "
        f"{_requested_srid(geom)}, {geom.srid}) "
        "else null end"
    )
    if geom.has_z:
        # Accept 2D GeoJSON into *Z columns (missing Z becomes 0).
        return f"ST_Force3D({stored})"
    return stored


def _prop_read(col: ColumnPlan) -> str:
    """SQL expression that extracts one property from the incoming feature JSON.

    For JSONB columns this applies the server-managed transforms: strips
    declared keys (e.g. the id path key the client must not persist)
    and injects write-time computed values (e.g. ISO timestamps).
    For scalar columns it does the original ->>'key'::type cast.
    """
    if col.sql_type == "jsonb":
        expr = f"feature->'properties'->'{_quote_key(col.name)}'"
        for key in col.strip_keys:
            # Remove server-managed sub-keys; #- takes a text-array path.
            expr = f"({expr} #- '{{{_quote_key(key)}}}')"
        for key, sql_expr in col.write_inject:
            expr = f"({expr} || jsonb_build_object('{_quote_key(key)}', {sql_expr}))"
        return expr
    return f"(feature->'properties'->>'{_quote_key(col.name)}')::{col.sql_type}"


def _enum_checks(writable: list[ColumnPlan], *, guarded_by_presence: bool) -> list[str]:
    """IF blocks that raise P0001 when a codelist field has an invalid value."""
    checks: list[str] = []
    for col in writable:
        if not col.codelist_values:
            continue
        key = _quote_key(col.name)
        values_sql = ", ".join(f"'{_quote_key(v)}'" for v in col.codelist_values)
        val_expr = f"feature->'properties'->>'{key}'"
        cond_parts: list[str] = []
        if guarded_by_presence:
            cond_parts.append(f"feature->'properties' ? '{key}'")
        cond_parts.append(f"({val_expr}) is not null")
        cond_parts.append(f"({val_expr}) not in ({values_sql})")
        cond = "\n       and ".join(cond_parts)
        checks.append(
            f"  if {cond} then\n"
            f"    raise exception 'field {col.name}: value % is not a valid code',"
            f" ({val_expr}) using errcode = 'P0001';\n"
            f"  end if;"
        )
    return checks


def _length_checks(
    writable: list[ColumnPlan], *, guarded_by_presence: bool
) -> list[str]:
    checks: list[str] = []
    for col in writable:
        if col.max_length is None:
            continue
        key = _quote_key(col.name)
        value_expr = f"feature->'properties'->>'{key}'"
        presence = (
            f"feature->'properties' ? '{key}' and " if guarded_by_presence else ""
        )
        checks.append(
            f"  if {presence}char_length({value_expr}) > {col.max_length} then\n"
            f"    raise exception 'field {col.name}: exceeds max_length {col.max_length}' "
            "using errcode = 'P0001';\n"
            "  end if;"
        )
    return checks


def _json_value_expr(parent_expr: str, key: str) -> str:
    return f"({parent_expr}->'{_quote_key(key)}')"


def _nested_field_checks(
    field: NestedFieldPlan, *, parent_expr: str, parent_path: str
) -> list[str]:
    key = _quote_key(field.name)
    path = f"{parent_path}.{field.name}"
    value_expr = _json_value_expr(parent_expr, field.name)
    checks: list[str] = []

    if field.required and not field.server_supplied:
        checks.append(
            f"  if not ({parent_expr} ? '{key}') "
            f"or jsonb_typeof({value_expr}) = 'null' then\n"
            f"    raise exception 'field {path}: required value is missing' "
            "using errcode = 'P0001';\n"
            "  end if;"
        )

    expected_json_type = {
        "text": "string",
        "date": "string",
        "timestamp": "string",
        "timestamptz": "string",
        "uuid": "string",
        "integer": "number",
        "double precision": "number",
        "boolean": "boolean",
        "jsonb": "object",
    }.get(field.sql_type)
    if expected_json_type is None:
        if field.sql_type.startswith("varchar("):
            expected_json_type = "string"
        else:
            raise ValueError(f"unknown nested field SQL type: {field.sql_type}")
    checks.append(
        f"  if {parent_expr} ? '{key}' "
        f"and jsonb_typeof({value_expr}) not in ('null', '{expected_json_type}') then\n"
        f"    raise exception 'field {path}: expected {expected_json_type}' "
        "using errcode = 'P0001';\n"
        "  end if;"
    )
    if field.max_length is not None:
        checks.append(
            f"  if jsonb_typeof({value_expr}) = 'string' "
            f"and char_length({value_expr} #>> '{{}}') > {field.max_length} then\n"
            f"    raise exception 'field {path}: exceeds max_length {field.max_length}' "
            "using errcode = 'P0001';\n"
            "  end if;"
        )

    if field.sql_type == "integer":
        number_text = f"({value_expr} #>> '{{}}')"
        checks.append(
            f"  if jsonb_typeof({value_expr}) = 'number' "
            f"and ({number_text})::numeric <> trunc(({number_text})::numeric) then\n"
            f"    raise exception 'field {path}: expected integer' "
            "using errcode = 'P0001';\n"
            "  end if;"
        )

    if field.codelist_values:
        values_sql = ", ".join(
            f"'{_quote_key(value)}'" for value in field.codelist_values
        )
        checks.append(
            f"  if jsonb_typeof({value_expr}) = 'string' "
            f"and ({value_expr}->>0) not in ({values_sql}) then\n"
            f"    raise exception 'field {path}: value % is not a valid code', "
            f"({value_expr}->>0) using errcode = 'P0001';\n"
            "  end if;"
        )

    if field.fields:
        checks.extend(_nested_object_checks(field.fields, value_expr, path))
    return checks


def _nested_object_checks(
    fields: tuple[NestedFieldPlan, ...], object_expr: str, object_path: str
) -> list[str]:
    declared = ", ".join(f"'{_quote_key(field.name)}'" for field in fields)
    unknown_expr = (
        f"(select key from jsonb_object_keys({object_expr}) as keys(key) "
        f"where key not in ({declared}) limit 1)"
    )
    checks = [
        f"  if jsonb_typeof({object_expr}) = 'object' and {unknown_expr} is not null then\n"
        f"    raise exception 'field {object_path}: undeclared child %', {unknown_expr} "
        "using errcode = 'P0001';\n"
        "  end if;"
    ]
    for field in fields:
        checks.extend(
            _nested_field_checks(
                field, parent_expr=object_expr, parent_path=object_path
            )
        )
    return checks


def _nested_checks(
    writable: list[ColumnPlan], *, guarded_by_presence: bool
) -> list[str]:
    checks: list[str] = []
    for column in writable:
        if not column.nested_fields:
            continue
        key = _quote_key(column.name)
        object_expr = f"feature->'properties'->'{key}'"
        required = (
            ""
            if guarded_by_presence or column.nullable
            else (
                f"  if not feature->'properties' ? '{key}' "
                f"or jsonb_typeof({object_expr}) = 'null' then\n"
                f"    raise exception 'field {column.name}: required value is missing' "
                "using errcode = 'P0001';\n"
                "  end if;\n"
            )
        )
        presence = (
            f"feature->'properties' ? '{key}' and " if guarded_by_presence else ""
        )
        checks.append(
            f"{required}  if {presence}jsonb_typeof({object_expr}) "
            "not in ('object', 'null') then\n"
            f"    raise exception 'field {column.name}: expected object' "
            "using errcode = 'P0001';\n"
            "  end if;"
        )
        nested = _nested_object_checks(column.nested_fields, object_expr, column.name)
        if guarded_by_presence:
            checks.append(
                f"  if feature->'properties' ? '{key}' then\n"
                + "\n".join(nested)
                + "\n  end if;"
            )
        else:
            checks.extend(nested)
    return checks


def _geom_checks(plan: CollectionPlan, *, guarded_by_presence: bool) -> list[str]:
    """IF blocks that raise P0001 when a geometry is missing, invalid, or non-simple."""
    checks: list[str] = []
    primary_geometry = plan.table.primary_geometry
    for geom in plan.table.geometries:
        value = _geometry_input(geom, primary_geometry)
        name = _quote_key(geom.name)
        # GeoJSON always has a geometry member, so complete writes require the
        # primary's; an optional geometry in properties may be left out.
        # PATCH validates a member only when it is supplied.
        if not geom.nullable:
            allowed = "('object')"
        elif geom.name == primary_geometry:
            allowed = "('object', 'null')"
        else:
            allowed = "('object', 'null', 'missing')"
        invalid_type = f"coalesce(jsonb_typeof({value}), 'missing') not in {allowed}"
        if guarded_by_presence:
            supplied = _geometry_supplied(geom, primary_geometry)
            first_condition = f"{supplied} and {invalid_type}"
        else:
            first_condition = invalid_type
        geom_expr = _geom_from_feature(geom, primary_geometry)
        checks.append(
            f"  if {first_condition} then\n"
            f"    raise exception 'missing geometry {name}' using errcode = 'P0001';\n"
            f"  end if;\n"
            f"  if jsonb_typeof({value}) = 'object' then\n"
            f"    if not ST_IsValid({geom_expr}) then\n"
            f"      raise exception 'invalid geometry {name}' using errcode = 'P0001';\n"
            f"    end if;\n"
            f"    if not ST_IsSimple({geom_expr}) then\n"
            f"      raise exception 'non-simple geometry {name}' using errcode = 'P0001';\n"
            f"    end if;\n"
            f"  end if;"
        )
    return checks


def _geometry_write_value(geom: GeometryColumnPlan, primary_geometry: str) -> str:
    """The stored value on create and replace."""
    return _geom_from_feature(geom, primary_geometry)


def _geometry_update_value(geom: GeometryColumnPlan, primary_geometry: str) -> str:
    """The stored value on PATCH: unchanged unless the feature supplies it."""
    return (
        f"case when {_geometry_supplied(geom, primary_geometry)} "
        f'then {_geom_from_feature(geom, primary_geometry)} else "{geom.name}" end'
    )


# ==========================================================================
# Link (association) SQL helpers
# ==========================================================================

import re as _re  # noqa: E402 — kept local; only used by _safe_var_name below


def _safe_var_name(prop: str) -> str:
    """Return a valid plpgsql identifier suffix for a property name."""
    return _re.sub(r"[^a-zA-Z0-9]", "_", prop)


def _link_declare_vars(roles: tuple[CollectionRolePlan, ...]) -> str:
    """DECLARE lines for per-property target-ID arrays."""
    if not roles:
        return ""
    lines = ["  _elem jsonb;", "  _target_id uuid;"]
    for role in roles:
        vname = _safe_var_name(role.property)
        lines.append(f"  _ids_{vname} uuid[] := array[]::uuid[];")
    return "\n".join(lines) + "\n"


def _link_validation_block(role: CollectionRolePlan) -> str:
    """Presence-guarded validation + lookup block for one link property.

    Validates shape, featuretype, identifier key, and target existence.
    Collects target uuids into _ids_<prop>; raises P0001 for duplicates.
    """
    prop = _quote_key(role.property)
    target = _quote_key(role.target_collection)
    id_leaf = _quote_key(role.id_leaf)
    vname = _safe_var_name(role.property)
    return f"""\
  if feature->'properties' ? '{prop}' then
    if jsonb_typeof(feature->'properties'->'{prop}') <> 'array' then
      raise exception 'property {prop}: expected array' using errcode = 'P0001';
    end if;
    for _elem in select value from jsonb_array_elements(
        feature->'properties'->'{prop}') loop
      if jsonb_typeof(_elem) <> 'object' then
        raise exception 'property {prop}: element is not an object'
          using errcode = 'P0001';
      end if;
      if (_elem->>'featuretype') is distinct from '{target}' then
        raise exception 'property {prop}: featuretype % is not {target}',
          coalesce(_elem->>'featuretype', 'null') using errcode = 'P0001';
      end if;
      if not (_elem ? '{id_leaf}') then
        raise exception 'property {prop}: expected identifier key {id_leaf}'
          using errcode = 'P0001';
      end if;
            if pg_input_is_valid(_elem->>'{id_leaf}', 'uuid') is not true then
                raise exception 'field {prop}.{id_leaf}: value % is not a uuid',
                    coalesce(_elem->>'{id_leaf}', 'null') using errcode = 'P0001';
            end if;
      select "id" into _target_id from {qualified(role.target_table)}
        where {role.id_lookup_cond};
      if not found then
        raise exception 'property {prop}: missing_member % not found in {target}',
          coalesce(_elem->>'{id_leaf}', 'null') using errcode = 'P0001';
      end if;
      _ids_{vname} := array_append(_ids_{vname}, _target_id);
    end loop;
    if cardinality(_ids_{vname}) <>
       (select count(distinct x)::int from unnest(_ids_{vname}) t(x)) then
      raise exception 'property {prop}: duplicate target' using errcode = 'P0001';
    end if;
  end if;"""


def _link_write_patch(role: CollectionRolePlan, source: str) -> str:
    """PATCH write: delete + reinsert one property when it is named in the document."""
    prop = _quote_key(role.property)
    vname = _safe_var_name(role.property)
    src = _quote_key(source)
    return f"""\
  if feature->'properties' ? '{prop}' then
    delete from {identifier(role.target_table.rsplit(".", 1)[0], "association")}
      where source_collection = '{src}' and source_id = fid
        and property = '{prop}';
    insert into {identifier(role.target_table.rsplit(".", 1)[0], "association")}
        (source_collection, source_id, property, target_id)
      select '{src}', fid, '{prop}', unnest(_ids_{vname});
  end if;"""


def _link_write_create(role: CollectionRolePlan, source: str) -> str:
    """Write links after INSERT, referencing new_id."""
    prop = _quote_key(role.property)
    vname = _safe_var_name(role.property)
    src = _quote_key(source)
    return f"""\
  if feature->'properties' ? '{prop}' then
    insert into {identifier(role.target_table.rsplit(".", 1)[0], "association")}
        (source_collection, source_id, property, target_id)
      select '{src}', new_id, '{prop}', unnest(_ids_{vname});
  end if;"""


def _link_clear_all(
    roles: tuple[CollectionRolePlan, ...], source: str, schema: str
) -> str:
    """PUT clear: delete all declared link properties for this feature at once."""
    props = ", ".join(f"'{_quote_key(r.property)}'" for r in roles)
    src = _quote_key(source)
    return (
        f"  delete from {identifier(schema)}.association\n"
        f"    where source_collection = '{src}' and source_id = fid\n"
        f"      and property in ({props});"
    )


def _link_write_put(role: CollectionRolePlan, source: str) -> str:
    """PUT write: insert for one property after the bulk clear."""
    prop = _quote_key(role.property)
    vname = _safe_var_name(role.property)
    src = _quote_key(source)
    return f"""\
  if feature->'properties' ? '{prop}' then
    insert into {identifier(role.target_table.rsplit(".", 1)[0], "association")}
        (source_collection, source_id, property, target_id)
      select '{src}', fid, '{prop}', unnest(_ids_{vname});
  end if;"""


def _fn_associations(plan: CollectionPlan) -> str:
    if not plan.roles:
        body = (
            "  select null::text as property, null::text as target_collection, null::uuid as target_id\n"
            "  where false"
        )
    else:
        selects = []
        for role in plan.roles:
            selects.append(
                "  select "
                f"'{_quote_key(role.property)}'::text as property, "
                f"'{_quote_key(role.target_collection)}'::text as target_collection, "
                "a.target_id\n"
                f"  from {identifier(plan.table.schema)}.association a\n"
                f"  where a.source_collection = '{_quote_key(plan.collection_name)}'\n"
                "    and a.source_id = fid\n"
                f"    and a.property = '{_quote_key(role.property)}'"
            )
        body = "\n  union all\n".join(selects) + "\n  order by property, target_id"
    return f"""\
create or replace function {identifier(plan.table.schema, f"_{plan.collection_name}_associations")}(fid uuid)
returns table (property text, target_collection text, target_id uuid)
language sql stable as $func$
{body};
$func$"""


def _fn_item(plan: CollectionPlan) -> str:
    t = plan.table
    return f"""\
create or replace function {qualified(plan.functions["item"])}(fid uuid, crs integer default null)
returns jsonb language sql stable as $func$
    with link_props as (
        select {_association_properties_object(plan, "fid")} as props
    )
    select {_feature_object(plan, "t", "link_props.props")}
  from {qualified(t.qualified)} t
    cross join link_props
  where t."{t.id_column}" = fid;
$func$"""


def _fn_items(plan: CollectionPlan) -> str:
    t = plan.table
    primary = t.geometry(t.primary_geometry)
    links_cte = ""
    links_join = ""
    assoc_expr = "null"
    if plan.roles:
        selects = []
        for role in plan.roles:
            selects.append(
                "    select a.source_id, "
                f"'{_quote_key(role.property)}'::text as property, "
                "jsonb_agg("
                + _association_element_object(role, "a.target_id")
                + " order by a.target_id) as refs\n"
                f"    from {identifier(t.schema)}.association a\n"
                f"    where a.source_collection = '{_quote_key(plan.collection_name)}'\n"
                f"      and a.property = '{_quote_key(role.property)}'\n"
                f'      and a.source_id in (select "{t.id_column}" from page)\n'
                "    group by a.source_id"
            )
        links_cte = (
            ",\n  page_links as (\n"
            "    select source_id, jsonb_object_agg(property, refs) as props\n"
            "    from (\n" + "\n    union all\n".join(selects) + "\n    ) link_rows\n"
            "    group by source_id\n"
            "  )"
        )
        links_join = (
            f'\n         left join page_links l on l.source_id = p."{t.id_column}"'
        )
        assoc_expr = "l.props"
    # numberMatched is optional in OGC Features and costs an extra count over the
    # filtered set, so it is only computed (and only included) when with_matched.
    return f"""\
create or replace function {qualified(plan.functions["items"])}(
    bbox float8[] default null, lim int default 10, off int default 0,
    with_matched boolean default true, crs integer default null)
returns jsonb language sql stable as $func$
  with filtered as (
    select t.* from {qualified(t.qualified)} t
    where bbox is null
       or t."{primary.name}" && ST_MakeEnvelope(bbox[1], bbox[2], bbox[3], bbox[4], {primary.srid})
  ),
    page as (select * from filtered order by "{t.id_column}" offset off limit lim){links_cte}
  select jsonb_build_object(
    'type', 'FeatureCollection',
    'features', coalesce(
      (select jsonb_agg(f) from (
                 select {_feature_object(plan, "p", assoc_expr)} as f from page p{links_join}
       ) sub), '[]'::jsonb),
    'numberReturned', (select count(*) from page)
  ) || case when with_matched
            then jsonb_build_object('numberMatched', (select count(*) from filtered))
            else '{{}}'::jsonb end;
$func$"""


def _id_path_value(table: TablePlan) -> str | None:
    """The incoming text value at the collection's id path, if it has one."""
    if table.id_path is None:
        return None
    *parents, leaf = table.id_path
    expr = "feature->'properties'" + "".join(f"->'{_quote_key(p)}'" for p in parents)
    return f"({expr}->>'{_quote_key(leaf)}')"


def _id_path_guard(table: TablePlan) -> str:
    """On replace/update, a supplied id path value must equal the feature id."""
    value = _id_path_value(table)
    if value is None:
        return ""
    label = _quote_key(".".join(table.id_path))
    return (
        f"  if {value} is not null and {value} <> fid::text then\n"
        f"    raise exception '{label} does not match the feature id' using errcode = 'P0001';\n"
        "  end if;\n"
    )


def _uuid_check(value_expr: str, field_path: str) -> str:
    return (
        f"  if ({value_expr}) is not null "
        f"and pg_input_is_valid(({value_expr}), 'uuid') is not true then\n"
        f"    raise exception 'field {field_path}: value % is not a uuid', "
        f"({value_expr}) using errcode = 'P0001';\n"
        "  end if;"
    )


def _fn_create(plan: CollectionPlan) -> str:
    t = plan.table
    id_value = _id_path_value(t)
    writable = t.writable_columns
    sw = _server_write_columns(t)
    cols = ", ".join(
        [f'"{t.id_column}"']
        + [f'"{g.name}"' for g in t.geometries]
        + [f'"{c.name}"' for c in writable]
        + [f'"{c.name}"' for c in sw]
    )
    if id_value:
        label = _quote_key(".".join(t.id_path))
        id_declare = f"  _id_path_raw text := {id_value};\n"
        id_resolve = (
            "  if (feature->>'id') is not null and _id_path_raw is not null\n"
            "     and (feature->>'id') <> _id_path_raw then\n"
            f"    raise exception 'feature.id and {label} disagree: %, %',\n"
            "      feature->>'id', _id_path_raw using errcode = 'P0001';\n"
            "  end if;\n"
            "  new_id := coalesce((feature->>'id')::uuid, _id_path_raw::uuid, gen_random_uuid());\n"
        )
        id_checks = "\n".join(
            (
                _uuid_check("feature->>'id'", "id"),
                _uuid_check("_id_path_raw", label),
            )
        )
        duplicate_value = "coalesce(feature->>'id', _id_path_raw)"
        id_val = "new_id"
    else:
        id_declare = ""
        id_resolve = ""
        id_checks = _uuid_check("feature->>'id'", "id")
        duplicate_value = "feature->>'id'"
        id_val = "coalesce((feature->>'id')::uuid, gen_random_uuid())"
    vals = ", ".join(
        [id_val]
        + [_geometry_write_value(g, t.primary_geometry) for g in t.geometries]
        + [_prop_read(c) for c in writable]
        + [c.server_write_expr for c in sw]
    )
    validations = [
        id_checks,
        *_enum_checks(writable, guarded_by_presence=False),
        *_length_checks(writable, guarded_by_presence=False),
        *_nested_checks(writable, guarded_by_presence=False),
        *_geom_checks(plan, guarded_by_presence=False),
    ]
    guard_block = ("\n".join(validations) + "\n") if validations else ""
    roles = plan.roles
    declare_extra = _link_declare_vars(roles)
    declare = (
        f"declare new_id uuid;\n{id_declare}{declare_extra}"
        if (id_declare or declare_extra)
        else "declare new_id uuid;"
    )
    link_validate = "\n".join(_link_validation_block(r) for r in roles)
    link_validate_block = (link_validate + "\n") if link_validate else ""
    link_write = "\n".join(_link_write_create(r, plan.collection_name) for r in roles)
    link_write_block = ("\n" + link_write) if link_write else ""
    return f"""\
create or replace function {qualified(plan.functions["create"])}(feature jsonb, crs integer default null)
returns uuid language plpgsql as $func$
{declare}
begin
{guard_block}{link_validate_block}{id_resolve}  begin
        insert into {qualified(t.qualified)} ({cols})
        values ({vals})
        returning "{t.id_column}" into new_id;
    exception
        when unique_violation then
            raise exception 'duplicate identifier %', {duplicate_value}
                using errcode = 'P0001';
    end;{link_write_block}
  return new_id;
end;
$func$"""


def _fn_replace(plan: CollectionPlan) -> str:
    t = plan.table
    roles = plan.roles
    writable = t.writable_columns
    sw = _server_write_columns(t)
    sets = [
        f'"{g.name}" = {_geometry_write_value(g, t.primary_geometry)}'
        for g in t.geometries
    ]
    sets += [f'"{c.name}" = {_prop_read(c)}' for c in writable]
    sets += [f'"{c.name}" = {c.server_write_expr}' for c in sw]
    set_clause = ",\n      ".join(sets)
    validations = [
        *_enum_checks(writable, guarded_by_presence=False),
        *_length_checks(writable, guarded_by_presence=False),
        *_nested_checks(writable, guarded_by_presence=False),
        *_geom_checks(plan, guarded_by_presence=False),
    ]
    guard_block = ("\n".join(validations) + "\n") if validations else ""
    id_guard = _id_path_guard(t)
    declare_extra = _link_declare_vars(roles)
    declare_block = ("declare\n" + declare_extra) if declare_extra else ""
    link_validate = "\n".join(_link_validation_block(r) for r in roles)
    link_validate_block = (link_validate + "\n") if link_validate else ""
    link_clear = (
        (_link_clear_all(roles, plan.collection_name, t.schema) + "\n") if roles else ""
    )
    link_inserts = "\n".join(_link_write_put(r, plan.collection_name) for r in roles)
    link_inserts_block = (link_inserts + "\n") if link_inserts else ""
    return (
        f"""\
create or replace function {qualified(plan.functions["replace"])}(fid uuid, feature jsonb, crs integer default null)
returns boolean language plpgsql as $func$
{declare_block}
begin
{guard_block}{id_guard}{link_validate_block}  update {qualified(t.qualified)} set
      {set_clause}
  where "{t.id_column}" = fid;
  if not found then return false; end if;
{link_clear}{link_inserts_block}  return true;
end;
$func$"""
        if roles
        else f"""\
create or replace function {qualified(plan.functions["replace"])}(fid uuid, feature jsonb, crs integer default null)
returns boolean language plpgsql as $func$
begin
{guard_block}{id_guard}  update {qualified(t.qualified)} set
      {set_clause}
  where "{t.id_column}" = fid;
  return found;
end;
$func$"""
    )


def _fn_update(plan: CollectionPlan) -> str:
    """Partial update: only keys present in the incoming feature change."""
    t = plan.table
    roles = plan.roles
    writable = t.writable_columns
    sw = _server_write_columns(t)
    sets = [
        f'"{g.name}" = {_geometry_update_value(g, t.primary_geometry)}'
        for g in t.geometries
    ]
    for c in writable:
        sets.append(
            f"\"{c.name}\" = case when feature->'properties' ? '{_quote_key(c.name)}' "
            f'then {_prop_read(c)} else "{c.name}" end'
        )
    # server_write columns are always refreshed on any write, unconditionally.
    sets += [f'"{c.name}" = {c.server_write_expr}' for c in sw]
    set_clause = ",\n      ".join(sets)
    validations = [
        *_enum_checks(writable, guarded_by_presence=True),
        *_length_checks(writable, guarded_by_presence=True),
        *_nested_checks(writable, guarded_by_presence=True),
        *_geom_checks(plan, guarded_by_presence=True),
    ]
    guard_block = ("\n".join(validations) + "\n") if validations else ""
    id_guard = _id_path_guard(t)
    declare_extra = _link_declare_vars(roles)
    declare_block = ("declare\n" + declare_extra) if declare_extra else ""
    link_validate = "\n".join(_link_validation_block(r) for r in roles)
    link_validate_block = (link_validate + "\n") if link_validate else ""
    link_patch = "\n".join(_link_write_patch(r, plan.collection_name) for r in roles)
    link_patch_block = (link_patch + "\n") if link_patch else ""
    return (
        f"""\
create or replace function {qualified(plan.functions["update"])}(fid uuid, feature jsonb, crs integer default null)
returns boolean language plpgsql as $func$
{declare_block}
begin
{guard_block}{id_guard}{link_validate_block}  update {qualified(t.qualified)} set
      {set_clause}
  where "{t.id_column}" = fid;
  if not found then return false; end if;
{link_patch_block}  return true;
end;
$func$"""
        if roles
        else f"""\
create or replace function {qualified(plan.functions["update"])}(fid uuid, feature jsonb, crs integer default null)
returns boolean language plpgsql as $func$
begin
{guard_block}{id_guard}  update {qualified(t.qualified)} set
      {set_clause}
  where "{t.id_column}" = fid;
  return found;
end;
$func$"""
    )


def _fn_delete(plan: CollectionPlan, *, linked_to: bool = False) -> str:
    """``linked_to``: some relationship targets this collection, so a feature
    still referenced by another feature's links must not be deleted.
    """
    t = plan.table
    src = _quote_key(plan.collection_name)
    link_delete = (
        (
            f"  delete from {identifier(t.schema)}.association\n"
            f"    where source_collection = '{src}' and source_id = fid;\n"
        )
        if plan.roles
        else ""
    )
    # Runs after the feature's own links are removed, so self-links do not block.
    target_guard = (
        f"""\
  select string_agg(
           format('%s.%s (%s)', a.source_collection, a.property, a.source_id),
           ', ' order by a.source_collection, a.property, a.source_id)
    into _sources
    from {identifier(t.schema)}.association a
    join {identifier(t.schema)}.association_role r
      on r.source_collection = a.source_collection and r.property = a.property
   where r.target_collection = '{src}' and a.target_id = fid;
  if _sources is not null then
    raise exception '% % is still linked from %; update the source first',
      '{src}', fid, _sources using errcode = 'P0001';
  end if;
"""
        if linked_to
        else ""
    )
    declare = "declare\n  _sources text;\n" if linked_to else ""
    return f"""\
create or replace function {qualified(plan.functions["delete"])}(fid uuid)
returns boolean language plpgsql as $func$
{declare}begin
{link_delete}{target_guard}  delete from {qualified(t.qualified)} where "{t.id_column}" = fid;
  return found;
end;
$func$"""


_BUILDER_BY_OP = {
    "items": _fn_items,
    "item": _fn_item,
    "create": _fn_create,
    "replace": _fn_replace,
    "update": _fn_update,
}


def function_statements(plan: SchemaPlan) -> list[str]:
    stmts: list[str] = []
    targets = {row.target_collection for row in plan.association_role_rows}
    for coll in plan.collections:
        if coll.roles:
            stmts.append(_fn_associations(coll))
        for op in coll.functions:
            if op == "delete":
                linked_to = coll.collection_name in targets
                stmts.append(_fn_delete(coll, linked_to=linked_to))
            else:
                stmts.append(_BUILDER_BY_OP[op](coll))
    return stmts


def render_functions(plan: SchemaPlan) -> str:
    return ";\n\n".join(function_statements(plan)) + ";\n"


def apply_functions(conn: psycopg.Connection, plan: SchemaPlan) -> None:
    """Create the per-collection functions the ``ogc.feature_*`` dispatch layer
    routes into (one per collection x operation).
    """
    schema_rules.assert_unchanged(conn, plan)
    for stmt in function_statements(plan):
        conn.execute(stmt)
    conn.commit()
