"""Synthetic fixture shared by the offline license-gate batch tests."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import yaml

from src.contracts.models.license_gate.common import LicenseAssessment
from src.contracts.models.repo_discovery.repo_discovery_analysis import (
    RepoIdentity, RepoManifest, WorkflowAnalysis, WorkflowCandidate,
)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="license-gate-")
        self.root = Path(self.temporary.name)
        self.workspace = self.root / "snapshot"
        self.workspace.mkdir()
        manifest = RepoManifest.model_validate(dict(
            repo_identity=dict(source_id="github:1", repo_url="https://github.com/example/fixture",
                owner="example", name="fixture"),
            commit_sha="a" * 40, snapshot_ref=str(self.workspace),
            discovery_config=dict(venues=["Example"]),
            analysis=dict(schema_version="0.2", repo_probe={}, scan_scope=["README.md"],
                candidate_workflows=[dict(workflow_info=dict(workflow_id="w1", name="w1",
                    summary="Synthetic batch test workflow"))],
                paper_hints=[], dataset_hints=[], pending_checks=[]),
        ))
        self.manifest_path = self.root / "manifest.json"
        self.manifest_path.write_text(manifest.model_dump_json(), encoding="utf-8")
        self.config_path = self.root / "license.yaml"
        self.config_path.write_text(yaml.safe_dump(dict(
            schema_version="0.2", policy_id="test", policy_version="1",
            required_uses=[dict(material_type="repo", scenario="academic", actions=["execute"])],
            runtime=dict(output_root=str(self.root / "output"), max_job_workers=1),
        )), encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def agent(self, *, license_info, **kwargs):
        info = license_info.model_copy(deep=True)
        evidence = dict(evidence_id="fixture-license", location="LICENSE",
            summary="Synthetic permission evidence for the batch test", source_version=info.commit_sha)
        info.repo_licenses = [LicenseAssessment.model_validate(dict(
            assessment_id="fixture-license", license_evidence=[evidence],
            applicable_scope=dict(scope_id="repo-source", applicable_scope="Synthetic repository source",
                locations=["."], applicable_evidence=[evidence]),
            permissions=[dict(scenario="academic", action="execute", status="unknown",
                reason_summary="Synthetic permission for batch decision checks", evidence=[evidence],
                obligations=[], pending_checks=[])],
        ))]
        return info
