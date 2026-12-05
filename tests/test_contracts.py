"""Contract, PostgreSQL immutability guard, and static boundary tests for tradeos-core-preview."""
from __future__ import annotations

import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ContractSchemaTests(unittest.TestCase):
    def test_all_contract_json_files_parse_and_declare_object_or_schema(self):
        schema_files = sorted((ROOT / "contracts").rglob("*.json"))
        self.assertGreaterEqual(len(schema_files), 15)
        for path in schema_files:
            with self.subTest(schema=str(path.relative_to(ROOT))):
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertIsInstance(data, dict)
                self.assertIn("$schema", data)
                self.assertIn("type", data)

    def test_stage2_command_contracts_present(self):
        expected = {
            "confirm_order.schema.json",
            "publish_report_snapshot.schema.json",
            "claim_ai_task.schema.json",
            "get_task_context.schema.json",
            "submit_action_proposal.schema.json",
            "accept_proposal.schema.json",
            "save_run_summary.schema.json",
        }
        actual = {p.name for p in (ROOT / "contracts" / "commands").glob("*.json")}
        self.assertTrue(expected.issubset(actual), f"Missing command schemas: {expected - actual}")


class AnalyticsKernelGuardTests(unittest.TestCase):
    def test_snapshot_immutability_trigger_migration_present(self):
        sql = (
            ROOT / "server/apps/analytics/migrations/0002_snapshot_immutable.py"
        ).read_text(encoding="utf-8")
        self.assertIn("BEFORE UPDATE OR DELETE", sql.upper())

    def test_snapshot_publication_uses_security_definer(self):
        sql = (
            ROOT / "server/apps/analytics/migrations/0004_snapshot_publication.py"
        ).read_text(encoding="utf-8")
        self.assertIn("SECURITY DEFINER", sql.upper())
        self.assertIn("publish_report_snapshot", sql)

    def test_python_files_parse_cleanly_with_ast(self):
        py_files = sorted((ROOT / "server/apps/analytics").rglob("*.py"))
        self.assertGreaterEqual(len(py_files), 8)
        for path in py_files:
            with self.subTest(file=str(path.relative_to(ROOT))):
                source = path.read_text(encoding="utf-8")
                ast.parse(source, filename=str(path))


class WebPreviewAssetsTests(unittest.TestCase):
    def test_preview_html_and_tokens_exist(self):
        html = (ROOT / "web-preview/index.html").read_text(encoding="utf-8")
        css = (ROOT / "web-preview/tokens-tactile.css").read_text(encoding="utf-8")
        self.assertIn("TradeOS", html)
        self.assertIn("--", css)
        for shot in ("v41_desktop_dark.png", "v41_desktop_light.png", "v41_mobile_390.png"):
            self.assertTrue((ROOT / "web-preview/screenshots" / shot).is_file())


if __name__ == "__main__":
    unittest.main()
