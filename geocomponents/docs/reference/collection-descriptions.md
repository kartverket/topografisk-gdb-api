# Collection descriptions

Each entry under a dataset's `collections` list describes one feature type.

| Key | Type | Accepted values | Required / default | Meaning |
| --- | --- | --- | --- | --- |
| `name` | string | [Collection name](./dataset-and-collection-names.md) | Required | Identifier used in the dataset's OGC API. |
| `title` | string | Any string | Optional; no default | Human-readable collection title. |
| `description` | string | Any string | Optional; no default | Human-readable collection description. |
| `feature_model` | string | `simple` or `topology` | Optional; `simple` | Determines which write operations are available; direct feature writes are available only for `simple`. |
| `geometries` | list | [Geometry descriptions](./geometry-descriptions.md) | Required; at least one | Shapes of features. |
| `primary_geometry` | string | Name of one of the collection's `geometries` | Required with several geometries; otherwise defaults to the single existing geometry | [Primary geometry](./geometry-descriptions.md#primary-geometry), presented in GeoJSON `geometry`. |
| `fields` | list | [Field descriptions](./field-descriptions.md) | Optional; empty list | Feature attributes. |
| `relationships` | list | [Relationship descriptions](./relationship-descriptions.md) | Optional; empty list | Links to collections in the same dataset. |
| `id` | string | Path to a top-level `string` or `uuid` field, or to such a key in a top-level object field, for example `identifikasjon.lokalid`; the field has no `codelist` or `max_length` and the path is not in `server_managed` | Optional; no default | Field that carries the feature ID on read and write; see the [database API](./database-api.md). |
| `server_managed` | map | [Field paths and tokens](./server-managed-fields.md) | Optional; empty map | Fields whose values are supplied by the server. |
| `bounds` | integer | `1` or `2` | Optional; no default | Number of distinct features that owns a collection with a `LineString` or `MultiLineString` primary geometry as a derived boundary. |

## Generated columns

Every collection has these columns without declaring them in `fields`:

| Column | Meaning |
| --- | --- |
| `id` | UUID primary key; generated when no ID is supplied. |
