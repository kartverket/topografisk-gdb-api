"""Load + validate + resolve dataset descriptions.

Pipeline: read YAML -> validate raw structure (Pydantic) -> resolve
codelist/relationship refs ->
return DB-neutral ``ResolvedDataset`` objects.

This is the layer a future GML/UML -> description factory would target: it just
needs to emit YAML that parses into the raw models here.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from geocomponents.descriptions.models import (
    BUILTIN_SQL_TYPES,
    CodeList,
    CollectionDef,
    DatasetDef,
    DerivedDef,
    FieldDef,
    ResolvedCollection,
    ResolvedDataset,
    ResolvedDerivedDef,
    ResolvedDerivedRole,
    ResolvedField,
    ResolvedGeometry,
    ResolvedRelationship,
)
from geocomponents.descriptions.naming import validate_unique_names
from geocomponents.processes.registry import known_process_ids


class DescriptionError(ValueError):
    """Raised when a description document is structurally invalid."""


_RESERVED_COLLECTION_NAMES = frozenset(
    {"association", "association_role", "collection_capability", "schema_rule"}
)
_LINE_GEOMETRY_TYPES = frozenset({"LineString", "MultiLineString"})


@dataclass(frozen=True)
class PreparedCollection:
    collection: CollectionDef
    where: str
    fields: tuple[ResolvedField, ...]


def _read_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise DescriptionError(f"{path}: expected a mapping at the top level")
    return data


def load_dataset(path: Path) -> DatasetDef:
    try:
        return DatasetDef.model_validate(_read_yaml(path))
    except Exception as exc:
        raise DescriptionError(f"invalid dataset file {path}: {exc}") from exc


def _validate_collection_name(name: str, *, where: str) -> None:
    if name.casefold() in _RESERVED_COLLECTION_NAMES:
        raise DescriptionError(
            f"{where}: collection name '{name}' is reserved for generated tables"
        )


# --------------------------------------------------------------------------
# Resolution
# --------------------------------------------------------------------------
def _resolve_field(
    fld: FieldDef,
    codelists: dict[str, CodeList],
    *,
    where: str,
) -> ResolvedField:
    """Resolve one FieldDef into a DB-neutral ResolvedField."""
    if fld.type == "object":
        # Recurse into sub-fields; compose the where path so error messages
        # name the full field path (e.g. "… / field 'kvalitet' / field 'x'").
        child_where = f"{where} / field '{fld.name}'"
        sub = tuple(
            _resolve_field(sf, codelists, where=child_where) for sf in fld.fields
        )
        return ResolvedField(
            fld.name,
            "jsonb",
            fld.required,
            sub_fields=sub,
            indexable=fld.indexable,
        )

    if fld.codelist is not None:
        if fld.codelist not in codelists:
            raise DescriptionError(
                f"{where}: field '{fld.name}' references unknown code list "
                f"'{fld.codelist}'"
            )
        # Code-list columns are plain text; code values are stored so the
        # function generator can emit DB-level validation.
        cl = codelists[fld.codelist]
        return ResolvedField(
            fld.name,
            "text",
            fld.required,
            codelist=fld.codelist,
            indexable=fld.indexable,
            codelist_values=tuple(v.code for v in cl.values),
        )

    if fld.type is not None:
        if fld.type not in BUILTIN_SQL_TYPES:
            raise DescriptionError(
                f"{where}: field '{fld.name}' has unknown builtin type "
                f"'{fld.type}' (known: {', '.join(sorted(BUILTIN_SQL_TYPES))})"
            )
        return ResolvedField(
            fld.name,
            f"varchar({fld.max_length})"
            if fld.type == "string" and fld.max_length is not None
            else BUILTIN_SQL_TYPES[fld.type],
            fld.required,
            indexable=fld.indexable,
            max_length=fld.max_length,
        )

    # FieldDef enforces "exactly one of type / codelist" at parse time,
    # so this branch is unreachable.
    raise AssertionError(
        f"{where}: field '{fld.name}' has no type source (should be unreachable)"
    )


def _resolve_dot_path(
    fields: tuple[ResolvedField, ...],
    dot_path: str,
    *,
    where: str,
    kind: str,
) -> ResolvedField:
    """Walk a dot-path through a resolved field tree; raise DescriptionError if any segment is missing."""
    parts = dot_path.split(".")
    current = fields
    found: ResolvedField | None = None
    for part in parts:
        found = next((f for f in current if f.name == part), None)
        if found is None:
            raise DescriptionError(
                f"{where}: {kind} path '{dot_path}' — segment '{part}' not found"
            )
        current = found.sub_fields
    if found is None:
        # Guards against callers passing an empty dot_path.
        raise DescriptionError(f"{where}: {kind} path cannot be empty")
    return found


_ID_SQL_TYPES = frozenset({"text", "uuid"})


def _validate_id_path(
    fields: tuple[ResolvedField, ...], coll: CollectionDef, *, where: str
) -> None:
    """The id path names a top-level field or a key of a top-level object."""
    path = coll.id
    if (
        path.count(".") > 1
    ):  # Current read/write contract limitation. Lifted with #192 and #244
        raise DescriptionError(
            f"{where}: id path '{path}' may be at most one object deep"
        )
    leaf = _resolve_dot_path(fields, path, where=where, kind="id")
    if leaf.sql_type not in _ID_SQL_TYPES or leaf.codelist is not None:
        raise DescriptionError(
            f"{where}: id path '{path}' must name a string or uuid field "
            "without a codelist or max_length"
        )
    if path in coll.server_managed:
        raise DescriptionError(
            f"{where}: id path '{path}' cannot also be server_managed"
        )


def _resolve_relationships(
    coll: CollectionDef,
    collection_names: set[str],
    *,
    where: str,
) -> tuple[ResolvedRelationship, ...]:
    resolved_rels: list[ResolvedRelationship] = []
    for rel in coll.relationships:
        if rel.target not in collection_names:
            raise DescriptionError(
                f"{where}: relationship '{rel.property}' targets unknown "
                f"collection '{rel.target}' (cross-dataset refs not allowed)"
            )
        resolved_rels.append(ResolvedRelationship(rel.property, rel.target))
    return tuple(resolved_rels)


def _resolve_derived(
    derived: DerivedDef | None,
    relationships: tuple[ResolvedRelationship, ...],
    collections_by_name: dict[str, CollectionDef],
    resolved_fields_by_collection: dict[str, tuple[ResolvedField, ...]],
    *,
    where: str,
) -> ResolvedDerivedDef | None:
    if derived is None:
        return None

    relationships_by_property = {rel.property: rel for rel in relationships}
    resolved_alternatives: list[tuple[ResolvedDerivedRole, ...]] = []
    for alternative in derived.one_of:
        resolved_roles: list[ResolvedDerivedRole] = []
        for role in alternative:
            relationship = relationships_by_property.get(role.name)
            if relationship is None:
                raise DescriptionError(
                    f"{where}: derived property '{role.name}' is not a declared "
                    "relationship"
                )

            target_collection = collections_by_name[relationship.target]
            target_geometry = target_collection.geometry_named(role.geometry)
            if target_geometry is None:
                raise DescriptionError(
                    f"{where}: derived property '{role.name}' reads unknown "
                    f"geometry '{role.geometry}' on target collection "
                    f"'{relationship.target}'"
                )
            if target_geometry.type not in _LINE_GEOMETRY_TYPES:
                raise DescriptionError(
                    f"{where}: derived property '{role.name}' reads geometry "
                    f"'{role.geometry}' of type '{target_geometry.type}' on "
                    f"target collection '{relationship.target}' (expected "
                    "LineString or MultiLineString)"
                )
            when_field = None
            if role.when is not None:
                target_fields = resolved_fields_by_collection[relationship.target]
                target_field = next(
                    (field for field in target_fields if field.name == role.when),
                    None,
                )
                if target_field is None:
                    raise DescriptionError(
                        f"{where}: derived property '{role.name}' names unknown "
                        f"when field '{role.when}' on target collection "
                        f"'{relationship.target}'"
                    )
                if target_field.sql_type != "boolean":
                    raise DescriptionError(
                        f"{where}: derived property '{role.name}' names non-boolean "
                        f"when field '{role.when}' on target collection "
                        f"'{relationship.target}'"
                    )
                when_field = target_field.name

            resolved_roles.append(
                ResolvedDerivedRole(
                    property=role.name,
                    target=relationship.target,
                    target_geometry=role.geometry,
                    when_field=when_field,
                )
            )
        resolved_alternatives.append(tuple(resolved_roles))

    return ResolvedDerivedDef(
        rule=derived.rule,
        areas=derived.areas,
        holes=derived.holes,
        one_of=tuple(resolved_alternatives),
    )


def _validate_bounds(
    coll: CollectionDef,
    targeted_collections: set[str],
    *,
    where: str,
) -> None:
    if coll.bounds is None:
        return
    if coll.name not in targeted_collections:
        raise DescriptionError(
            f"{where}: bounds declared on untargeted collection '{coll.name}'"
        )
    primary_type = coll.geometry_named(coll.primary_geometry).type
    if primary_type not in _LINE_GEOMETRY_TYPES:
        raise DescriptionError(
            f"{where}: bounds requires primary geometry type LineString or "
            f"MultiLineString (got '{primary_type}')"
        )


def _prepare_collections(dataset: DatasetDef):
    codelists: dict[str, CodeList] = {c.name: c for c in dataset.codelists}

    prepared_collections: list[PreparedCollection] = []
    resolved_fields_by_collection: dict[str, tuple[ResolvedField, ...]] = {}
    for coll in dataset.collections:
        where = f"dataset '{dataset.name}' / collection '{coll.name}'"
        _validate_collection_name(coll.name, where=where)

        # id and geometry columns are added later by the schema builder.
        seen: set[str] = set()
        resolved_fields: list[ResolvedField] = []
        for fld in coll.fields:
            if fld.name in seen:
                raise DescriptionError(f"{where}: duplicate field name '{fld.name}'")
            seen.add(fld.name)
            resolved_fields.append(_resolve_field(fld, codelists, where=where))

        resolved_tuple = tuple(resolved_fields)
        if coll.id:
            _validate_id_path(resolved_tuple, coll, where=where)
        for path in coll.server_managed:
            _resolve_dot_path(
                resolved_tuple,
                path,
                where=where,
                kind="server_managed",
            )

        resolved_fields_by_collection[coll.name] = resolved_tuple
        prepared_collections.append(
            PreparedCollection(
                collection=coll,
                where=where,
                fields=resolved_tuple,
            )
        )

    return prepared_collections, resolved_fields_by_collection


def resolve_dataset(dataset: DatasetDef) -> ResolvedDataset:
    if dataset.name.casefold() in {"ogc", "topogdb"}:
        raise DescriptionError(f"dataset name {dataset.name!r} is reserved")
    targeted_collections = {
        rel.target for coll in dataset.collections for rel in coll.relationships
    }
    collection_names = {c.name for c in dataset.collections}
    collections_by_name = {c.name: c for c in dataset.collections}

    unknown_processes = set(dataset.processes) - known_process_ids()
    if unknown_processes:
        raise DescriptionError(
            f"dataset '{dataset.name}': unknown process(es) "
            f"{sorted(unknown_processes)} (known: {sorted(known_process_ids())})"
        )

    prepared_collections, resolved_fields_by_collection = _prepare_collections(dataset)

    resolved_collections: list[ResolvedCollection] = []
    for prepared in prepared_collections:
        _validate_bounds(
            prepared.collection,
            targeted_collections,
            where=prepared.where,
        )
        resolved_rels = _resolve_relationships(
            prepared.collection,
            collection_names,
            where=prepared.where,
        )
        geometries = tuple(
            ResolvedGeometry(
                name=geometry.name,
                geometry_type=geometry.type,
                has_z=geometry.has_z,
                required=geometry.required,
                derived=_resolve_derived(
                    geometry.derived,
                    resolved_rels,
                    collections_by_name,
                    resolved_fields_by_collection,
                    where=f"{prepared.where} / geometry '{geometry.name}'",
                ),
            )
            for geometry in prepared.collection.geometries
        )
        resolved_collections.append(
            ResolvedCollection(
                name=prepared.collection.name,
                title=prepared.collection.title
                or prepared.collection.name.replace("_", " ").title(),
                description=prepared.collection.description or "",
                feature_model=prepared.collection.feature_model,
                bounds=prepared.collection.bounds,
                geometries=geometries,
                primary_geometry=prepared.collection.primary_geometry,
                fields=prepared.fields,
                relationships=resolved_rels,
                id_path=tuple(prepared.collection.id.split("."))
                if prepared.collection.id
                else None,
                server_managed_paths=dict(prepared.collection.server_managed),
            )
        )

    return ResolvedDataset(
        name=dataset.name,
        title=dataset.title or dataset.name.replace("_", " ").title(),
        description=dataset.description or "",
        srid=dataset.srid,
        processes=tuple(dataset.processes),
        collections=tuple(resolved_collections),
    )


def load_resolved_datasets(
    descriptions_dir: Path,
) -> list[ResolvedDataset]:
    """Read every ``*.yaml`` in ``descriptions_dir``, validate, and return the
    resolved datasets sorted by name.
    """

    descriptions_dir = Path(descriptions_dir)
    datasets: list[ResolvedDataset] = []
    for path in sorted(descriptions_dir.glob("*.yaml")):
        datasets.append(resolve_dataset(load_dataset(path)))
    try:
        validate_unique_names(
            (dataset.name for dataset in datasets),
            where=f"descriptions in {descriptions_dir}",
        )
    except ValueError as exc:
        raise DescriptionError(str(exc)) from exc
    return datasets
