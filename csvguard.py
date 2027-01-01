"""Validate CSV import contracts without printing cell values."""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

TYPES = {"string", "integer", "decimal", "date", "boolean"}
INT = re.compile(r"[+-]?[0-9]+\Z")
DEC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)\Z")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*\Z")
FORMULA_PREFIXES = frozenset("=+-@＝＋－＠\t\r\n\x00")


class ContractError(ValueError):
    pass


def reject_duplicate_members(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            # Never echo untrusted member names into logs.
            raise ContractError("Duplicate JSON member in contract")
        result[name] = value
    return result


def reject_nonfinite_constant(_value):
    raise ContractError("Non-finite JSON constant in contract")


def load_contract(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"),
                          object_pairs_hook=reject_duplicate_members,
                          parse_constant=reject_nonfinite_constant)
    except ContractError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise ContractError("Cannot read valid JSON contract") from None
    if not isinstance(data, dict) or set(data) - {"columns", "unique", "allow_extra"}:
        raise ContractError("Invalid contract fields")
    cols = data.get("columns")
    if not isinstance(cols, dict) or not cols:
        raise ContractError("columns must be a nonempty object")
    for name, spec in cols.items():
        if not NAME.fullmatch(name) or not isinstance(spec, dict):
            raise ContractError("Invalid column declaration")
        if set(spec) - {"type", "required", "nullable", "reject_formula_prefix",
                        "minimum", "maximum", "min_length", "max_length", "enum",
                        "precision", "scale"}:
            raise ContractError("Unknown column options")
        if not isinstance(spec.get("type", "string"), str) or spec.get("type", "string") not in TYPES:
            raise ContractError("Unknown column type")
        if any(type(spec[k]) is not bool for k in ("required", "nullable", "reject_formula_prefix") if k in spec):
            raise ContractError("Column flags must be booleans")
        if spec.get("reject_formula_prefix", False) and spec.get("type", "string") != "string":
            raise ContractError("reject_formula_prefix is only supported on string columns")
        compile_bounds(spec)
    if type(data.get("allow_extra", False)) is not bool:
        raise ContractError("allow_extra must be a boolean")
    groups = data.get("unique", [])
    if not isinstance(groups, list):
        raise ContractError("unique must be a list of column groups")
    for group in groups:
        if not isinstance(group, list) or not group or any(not isinstance(c, str) or c not in cols for c in group):
            raise ContractError("Invalid unique key")
        if len(set(group)) != len(group):
            raise ContractError("Duplicate column in unique key")
        if any(not cols[c].get("required", True) or cols[c].get("nullable", False) for c in group):
            raise ContractError("Unique key columns must be required and non-nullable")
    return data


def parse_value(value: str, kind: str):
    if kind == "integer" and INT.fullmatch(value):
        return int(value)
    if kind == "decimal" and DEC.fullmatch(value):
        return Decimal(value)
    if kind == "date" and DAY.fullmatch(value):
        return date.fromisoformat(value)
    if kind == "boolean" and value.lower() in {"true", "false", "1", "0"}:
        return value.lower() in {"true", "1"}
    if kind == "string":
        return value
    raise ValueError("type")


def compile_bounds(spec: dict) -> dict:
    """Validate and parse optional constraints exactly once per column."""
    kind = spec.get("type", "string")
    result = {}
    for key in ("minimum", "maximum"):
        if key not in spec:
            continue
        if kind not in {"integer", "decimal", "date"}:
            raise ContractError("Value bounds require integer, decimal or date columns")
        value = spec[key]
        # Quoted decimal literals avoid binary floating-point conversion.
        if type(value) is int and kind != "date":
            try:
                value = str(value)
            except ValueError:
                raise ContractError("Invalid value bound") from None
        if not isinstance(value, str):
            raise ContractError("Value bounds require exact strings or JSON integers")
        try:
            result[key] = parse_value(value, kind)
        except (ValueError, InvalidOperation, OverflowError):
            raise ContractError("Invalid value bound") from None
    if "minimum" in result and "maximum" in result and result["minimum"] > result["maximum"]:
        raise ContractError("Minimum exceeds maximum")
    for key in ("min_length", "max_length"):
        if key not in spec:
            continue
        value = spec[key]
        if kind != "string" or type(value) is not int or value < 0:
            raise ContractError("Length bounds require nonnegative integers on string columns")
        result[key] = value
    if "min_length" in result and "max_length" in result and result["min_length"] > result["max_length"]:
        raise ContractError("Minimum length exceeds maximum length")
    if "precision" in spec or "scale" in spec:
        precision, scale = spec.get("precision"), spec.get("scale")
        if (kind != "decimal" or type(precision) is not int or type(scale) is not int
                or not 1 <= precision <= 1000 or not 0 <= scale <= precision):
            raise ContractError("Decimal precision and scale require integers with 1 <= precision <= 1000 and 0 <= scale <= precision")
        result["decimal_shape"] = (precision, scale)
    if "enum" in spec:
        values = spec["enum"]
        if not isinstance(values, list) or not values:
            raise ContractError("enum must be a nonempty array")
        allowed = set()
        for item in values:
            # Match the same logical representation as parsed CSV cells.
            if type(item) is bool and kind == "boolean":
                item = "true" if item else "false"
            elif type(item) is int and kind in {"integer", "decimal"}:
                try:
                    item = str(item)
                except ValueError:
                    raise ContractError("Invalid enum value") from None
            if not isinstance(item, str) or not item.strip():
                raise ContractError("Invalid enum value")
            try:
                value = parse_value(item.strip(), kind)
            except (ValueError, InvalidOperation, OverflowError):
                raise ContractError("Invalid enum value") from None
            if value in allowed:
                raise ContractError("Duplicate logical enum value")
            allowed.add(value)
        result["enum"] = frozenset(allowed)
    return result


def decimal_digits(value: Decimal):
    """Return exact integer and fractional digit counts, ignoring redundant zeros.

    Decimal.normalize() can round a long coefficient under the current context;
    count the stored digits directly instead, without arithmetic or conversion.
    """
    if value.is_zero():
        return 0, 0
    _, digits, exponent = value.as_tuple()
    integer = max(0, len(digits) + exponent)
    fractional = max(0, -exponent)
    if fractional:
        trailing = 0
        for digit in reversed(digits):
            if digit or trailing == fractional:
                break
            trailing += 1
        fractional -= trailing
    return integer, fractional


def constraint_issues(value, bounds: dict):
    """Yield redacted issue codes without exposing values or limits."""
    if "decimal_shape" in bounds:
        precision, scale = bounds["decimal_shape"]
        integer, fractional = decimal_digits(value)
        if integer > precision - scale:
            yield "decimal_integer_digits"
        if fractional > scale:
            yield "decimal_scale"
    if "enum" in bounds and value not in bounds["enum"]:
        yield "not_in_enum"
    if "minimum" in bounds and value < bounds["minimum"]:
        yield "below_minimum"
    if "maximum" in bounds and value > bounds["maximum"]:
        yield "above_maximum"
    if "min_length" in bounds and len(value) < bounds["min_length"]:
        yield "below_min_length"
    if "max_length" in bounds and len(value) > bounds["max_length"]:
        yield "above_max_length"


def has_formula_prefix(raw: str) -> bool:
    """Conservative check of the first non-space character, retaining control prefixes."""
    for char in raw:
        if char in FORMULA_PREFIXES:
            return True
        if not char.isspace() and char != "\ufeff":
            return False
    return False


def validate(path: Path, contract: dict, limit: int = 100, delimiter: str = ",") -> dict:
    issues = []
    counts = Counter()
    rows = 0
    cols = contract["columns"]
    bounds = {name: compile_bounds(spec) for name, spec in cols.items()}
    groups = contract.get("unique", [])
    seen = [{} for _ in groups]

    def error(code, row, column=None, first_row=None):
        counts[code] += 1
        if len(issues) < limit:
            item = {"code": code, "row": row}
            if column is not None:
                item["column"] = column
            if first_row is not None:
                item["first_row"] = first_row
            issues.append(item)

    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, delimiter=delimiter, strict=True)
            header = next(reader, None)
            if not header:
                error("empty_header", 1)
            else:
                counts_by_header = Counter(header)
                for name, count in counts_by_header.items():
                    if count > 1:
                        error("duplicate_header", 1, name if name in cols else None)
                    if name == "":
                        error("blank_header", 1)
                    elif name not in cols and not contract.get("allow_extra", False):
                        error("extra_header", 1)
                for name, spec in cols.items():
                    if spec.get("required", True) and name not in counts_by_header:
                        error("missing_header", 1, name)
                idx = {name: i for i, name in enumerate(header) if name in cols and counts_by_header[name] == 1}
                for row in reader:
                    rows += 1
                    line = rows + 1
                    if len(row) != len(header):
                        error("row_width", line)
                        continue
                    parsed = {}
                    for name, i in idx.items():
                        spec = cols[name]
                        raw = row[i]
                        if spec.get("reject_formula_prefix", False) and has_formula_prefix(raw):
                            error("formula_prefix", line, name)
                            continue
                        value = raw.strip()
                        if not value:
                            if not spec.get("nullable", False):
                                error("blank_value", line, name)
                            continue
                        try:
                            parsed[name] = parse_value(value, spec.get("type", "string"))
                        except (ValueError, InvalidOperation, OverflowError):
                            error("invalid_type", line, name)
                            continue
                        for code in constraint_issues(parsed[name], bounds[name]):
                            error(code, line, name)
                    for group, already in zip(groups, seen):
                        if not all(name in parsed for name in group):
                            continue
                        key = tuple(parsed[name] for name in group)
                        if key in already:
                            error("duplicate_key", line, ",".join(group), already[key])
                        else:
                            already[key] = line
    except (csv.Error, UnicodeError):
        error("invalid_csv", rows + 2)
    except OSError:
        error("unreadable_input", 0)
    return {"schema_version": 1, "valid": not counts, "rows": rows,
            "error_count": sum(counts.values()), "counts": dict(sorted(counts.items())),
            "issues": issues, "truncated": sum(counts.values()) > len(issues)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file", type=Path, nargs="?")
    parser.add_argument("contract", type=Path, nargs="?")
    parser.add_argument("--check-contract", type=Path, metavar="CONTRACT",
                        help="validate the JSON contract without opening a CSV")
    parser.add_argument("--max-issues", type=int, default=100)
    parser.add_argument("--delimiter", choices=[",", ";", "\t"], default=",")
    args = parser.parse_args(argv)
    if args.max_issues < 0:
        parser.error("--max-issues must be nonnegative")
    if args.check_contract is not None:
        if args.csv_file is not None or args.contract is not None:
            parser.error("--check-contract cannot be combined with positional arguments")
    elif args.csv_file is None or args.contract is None:
        parser.error("provide CSV and contract paths, or --check-contract CONTRACT")
    try:
        contract = load_contract(args.check_contract if args.check_contract is not None else args.contract)
    except ContractError as exc:
        print(json.dumps({"valid": False, "contract_error": str(exc)}))
        return 2
    if args.check_contract is not None:
        print(json.dumps({"schema_version": 1, "valid": True, "contract_check": True}))
        return 0
    report = validate(args.csv_file, contract, args.max_issues, args.delimiter)
    print(json.dumps(report, indent=2))
    if "unreadable_input" in report["counts"]:
        return 2
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
