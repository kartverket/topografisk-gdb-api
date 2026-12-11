"""One applied collection and its expected logical and GeoJSON schemas."""

from copy import deepcopy


def schema_example_description(base_description: dict) -> dict:
    description = deepcopy(base_description)
    description["codelists"] = [
        {"name": "status", "values": [{"code": "active"}, {"code": "retired"}]}
    ]
    collection = description["collections"][0]
    collection["fields"].append({"name": "status", "codelist": "status"})
    collection["fields"][1]["fields"].append(
        {"name": "namespace", "type": "string", "required": True}
    )
    return description


def expected_logical_schema() -> dict:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "geometry": {
                "format": "geometry-linestring",
                "x-ogc-role": "primary-geometry",
            },
            "label": {"type": "string", "maxLength": 4},
            "identification": {
                "type": "object",
                "properties": {
                    "testoi": {
                        "type": "string",
                        "format": "uuid",
                        "x-ogc-role": "id",
                    },
                    "namespace": {"type": "string"},
                },
                "additionalProperties": False,
                "required": ["namespace"],
            },
            "status": {"type": "string", "enum": ["active", "retired"]},
        },
        "required": ["geometry", "identification"],
    }


def expected_geojson_schema() -> dict:
    return {
        "type": "object",
        "required": ["type", "properties", "geometry"],
        "properties": {
            "type": {"type": "string", "enum": ["Feature"]},
            "id": {"type": "string", "format": "uuid"},
            "geometry": {
                "type": "object",
                "required": ["type", "coordinates"],
                "properties": {
                    "type": {"type": "string", "enum": ["LineString"]},
                    "coordinates": {"type": "array"},
                },
                "example": {
                    "type": "LineString",
                    "coordinates": [[10.0, 60.0], [10.5, 60.5]],
                },
                "description": "LineString geometry",
            },
            "properties": {
                "type": "object",
                "properties": {
                    "label": {"type": "string", "maxLength": 4},
                    "identification": {
                        "type": "object",
                        "properties": {
                            "testoi": {
                                "type": "string",
                                "format": "uuid",
                                "x-ogc-role": "id",
                            },
                            "namespace": {"type": "string"},
                        },
                        "additionalProperties": False,
                        "required": ["namespace"],
                    },
                    "status": {"type": "string", "enum": ["active", "retired"]},
                },
                "required": ["identification"],
            },
        },
    }
