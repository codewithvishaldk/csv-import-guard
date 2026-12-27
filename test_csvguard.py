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
