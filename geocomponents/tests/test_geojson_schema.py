from fixtures.schema_examples import expected_geojson_schema, expected_logical_schema

from geocomponents.api.geojson_schema import geojson_feature_schema


def test_logical_schema_maps_to_expected_geojson_feature_schema():
    assert geojson_feature_schema(expected_logical_schema()) == (
        expected_geojson_schema()
    )


def test_feature_id_takes_the_schema_of_the_id_role_property():
    logical = {
        "properties": {
            "fid": {"type": "integer", "x-ogc-role": "id"},
            "geometry": {
                "format": "geometry-point",
                "x-ogc-role": "primary-geometry",
            },
        }
    }
    assert geojson_feature_schema(logical) == {
        "type": "object",
        "required": ["type", "properties"],
        "properties": {
            "type": {"type": "string", "enum": ["Feature"]},
            "id": {"type": "integer"},
            "geometry": {
                "type": "object",
                "required": ["type", "coordinates"],
                "properties": {
                    "type": {"type": "string", "enum": ["Point"]},
                    "coordinates": {"type": "array"},
                },
                "example": {"type": "Point", "coordinates": [10.0, 60.0]},
                "description": "Point geometry",
            },
            "properties": {"type": "object", "properties": {}, "required": []},
        },
    }
