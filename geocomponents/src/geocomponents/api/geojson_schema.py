"""Derive a GeoJSON Feature schema from a collection's logical schema."""

from copy import deepcopy


def _example_geometry(geometry_type: str) -> dict:
    """A small valid example geometry for Swagger docs."""
    ring = [[10.0, 60.0], [10.5, 60.0], [10.5, 60.5], [10.0, 60.0]]
    coordinates = {
        "Point": [10.0, 60.0],
        "MultiPoint": [[10.0, 60.0], [10.5, 60.5]],
        "LineString": [[10.0, 60.0], [10.5, 60.5]],
        "MultiLineString": [[[10.0, 60.0], [10.5, 60.5]]],
        "Polygon": [ring],
        "MultiPolygon": [[ring]],
    }
    if geometry_type == "GeometryCollection":
        return {"type": "GeometryCollection", "geometries": []}
    return {
        "type": geometry_type,
        "coordinates": coordinates.get(geometry_type, [10.0, 60.0]),
    }


_GEOMETRY_TYPES = {
    name.lower(): name
    for name in (
        "Point",
        "MultiPoint",
        "LineString",
        "MultiLineString",
        "Polygon",
        "MultiPolygon",
        "GeometryCollection",
    )
}


def primary_geometry(schema: dict) -> tuple[str, str]:
    name, spec = next(
        (name, spec)
        for name, spec in schema["properties"].items()
        if spec.get("x-ogc-role") == "primary-geometry"
    )
    return name, _GEOMETRY_TYPES[spec["format"].removeprefix("geometry-")]


def _id_property(properties: dict) -> dict | None:
    """The id-role property; nested under an outward identifier."""
    for spec in properties.values():
        if spec.get("x-ogc-role") == "id":
            return spec
        if nested := _id_property(spec.get("properties", {})):
            return nested
    return None


def _geometry_schema(geometry_type: str) -> dict:
    """A GeoJSON geometry schema fixed to the collection's exact type."""
    member = "geometries" if geometry_type == "GeometryCollection" else "coordinates"
    return {
        "type": "object",
        "required": ["type", member],
        "properties": {
            "type": {"type": "string", "enum": [geometry_type]},
            member: {"type": "array"},
        },
        "example": _example_geometry(geometry_type),
        "description": f"{geometry_type} geometry",
    }


def _feature_properties(logical_schema: dict) -> dict:
    geometry_name, _geometry_type = primary_geometry(logical_schema)
    return {
        name: spec
        for name, spec in logical_schema["properties"].items()
        if name != geometry_name and spec.get("x-ogc-role") != "id"
    }


def geojson_feature_schema(logical_schema: dict) -> dict:
    geometry_name, geometry_type = primary_geometry(logical_schema)
    # Copied so the served logical and GeoJSON schemas share no mutable specs.
    field_defs = deepcopy(_feature_properties(logical_schema))
    required = logical_schema.get("required", [])
    geometry = _geometry_schema(geometry_type)
    feature_id = dict(_id_property(logical_schema["properties"]))
    feature_id.pop("x-ogc-role")
    if logical_schema["properties"][geometry_name].get("readOnly"):
        geometry["readOnly"] = True
    return {
        "type": "object",
        "required": [
            "type",
            "properties",
            *(["geometry"] if geometry_name in required else []),
        ],
        "properties": {
            "type": {"type": "string", "enum": ["Feature"]},
            "id": feature_id,
            "geometry": geometry,
            "properties": {
                "type": "object",
                "properties": field_defs,
                "required": [name for name in required if name in field_defs],
            },
        },
    }
