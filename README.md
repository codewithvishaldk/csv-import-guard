# CSV Import Guard

A zero-dependency Python CLI for checking a CSV against a versioned import contract **before** a database import. It reports logical row numbers, contract column names and error codes—never CSV cell contents or unknown header text. No network, database access, data uploads or source modification.

## Quick start

Requires Python 3.10+.

```sh
python csvguard.py example-valid.csv example-contract.json
python csvguard.py example-invalid.csv example-contract.json
python -m unittest -v
```

The invalid example returns exit 1 and reports an invalid integer, a duplicate compound key, and invalid decimal and date fields. Exit codes: **0** valid, **1** validation errors, **2** invalid contract, CLI usage or unreadable input.

## Contract format

```json
{
  "columns": {
    "sku": {"type": "string"},
    "warehouse": {"type": "string"},
    "quantity": {"type": "integer"},
    "unit_price": {"type": "decimal"},
    "notes": {"required": false, "nullable": true}
  },
  "unique": [["sku", "warehouse"]],
  "allow_extra": false
}
```

Types: string, integer, decimal (no exponent or currency symbol), ISO date (YYYY-MM-DD), boolean (true/false/1/0, case insensitive). Column headers are case sensitive. By default headers are required and cells non-nullable. Optional columns may be absent; if present their cells must meet the type and nullability rule. Unique keys may contain multiple required, non-nullable columns and compare typed values; integers 01 and 1 are equivalent. Whitespace around each cell is ignored.

Output is JSON with a versioned schema, total rows, per-code counts, and bounded issue list. Use `--max-issues 20` to cap details without losing counts, or `--delimiter ";"` for semicolon-separated exports. Logical row 1 is the header, even for quoted multiline records. Unknown header names are deliberately suppressed.

## In a CI/import pipeline

Run the validator before your actual importer and fail on a non-zero exit:

```sh
python csvguard.py staging/export.csv contract.json --max-issues 25
```

No real customer data is included in this repository. Example inventory data is synthetic. This is a preflight check, not an importer, financial validator, or full RFC dialect detector. It streams records but retains unique-key tuples in memory; for very large datasets use a database uniqueness check. Reports omit raw values, but row counts and declared field names can still reveal structure, so review before publishing logs.

MIT licensed. Contributions welcome via focused issues or tested PRs.
