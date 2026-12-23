# Generate a dataset description from QMS

From the repository root, run the converter with a QMS export, its domain file,
and an output path:

```sh
uv run --project geocomponents python -m geocomponents.convert \
  --uml models/uml/Tiltak_51_qms.json \
  --domain models/example-domain/tiltak.yaml \
  --output /tmp/tiltak-dataset.yaml
```

To convert a different export, supply a [domain file](../reference/domain-file.md)
with an SRID, a Z setting, and a `primary_geometry` for each collection with
several geometries.
