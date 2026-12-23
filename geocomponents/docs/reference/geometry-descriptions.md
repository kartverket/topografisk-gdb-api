# Geometry descriptions

Each collection declares its geometries in a nonempty `geometries` list.
Geometries are separate from the collection's attribute `fields`.
All geometries in a dataset use the dataset's SRID.

| Key | Type | Accepted values | Required / default | Meaning |
| --- | --- | --- | --- | --- |
| `name` | string | [Name](./dataset-and-collection-names.md) | Required | Property name of the geometry. |
| `type` | string | Geometry types listed below | Required | PostGIS geometry type; the declared type is enforced, so `MultiPolygon` does not accept `Polygon`. |
| `has_z` | boolean | `true` or `false` | Optional; `false` | Stores coordinates with a Z dimension using the corresponding PostGIS `*Z` type. |
| `required` | boolean | `true` or `false` | Optional; `true` | Requires the geometry on create and replace. |

Allowed `type` values are `Point`, `MultiPoint`, `LineString`, `MultiLineString`, `Polygon`, `MultiPolygon`, and `GeometryCollection`.

Geometry names share one namespace with field and relationship names in the collection; names that differ only in case conflict.
`id` and `crs` are reserved.

## Primary geometry

The primary geometry of a collection is the geometry presented in the GeoJSON `geometry` field.
A collection with one geometry uses it as the primary geometry.
A collection with several geometries names its primary geometry with the collection key `primary_geometry`.

| Aspect | Primary geometry | Other geometries |
| --- | --- | --- |
| GeoJSON member | `geometry` | `properties.<name>` |
| Logical schema | `x-ogc-role: primary-geometry` | No role |
| `bbox` filter | Applies | Does not apply |

A feature without a stored primary geometry has `"geometry": null`.
An optional non-primary geometry without a value is omitted from `properties`.
`PATCH` changes only the geometries present in the request.

Every geometry is returned in the CRS of the `crs` query parameter and read from requests in the CRS of the `Content-Crs` header.

```yaml
name: example
srid: 25832
collections:
  - name: building
    primary_geometry: area
    geometries:
      - name: area
        type: MultiPolygon
        has_z: true
      - name: position
        type: Point
        required: false
```
