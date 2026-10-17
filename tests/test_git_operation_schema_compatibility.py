"""Offline regression for Git request schemas supplied to Codex."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from pydantic import ValidationError

from src.contracts.models.env_building_and_baseline_reproduction.git_operations import (
    GitCommitRequest, GitMergeRequest, GitOperationRequestDocument, GitResetRequest,
)
from src.contracts.models.env_building_and_baseline_reproduction.run import CONTRACT_MODELS
from src.runtime.codex_runner import _prepare_codex_output_schema


SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas" / "env_building_and_baseline_reproduction"


def schema_nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from schema_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from schema_nodes(child)


class GitOperationSchemaCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "repo_id": "repo-a",
            "workspace_state_ref": {
                "workspace_id": "workspace-a",
                "state_id": "saved-state",
                "manifest_ref": "fixture://saved-state",
                "manifest_sha256": "a" * 64,
            },
        }
        self.requests = [
            {"operation": "commit", "before_state_ref": self.state, "message": None},
            {"operation": "reset", "before_state_ref": self.state, "target_state_ref": self.state},
            {"operation": "merge", "repo_id": "repo-a", "source_state_refs": [self.state], "message": None},
        ]

    def test_valid_requests_keep_operation_specific_models_and_payloads(self):
        for raw, model in zip(self.requests, (GitCommitRequest, GitResetRequest, GitMergeRequest)):
            with self.subTest(operation=raw["operation"]):
                parsed = GitOperationRequestDocument.model_validate_json(json.dumps(raw))
                self.assertIsInstance(parsed.root, model)
                self.assertEqual(parsed.root.repo_id, "repo-a")
                self.assertEqual(parsed.model_dump(mode="json"), raw)
        self.assertNotIn("before_state_ref", self.requests[2])

    def test_wrong_tags_missing_arguments_and_mixed_fields_still_fail(self):
        invalid = [
            {"before_state_ref": self.state},
            {"operation": "checkout", "before_state_ref": self.state},
            {"operation": "commit", "message": None},
            {"operation": "reset", "before_state_ref": self.state},
            {"operation": "merge", "repo_id": "repo-a", "source_state_refs": []},
            {"operation": "merge", "source_state_refs": [self.state]},
            {**self.requests[0], "target_state_ref": self.state},
            {**self.requests[1], "message": "not a reset field"},
            {**self.requests[2], "before_state_ref": self.state},
            {**self.requests[2], "operation": "reset"},
        ]
        for raw in invalid:
            with self.subTest(request=raw), self.assertRaises(ValidationError):
                GitOperationRequestDocument.model_validate(raw)

    def test_exported_stage_schemas_match_contracts_without_tagged_union_keywords(self):
        for name, model in CONTRACT_MODELS.items():
            with self.subTest(contract=name):
                schema = json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text(encoding="utf-8"))
                self.assertEqual(schema, model.model_json_schema(mode="validation"))
                for node in schema_nodes(schema):
                    self.assertNotIn("oneOf", node)
                    self.assertNotIn("discriminator", node)

    def test_codex_attempt_schema_uses_disjoint_anyof_with_required_fields(self):
        raw = json.loads((SCHEMA_DIR / "baseline_reproduction_attempt_result.schema.json").read_text(encoding="utf-8"))
        schema = deepcopy(raw)
        _prepare_codex_output_schema(schema)
        self.assertEqual(schema["type"], "object")
        self.assertNotIn("anyOf", schema)
        branches = schema["properties"]["git_operation_requests"]["items"]["anyOf"]
        self.assertEqual(len(branches), 3)
        expected = {
            "commit": {"operation", "before_state_ref", "message"},
            "reset": {"operation", "before_state_ref", "target_state_ref"},
            "merge": {"operation", "repo_id", "source_state_refs", "message"},
        }
        seen = set()
        for branch in branches:
            definition = schema["$defs"][branch["$ref"].removeprefix("#/$defs/")]
            operation = definition["properties"]["operation"]["const"]
            self.assertNotIn(operation, seen)
            seen.add(operation)
            self.assertEqual(set(definition["required"]), expected[operation])
            self.assertIs(definition["additionalProperties"], False)
        self.assertEqual(seen, set(expected))
        for node in schema_nodes(schema):
            self.assertNotIn("oneOf", node)
            self.assertNotIn("discriminator", node)
            self.assertNotIn("default", node)
            if "properties" in node:
                self.assertEqual(set(node["required"]), set(node["properties"]))


if __name__ == "__main__":
    unittest.main()
