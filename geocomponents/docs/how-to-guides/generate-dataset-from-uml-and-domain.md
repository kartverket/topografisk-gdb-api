# Generate dataset from UML and domain file

Run the following command in the root of the project to generate a dataset from a JSON QMS export and a YAML domain file:

```
uv run --project geocomponents python -m geocomponents.convert --uml [path/to/qms_export.json] --domain [path/to/domain_file.yaml] --output [desired/output/path.yaml]
```
