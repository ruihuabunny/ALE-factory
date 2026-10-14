"""Config loading stays independent of stage execution and result validation."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
import unittest

import yaml

from src.config.baseline_options import WORKER_ACTIONS
from src.config.config_loader import (
    baseline_runtime_snapshot, load_baseline_reproduction_config, resolve_baseline_runtime,
)


def payload() -> dict[str, Any]:
    return dict(total_timeout_s=120, finalise_reserve_s=10, attempt_limit=3,
        router_call_limit=5, max_finalise_calls=2,
        inspection=dict(timeout_s=10, model="fixture"), build=dict(timeout_s=20, model="fixture"),
        router=dict(timeout_s=5, model="fixture"), finalise=dict(timeout_s=8, model="fixture"),
        workers={role: dict(timeout_s=30, model="fixture", reasoning_effort="xhigh") for role in WORKER_ACTIONS})


class BaselineConfigTests(unittest.TestCase):
    def test_json_yaml_and_programmatic_resolution_agree_without_mutating_input(self):
        raw = payload()
        original = deepcopy(raw)
        expected = resolve_baseline_runtime(raw)
        self.assertEqual(resolve_baseline_runtime(expected), expected)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for extension, content in (("json", json.dumps({"runtime": raw})),
                                       ("yaml", yaml.safe_dump({"runtime": raw}))):
                path = root / f"baseline.{extension}"
                path.write_text(content)
                actual = load_baseline_reproduction_config(path.name, project_root=root)
                self.assertEqual(actual, expected)
        self.assertEqual(raw, original)

    def test_nested_overrides_keep_other_roles_and_explicit_none_and_zero(self):
        raw = payload()
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "baseline.yaml"
            path.write_text(yaml.safe_dump({"runtime": raw}))
            actual = load_baseline_reproduction_config(path, runtime_overrides=dict(
                max_finalise_calls=0, router=dict(model=None),
                workers=dict(repair_sequence=dict(reasoning_effort="high"))))
        self.assertEqual(actual.max_finalise_calls, 0)
        self.assertIsNone(actual.router.model)
        self.assertEqual(actual.router.timeout_s, 5)
        self.assertEqual(actual.workers["repair_sequence"].reasoning_effort, "high")
        self.assertEqual(actual.workers["repair_sequence"].timeout_s, 30)
        self.assertEqual(actual.workers["reproduce_sequence"].reasoning_effort, "xhigh")
        self.assertEqual(actual.inspection.timeout_s, 10)
        self.assertEqual(raw["workers"]["repair_sequence"]["reasoning_effort"], "xhigh")

    def test_invalid_runtime_values_and_unknown_keys_are_rejected(self):
        variants = [dict(attempt_limit=True), dict(total_timeout_s=float("nan")),
            dict(finalise_reserve_s=120), dict(unknown_option=1),
            dict(workers={}), dict(finalise=dict(timeout_s=1, web_search="live")),
            dict(router=dict(timeout_s=1, reasoning_effort="invented")),
            dict(required_extra_paths=["../outside"])]
        for change in variants:
            with self.subTest(change=change), self.assertRaises(ValueError):
                resolve_baseline_runtime({**payload(), **change})

    def test_resolved_options_own_nested_settings_and_audit_omits_env_secrets(self):
        raw = payload()
        raw["workers"]["repair_sequence"]["env"] = {"FIXTURE_SECRET": "test-secret"}
        options = resolve_baseline_runtime(raw)
        raw["workers"]["repair_sequence"]["env"]["FIXTURE_SECRET"] = "changed"
        self.assertEqual(options.workers["repair_sequence"].env, {"FIXTURE_SECRET": "test-secret"})
        audit = baseline_runtime_snapshot(options)
        self.assertNotIn("test-secret", json.dumps(audit))
        self.assertNotIn("env", audit["agents"]["workers"]["repair_sequence"])
        self.assertEqual(audit["agents"]["router"]["reasoning_effort"], "high")
