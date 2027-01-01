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

## Optional value and text bounds

Types alone cannot prevent valid-looking but impossible inventory or date values. Add inclusive bounds to numeric or date columns and character-count limits to strings:

```json
{
  "columns": {
    "quantity": {"type": "integer", "minimum": 0, "maximum": 10000},
    "unit_price": {"type": "decimal", "minimum": "0.00", "maximum": "99999.99"},
    "received": {"type": "date", "minimum": "2024-01-01", "maximum": "2027-12-31"},
    "sku": {"type": "string", "min_length": 2, "max_length": 32}
  }
}
```

Numeric bounds use JSON integers or quoted exact numeric strings (quote fractional decimal bounds to avoid binary floating-point rounding); dates use ISO strings. Length limits are nonnegative JSON integers counting Unicode code points after normal cell trimming, not bytes. Invalid option types, reversed bounds, and bounds on unsupported column types are contract errors. Nullable blank cells and absent optional columns bypass bounds; invalid types report only their type error. Duplicate-key checks still run on successfully parsed values. Bounds are optional and reports use issue codes `below_minimum`, `above_maximum`, `below_min_length`, and `above_max_length` without exposing values or bound literals.

These are intentionally lightweight, project-specific constraints inspired by common tabular-data validation needs (see the [Table Schema constraints specification](https://specs.frictionlessdata.io/table-schema/#constraints)); this CLI does not implement the full Table Schema standard.

## Optional exact decimal precision and scale

Avoid silent rounding or numeric overflow in fixed-point database imports.
For a target with an ordinary nonnegative scale no greater than its precision,
declare both:

```json
{"columns": {"unit_price": {"type": "decimal", "precision": 8, "scale": 2}}}
```

This allows up to six digits to the left of the decimal point and two
significant fractional places. The validator rejects values that would need
rounding or exceed the integer capacity; it never rounds or rewrites them.
For example, `123.4500` fits exactly, while `123.451` and `1000000` do not.
Leading zeros, redundant trailing fractional zeros, signs and signed zero
do not consume capacity. Counts are exact even for long decimal coefficients,
independent of Python's decimal arithmetic precision.

Both options must be integers on a decimal column, with precision 1–1000
and scale 0–precision. They are optional and do not affect older contracts.
Reports use `decimal_integer_digits` and `decimal_scale` without exposing the
values or limits. Other constraints still apply; nullable blanks skip checks,
and invalid decimal syntax reports `invalid_type`.

This is a strict preflight check, not a database emulator. Vendor-specific
negative or greater-than-precision scales are not supported. See
[PostgreSQL numeric types](https://www.postgresql.org/docs/current/datatype-numeric.html)
for an example of database rounding and overflow behavior.

## Optional allowed-value lists

Use `enum` to reject unexpected status codes, warehouse names or other categorical import values before the database sees them:

```json
{
  "columns": {
    "status": {"type": "string", "enum": ["pending", "shipped", "cancelled"]},
    "priority": {"type": "integer", "enum": [1, 2, 3]},
    "rate": {"type": "decimal", "enum": ["0.10", "0.25"]},
    "active": {"type": "boolean", "enum": [true]}
  }
}
```

Lists must be nonempty, with unique logical values of the declared type.
Strings are trimmed and compared case-sensitively; numbers and booleans compare
as parsed values (for example, integer `01` matches `1`). Decimal entries
must be quoted exact literals or JSON integers, dates ISO strings, and booleans
JSON booleans or supported boolean strings. Null, blank, fractional JSON
numbers and duplicate logical values are invalid contract declarations.
Nullable blank cells and absent optional columns skip the check.
A disallowed value reports only `not_in_enum` and the declared column and
row, without printing the value or the allowed list. Other constraints
still apply independently. Inspired by [Table Schema's enum constraint](https://specs.frictionlessdata.io/table-schema/#constraints).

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
