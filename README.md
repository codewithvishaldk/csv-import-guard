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

## Optional spreadsheet formula-risk check

For text fields that may later be opened in a spreadsheet, opt into a conservative prefix check:

```json
{"columns": {"reference": {"type": "string", "reject_formula_prefix": true}}}
```

This emits a redacted `formula_prefix` issue for a selected string cell starting with a potentially formula-triggering character, including full-width variants, tab, CR, LF or NUL (older Python CSV parsers may instead reject a NUL-containing input as `invalid_csv`). Leading whitespace and BOM cannot hide a flagged prefix. Legitimate text beginning with a sign or @ can also be flagged; select columns deliberately. The default is disabled, so ordinary signed numeric columns and existing contracts are unchanged. The original CSV is never modified and flagged cell contents are never included in the report.

This is a **risk detector, not a spreadsheet sanitizer or a safety guarantee**. It checks only opted-in string columns, using the selected CSV dialect; it does not inspect unselected columns or certify exports safe for all spreadsheet applications. See [OWASP's CSV injection guidance](https://community.owasp.org/attacks/CSV_Injection) for context and export-specific mitigations.

## Check a contract before importing data

Run `python csvguard.py --check-contract example-contract.json` to validate the contract without opening any CSV. This is useful for CI checks on schema changes before real input files are available. Exit 0 means the contract is valid, and exit 2 means invalid or unreadable contract. The success result includes `contract_check: true` and does not report CSV rows.

Contracts reject repeated JSON member names at every nesting level instead of silently allowing the last value to overwrite a previous one. Non-standard `NaN` and infinity constants and excessively nested invalid contracts are rejected. Error messages never include untrusted member names. Existing well-formed contracts and CSV validation commands continue to work.

## In a CI/import pipeline

Run the validator before your actual importer and fail on a non-zero exit:

```sh
python csvguard.py staging/export.csv contract.json --max-issues 25
```

No real customer data is included in this repository. Example inventory data is synthetic. This is a preflight check, not an importer, financial validator, or full RFC dialect detector. It streams records but retains unique-key tuples in memory; for very large datasets use a database uniqueness check. Reports omit raw values, but row counts and declared field names can still reveal structure, so review before publishing logs.

MIT licensed. Contributions welcome via focused issues or tested PRs.
