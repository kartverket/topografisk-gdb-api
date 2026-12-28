# Dev client specification

A browser client for trying out the geocomponents API by hand: browse, create,
edit and delete features, run processes, and send raw requests to see how the
server responds.

## Hard rule: learn only from the API

The client knows nothing about geocomponents in advance. Everything it does
follows from what the running API declares:

* the `/datasets` index and the links in API responses,
* collection descriptions and `/schema` documents,
* the `Allow` header of `OPTIONS` responses,
* process descriptions.

The client may rely on published standards that give those declarations their
meaning: HTTP, JSON Schema, GeoJSON (RFC 7946), JSON Merge Patch (RFC 7396),
and OGC API Features Parts 1, 4 and 5 and OGC API Processes.

It must not encode anything else: no knowledge from the geocomponents docs, no
special cases for particular datasets or collections, no workarounds for
server behaviour. When the API declares one thing and does another, the client
follows the declaration and the server's error shows the mismatch.

This rule may later be relaxed for processes, so that the client can use a
process's documentation to offer a dedicated way of running it.

## Constraints

* **Light:** no build step and nothing to install. Plain HTML, CSS and ES
  modules, plus Leaflet from a CDN for the map. At most 600 lines of
  JavaScript, not counting `ogc.js`, which only holds what the standards
  define (link relations, Part 5 roles and geometry formats, GeoJSON
  structure).
* **Readable:** idiomatic modern JavaScript, small modules, short functions,
  comments only where the reason isn't obvious.
* **Local proxy:** a small Python standard-library server serves the client
  and forwards `/api/*` to the API, so every request is same-origin. (Without
  it, a 500 from an unhandled exception arrives without CORS headers, and the
  browser hides it as "NetworkError".)
* **No tests.**

## Discovery

1. `GET /datasets` lists the datasets. For each, follow its `service-desc`
   link to the dataset's landing page.
2. From the landing page, follow `data` to the collections and the
   `.../rel/ogc/1.0/processes` link to the processes. No processes link, or a
   failing one, means the dataset has no processes.
3. Within a collection, use the links the collection description gives:
   `items` (GeoJSON) for features and the Part 5 schema link for `/schema`.
   A feature's URL is `{items}/{featureId}` (Part 1).
4. The write methods come from `OPTIONS` on the items URL (`POST`) and on an
   item URL (`PUT`, `PATCH`, `DELETE`).
5. A process's inputs come from its description; it is run through its
   `execute` link.

Formats are chosen with the `Accept` header, not query parameters. Absolute
links from the API are rewritten to go through the proxy.

## Layout

* **Side panel** on the left, from the top:
  * a **dataset** drop-down;
  * below it, a **collection** drop-down for the chosen dataset, listing its
    collections and, in a group of their own, its processes;
  * title and description of what is chosen, facts (geometries, write
    methods), a hint about what to do next, action buttons, the form, and the
    raw request panel at the bottom.

  Choosing a dataset shows its collections on the map before any is opened.
  The choice is kept in the URL hash, so a reload reopens it.
* **Map** filling the rest of the window, with zoom buttons and the layer list
  at top left.
* **Response box** at bottom right after each request: status code, method and
  URL, bytes sent, the error message on failure, and the response body.
  Green for success, red for failure. Can be closed.

Long descriptions are clamped to a few lines; clicking expands them.

## Map

* Features are loaded for the current view (`bbox`) and reloaded when the map
  moves. On opening a collection, the map moves to its features only if they
  are out of view or would be too small to see.
* The layer list has one toggle per collection of the selected dataset. The
  open collection is coloured; the others are grey context. All are clickable.
  Toggles are kept when switching collections, and hidden collections are not
  fetched.
* There is no background map.

## Geometries

* A geometry is a schema property whose `format` starts with `geometry-`, or
  that has `x-ogc-role: primary-geometry`.
* The `primary-geometry` one is the GeoJSON `geometry`; the others are in
  `properties`.
* The `format` names the GeoJSON type to draw (`geometry-polygon` →
  `Polygon`). If it doesn't name one (`geometry-any`, or no format), the user
  chooses the type.
* Each geometry property has its own color, shown as a swatch in the panel.
  All geometries of every feature are drawn on the map.
* While creating or editing, a drop-down picks which geometry the map editor
  works on. The others stay visible in their colors. `readOnly` geometries are
  shown but not offered.
* Drawing: each map click adds a vertex (a click replaces a point). Editing:
  every vertex is draggable. *Redraw* discards the chosen geometry and starts
  drawing it again.

## Forms from JSON Schema

One form builder serves both collection schemas and process inputs.

| Schema | Input |
| --- | --- |
| `enum` | drop-down with an empty choice |
| `boolean` | drop-down: empty, true, false |
| `integer`, `number` | number field |
| `string` with `format: date` | date field |
| other `string` | text field, `format` as placeholder |
| `array` of scalars | comma-separated text field |
| `object` with `properties` | a group of fields |
| anything else | JSON text field |

* Required fields are marked with `*`; `description` is the field's tooltip.
* `readOnly` fields are shown but never sent.
* The `x-ogc-role: id` field can only be set when creating. When showing a
  feature, it shows the feature's `id` if the properties don't contain it.
* An array whose items have `x-ogc-role: reference` notes the target
  collection from `x-ogc-collectionId` in its label. Its values are whatever
  the items schema says (e.g. uuid strings). A *Pick* button next to it lets
  the user click a feature of that collection on the map to add its id.
* Empty fields are left out. Values are converted to the type the schema asks
  for.
* The fields form a real HTML form, so the browser checks them before the
  client sends: `required`, and the JSON Schema limits `maxLength`,
  `minLength`, `pattern`, `minimum` and `maximum` as HTML attributes.

## Modes and requests

Buttons appear only for methods the server allows.

* **Browse:** clicking any feature on the map, in any collection and on any of
  its geometries, shows a popup with its collection and id. Its *Show info*
  button opens the feature in the panel, switching to its collection first
  without moving the map. *New* starts creating.
* **Create:** draw the geometries and fill in the form, then *Create* sends
  `POST` to the items URL with the whole feature.
* **Edit:** the form is filled from the feature.
  * *Replace* sends `PUT` with the whole feature and its `id`.
  * *Patch* sends `PATCH` as `application/merge-patch+json` with only what
    changed: changed fields (cleared ones as `null`) and changed geometries.
  * *Delete* sends `DELETE`.
  * *Close*, or clicking the empty map, goes back to browsing.
  * Without `PUT` and `PATCH` the form is read-only.
* **Process:** the inputs form, and *Execute* posts `{"inputs": {...}}` as
  `application/json`.

After a successful write the client returns to browsing and reloads the
features.

## Raw request

Every request goes through the raw request panel: the client fills in method,
URL, content type and body, and sends what the panel holds. The panel can be
edited and sent again, valid or not; the browser's form checks do not apply
there.

## Errors

Nothing fails silently: request failures and uncaught errors show in the
response box. The message is the response's `description` or `detail` for
JSON, the page `<title>` for HTML, or the start of the body.
