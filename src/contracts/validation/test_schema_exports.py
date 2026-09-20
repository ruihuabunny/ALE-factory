"""Offline regressions for stage-owned exports and the all-stage CLI.

Run from the project root:
    .venv/bin/python -m unittest src.contracts.validation.test_schema_exports -v
"""

from contextlib import chdir
import json
from pathlib import Path
from shutil import copytree, ignore_patterns
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from src.contracts.models import cli
from src.contracts.models.repo_discovery import run


PROJECT_ROOT = Path(__file__).resolve().parents[3]


class SchemaExportTests(unittest.TestCase):
    def assert_exported_schemas(self, schema_root):
        self.assertEqual(
            {str(path.relative_to(schema_root))
             for path in schema_root.rglob("*.schema.json")},
            set(run.SCHEMA_MODELS),
        )
        for relative_path, model in run.SCHEMA_MODELS.items():
            with self.subTest(schema=relative_path):
                self.assertEqual(
                    json.loads((schema_root / relative_path).read_text(encoding="utf-8")),
                    model.model_json_schema(mode="validation"),
                )

    def test_copied_stage_package_exports_without_repository_parent(self):
        with TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            copytree(
                Path(run.__file__).parent,
                temp_root / "repo_discovery",
                ignore=ignore_patterns("__pycache__"),
            )
            schema_root = temp_root / "schemas"
            script = """
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])
from repo_discovery.run import export_schemas

paths = export_schemas(sys.argv[2])
assert len(paths) == 5
assert all(path.is_absolute() and path.is_file() for path in paths)
assert not any(name == 'src' or name.startswith('src.') for name in sys.modules)
"""
            result = subprocess.run(
                [sys.executable, "-I", "-c", script, str(temp_root), str(schema_root)],
                cwd=temp_root, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assert_exported_schemas(schema_root)

    def test_global_cli_exports_the_registered_stage_schemas(self):
        with TemporaryDirectory() as temp_dir:
            result = subprocess.run(
                [sys.executable, "-m", "src.contracts.models.cli",
                 "--output-dir", temp_dir],
                cwd=PROJECT_ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            schema_root = Path(temp_dir)
            self.assert_exported_schemas(schema_root)
            self.assertEqual(
                set(result.stdout.splitlines()),
                {f"Exported: {schema_root / name}" for name in run.SCHEMA_MODELS},
            )

    def test_global_export_delegates_each_stage_to_the_same_schema_root(self):
        with TemporaryDirectory() as temp_dir, chdir(temp_dir):
            schema_root = Path(temp_dir) / "custom-schemas"
            other_path = schema_root / "other_stage" / "example.schema.json"
            second_stage = Mock(return_value=[other_path])
            with patch.dict(
                cli.STAGE_EXPORTERS,
                {"repo_discovery": run.export_schemas, "other_stage": second_stage},
                clear=True,
            ):
                exported = cli.export_schemas("custom-schemas")
            second_stage.assert_called_once_with(schema_root)
            self.assertEqual(
                exported,
                [schema_root / name for name in run.SCHEMA_MODELS] + [other_path],
            )
            self.assert_exported_schemas(schema_root)

    def test_global_cli_reports_an_invalid_output_directory(self):
        with TemporaryDirectory() as temp_dir:
            output_file = Path(temp_dir) / "existing-file"
            output_file.write_text("Keep this content.", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-m", "src.contracts.models.cli",
                 "--output-dir", str(output_file)],
                cwd=PROJECT_ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn(str(output_file), result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(output_file.read_text(encoding="utf-8"), "Keep this content.")

    def test_default_output_paths_do_not_depend_on_working_directory(self):
        expected = [PROJECT_ROOT / "schemas" / name for name in run.SCHEMA_MODELS]
        with TemporaryDirectory() as temp_dir, chdir(temp_dir):
            for exporter in (run.export_schemas, cli.export_schemas):
                with self.subTest(exporter=exporter.__module__), \
                     patch.object(Path, "mkdir"), \
                     patch.object(Path, "write_text", autospec=True) as write_text:
                    self.assertEqual(exporter(), expected)
                    self.assertEqual(
                        [call.args[0] for call in write_text.call_args_list], expected,
                    )

    def test_both_entrypoints_export_with_no_arguments(self):
        for module in (run, cli):
            with self.subTest(module=module.__name__), \
                 patch.object(module, "export_schemas", return_value=[]) as export:
                module.main([])
                export.assert_called_once_with(None)


if __name__ == "__main__":
    unittest.main()
