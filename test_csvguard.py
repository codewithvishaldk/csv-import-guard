import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from csvguard import ContractError, load_contract, validate


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.contract = {"columns": {"id": {"type": "integer"}, "region": {"type": "string"},
                         "amount": {"type": "decimal"}, "active": {"type": "boolean"},
                         "date": {"type": "date"}, "memo": {"required": False, "nullable": True}},
                         "unique": [["id", "region"]]}
        self.schema = self.root / "schema.json"
        self.schema.write_text(json.dumps(self.contract), encoding="utf-8")
        self.header = "id,region,amount,active,date\n"

    def report(self, data, **kwargs):
        source = self.root / "input.csv"
        source.write_text(data, encoding="utf-8")
        return validate(source, load_contract(self.schema), **kwargs)

    def test_valid(self):
        self.assertTrue(self.report(self.header + "1,north,0.10,true,2024-02-29\n")["valid"])

    def test_number_normalization_duplicate(self):
        r = self.report(self.header + "1,north,1.00,1,2026-01-01\n01,north,2.00,false,2026-01-02\n")
        self.assertEqual(r["issues"], [{"code": "duplicate_key", "row": 3, "column": "id,region", "first_row": 2}])

    def test_compound_unique(self):
        self.assertTrue(self.report(self.header + "1,north,1.00,1,2026-01-01\n1,south,2.00,false,2026-01-02\n")["valid"])

    def test_types_and_empty(self):
        r = self.report(self.header + "1,north,NaN,maybe,2026-02-29\n2,,2.0,true,2026-01-01\n")
        self.assertEqual(r["counts"], {"blank_value": 1, "invalid_type": 3})

    def test_no_values_or_unknown_headers(self):
        r = self.report(self.header.strip() + ",SECRET-ABC\n1,PRIVATE,SECRET-XYZ,true,2026-01-01,x\n")
        self.assertNotIn("SECRET", json.dumps(r))
        self.assertNotIn("PRIVATE", json.dumps(r))

    def test_duplicate_header(self):
        self.assertEqual(self.report("id,id,region,amount,active,date\n1,2,north,1,true,2026-01-01\n")["counts"], {"duplicate_header": 1})

    def test_missing_header(self):
        self.assertEqual(self.report("id,region,amount,active\n")["counts"], {"missing_header": 1})

    def test_bad_width(self):
        self.assertEqual(self.report(self.header + "1,only-two\n")["counts"], {"row_width": 1})

    def test_max_issues_counts_all(self):
        r = self.report(self.header + "x,north,NaN,no,invalid\n", limit=1)
        self.assertEqual(r["error_count"], 4)
        self.assertEqual(len(r["issues"]), 1)
        self.assertTrue(r["truncated"])

    def test_malformed_quoting(self):
        self.assertEqual(self.report(self.header + '1,"unterminated\n')["counts"], {"invalid_csv": 1})

    def test_multiline_logical_row(self):
        r = self.report(self.header.strip() + ",memo\n1,north,1,true,2026-01-01,\"line 1\nline 2\"\n01,north,2,true,2026-01-01,ok\n")
        self.assertEqual(r["issues"][0]["row"], 3)

    def test_bom(self):
        self.assertTrue(self.report("\ufeff" + self.header + "1,north,1,true,2026-01-01\n")["valid"])

    def test_contract_reject_optional_key(self):
        self.contract["unique"] = [["memo"]]
        self.schema.write_text(json.dumps(self.contract), encoding="utf-8")
        with self.assertRaises(ContractError):
            load_contract(self.schema)

    def enable_formula_guard(self, column="memo"):
        self.contract["columns"][column]["reject_formula_prefix"] = True
        self.schema.write_text(json.dumps(self.contract), encoding="utf-8")

    def test_formula_guard_is_opt_in(self):
        r = self.report(self.header.strip() + ",memo\n1,north,-2.5,true,2026-01-01,=1+1\n")
        self.assertTrue(r["valid"])

    def test_formula_guard_redacts_and_counts(self):
        self.enable_formula_guard()
        data = self.header.strip() + ",memo\n"
        data += "1,north,-2.5,true,2026-01-01,=1+1\n"
        data += '2,south,3,true,2026-01-01," +1+1,PRIVATE"\n'
        report = self.report(data, limit=1)
        self.assertEqual(report["counts"], {"formula_prefix": 2})
        self.assertEqual(report["issues"], [{"code": "formula_prefix", "row": 2, "column": "memo"}])
        self.assertTrue(report["truncated"])
        self.assertNotIn("PRIVATE", json.dumps(report))
        self.assertNotIn("=1+1", json.dumps(report))

    def test_formula_guard_unicode_and_control(self):
        import csv
        self.enable_formula_guard()
        path = self.root / "input.csv"
        values = ["＝1+1", "＋1", "－1", "＠name", "@name", "-text", "+text", "\ttext",
                  "\rtext", "\ntext", " \ttext", "\u00a0=1+1", "\ufeff=1+1"]
        with path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["id", "region", "amount", "active", "date", "memo"])
            for i, value in enumerate(values):
                writer.writerow([i, "north", "-1.5", "true", "2026-01-01", value])
        report = validate(path, load_contract(self.schema))
        self.assertEqual(report["counts"], {"formula_prefix": len(values)})

    def test_formula_guard_nul_fails_closed_across_python_versions(self):
        self.enable_formula_guard()
        # Older Python CSV implementations reject NUL during parsing.
        # Construct the fixture directly instead of relying on csv.writer.
        report = self.report(self.header.strip() + ",memo\n1,north,-1,true,2026-01-01,\x00text\n")
        self.assertFalse(report["valid"])
        self.assertIn(report["counts"], ({"formula_prefix": 1}, {"invalid_csv": 1}))
        self.assertNotIn("text", json.dumps(report))

    def test_formula_guard_normal_text_and_nullable(self):
        self.enable_formula_guard()
        r = self.report(self.header.strip() + ",memo\n1,north,-2.5,true,2026-01-01,hello = world\n"
                        "2,north,1,true,2026-01-01,\n3,north,2,true,2026-01-01,  safe text\n")
        self.assertTrue(r["valid"])

    def test_formula_guard_optional_column_absent(self):
        self.enable_formula_guard()
        self.assertTrue(self.report(self.header + "1,north,1,true,2026-01-01\n")["valid"])

    def test_formula_guard_rejects_bad_contracts(self):
        self.enable_formula_guard("amount")
        with self.assertRaises(ContractError):
            load_contract(self.schema)
        self.contract["columns"]["amount"].pop("reject_formula_prefix")
        self.contract["columns"]["memo"]["reject_formula_prefix"] = "true"
        self.schema.write_text(json.dumps(self.contract), encoding="utf-8")
        with self.assertRaises(ContractError):
            load_contract(self.schema)

    def test_formula_guard_cli_exit(self):
        self.enable_formula_guard()
        script = Path(__file__).with_name("csvguard.py")
        source = self.root / "input.csv"
        source.write_text(self.header.strip() + ",memo\n1,north,-1,true,2026-01-01,=1+1\n", encoding="utf-8")
        result = subprocess.run([sys.executable, str(script), str(source), str(self.schema)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["counts"], {"formula_prefix": 1})

    def test_duplicate_contract_members_at_each_level(self):
        for payload in (
            '{"columns":{"id":{}},"columns":{"other":{}}}',
            '{"columns":{"id":{},"id":{"nullable":true}}}',
            '{"columns":{"id":{"required":true,"required":false}}}',
            '{"columns":{"id":{}},"allow_extra":false,"allow_extra":true}',
            r'{"columns":{"id":{},"\u0069d":{}}}',
            '{"columns":{"SECRET":{"type":"string","type":"integer"}}}',
        ):
            with self.subTest(payload=payload):
                self.schema.write_text(payload, encoding="utf-8")
                with self.assertRaisesRegex(ContractError, "Duplicate JSON member") as ctx:
                    load_contract(self.schema)
                self.assertNotIn("SECRET", str(ctx.exception))

    def test_nonfinite_contract_constants(self):
        for value in ("NaN", "Infinity", "-Infinity"):
            self.schema.write_text('{"columns":{"id":{}},"allow_extra":' + value + '}', encoding="utf-8")
            with self.assertRaisesRegex(ContractError, "Non-finite JSON constant"):
                load_contract(self.schema)

    def test_excessively_nested_contract_is_rejected(self):
        self.schema.write_text("[" * 2000 + "0" + "]" * 2000, encoding="utf-8")
        with self.assertRaises(ContractError):
            load_contract(self.schema)

    def test_contract_check_cli(self):
        script = Path(__file__).with_name("csvguard.py")
        cmd = [sys.executable, str(script), "--check-contract", str(self.schema)]
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout),
                         {"schema_version": 1, "valid": True, "contract_check": True})
        self.schema.write_text('{"columns":{"SECRET":{},"SECRET":{}}}', encoding="utf-8")
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("SECRET", result.stdout + result.stderr)
        self.assertIn("Duplicate JSON member", json.loads(result.stdout)["contract_error"])
        self.assertEqual(subprocess.run(cmd + ["input.csv"], capture_output=True).returncode, 2)
        self.assertEqual(subprocess.run([sys.executable, str(script), "input.csv"],
                                        capture_output=True).returncode, 2)

    def set_column_bounds(self, column, **options):
        self.contract["columns"][column].update(options)
        self.schema.write_text(json.dumps(self.contract), encoding="utf-8")

    def test_inclusive_numeric_and_date_bounds(self):
        self.set_column_bounds("id", minimum=1, maximum="3")
        self.set_column_bounds("amount", minimum="0.1", maximum="0.3")
        self.set_column_bounds("date", minimum="2024-02-29", maximum="2026-01-01")
        r = self.report(self.header + "1,north,0.10,true,2024-02-29\n"
                        "3,north,0.30,false,2026-01-01\n")
        self.assertTrue(r["valid"])

    def test_out_of_range_values_are_redacted(self):
        self.set_column_bounds("id", minimum=1, maximum=9)
        self.set_column_bounds("amount", minimum="0.1", maximum="0.3")
        self.set_column_bounds("date", minimum="2024-01-01", maximum="2026-01-01")
        r = self.report(self.header + "0,north,0.099999999999999999999,true,2023-12-31\n"
                        "99,north,0.300000000000000000001,true,2026-01-02\n")
        self.assertEqual(r["counts"], {"above_maximum": 3, "below_minimum": 3})
        self.assertNotIn("0.099999", json.dumps(r))
        self.assertNotIn("2023-12-31", json.dumps(r))

    def test_text_length_after_trim_and_nullable(self):
        self.set_column_bounds("memo", min_length=2, max_length=4)
        r = self.report(self.header.strip() + ",memo\n1,north,1,true,2026-01-01, a \n"
                        "2,north,1,true,2026-01-01, café \n3,north,1,true,2026-01-01,\n"
                        "4,north,1,true,2026-01-01, SECRET \n")
        self.assertEqual(r["counts"], {"above_max_length": 1, "below_min_length": 1})
        self.assertNotIn("SECRET", json.dumps(r))
        self.assertTrue(self.report(self.header + "1,north,1,true,2026-01-01\n")["valid"])

    def test_invalid_type_does_not_duplicate_bound_error(self):
        self.set_column_bounds("amount", minimum=0)
        r = self.report(self.header + "1,north,invalid,true,2026-01-01\n")
        self.assertEqual(r["counts"], {"invalid_type": 1})

    def test_bound_errors_are_counted_despite_limit(self):
        self.set_column_bounds("id", minimum=4)
        r = self.report(self.header + "1,north,1,true,2026-01-01\n"
                        "1,north,1,true,2026-01-01\n", limit=0)
        self.assertEqual(r["counts"], {"below_minimum": 2, "duplicate_key": 1})
        self.assertEqual(r["issues"], [])
        self.assertTrue(r["truncated"])

    def test_bad_bounds_rejected_without_echo(self):
        cases = [
            ("memo", {"minimum": "SECRET"}),
            ("active", {"maximum": 1}),
            ("date", {"minimum": "2026-02-29"}),
            ("date", {"minimum": 2026}),
            ("id", {"minimum": True}),
            ("id", {"minimum": "1.1"}),
            ("amount", {"maximum": 0.3}),
            ("amount", {"maximum": "NaN"}),
            ("amount", {"minimum": "SECRET"}),
            ("id", {"minimum": 6, "maximum": 5}),
            ("id", {"min_length": 1}),
            ("memo", {"min_length": True}),
            ("memo", {"max_length": -1}),
            ("memo", {"min_length": 5, "max_length": 4}),
        ]
        for col, options in cases:
            with self.subTest(col=col, options=options):
                original = self.contract["columns"][col].copy()
                self.set_column_bounds(col, **options)
                try:
                    with self.assertRaises(ContractError) as ctx:
                        load_contract(self.schema)
                    self.assertNotIn("SECRET", str(ctx.exception))
                finally:
                    self.contract["columns"][col] = original

    def test_bounds_cli_contract_and_input_exit_codes(self):
        script = Path(__file__).with_name("csvguard.py")
        self.set_column_bounds("amount", minimum="0.1")
        source = self.root / "input.csv"
        source.write_text(self.header + "1,north,0.01,true,2026-01-01\n", encoding="utf-8")
        check = subprocess.run([sys.executable, str(script), "--check-contract", str(self.schema)],
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 0)
        result = subprocess.run([sys.executable, str(script), str(source), str(self.schema)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["counts"], {"below_minimum": 1})
        self.set_column_bounds("amount", minimum="SECRET")
        check = subprocess.run([sys.executable, str(script), "--check-contract", str(self.schema)],
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 2)
        self.assertNotIn("SECRET", check.stdout + check.stderr)

    def test_enum_matches_typed_values(self):
        self.set_column_bounds("id", enum=[1, "002"])
        self.set_column_bounds("amount", enum=["1.20", 2])
        self.set_column_bounds("active", enum=[True])
        self.set_column_bounds("date", enum=["2026-01-01"])
        self.set_column_bounds("region", enum=["north", "south"])
        r = self.report(self.header + "01,north,1.200,1,2026-01-01\n"
                        "2,south,2.0,TRUE,2026-01-01\n")
        self.assertTrue(r["valid"])
        r = self.report(self.header + "3,PRIVATE,1.20000001,false,2026-01-02\n")
        self.assertEqual(r["counts"], {"not_in_enum": 5})
        self.assertNotIn("PRIVATE", json.dumps(r))
        self.assertNotIn("1.20000001", json.dumps(r))

    def test_enum_nullable_optional_and_invalid_type(self):
        self.set_column_bounds("memo", enum=["ok"])
        self.set_column_bounds("id", enum=[1])
        self.assertTrue(self.report(self.header + "1,north,1,true,2026-01-01\n")["valid"])
        r = self.report(self.header.strip() + ",memo\n1,north,1,true,2026-01-01,  \n"
                        "x,north,1,true,2026-01-01, ok \n")
        self.assertEqual(r["counts"], {"invalid_type": 1})

    def test_enum_composes_with_bounds_and_issue_limit(self):
        self.set_column_bounds("id", enum=[3, 4], minimum=2)
        r = self.report(self.header + "1,north,1,true,2026-01-01\n"
                        "1,north,1,true,2026-01-01\n", limit=1)
        self.assertEqual(r["counts"], {"below_minimum": 2, "duplicate_key": 1, "not_in_enum": 2})
        self.assertEqual(len(r["issues"]), 1)
        self.assertTrue(r["truncated"])

    def test_malformed_enum_and_logical_duplicates(self):
        cases = [
            ("id", []), ("id", "SECRET"), ("id", [True]), ("id", [1.5]),
            ("id", [1, "01"]), ("amount", ["1.0", "1.00"]),
            ("amount", ["NaN"]), ("amount", [0.1]), ("date", ["2026-02-29"]),
            ("active", [True, "1"]), ("active", [1]), ("memo", [None]),
            ("memo", [" "]), ("memo", ["ok", " ok "]), ("memo", [{"private": "SECRET"}]),
            ("memo", [123]), ("id", ["SECRET"]),
        ]
        for column, values in cases:
            with self.subTest(column=column, values=values):
                original = self.contract["columns"][column].copy()
                self.set_column_bounds(column, enum=values)
                try:
                    with self.assertRaises(ContractError) as ctx:
                        load_contract(self.schema)
                    self.assertNotIn("SECRET", str(ctx.exception))
                finally:
                    self.contract["columns"][column] = original

    def test_enum_cli_lint_and_validation(self):
        script = Path(__file__).with_name("csvguard.py")
        self.set_column_bounds("region", enum=["north"])
        source = self.root / "input.csv"
        source.write_text(self.header + "1,south,1,true,2026-01-01\n", encoding="utf-8")
        check = subprocess.run([sys.executable, str(script), "--check-contract", str(self.schema)],
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 0)
        result = subprocess.run([sys.executable, str(script), str(source), str(self.schema)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["counts"], {"not_in_enum": 1})
        self.assertNotIn("south", result.stdout)
        self.set_column_bounds("region", enum=[])
        check = subprocess.run([sys.executable, str(script), "--check-contract", str(self.schema)],
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 2)

    def test_decimal_shape_exact_fit_and_redundant_zeros(self):
        self.set_column_bounds("amount", precision=5, scale=2)
        values = ["999.99", "-999.9900", "+0001.2000", ".0100", "0", "-0.0000"]
        rows = "".join(f"{i},north,{v},true,2026-01-01\n" for i, v in enumerate(values))
        self.assertTrue(self.report(self.header + rows)["valid"])

    def test_decimal_shape_rejects_rounding_and_overflow_without_values(self):
        self.set_column_bounds("amount", precision=5, scale=2)
        r = self.report(self.header + "1,north,1000.001,true,2026-01-01\n"
                        "2,north,-999.991,true,2026-01-01\n"
                        "3,north,1000,true,2026-01-01\n")
        self.assertEqual(r["counts"], {"decimal_integer_digits": 2, "decimal_scale": 2})
        self.assertNotIn("1000.001", json.dumps(r))
        self.assertEqual({issue["column"] for issue in r["issues"]}, {"amount"})

    def test_decimal_shape_all_fraction_and_integer_only(self):
        self.set_column_bounds("amount", precision=2, scale=2)
        self.assertTrue(self.report(self.header + "1,north,.99,true,2026-01-01\n")["valid"])
        self.assertEqual(self.report(self.header + "1,north,1,true,2026-01-01\n")["counts"],
                         {"decimal_integer_digits": 1})
        self.set_column_bounds("amount", precision=2, scale=0)
        self.assertTrue(self.report(self.header + "1,north,-99.000,true,2026-01-01\n")["valid"])
        self.assertEqual(self.report(self.header + "1,north,0.01,true,2026-01-01\n")["counts"],
                         {"decimal_scale": 1})

    def test_decimal_shape_is_context_independent(self):
        from decimal import localcontext
        self.set_column_bounds("amount", precision=40, scale=10)
        with localcontext() as context:
            context.prec = 3
            good = "123456789012345678901234567890.1234567890"
            self.assertTrue(self.report(self.header + f"1,north,{good},true,2026-01-01\n")["valid"])
            self.assertEqual(self.report(self.header + f"1,north,{good}1,true,2026-01-01\n")["counts"],
                             {"decimal_scale": 1})
            self.assertEqual(self.report(self.header + f"1,north,1{good},true,2026-01-01\n")["counts"],
                             {"decimal_integer_digits": 1})

    def test_decimal_shape_strict_contract_declarations(self):
        cases = [
            ("amount", {"precision": 5}), ("amount", {"scale": 2}),
            ("amount", {"precision": True, "scale": 0}),
            ("amount", {"precision": 5, "scale": False}),
            ("amount", {"precision": 5, "scale": 6}),
            ("amount", {"precision": 0, "scale": 0}),
            ("amount", {"precision": 1001, "scale": 0}),
            ("amount", {"precision": 5, "scale": -1}),
            ("amount", {"precision": "SECRET", "scale": 2}),
            ("id", {"precision": 5, "scale": 2}),
        ]
        for column, options in cases:
            with self.subTest(column=column, options=options):
                original = self.contract["columns"][column].copy()
                self.set_column_bounds(column, **options)
                try:
                    with self.assertRaises(ContractError) as ctx:
                        load_contract(self.schema)
                    self.assertNotIn("SECRET", str(ctx.exception))
                finally:
                    self.contract["columns"][column] = original

    def test_decimal_shape_nullable_and_existing_constraints(self):
        self.set_column_bounds("amount", precision=3, scale=1, maximum="20.0", nullable=True)
        r = self.report(self.header + "1,north,,true,2026-01-01\n"
                        "2,north,invalid,true,2026-01-01\n"
                        "3,north,21.12,true,2026-01-01\n", limit=1)
        self.assertEqual(r["counts"], {"above_maximum": 1, "decimal_scale": 1, "invalid_type": 1})
        self.assertTrue(r["truncated"])
        self.assertEqual(len(r["issues"]), 1)

    def test_cli_exit_codes(self):
        script = Path(__file__).with_name("csvguard.py")
        source = self.root / "input.csv"
        source.write_text(self.header + "1,north,1,true,2026-01-01\n", encoding="utf-8")
        cmd = [sys.executable, str(script), str(source), str(self.schema)]
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        source.write_text(self.header + "x,north,1,true,2026-01-01\n", encoding="utf-8")
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 1)
        self.schema.write_text("not-json", encoding="utf-8")
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)


if __name__ == "__main__":
    unittest.main()
