"""Focused, offline checks for repo discovery contract integration.

Run from the project root:
    .venv/bin/python -m unittest src.contracts.validation.test_repo_discovery_contracts -v
These checks validate JSON structure; cross-object business rules remain separate.
"""

from copy import deepcopy
import importlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from typing import Any

from pydantic import ValidationError

from src.config.config_loader import load_discovery_spec
from src.contracts.models import repo_discovery
from src.contracts.models.repo_discovery import common
from src.contracts.models.repo_discovery import repo_discovery_analysis as analysis
from src.contracts.models.repo_discovery import repo_discovery_search as search
from src.contracts.models.repo_discovery import run
from src.contracts.models.repo_discovery.run import (
    validate_analysis_json,
    validate_search_json,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN_MODULE = "src.contracts.models.repo_discovery.run"
EXPECTED_SCHEMAS = {
    "repo_discovery/discovery_spec.schema.json": common.DiscoverySpec,
    "repo_discovery/repo_discovery_search.schema.json": search.RepoDiscoverySearchResult,
    "repo_discovery/repo_discovery_analysis.schema.json": analysis.RepoDiscoveryAnalysis,
    "repo_discovery/repo_manifest.schema.json": analysis.RepoManifest,
    "repo_discovery/repo_assessment.schema.json": analysis.RepoAssessment,
}


def evidence():
    return {
        "evidence_id": "readme_1",
        "location": "README.md#overview",
        "summary": "README declares the implementation and links its paper.",
        "basis": "declared",
    }


def probe():
    return {
        "status": "unknown",
        "reason": "The declared information still needs verification.",
        "evidence": [evidence()],
        "pending_checks": ["Verify against the pinned repository snapshot."],
    }


def search_payload():
    return {
        "schema_version": "0.1",
        "candidates": [{
            "repo_url": "https://github.com/example/research",
            "readme": {
                "read_status": "read",
                "summary": "A numerical optimisation implementation.",
                "evidence": [evidence()],
                "pending_checks": [],
            },
            "code_license": {
                "read_status": "not_found",
                "declarations": [],
                "pending_checks": ["No license file found in the root listing."],
            },
            "paper_hints": [{
                "paper_identity": {"title": "Example research", "publication_year": 2024},
                "identity_status": "unconfirmed",
                "repo_relation_claim": "README declares an implementation of this paper.",
                "venue_match": probe(),
                "year_match": probe(),
                "evidence": [evidence()],
                "pending_checks": ["Verify the paper metadata."],
            }],
            "topic_match": probe(),
            "discovery_evidence": [],
            "scan_scope": ["Read README.md; checked the repository root for license files."],
            "pending_checks": ["Resolve repository identity and commit."],
        }],
        "search_scope": ["Inspected the supplied seed repository."],
        "pending_checks": [],
    }


def analysis_payload():
    return {
        "schema_version": "0.2",
        "repo_probe": {"topic_relevance": probe()},
        "candidate_workflows": [{
            "workflow_info": {
                "workflow_id": "workflow_1",
                "name": "Example experiment",
                "summary": "Evaluate the example numerical method.",
                "paper_refs": ["paper_1"],
                "dataset_refs": ["dataset_1"],
                "paper_result_refs": [{
                    "paper_id": "paper_1",
                    "location": "Table 1",
                    "summary": "A candidate result to reproduce.",
                }],
            },
        }],
        "paper_hints": [{
            "paper_id": "paper_1",
            "paper_identity": {"title": "Example research", "publication_year": 2024},
        }],
        "dataset_hints": [{
            "dataset_id": "dataset_1",
            "dataset_identity": {"name": "Example data"},
            "paper_refs": ["paper_1"],
        }],
        "scan_scope": ["README.md in the supplied pinned snapshot."],
        "pending_checks": ["Inspect the candidate experiment entrypoint."],
    }


class RepoDiscoveryContractTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", RUN_MODULE, *map(str, args)],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_public_exports_and_existing_callers(self):
        exports = {
            common: (
                "ContractModel", "DiscoverySpec", "EvidenceRef", "PaperIdentity",
                "ProbeResult", "ProbeStatus", "ResolutionStatus", "SchemaVersion",
            ),
            search: (
                "MaterialReadStatus", "SearchSchemaVersion", "RepoReadmeSearchInfo",
                "RepoLicenseDeclaration", "RepoLicenseSearchInfo", "RepoPaperSearchHint",
                "RepoSearchCandidate", "RepoDiscoverySearchResult",
            ),
            analysis: (
                "AssessmentProbe", "RepoIdentity", "DatasetIdentity", "CandidateDataset",
                "RepoPaperRelation", "CandidatePaper", "PaperResultRef", "WorkflowCandidate",
                "WorkflowAnalysis", "RepoDiscoveryAnalysis", "RepoManifest",
                "WorkflowAssessment", "RepoAssessment", "AdmissionDecision",
            ),
        }
        for module, names in exports.items():
            for name in names:
                with self.subTest(name=name):
                    self.assertIn(name, repo_discovery.__all__)
                    self.assertIs(getattr(repo_discovery, name), getattr(module, name))
        for module in (search, analysis):
            for name in ("ContractModel", "DiscoverySpec", "EvidenceRef", "PaperIdentity", "ProbeResult"):
                self.assertIs(getattr(module, name), getattr(common, name))
        self.assertIsNot(search.RepoPaperSearchHint, analysis.CandidatePaper)
        agent = importlib.import_module("src.agents.repo_discovery")
        self.assertIs(agent.RepoDiscoveryAnalysis, analysis.RepoDiscoveryAnalysis)

    def test_config_loads_at_existing_analysis_version(self):
        spec = load_discovery_spec(PROJECT_ROOT / "configs/osqp/repo_discovery.yaml")
        self.assertIsInstance(spec, common.DiscoverySpec)
        self.assertEqual(spec.schema_version, "0.2")
        self.assertTrue(spec.venues)

    def test_export_cli_generates_registered_schemas_with_resolvable_refs(self):
        self.assertEqual(run.SCHEMA_MODELS, EXPECTED_SCHEMAS)
        with TemporaryDirectory() as output_dir:
            result = self.run_cli("export", "--output-dir", output_dir)
            self.assertEqual(result.returncode, 0, result.stderr)
            root = Path(output_dir)
            self.assertEqual(
                {str(path.relative_to(root)) for path in root.rglob("*.schema.json")},
                set(EXPECTED_SCHEMAS),
            )
            for relative_path, model in EXPECTED_SCHEMAS.items():
                with self.subTest(model=model.__name__):
                    schema = json.loads((root / relative_path).read_text(encoding="utf-8"))
                    self.assertTrue(schema)
                    self.assertEqual(schema, model.model_json_schema(mode="validation"))
                    self.assert_schema_refs_resolve(schema, schema)

    def assert_schema_refs_resolve(self, node, root):
        if isinstance(node, dict):
            if "$ref" in node:
                ref = node["$ref"]
                self.assertTrue(ref.startswith("#/"), ref)
                target = root
                for token in ref[2:].split("/"):
                    target = target[token.replace("~1", "/").replace("~0", "~")]
                self.assertIsInstance(target, dict)
            for value in node.values():
                self.assert_schema_refs_resolve(value, root)
        elif isinstance(node, list):
            for value in node:
                self.assert_schema_refs_resolve(value, root)

    def test_nested_valid_json_and_default_probes(self):
        for validator, payload, model in (
            (validate_search_json, search_payload(), search.RepoDiscoverySearchResult),
            (validate_analysis_json, analysis_payload(), analysis.RepoDiscoveryAnalysis),
        ):
            encoded = json.dumps(payload)
            for data in (encoded, encoded.encode(), bytearray(encoded.encode())):
                with self.subTest(model=model.__name__, input_type=type(data).__name__):
                    self.assertIsInstance(validator(data), model)
        first = validate_analysis_json(json.dumps(analysis_payload()))
        second = validate_analysis_json(json.dumps(analysis_payload()))
        self.assertEqual(first.repo_probe.source_reliability.status, "unknown")
        self.assertEqual(first.candidate_workflows[0].workflow_probe.method_rigor.status, "unknown")
        first.repo_probe.source_reliability.pending_checks.append("Only this probe")
        self.assertEqual(first.repo_probe.method_rigor.pending_checks, [])
        self.assertEqual(second.repo_probe.source_reliability.pending_checks, [])

    def test_invalid_contract_fields_are_rejected(self):
        cases = (
            (validate_search_json, search_payload, (
                (("schema_version",), "0.2"),
                (("candidates", 0, "unexpected"), True),
                (("candidates", 0, "readme", "read_status"), "complete"),
                (("candidates", 0, "paper_hints", 0, "evidence"), []),
                (("candidates", 0, "topic_match", "reason"), "   "),
                (("candidates", 0, "paper_hints", 0, "paper_identity", "publication_year"), 0),
                (("candidates", 0, "repo_url"), "not-a-url"),
            )),
            (validate_analysis_json, analysis_payload, (
                (("schema_version",), "0.1"),
                (("candidate_workflows", 0, "decision"), "proceed"),
                (("repo_probe", "topic_relevance", "status"), "approved"),
                (("candidate_workflows", 0, "workflow_info", "name"), ""),
                (("paper_hints", 0, "paper_identity", "publication_year"), 0),
                (("dataset_hints", 0, "identity_status"), "resolved"),
            )),
        )
        for validator, fixture, changes in cases:
            for path, value in changes:
                payload = fixture()
                target: Any = payload
                for part in path[:-1]:
                    target = target[part]
                target[path[-1]] = value
                with self.subTest(validator=validator.__name__, field=path):
                    with self.assertRaises(ValidationError):
                        validator(json.dumps(payload))
            missing_required = fixture()
            del missing_required["schema_version"]
            with self.assertRaises(ValidationError):
                validator(json.dumps(missing_required))
            with self.assertRaises(ValidationError):
                validator("{invalid json")

    def test_validation_cli_reports_success_and_errors(self):
        with TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "input.json"
            for command, payload in (
                ("validate-search", search_payload()),
                ("validate-analysis", analysis_payload()),
            ):
                with self.subTest(command=command):
                    input_path.write_text(json.dumps(payload), encoding="utf-8")
                    result = self.run_cli(command, input_path)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    invalid = deepcopy(payload)
                    invalid["schema_version"] = "invalid"
                    input_path.write_text(json.dumps(invalid), encoding="utf-8")
                    result = self.run_cli(command, input_path)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("schema_version", result.stderr)
            input_path.write_text("{invalid json", encoding="utf-8")
            self.assertNotEqual(self.run_cli("validate-search", input_path).returncode, 0)
            missing = self.run_cli("validate-analysis", Path(temp_dir) / "missing.json")
            self.assertNotEqual(missing.returncode, 0)
            self.assertTrue(missing.stderr)

    def test_importing_package_run_and_global_cli_has_no_execution_side_effects(self):
        script = """
import importlib
import sys
from unittest.mock import patch

# Load dependency machinery before checking our own import behavior.
from pydantic import BaseModel, ValidationError

sys.dont_write_bytecode = True
with patch('pathlib.Path.mkdir', side_effect=AssertionError('mkdir on import')), \\
     patch('pathlib.Path.write_text', side_effect=AssertionError('write on import')), \\
     patch('pathlib.Path.write_bytes', side_effect=AssertionError('write on import')), \\
     patch('subprocess.Popen', side_effect=AssertionError('process on import')), \\
     patch('socket.create_connection', side_effect=AssertionError('network on import')):
    importlib.import_module('src.contracts.models.repo_discovery')
    assert 'src.contracts.models.repo_discovery.run' not in sys.modules
    importlib.import_module('src.contracts.models.repo_discovery.run')
    assert 'src.contracts.models.cli' not in sys.modules
    importlib.import_module('src.contracts.models.cli')
assert not any(
    name == prefix or name.startswith(prefix + '.')
    for name in sys.modules
    for prefix in ('src.agents', 'src.stages')
)
"""
        result = subprocess.run(
            [sys.executable, "-c", script], cwd=PROJECT_ROOT,
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "")


if __name__ == "__main__":
    unittest.main()
