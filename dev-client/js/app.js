// The dev client (see SPEC.md): choose a dataset and one of its collections or
// processes, then browse, create, edit and delete features. Everything comes from the API.
import * as api from "./api.js";
import { SchemaForm, h } from "./form.js";
import { CollectionMap, GeometryEditor } from "./map.js";
import { GEOMETRY_TYPES, geometryType, isGeometry, isPrimaryGeometry } from "./ogc.js";

const $ = (id) => document.getElementById(id);
const state = {
  datasets: [], dataset: null, collection: null,
  info: null,     // the open collection's items URL, schema and allowed methods
  geometries: [], // its geometry properties: { name, format, type, primary, readOnly }
  form: null, feature: null, // the open form, and a copy of the feature being edited
  picking: null,  // { input, collectionId } while picking a feature to link to
  shapes: {},     // geometry name -> GeoJSON of the feature being created or edited
  shape: null,    // the geometry the editor works on
  changed: new Set(),
};

const map = new CollectionMap($("map"), {
  fetchFeatures: api.getFeatures,
  onSelect: (feature, collection, latlng) => {
    if (state.picking?.collectionId === collection.id) return addLink(feature);
    return editor.drawType ? editor.add(latlng) : showPopup(feature, collection, latlng);
  },
  onBackground: () => state.feature && !editor.drawType && browse(),
});
const editor = new GeometryEditor(map.map, (geometry) => {
  state.shapes[state.shape] = geometry;
  state.changed.add(state.shape);
});

async function start() {
  state.datasets = await api.discover();
  $("dataset").append(...state.datasets.map((d) => new Option(d.title || d.id, d.id)));
  // The URL hash (dataset/collections/id) reopens what was chosen before a reload.
  const [datasetId, ...choice] = decodeURIComponent(location.hash.slice(1)).split("/");
  if (state.datasets.some((d) => d.id === datasetId)) {
    $("dataset").value = datasetId;
    openDataset(choice.join("/"));
  }
}

function openDataset(choice = "") {
  const dataset = state.datasets.find((d) => d.id === $("dataset").value);
  Object.assign(state, { dataset, collection: null, info: null });
  const processes = dataset.processes.map((p) => new Option(`⚙ ${p.title || p.id}`, `processes/${p.id}`));
  $("collection").replaceChildren(h("option", { value: "", disabled: true }, "Choose a collection…"),
    ...dataset.collections.map((c) => new Option(c.title || c.id, `collections/${c.id}`)),
    ...(processes.length ? [h("optgroup", { label: "Processes" }, ...processes)] : []));
  $("collection").hidden = false;
  $("collection").value = choice;
  if ($("collection").value) return openChoice();
  $("collection").value = "";
  location.hash = dataset.id;
  clearMode();
  showHeading(dataset.title || dataset.id, dataset.description);
  map.show(dataset.collections);
  map.load();
}

/** Open the chosen collection or process; `fit` brings a collection's features into view. */
function openChoice({ fit = true } = {}) {
  const { dataset } = state;
  const [kind, id] = $("collection").value.split("/");
  location.hash = `${dataset.id}/${kind}/${id}`;
  return kind === "processes"
    ? openProcess(dataset.processes.find((p) => p.id === id))
    : openCollection(dataset.collections.find((c) => c.id === id), fit);
}

async function openCollection(collection, fit) {
  const info = await api.describeCollection(collection);
  const geometries = Object.entries(info.schema.properties ?? {}).filter(([, def]) => isGeometry(def))
    .map(([name, def]) => ({ name, format: def.format ?? "unspecified", type: geometryType(def.format),
      primary: isPrimaryGeometry(def), readOnly: Boolean(def.readOnly) }));
  Object.assign(state, { collection, info, geometries });
  map.show(state.dataset.collections, collection, geometries);
  showHeading(collection.title || collection.id, collection.description);
  showFacts();
  browse();
  await map.load({ fit });
}

function showFacts() {
  const rows = state.geometries.map((g) => {
    const notes = [g.primary && "primary", g.readOnly && "set by server"].filter(Boolean).join(", ");
    const detail = [h("span", { className: "swatch", style: `background: ${map.colorOf(g.name)}` }),
      `${g.name}: ${g.format}${notes && ` (${notes})`}`];
    if (!g.type) { // the schema doesn't say which type, so the user chooses
      const choose = h("select", { onchange: () => { g.type = choose.value; } }, ...GEOMETRY_TYPES.map((t) => new Option(t)));
      g.type = choose.value;
      detail.push(", draw as ", choose);
    }
    return ["Geometry", detail];
  });
  const methods = Object.keys(state.info.can).filter((method) => state.info.can[method]);
  rows.push(["Write methods", [methods.join(", ") || "none (read only)"]]);
  $("facts").replaceChildren(...rows.flatMap(([term, detail]) => [h("dt", {}, term), h("dd", {}, ...detail)]));
}

async function openProcess(summary) {
  const process = await api.describeProcess(summary);
  clearMode();
  showHeading(process.title || process.id, process.description);
  map.show(state.dataset.collections);
  // OGC API Processes describes the inputs one by one; combine them into one schema.
  const inputs = Object.entries(process.inputs ?? {});
  showForm(new SchemaForm({
    properties: Object.fromEntries(inputs.map(([id, input]) => [id, { description: input.description, ...input.schema }])),
    required: inputs.filter(([, input]) => (input.minOccurs ?? 1) > 0).map(([id]) => id),
  }));
  const execute = api.executeUrlOf(process);
  $("hint").textContent = execute ? "Fill in the inputs and execute." : "The process declares no execute link.";
  showButtons(execute && button("Execute", () =>
    request("POST", execute, { inputs: state.form.read() }, "application/json")));
}

function showHeading(title, description = "") {
  $("title").textContent = title;
  $("description").textContent = description;
  $("description").classList.remove("expanded");
  $("facts").replaceChildren();
}

function clearMode() {
  Object.assign(state, { feature: null, shapes: {}, changed: new Set(), picking: null });
  editor.stop();
  map.hideFeature(null);
  map.showSelection({});
  $("hint").textContent = "";
  $("geometry-picker").hidden = true;
  showForm(null);
  showButtons();
}

function browse() {
  const { can } = state.info;
  clearMode();
  $("hint").textContent = can.POST ? "Click a feature on the map to see it, or New to create one." : "Click a feature on the map to see it.";
  showButtons(can.POST && button("New", startCreate));
}

function startCreate() {
  showForm(new SchemaForm(state.info.schema, { creating: true, onPick: pickLink }));
  showGeometryPicker(true);
  $("hint").textContent = state.geometries.length ? "Click the map to draw, drag vertices to adjust, fill in the form." : "Fill in the form.";
  showButtons(button("Create (POST)", () => request("POST", state.info.items, featureBody())), button("Cancel", browse));
}

function openFeature(feature) {
  const { items, schema, can } = state.info;
  const editable = can.PUT || can.PATCH;
  const copy = structuredClone(feature);
  const shapes = Object.fromEntries(state.geometries.map(({ name, primary }) =>
    [name, (primary ? copy.geometry : copy.properties[name]) ?? null]));
  const url = `${items}/${encodeURIComponent(copy.id)}`;
  Object.assign(state, { feature: copy, shapes, changed: new Set() });

  map.hideFeature(copy.id);
  showForm(new SchemaForm(schema, { editable, onPick: pickLink }));
  state.form.fill(copy.properties, copy.id);
  showGeometryPicker(editable);
  $("hint").textContent = editable ? "Drag the vertices or change the form, then save." : "This collection is read only.";
  showButtons(
    can.PUT && button("Replace (PUT)", () => request("PUT", url, featureBody(copy.id))),
    can.PATCH && button("Patch (PATCH)", () => request("PATCH", url, mergePatch(), "application/merge-patch+json")),
    can.DELETE && button("Delete", () => request("DELETE", url)),
    button("Close", browse));
}

/** A popup on a clicked feature, from any collection; "Show info" opens it in the panel. */
function showPopup(feature, collection, latlng) {
  map.showPopup(latlng, h("div", { className: "popup" },
    h("strong", {}, collection.title || collection.id),
    h("div", { className: "id" }, String(feature.id), button("Copy", (event) => // e.g. to paste into a link field
      navigator.clipboard.writeText(String(feature.id)).then(() => { event.target.textContent = "Copied"; }))),
    button("Show info", async () => {
      map.map.closePopup();
      if (collection !== state.collection) {
        $("collection").value = `collections/${collection.id}`;
        await openChoice({ fit: false }); // the feature was just clicked, so it is in view
      }
      openFeature(feature);
    })));
}

/** Link to a feature by clicking it on the map: its id is added to the link field. */
function pickLink(input, collectionId) {
  state.picking = { input, collectionId };
  $("hint").textContent = `Click a feature in ${collectionId} on the map to link to it.`;
}

function addLink(feature) {
  const { input } = state.picking;
  input.value = [...input.value.split(",").map((id) => id.trim()).filter(Boolean), feature.id].join(", ");
  state.picking = null;
  $("hint").textContent = `Linked to ${feature.id}.`;
}

/** Choose which writable geometry the editor works on; the others stay visible. */
function showGeometryPicker(editable) {
  const writable = state.geometries.filter((g) => !g.readOnly);
  $("geometry-picker").hidden = !editable || !writable.length;
  if ($("geometry-picker").hidden) return map.showSelection(state.shapes);
  const choose = $("geometry-name");
  choose.replaceChildren(...writable.map(({ name, primary }) =>
    h("option", { value: name, style: `color: ${map.colorOf(name)}` }, primary ? `${name} (primary)` : name)));
  choose.onchange = () => editShape(choose.value);
  $("geometry-redraw").onclick = () => { state.shapes[choose.value] = null; state.changed.add(choose.value); editShape(choose.value); };
  editShape(choose.value);
}

function editShape(name) {
  state.shape = name;
  $("geometry-name").style.color = map.colorOf(name);
  map.showSelection(Object.fromEntries(Object.entries(state.shapes).filter(([other, shape]) => other !== name && shape)));
  editor.start(state.shapes[name], state.geometries.find((g) => g.name === name).type, map.colorOf(name));
}

/** The whole feature: the primary geometry in `geometry`, the others among the properties. */
function featureBody(id) {
  const feature = { type: "Feature", ...(id !== undefined && { id }), geometry: null, properties: state.form.read() };
  for (const { name, primary, readOnly } of state.geometries) {
    if (primary) feature.geometry = state.shapes[name] ?? null;
    else if (!readOnly && state.shapes[name]) feature.properties[name] = state.shapes[name];
  }
  return feature;
}

/** Only what changed, as a JSON merge patch. */
function mergePatch() {
  const patch = {};
  const properties = state.form.read({ changed: true });
  for (const name of state.changed) {
    if (state.geometries.find((g) => g.name === name).primary) patch.geometry = state.shapes[name] ?? null;
    else properties[name] = state.shapes[name] ?? null;
  }
  if (Object.keys(properties).length) patch.properties = properties;
  return patch;
}

function showForm(form) {
  state.form = form;
  $("form").replaceChildren(form?.element ?? "");
}

const showButtons = (...buttons) => $("actions").replaceChildren(...buttons.filter(Boolean));
const button = (text, onclick) => h("button", { onclick }, text);

/** Every request goes through the raw request panel: fill it in (after checking the form), then send it. */
function request(method, url, body, contentType = "application/geo+json") {
  if (body && state.form && !state.form.element.reportValidity()) return;
  Object.entries({ method, url, type: contentType, body: body ? JSON.stringify(body, null, 2) : "" })
    .forEach(([key, value]) => { $(`raw-${key}`).value = value; });
  return sendRaw();
}

/** Send what the raw request panel holds, valid or not. */
async function sendRaw() {
  const [method, url, type, body] = ["method", "url", "type", "body"].map((key) => $(`raw-${key}`).value.trim());
  showResponse({ status: "…", line: `${method} ${url}` });
  const result = await api.send(method, url, body, type);
  showResponse({ ...result, line: `${method} ${url} · ${result.sentBytes} B sent` });
  if (result.ok && state.collection) { browse(); await map.load(); }
}

function showResponse({ status, line, ok = true, text = "" }) {
  $("response").hidden = false;
  $("response").className = ok ? "ok" : "error";
  const parts = { status, line, message: ok ? "" : summarize(text), body: text.slice(0, 2000) };
  for (const [part, value] of Object.entries(parts)) $("response").querySelector(`.${part}`).textContent = value;
}

/** The readable part of an error: `description` or `detail` in JSON, the <title> of an HTML page. */
function summarize(text) {
  try { const json = JSON.parse(text); return json.description ?? json.detail ?? text.slice(0, 200); }
  catch { return new DOMParser().parseFromString(text, "text/html").title || text.slice(0, 200); }
}

$("dataset").onchange = () => openDataset();
$("collection").onchange = () => openChoice();
$("description").onclick = () => $("description").classList.toggle("expanded");
$("raw-send").onclick = sendRaw;
$("response").querySelector(".close").onclick = () => { $("response").hidden = true; };
// Nothing fails silently.
addEventListener("error", (e) => showResponse({ status: "!", ok: false, line: e.message }));
addEventListener("unhandledrejection", (e) => showResponse({ status: "!", ok: false, line: String(e.reason) }));

start();
