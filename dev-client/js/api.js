// All talk with the API: the client follows its links and reads what it declares.
import { REL } from "./ogc.js";

const PROXY = "/api"; // server.py forwards /api/* to the API

/** The first link with this rel (and media type), as a path through the proxy. */
function link(links = [], rel, type) {
  const found = links.find((l) => l.rel === rel && (!type || l.type === type));
  return found && PROXY + new URL(found.href).pathname.replace(/\/$/, "");
}

async function get(url, params = {}, accept = "application/json") {
  const response = await fetch(`${url}?${new URLSearchParams(params)}`, { headers: { Accept: accept } });
  if (!response.ok) throw new Error(`GET ${url}: ${response.status}`);
  return response.json();
}

/** Every dataset in the /datasets index, with its collections and processes. */
export async function discover() {
  const { datasets } = await get(`${PROXY}/datasets`);
  return Promise.all(datasets.map(async (dataset) => {
    const landing = await get(link(dataset.links, "service-desc"));
    const processes = link(landing.links, REL.processes);
    const [{ collections }, { processes: list = [] }] = await Promise.all([
      get(link(landing.links, "data")),
      processes ? get(processes).catch(() => ({})) : {},
    ]);
    return { ...dataset, collections, processes: list };
  }));
}

/** Where a collection's features are; one feature is at `{items}/{featureId}` (Part 1). */
export const itemsOf = (collection) => link(collection.links, "items", "application/geo+json");

/** A collection's schema and the write methods the server allows on it. */
export async function describeCollection(collection) {
  const items = itemsOf(collection);
  const [schema, onItems, onItem] = await Promise.all([
    get(link(collection.links, REL.schema), {}, "application/schema+json"),
    allowedMethods(items),
    allowedMethods(`${items}/any`), // the same for every feature
  ]);
  const can = { POST: onItems.has("POST") };
  for (const method of ["PUT", "PATCH", "DELETE"]) can[method] = onItem.has(method);
  return { items, schema, can };
}

async function allowedMethods(url) {
  const response = await fetch(url, { method: "OPTIONS" });
  return new Set((response.headers.get("allow") ?? "").split(",").map((m) => m.trim()));
}

export const getFeatures = async (collection, bbox) =>
  (await get(itemsOf(collection), { limit: 1000, ...(bbox && { bbox }) }, "application/geo+json")).features;

export const describeProcess = (summary) => get(link(summary.links, "self"));

export const executeUrlOf = (process) => link(process.links, REL.execute);

/** Send a request (body as text) and return the outcome, successful or not. */
export async function send(method, url, body, contentType) {
  const response = await fetch(url, { method, headers: body ? { "Content-Type": contentType } : {}, body: body || undefined });
  return { ok: response.ok, status: response.status, sentBytes: new Blob([body]).size, text: await response.text() };
}
