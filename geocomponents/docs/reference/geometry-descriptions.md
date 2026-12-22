# Geometry descriptions

Each collection declares its geometries in a nonempty `geometries` list.
Geometries are separate from the collection's attribute `fields`.
All geometries in a dataset use the dataset's SRID.

| Key | Type | Accepted values | Required / default | Meaning |
| --- | --- | --- | --- | --- |
| `name` | string | [Name](./dataset-and-collection-names.md) | Required | Property name of the geometry. |
| `type` | string | Geometry types listed below | Required | PostGIS geometry type; the declared type is enforced, so `MultiPolygon` does not accept `Polygon`. |
| `has_z` | boolean | `true` or `false` | Optional; `false` | Stores coordinates with a Z dimension using the corresponding PostGIS `*Z` type. |
| `required` | boolean | `true` or `false` | Optional; `true` | Requires the geometry on create and replace when it is not derived. |
| `derived` | object | [Derived geometry rules](#derived-geometries) | Optional; no default | Constructs the geometry from related features. |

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

## Derived geometries

> **Work in progress:** Derived geometries are not ready for use.


The optional `derived` object selects a rule for constructing a geometry from related features.
A derived geometry is read-only: write requests must leave it out or send `null`.

### Footprint

`footprint` builds a `MultiPolygon` surface from linked boundary features.

| Key | Type | Accepted values | Required / default | Meaning |
| --- | --- | --- | --- | --- |
| `rule` | string | `footprint` | Required | Derives a surface from linked linework. |
| `areas` | string | `one` or `many` | Required | Whether multiple disjoint areas are accepted. |
| `holes` | string | `allowed` or `forbidden` | Required | Whether holes in the derived surface are accepted. |
| `one_of` | list of lists | Nonempty alternatives of boundary roles | Required | Alternative sets of boundary roles; at least one alternative is required. |

Each role in `one_of` is an object:

| Key | Type | Accepted values | Required / default | Meaning |
| --- | --- | --- | --- | --- |
| `name` | string | A [relationship](./relationship-descriptions.md) property of the collection | Required | Relationship whose targets are boundary features. |
| `geometry` | string | A `LineString` or `MultiLineString` geometry name of the target collection | Required | Target geometry read as boundary linework. |
| `when` | string | A boolean field of the target collection | Optional; no default | The role participates only when this field is true. |

Relationships that no role names are plain references and do not affect any geometry.

```yaml
name: example
srid: 4326
collections:
  - name: area
    geometries:
      - name: area
        type: MultiPolygon
        required: false
        derived:
          rule: footprint
          areas: many
          holes: forbidden
          one_of:
            - - {name: boundedByOuter, geometry: line}
            - - {name: boundedByConditional, geometry: line, when: is_bounding}
    relationships:
      - property: boundedByOuter
        target: border
      - property: boundedByConditional
        target: border
  - name: border
    geometries:
      - name: line
        type: LineString
    fields:
      - name: is_bounding
        type: boolean
```

`feature_model: topology` and `derived` are separate settings: a topology collection may declare direct geometries, a derived geometry, or both.
