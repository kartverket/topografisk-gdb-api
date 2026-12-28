// The describer page (see SPEC.md): upload a QMS export, make the choices the model
// can't, and publish. The server validates everything with geocomponents.
const $ = (id) => document.getElementById(id);
const FKB_ID = "identifikasjon.lokalId";
const FKB_MANAGED = ["identifikasjon.versjonId", "oppdateringsdato"];
const TOKENS = [["timestamp_iso", "timestamp_iso – tidspunkt for skriving"]];
const SRIDS = ["25832", "25833", "25835", "5972", "5973", "5975", "4326"];

let qms = null;     // the uploaded export, sent again on publish
let model = null;   // what the server read from it: collections, geometries, fields, references
let choices = null; // everything the user decides, edited in place by the inputs
let step = 0;

/** An element; `list` and `aria-*` are attributes, everything else a property. */
function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "list" || key.startsWith("aria-")) node.setAttribute(key, value);
    else node[key] = value;
  }
  node.append(...children.filter((child) => child != null && child !== false));
  return node;
}

/** Keep `target[key]` equal to the control's value. */
function bind(control, target, key) {
  control.value = target[key];
  control.addEventListener("input", () => { target[key] = control.value; });
  return control;
}

async function request(path, body) {
  const response = await fetch(path, body && {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function showError(error, target) {
  target.textContent = error.message;
  target.hidden = false;
}

async function showDatasets() {
  const { datasets, client } = await request("/describe/datasets");
  const file = (folder, name, label) =>
    h("a", { href: `/data/${folder}/${encodeURIComponent(name)}.yaml`, target: "_blank" }, label);
  $("datasets").replaceChildren(...datasets.map(({ name, title }) => h("li", {},
    h("div", {}, h("a", { href: `${client}#${encodeURIComponent(name)}`, target: "_blank" }, title),
      h("small", {}, name)),
    h("div", { className: "files" },
      file("descriptions", name, "Beskrivelse"), file("domains", name, "Domenefil")))));
  $("empty").hidden = datasets.length > 0;
  $("count").textContent = datasets.length ? `(${datasets.length})` : "";
}

async function upload(file) {
  if (!file) return;
  $("message").hidden = true;
  try {
    if (file.size > 20 * 1024 * 1024) throw new Error("Filen er for stor (maks 20 MB).");
    qms = JSON.parse(await file.text());
    model = await request("/describe/inspect", { qms });
    choices = {
      fkb: false, srid: "", hasZ: "", id: "", managed: [],
      collections: Object.fromEntries(model.collections.map((c) => [c.name, { primary: "", id: "", managed: [] }])),
    };
    const fkb = [file.name, model.name, model.title].some((name) => /^fkb(?:[-_ ]|[A-ZÆØÅ]|$)/i.test(name));
    if (fkb) setPreset(true);
    step = 0;
    render();
    $("wizard").showModal();
  } catch (error) {
    showError(error, $("message"));
  } finally {
    $("file").value = "";
  }
}

/** Turn the FKB values on or off, leaving everything else the user entered. */
function setPreset(on) {
  choices.fkb = on;
  choices.hasZ = on ? "true" : "";
  choices.id = on && model.id_paths.includes(FKB_ID) ? FKB_ID : "";
  choices.managed = choices.managed.filter((row) => !FKB_MANAGED.includes(row.path));
  if (on) {
    const present = FKB_MANAGED.filter((path) => model.field_paths.includes(path));
    choices.managed.unshift(...present.map((path) => ({ path, token: "timestamp_iso" })));
  }
}

const field = (label, control, hint) =>
  h("label", { className: "field" }, label, control, hint && h("small", { className: "hint" }, hint));

const datalist = (id, values) => h("datalist", { id }, ...values.map((value) => h("option", { value })));

function select(options, placeholder = "Velg …") {
  return h("select", { required: true }, h("option", { value: "" }, placeholder),
    ...options.map(([value, label]) => h("option", { value }, label)));
}

/** Server-managed rows: a field path and a token each. */
function managedRows(rows, listId, changed = () => {}) {
  const list = h("div");
  const draw = () => {
    list.replaceChildren(...rows.map((row, index) => h("div", { className: "row" },
      bind(h("input", { required: true, placeholder: "feltsti", list: listId, "aria-label": "Feltsti" }), row, "path"),
      bind(select(TOKENS), row, "token"),
      h("button", { type: "button", className: "secondary small",
        onclick: () => { rows.splice(index, 1); draw(); changed(); } }, "Fjern"))));
  };
  draw();
  return h("div", {}, list, h("button", {
    type: "button", className: "secondary small",
    onclick: () => {
      rows.push({ path: "", token: "timestamp_iso" });
      draw();
      changed();
      list.lastElementChild.querySelector("input").focus();
    },
  }, "+ Legg til serverstyrt felt"));
}

function commonStep() {
  const preset = h("input", { type: "checkbox", checked: choices.fkb,
    onchange: (event) => { setPreset(event.target.checked); render(); } });
  return [
    h("label", { className: "check" }, preset, "Bruk FKB-forslag for ID, Z og serverstyrte felt"),
    field("Koordinatsystem (SRID)",
      bind(h("input", { type: "number", min: 1, step: 1, required: true, list: "srids" }), choices, "srid"),
      "Skriv en EPSG-kode eller velg et forslag."),
    datalist("srids", SRIDS),
    field("Har geometriene Z-koordinat?", bind(select([["true", "Ja"], ["false", "Nei"]]), choices, "hasZ")),
    field("ID-felt (valgfritt)",
      bind(h("input", { list: "shared-ids", placeholder: "Intern ID" }), choices, "id"),
      "Forslagene finnes i alle samlinger. En samling kan få et annet ID-felt i neste steg."),
    datalist("shared-ids", model.id_paths),
    h("fieldset", {}, h("legend", {}, "Serverstyrte felt i alle samlinger"),
      managedRows(choices.managed, "shared-fields")),
    datalist("shared-fields", model.field_paths),
  ];
}

const sharedPaths = () => choices.managed.map((row) => row.path.trim()).filter(Boolean);

function summaryLine(collection) {
  const own = choices.collections[collection.name];
  const several = collection.geometries.length > 1;
  const managed = sharedPaths().length + own.managed.length;
  return [
    several && !own.primary ? h("span", { className: "todo" }, "Velg primærgeometri")
      : h("span", {}, `${several ? own.primary : collection.geometries[0].name} (primær)`),
    h("span", {}, `ID: ${own.id.trim() || choices.id.trim() || "intern"}`),
    h("span", {}, `${managed} serverstyrte felt`),
    h("span", {}, `${collection.references.length} referanser`),
  ];
}

function collectionRow(collection, index) {
  const own = choices.collections[collection.name];
  const summary = h("summary");
  const refresh = () => summary.replaceChildren(h("strong", {}, collection.name), ...summaryLine(collection));
  const several = collection.geometries.length > 1;
  const geometries = collection.geometries.map((g) => {
    const text = `${g.name} (${g.type}${g.required ? ", påkrevd" : ""})`;
    if (!several) return h("div", {}, `${text} – primær`);
    const radio = h("input", { type: "radio", name: `primary-${index}`, value: g.name, required: true,
      checked: own.primary === g.name, onchange: () => { own.primary = g.name; } });
    return h("label", { className: "check" }, radio, text);
  });
  const shared = sharedPaths();
  const details = h("details", { open: several && !own.primary }, summary, h("div", {},
    h("fieldset", {}, h("legend", {}, several ? "Primærgeometri" : "Geometri"), ...geometries),
    field("ID-felt", bind(h("input", { list: `ids-${index}`, placeholder: choices.id.trim() || "Intern ID" }), own, "id"),
      "Tomt betyr det felles ID-feltet."),
    datalist(`ids-${index}`, collection.id_paths),
    h("fieldset", {}, h("legend", {}, "Serverstyrte felt i denne samlingen"),
      shared.length ? h("small", { className: "hint" }, `I tillegg til de felles: ${shared.join(", ")}.`) : null,
      managedRows(own.managed, `fields-${index}`, refresh)),
    datalist(`fields-${index}`, collection.field_paths.filter((path) => !shared.includes(path))),
    h("fieldset", {}, h("legend", {}, "Referanser"), collection.references.length
      ? h("ul", { className: "references" }, ...collection.references.map((r) => h("li", {}, `${r.property} → ${r.target}`)))
      : h("span", { className: "hint" }, "Ingen referanser."))));
  details.addEventListener("input", refresh);
  details.addEventListener("change", refresh);
  refresh();
  return details;
}

function collectionsStep() {
  const shared = [`EPSG:${choices.srid}`, choices.hasZ === "true" ? "med Z" : "uten Z",
    `ID: ${choices.id.trim() || "intern"}`, `${sharedPaths().length} felles serverstyrte felt`];
  return [
    h("p", { className: "hint" }, `${shared.join(" · ")}. Referansene kommer fra de navigerbare rollene i UML-modellen; navn som beskrivesAv og avgrensesAv gir ingen særregler.`),
    ...model.collections.map(collectionRow),
  ];
}

const managedMap = (rows) => Object.fromEntries(rows.map((row) => [row.path.trim(), row.token]));

/** The choices as a geocomponents domain file. */
function domain() {
  const general = { srid: Number(choices.srid), has_z: choices.hasZ === "true" };
  const ids = model.collections.map((c) => choices.collections[c.name].id.trim() || choices.id.trim());
  const sameId = ids.every((id) => id === ids[0]);
  if (sameId && ids[0]) general.id = ids[0];
  if (choices.managed.length) general.server_managed = managedMap(choices.managed);
  const collections = {};
  model.collections.forEach((collection, index) => {
    const own = choices.collections[collection.name];
    const setting = {};
    if (collection.geometries.length > 1) setting.primary_geometry = own.primary;
    if (!sameId && ids[index]) setting.id = ids[index];
    if (own.managed.length) setting.server_managed = managedMap(own.managed);
    if (Object.keys(setting).length) collections[collection.name] = setting;
  });
  return { general, collections };
}

function render() {
  const [title, build, action] = step === 0
    ? ["Felles innstillinger", commonStep, "Neste"]
    : ["Samlinger", collectionsStep, "Publiser datasett"];
  $("progress").textContent = `Steg ${step + 1} av 2 · ${model.title}`;
  $("wizard-title").textContent = title;
  $("step").replaceChildren(...build());
  $("step").scrollTop = 0;
  $("wizard-error").hidden = true;
  $("back").hidden = step === 0;
  $("next").textContent = action;
}

$("wizard-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  for (const details of $("step").querySelectorAll("details")) {
    if (details.querySelector(":invalid")) details.open = true;
  }
  if (!event.target.reportValidity()) return;
  if (step === 0) {
    step = 1;
    return render();
  }
  $("next").disabled = true;
  $("next").textContent = "Publiserer …";
  $("wizard-error").hidden = true;
  try {
    await request("/describe/publish", { qms, domain: domain() });
    $("wizard").close();
    await showDatasets();
  } catch (error) {
    showError(error, $("wizard-error"));
  } finally {
    $("next").disabled = false;
    $("next").textContent = "Publiser datasett";
  }
});

$("back").addEventListener("click", () => { step = 0; render(); });
$("close").addEventListener("click", () => $("wizard").close());
$("file").addEventListener("change", (event) => upload(event.target.files[0]));
for (const type of ["dragenter", "dragover", "dragleave", "drop"]) {
  $("drop").addEventListener(type, (event) => {
    event.preventDefault();
    $("drop").classList.toggle("dragging", type === "dragenter" || type === "dragover");
    if (type === "drop") upload(event.dataTransfer.files[0]);
  });
}
showDatasets().catch((error) => showError(error, $("message")));
