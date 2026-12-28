# Describer specification

A browser tool that turns a UML model into a dataset served by geocomponents, ready to explore in the [dev client](../dev-client/README.md).

## Rules

* **geocomponents decides.** The upload is parsed with `parse_qms_json`, the choices are validated as a `DomainDef` and converted with `convert_qms`. The describer offers only what a [domain file](../geocomponents/docs/reference/domain-file.md) can express and never changes the converter.
* **Add only.** A saved dataset is never edited or overwritten; editing waits for migrations in geocomponents.
* **Norwegian** user interface.

## Flow

1. **Start page.** A drop zone that also opens a file picker, and the saved datasets. Each links to the dev client and to its description and domain file.
2. **Upload.** A QMS JSON export; the file name does not matter. An unreadable file is reported on the page.
3. **Felles.** Settings for every collection:
   * *FKB preset*, on when the catalogue short name, title or file name starts with "FKB": Z, ID `identifikasjon.lokalId`, and `identifikasjon.versjonId` and `oppdateringsdato` as `timestamp_iso`, each only when present in every collection. Turning it off removes only these values.
   * *SRID*, typed or picked from suggestions; never filled in advance.
   * *Z*, yes or no.
   * *ID field*, optional. Suggestions are the string fields, at most one object deep, found in every collection.
   * *Server-managed fields*, rows of a field path and a token (`timestamp_iso`). Suggestions are the fields found in every collection.
4. **Samlinger.** One expandable row per collection, so this step is also the review. A closed row summarises the primary geometry, ID, server-managed fields and references. A row that still needs a choice is open and marked. Each row has:
   * *Primary geometry*, required when there are several, never chosen in advance. Every geometry is listed with its type and whether it is required.
   * *ID field*; empty means the shared one.
   * *Server-managed fields* for this collection only, suggesting its own fields.
   * *References*, the navigable UML roles, read only. Names such as `beskrivesAv*` and `avgrensesAv*` carry no rules.
5. **Publish** from the Samlinger step.

When every collection ends up with the same ID it is written as `general.id`, otherwise per collection.

## Publishing

1. Validate and convert. An error is shown in the dialog; nothing is written.
2. Refuse a name that is already saved, ignoring case.
3. Write `data/descriptions/<name>.yaml` and `data/domains/<name>.yaml`.
4. Deploy: start the database, drop any schema `<name>` left over (a new dataset starts empty), apply the schema, restart the API, and wait until the API lists every saved dataset.
5. If deploying fails, delete both files and show the error in the dialog; the choices are kept for another try.

One publish runs at a time.

## Runtime

* Started from the repository root with `uv run --project geocomponents python describer/server.py`; needs Docker.
* `:8081` the describer, `:8082` the dev client (its own `server.py`, forwarding to the API), `:8001` the API. Database and API are a separate compose project with its own volume, started only by the describer.
* At startup the describer deploys unless the API already lists every saved dataset. A failure is logged; the page still works.
* It serves only its own page, script and style, and the files under `data/`.

## Constraints

* No build step: one HTML page, one ES module, one stylesheet; Python standard library plus geocomponents.
* `server.py` and `app.js` under 300 lines each.
* Tests in `test_server.py` cover reading uploads, publishing, rollback and startup; the page itself has none.
