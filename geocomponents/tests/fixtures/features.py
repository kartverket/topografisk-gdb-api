"""Shared feature builders for the DB-backed contract suites."""

from __future__ import annotations

import uuid as _uuid_mod

GEOM = {
    "Point": {"type": "Point", "coordinates": [10, 55]},
    "MultiPoint": {"type": "MultiPoint", "coordinates": [[10, 55]]},
    "LineString": {"type": "LineString", "coordinates": [[10, 55], [11, 56]]},
    "MultiLineString": {
        "type": "MultiLineString",
        "coordinates": [[[10, 55], [11, 56]]],
    },
    "Polygon": {
        "type": "Polygon",
        "coordinates": [[[10, 55], [10, 56], [11, 56], [11, 55], [10, 55]]],
    },
    "MultiPolygon": {
        "type": "MultiPolygon",
        "coordinates": [[[[10, 55], [10, 56], [11, 56], [11, 55], [10, 55]]]],
    },
}
_DEFAULT_GEOMETRY = object()
OMIT_GEOMETRY = object()


def _value(sql_type, variant=0):
    s = sql_type.lower()
    if s == "integer":
        return 1 + variant
    if s in ("double precision", "real", "numeric"):
        return 1.0 + variant
    if s == "boolean":
        return variant == 0
    if s in ("timestamptz", "timestamp with time zone", "timestamp"):
        return "2026-01-01T00:00:00Z" if variant == 0 else "2026-02-01T00:00:00Z"
    if s == "date":
        return "2026-01-01" if variant == 0 else "2026-02-01"
    return "x" if variant == 0 else "y"


def field_value(f, variant=0):
    """Pick a value for *f* that satisfies DB constraints."""
    if f.codelist_values:
        return f.codelist_values[variant % len(f.codelist_values)]
    if f.sql_type == "jsonb":
        return {sf.name: field_value(sf, variant) for sf in f.sub_fields}
    return _value(f.sql_type, variant)


def sample_feature(coll, *, geometry=_DEFAULT_GEOMETRY, properties=None, fid=None):
    props = {f.name: field_value(f) for f in coll.fields if f.required}
    props.update(
        (g.name, GEOM[g.geometry_type])
        for g in coll.geometries
        if g.name != coll.primary_geometry and g.required and g.derived is None
    )
    if properties:
        props.update(properties)
    if coll.id_path:
        *parents, leaf = coll.id_path
        target = props
        for part in parents:
            target = target.get(part)
            if not isinstance(target, dict):
                break
        else:
            target[leaf] = str(fid) if fid is not None else str(_uuid_mod.uuid4())
    feature = {
        "type": "Feature",
        "properties": props,
    }
    if fid is not None:
        feature["id"] = str(fid)
    if geometry is not OMIT_GEOMETRY:
        feature["geometry"] = (
            GEOM[coll.geometry(coll.primary_geometry).geometry_type]
            if geometry is _DEFAULT_GEOMETRY
            else geometry
        )
    return feature
