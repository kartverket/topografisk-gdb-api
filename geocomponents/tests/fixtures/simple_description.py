"""Fresh expected description for the simple-feature test fixture."""


def expected_simple_description() -> dict:
    return {
        "name": "EksempelDatasett",
        "srid": 4326,
        "title": "Example simple features",
        "description": "Simple features with and without a projected identifier.",
        "collections": [
            {
                "name": "with_id",
                "title": "With id",
                "description": "",
                "geometries": [{"name": "line", "type": "LineString"}],
                "id": "identification.testid",
                "fields": [
                    {"name": "label", "type": "string", "max_length": 4},
                    {
                        "name": "identification",
                        "type": "object",
                        "required": True,
                        "fields": [{"name": "testid", "type": "string"}],
                    },
                ],
            },
            {
                "name": "NårwegiænØbject",
                "title": "Example object",
                "description": "Simple feature with norwegian letters and camelCase",
                "geometries": [{"name": "line", "type": "LineString"}],
                "fields": [
                    {"name": "feltØ", "type": "string", "indexable": True},
                    {
                        "name": "egenskaper",
                        "type": "object",
                        "fields": [
                            {"name": "verdiÅ", "type": "integer", "indexable": True}
                        ],
                    },
                ],
            },
            {
                "name": "multi_geometry",
                "title": "Multi geometry",
                "description": "Primary surface with a required line and an optional point",
                "primary_geometry": "area",
                "geometries": [
                    {"name": "area", "type": "MultiPolygon"},
                    {"name": "line", "type": "MultiLineString"},
                    {"name": "position", "type": "Point", "required": False},
                ],
            },
            {
                "name": "with_links",
                "title": "With links",
                "description": "Simple feature linking to other collections",
                "geometries": [{"name": "area", "type": "MultiPolygon"}],
                "relationships": [
                    {"property": "boundedBy", "target": "with_id"},
                    {"property": "describedBy", "target": "NårwegiænØbject"},
                ],
            },
        ],
    }
