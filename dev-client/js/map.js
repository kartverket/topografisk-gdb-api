// The map: one toggleable layer per collection of the open dataset, and an
// editor that draws or reshapes one geometry at a time.
import { fromPositions, partsOf } from "./ogc.js";

const COLORS = ["#1f5fa8", "#d35400", "#2e8b57", "#8e44ad", "#b8860b", "#c0392b"];
const circle = (radius) => (_, latlng) => L.circleMarker(latlng, { radius });

export class CollectionMap {
  /** Callbacks: fetchFeatures(collection, bbox), onSelect(feature, collection, latlng), onBackground(). */
  constructor(element, { fetchFeatures, onSelect, onBackground }) {
    this.map = L.map(element).setView([64.5, 12], 5);
    this.control = L.control.layers(null, null, { position: "topleft", collapsed: false }).addTo(this.map);
    Object.assign(this, { fetchFeatures, onSelect, layers: [], hidden: new Set(), geometries: [], colors: new Map() });
    // The open collection: one shape per geometry of each feature; `shape.owner` is the feature.
    this.open = L.geoJSON(null, {
      style: (shape) => ({ color: this.colorOf(shape.geometryName), weight: 4, fillOpacity: 0.2 }),
      pointToLayer: circle(6),
      onEachFeature: (shape, layer) => this.onClick(this.open, shape, layer),
    });
    this.selection = L.layerGroup().addTo(this.map); // geometries of the feature being edited
    this.map.on("click", onBackground);
    this.map.on("moveend", () => this.load());
    this.map.on("overlayadd", ({ layer }) => { this.hidden.delete(layer.collection.id); this.load(); });
    this.map.on("overlayremove", ({ layer }) => this.hidden.add(layer.collection.id));
  }

  /** A click on any feature of any collection layer selects it. */
  onClick(group, shape, layer) {
    layer.on("click", (event) => {
      L.DomEvent.stopPropagation(event);
      this.onSelect(shape.owner ?? shape, group.collection, event.latlng);
    });
  }

  showPopup(latlng, content) { L.popup().setLatLng(latlng).setContent(content).openOn(this.map); }

  /** Show a dataset's collections: `open` (if any) coloured and clickable, the others grey. */
  show(collections, open = null, geometries = []) {
    this.layers.forEach(({ layer }) => { this.control.removeLayer(layer); layer.remove(); });
    this.geometries = geometries;
    this.colors = new Map(geometries.map((g, i) => [g.name, COLORS[i % COLORS.length]]));
    this.hideFeature(null);
    this.showSelection({});
    this.layers = collections.map((collection) => {
      const layer = collection === open ? this.open : L.geoJSON(null, { style: { color: "#888", weight: 3 },
        pointToLayer: circle(4), onEachFeature: (shape, l) => this.onClick(layer, shape, l) });
      layer.collection = collection;
      if (!this.hidden.has(collection.id)) layer.addTo(this.map);
      this.control.addOverlay(layer, collection.title || collection.id);
      return { collection, layer };
    });
  }

  colorOf(geometryName) { return this.colors.get(geometryName) ?? COLORS[0]; }

  /** Load the visible collections in view; `fit` loads all and brings the open one into view. */
  async load({ fit = false } = {}) {
    const bbox = fit ? undefined : this.map.getBounds().toBBoxString();
    await Promise.all(this.layers.filter(({ layer }) => this.map.hasLayer(layer)).map(async ({ collection, layer }) => {
      const features = await this.fetchFeatures(collection, bbox);
      layer.clearLayers().addData(layer === this.open ? features.flatMap((f) => this.shapesOf(f)) : features);
    }));
    this.hideFeature(this.hiddenId);
    // Move only when the features are out of view, or would be tiny in it.
    const bounds = this.open.getLayers().length && this.open.getBounds();
    const tooFar = bounds && this.map.getZoom() < Math.min(this.map.getBoundsZoom(bounds), 17) - 3;
    if (fit && bounds && (tooFar || !this.map.getBounds().contains(bounds))) this.map.fitBounds(bounds, { maxZoom: 17 });
  }

  shapesOf(feature) {
    return this.geometries
      .map(({ name, primary }) => ({ type: "Feature", properties: {}, owner: feature, geometryName: name,
        geometry: primary ? feature.geometry : feature.properties[name] }))
      .filter((shape) => shape.geometry);
  }

  /** Hide a feature's stored shapes while it is edited (null: hide none). */
  hideFeature(id) {
    this.hiddenId = id;
    this.open.resetStyle();
    this.open.eachLayer((layer) => layer.feature.owner.id === id && layer.setStyle({ opacity: 0, fillOpacity: 0 }));
  }

  /** Draw the given geometries (name -> GeoJSON) of the feature being edited. */
  showSelection(geometries) {
    this.selection.clearLayers();
    for (const [name, geometry] of Object.entries(geometries)) {
      L.geoJSON(geometry, { interactive: false, style: { color: this.colorOf(name), weight: 3 }, pointToLayer: circle(6) })
        .addTo(this.selection);
    }
  }
}

const VERTEX = L.divIcon({ className: "vertex", iconSize: [12, 12] });

/** Reshapes a GeoJSON geometry in place by dragging its vertices, or draws a new one click by click. */
export class GeometryEditor {
  constructor(map, onChange) {
    Object.assign(this, { map, onChange, layer: L.layerGroup().addTo(map), geometry: null, drawType: null });
    map.on("click", (event) => this.drawType && this.add(event.latlng));
  }

  /** Edit `geometry`, or with none, draw a new one of `type`. */
  start(geometry, type, color) {
    Object.assign(this, { geometry, color, drawType: geometry ? null : type, positions: [] });
    // Close rings with the same position, so moving the first vertex moves the last.
    if (geometry?.type.endsWith("Polygon")) for (const ring of partsOf(geometry)) ring[ring.length - 1] = ring[0];
    this.map.getContainer().classList.toggle("drawing", Boolean(this.drawType));
    this.render();
  }

  stop() { this.start(null); }

  add({ lng, lat }) {
    this.positions = this.drawType === "Point" ? [[lng, lat]] : [...this.positions, [lng, lat]];
    this.geometry = fromPositions(this.drawType, this.positions);
    this.render();
    this.onChange(this.geometry);
  }

  render() {
    this.layer.clearLayers();
    if (!this.geometry) return;
    const shape = L.geoJSON(this.geometry, { interactive: false, style: { color: this.color, weight: 5 },
      pointToLayer: circle(7) }).addTo(this.layer);
    for (const position of new Set(partsOf(this.geometry).flat())) {
      const vertex = L.marker([position[1], position[0]], { draggable: true, icon: VERTEX }).addTo(this.layer);
      vertex.getElement().style.borderColor = this.color;
      vertex.on("drag", ({ latlng }) => {
        [position[0], position[1]] = [latlng.lng, latlng.lat];
        shape.clearLayers().addData(this.geometry);
      });
      vertex.on("dragend", () => this.onChange(this.geometry));
    }
  }
}
