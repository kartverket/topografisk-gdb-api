// What the standards define, as tables and helpers: OGC API link relations,
// OGC API Features Part 5 schema roles and geometry formats, and GeoJSON structure.

export const REL = {
  schema: "http://www.opengis.net/def/rel/ogc/1.0/schema",
  processes: "http://www.opengis.net/def/rel/ogc/1.0/processes",
  execute: "http://www.opengis.net/def/rel/ogc/1.0/execute",
};

// Part 5: a geometry property's `format` names its GeoJSON type.
const GEOMETRY_FORMATS = {
  "geometry-point": "Point",
  "geometry-multipoint": "MultiPoint",
  "geometry-linestring": "LineString",
  "geometry-multilinestring": "MultiLineString",
  "geometry-polygon": "Polygon",
  "geometry-multipolygon": "MultiPolygon",
};

export const GEOMETRY_TYPES = Object.values(GEOMETRY_FORMATS);

/** The GeoJSON type a `format` names, or undefined (as for "geometry-any"). */
export const geometryType = (format) => GEOMETRY_FORMATS[format];

// Part 5 schema roles.
export const isPrimaryGeometry = (def) => def["x-ogc-role"] === "primary-geometry";
export const isGeometry = (def) => def.format?.startsWith("geometry-") || isPrimaryGeometry(def);
export const isFeatureId = (def) => def["x-ogc-role"] === "id";
export const referencedCollection = (def) => def.items?.["x-ogc-collectionId"];

/** GeoJSON: the position lists of a geometry, one per point set, line or ring. */
export function partsOf({ type, coordinates }) {
  switch (type) {
    case "Point": return [[coordinates]];
    case "MultiPoint":
    case "LineString": return [coordinates];
    case "MultiLineString":
    case "Polygon": return coordinates;
    case "MultiPolygon": return coordinates.flat(1);
    default: return [];
  }
}

/** GeoJSON: a single-part geometry of the given type through these positions. */
export function fromPositions(type, positions) {
  const ring = positions.length > 2 ? [...positions, positions[0]] : positions;
  switch (type) {
    case "Point": return { type, coordinates: positions[0] };
    case "MultiPoint":
    case "LineString": return { type, coordinates: positions };
    case "MultiLineString": return { type, coordinates: [positions] };
    case "Polygon": return { type, coordinates: [ring] };
    case "MultiPolygon": return { type, coordinates: [[ring]] };
  }
}
