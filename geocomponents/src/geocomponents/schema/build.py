"""Turn a resolved description into a DB-neutral ``SchemaPlan``.

Mapping rules (the heart of "description owns the names"):

* dataset            -> PostgreSQL schema (named after the dataset)
* collection         -> table inside that schema
* every collection   -> id (uuid PK) + one column per geometry
* declared fields    -> attribute columns
* relationship       -> rows in ``<ds>.association_role``
* each collection    -> one function name per operation (``<table>_<op>``)
"""

from __future__ import annotations

from geocomponents.descriptions.models import (
    ResolvedCollection,
    ResolvedDataset,
    ResolvedField,
    ResolvedGeometry,
    ResolvedRelationship,
)
from geocomponents.schema.plan import (
    READ_OPS,
    WRITE_OPS,
    AssociationRoleRow,
    CollectionPlan,
    CollectionRolePlan,
    ColumnPlan,
    DerivedPlan,
    DerivedRolePlan,
    FootprintOwnerRolePlan,
    ForeignKeyPlan,
    GeometryColumnPlan,
    IndexPlan,
    NestedFieldPlan,
    SchemaPlan,
    TablePlan,
    internal_function,
)

# Token → SQL expression for top-level scalar server_managed fields.
_SCALAR_SERVER_WRITE: dict[str, str] = {
    "timestamp_iso": "now()",
}


def _standard_columns() -> list[ColumnPlan]:
    return [
        ColumnPlan(
            "id", "uuid", nullable=False, primary_key=True, default="gen_random_uuid()"
        )
    ]


def _nested_field_plan(
    field,
    *,
    path: str,
    server_supplied_paths: set[str],
) -> NestedFieldPlan:
    field_path = f"{path}.{field.name}"
    return NestedFieldPlan(
        name=field.name,
        sql_type=field.sql_type,
        required=field.required,
        server_supplied=field_path in server_supplied_paths,
        codelist_values=field.codelist_values,
        max_length=field.max_length,
        fields=tuple(
            _nested_field_plan(
                child,
                path=field_path,
                server_supplied_paths=server_supplied_paths,
            )
            for child in field.sub_fields
        ),
    )


def _build_jsonb_column(
    coll: ResolvedCollection, fld: ResolvedField
):  # Nested objects one level deep. Remove constraint in #192, #244
    server_supplied_paths = set(coll.server_managed_paths)
    strip_keys: list[str] = []
    write_inject: list[tuple[str, str]] = []

    for path, rule in coll.server_managed_paths.items():
        parts = path.split(".", 1)
        if len(parts) == 2 and parts[0] == fld.name and rule == "timestamp_iso":  # noqa: PLR2004
            strip_keys.append(parts[1])
            write_inject.append((parts[1], "now()::text"))

    # A nested id key is projected from the row id on read, never stored.
    if coll.id_path and coll.id_path[:-1] == (fld.name,):
        server_supplied_paths.add(".".join(coll.id_path))
        strip_keys.append(coll.id_path[-1])

    return ColumnPlan(
        fld.name,
        fld.sql_type,
        nullable=not fld.required,
        strip_keys=tuple(strip_keys),
        write_inject=tuple(write_inject),
        nested_fields=tuple(
            _nested_field_plan(
                child,
                path=fld.name,
                server_supplied_paths=server_supplied_paths,
            )
            for child in fld.sub_fields
        ),
    )


def _build_table(schema: str, coll: ResolvedCollection, srid: int) -> TablePlan:
    columns: list[ColumnPlan] = _standard_columns()
    indexes: list[IndexPlan] = []

    for fld in coll.fields:
        if coll.id_path == (fld.name,):
            continue
        if fld.sql_type == "jsonb":
            jsonb_column = _build_jsonb_column(coll, fld)
            columns.append(jsonb_column)

            # Functional indexes for directly indexable sub-fields.
            # Description names contain no quotes in JSON keys.
            for sf in fld.sub_fields:
                if sf.indexable:
                    expr = f"(\"{fld.name}\"->>'{sf.name}')"
                    indexes.append(IndexPlan(expr))
        else:
            server_managed_rule = coll.server_managed_paths.get(fld.name)
            columns.append(
                ColumnPlan(
                    fld.name,
                    fld.sql_type,
                    nullable=not fld.required,
                    max_length=fld.max_length,
                    codelist_values=fld.codelist_values,
                    server_write_expr=_SCALAR_SERVER_WRITE.get(server_managed_rule),
                )
            )
            if fld.indexable:
                indexes.append(IndexPlan(f'"{fld.name}"'))

    foreign_keys: list[ForeignKeyPlan] = []

    geometries = tuple(
        GeometryColumnPlan(
            name=geom.name,
            geometry_type=geom.geometry_type,
            srid=srid,
            has_z=geom.has_z,
            nullable=(geom.derived is not None) or (not geom.required),
            writable=geom.derived is None,
        )
        for geom in coll.geometries
    )
    return TablePlan(
        schema=schema,
        name=coll.name,
        columns=tuple(columns),
        geometries=geometries,
        primary_geometry=coll.primary_geometry,
        foreign_keys=tuple(foreign_keys),
        indexes=tuple(indexes),
        id_path=coll.id_path,
    )


def _build_role(
    rel: ResolvedRelationship,
    schema: str,
    target_coll: ResolvedCollection,
) -> CollectionRolePlan:
    id_leaf = target_coll.id_path[-1] if target_coll.id_path else "id"
    id_lookup_cond = f"\"id\" = (_elem->>'{id_leaf}')::uuid"
    return CollectionRolePlan(
        property=rel.property,
        target_collection=rel.target,
        target_table=f"{schema}.{rel.target}",
        id_leaf=id_leaf,
        id_lookup_cond=id_lookup_cond,
    )


def _derived_geometry(coll: ResolvedCollection) -> ResolvedGeometry | None:
    return next((g for g in coll.geometries if g.derived is not None), None)


def _build_derived(coll: ResolvedCollection, schema: str) -> DerivedPlan | None:
    geometry = _derived_geometry(coll)
    if geometry is None:
        return None
    derived = geometry.derived
    one_of = tuple(
        tuple(
            DerivedRolePlan(
                property=role.property,
                target_collection=role.target,
                target_table=f"{schema}.{role.target}",
                target_geometry=role.target_geometry,
                when_field=role.when_field,
            )
            for role in alternative
        )
        for alternative in derived.one_of
    )
    return DerivedPlan(
        rule=derived.rule,
        geometry=geometry.name,
        required=geometry.required,
        areas=derived.areas,
        holes=derived.holes,
        one_of=one_of,
    )


def _build_footprint_owner_roles(
    coll: ResolvedCollection, schema: str
) -> tuple[FootprintOwnerRolePlan, ...]:
    geometry = _derived_geometry(coll)
    if geometry is None or geometry.derived.rule != "footprint":
        return ()

    roles_by_property: dict[str, FootprintOwnerRolePlan] = {}
    for alternative in geometry.derived.one_of:
        for role in alternative:
            roles_by_property.setdefault(
                role.property,
                FootprintOwnerRolePlan(
                    source_collection=coll.name,
                    property=role.property,
                    target_collection=role.target,
                    target_table=f"{schema}.{role.target}",
                    when_field=role.when_field,
                ),
            )
    return tuple(roles_by_property.values())


def build_schema_plan(dataset: ResolvedDataset) -> SchemaPlan:
    """Turn a resolved dataset into a ``SchemaPlan`` -- the tables, columns,
    geometries, foreign keys, and function names it needs.
    """
    schema = dataset.name
    coll_by_name = {c.name: c for c in dataset.collections}
    collections: list[CollectionPlan] = []
    for coll in dataset.collections:
        table = _build_table(schema, coll, dataset.srid)
        functions = {
            op: internal_function(schema, coll.name, op) for op in READ_OPS + WRITE_OPS
        }
        roles = tuple(
            _build_role(rel, schema, coll_by_name[rel.target])
            for rel in coll.relationships
        )
        collections.append(
            CollectionPlan(
                collection_name=coll.name,
                feature_model=coll.feature_model,
                table=table,
                functions=functions,
                bounds=coll.bounds,
                roles=roles,
                derived=_build_derived(coll, schema),
                footprint_owner_roles=_build_footprint_owner_roles(coll, schema),
            )
        )
    role_rows = [
        AssociationRoleRow(coll.name, rel.property, rel.target)
        for coll in dataset.collections
        for rel in coll.relationships
    ]
    return SchemaPlan(
        schema_name=schema,
        collections=tuple(collections),
        association_role_rows=tuple(role_rows),
    )
