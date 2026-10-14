"""Offline stage integration through the real agents, runner and GitHub client."""

from contextlib import redirect_stdout
import importlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import httpx

from src.contracts.models.repo_discovery import (
    DiscoverySpec, RepoDiscoveryAnalysis, RepoDiscoverySearchResult, RepoManifest,
)
from src.contracts.validation.test_repo_discovery_contracts import search_payload
from src.runtime.codex_runner import CodexRunError
from src.stages.repo_discovery.collection import extract_snapshot


stage = importlib.import_module("src.stages.repo_discovery.discover")
COMMIT_SHA = "a" * 40


def archive_bytes():
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path in ("README.md", "LICENSE", "requirements.txt", "experiments/run.py"):
            data = b"Offline source fixture\n"
            entry = tarfile.TarInfo(f"example-research-aaaaaaa/{path}")
            entry.size = len(data)
            archive.addfile(entry, BytesIO(data))
    return buffer.getvalue()


class DiscoveryStageTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.spec = DiscoverySpec(venues=["Example venue"], max_candidates=2)
        self.analysis = RepoDiscoveryAnalysis.model_validate(dict(
            schema_version="0.2", repo_probe={}, candidate_workflows=[], paper_hints=[],
            dataset_hints=[], scan_scope=["README.md"], pending_checks=[],
        ))
        self.counter = 0

    def search_result(self, *urls):
        payload = search_payload()
        candidate = payload["candidates"][0]
        payload["candidates"] = [{**candidate, "repo_url": url} for url in urls]
        return RepoDiscoverySearchResult.model_validate(payload)

    def run_stage(self, search_result, *, reuse=False, failure=None, cli=False):
        self.counter += 1
        run_dir = self.temp / f"run-{self.counter}"
        requests = []
        processes = []
        archive = archive_bytes()

        def respond(request):
            path = request.url.path
            requests.append(path)
            if path in {"/repos/example/research", "/repos/old/research", "/repos/example/second"}:
                if failure == "identity" and path == "/repos/example/research":
                    return httpx.Response(503)
                second = path.endswith("/second")
                return httpx.Response(200, json={
                    "id": 2 if second else 1, "html_url": "https://github.com/canonical/second" if second
                        else "https://github.com/canonical/research",
                    "owner": {"login": "canonical"}, "name": "second" if second else "research",
                    "default_branch": "main",
                })
            if "/commits/" in path:
                self.assertTrue(path.startswith("/repos/canonical/"))
                self.assertTrue(path.endswith("heads/main"))
                return httpx.Response(200, json={"sha": COMMIT_SHA})
            self.assertTrue(path.endswith(f"/tarball/{COMMIT_SHA}"))
            is_first = "/research/" in path
            if failure == "download_snapshot" and is_first:
                return httpx.Response(503)
            return httpx.Response(200, content=b"invalid" if failure == "extract_snapshot" and is_first else archive)

        def start_process(command, **kwargs):
            is_search = kwargs["cwd"] == stage.PROJECT_ROOT
            processes.append((command, kwargs["cwd"]))
            if failure == "search" or (failure == "analysis" and not is_search and "0001" in kwargs["cwd"].parts):
                return Mock(returncode=1)
            result = search_result if is_search else self.analysis
            output = Path(command[command.index("--output-last-message") + 1])
            output.write_text(result.model_dump_json(), encoding="utf-8")
            kwargs["stdout"].write(b'{"type":"turn.completed"}\n')
            return Mock(returncode=0)

        http_client = httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(respond))
        search_path = self.temp / f"search-{self.counter}.json"
        search_path.write_text(search_result.model_dump_json(), encoding="utf-8")
        with (
            patch("src.integrations.github.httpx.Client", return_value=http_client),
            patch("src.runtime.codex_runner.shutil.which", return_value=sys.executable),
            patch("src.runtime.codex_runner.subprocess.Popen", side_effect=start_process),
            patch.object(stage, "search_repository", wraps=stage.search_repository) as search,
            patch.object(stage, "analyze_repository", wraps=stage.analyze_repository) as analyze,
            patch.object(stage.logging, "basicConfig"),
        ):
            if failure == "search":
                with self.assertRaises(CodexRunError):
                    stage.discover(self.spec, run_dir=run_dir, snapshot_root=self.temp / "snapshots")
                manifests = []
            elif cli:
                with redirect_stdout(StringIO()) as output:
                    exit_code = stage.main([
                        "--run-dir", str(run_dir), "--snapshot-root", str(self.temp / "snapshots"),
                        "--search-result", str(search_path), "--max-candidates", "2", "--timeout-s", "42",
                    ])
                self.assertEqual(exit_code, 1 if failure else 0)
                self.assertIn("Run index:", output.getvalue())
                run_dir, = run_dir.iterdir()
                manifests = []
            else:
                manifests = stage.discover(
                    self.spec, run_dir=run_dir, snapshot_root=self.temp / "snapshots",
                    search_result=search_path if reuse else None,
                    timeout_s=42, search_model="search-model", analysis_model="analysis-model",
                    search_reasoning_effort="low", analysis_reasoning_effort="medium",
                )
        if requests:
            self.assertTrue(http_client.is_closed)
        else:
            http_client.close()
        record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        return manifests, record, run_dir, search, analyze, requests, processes

    def test_search_to_manifests_uses_existing_prompts_and_pinned_snapshots(self):
        result = self.run_stage(self.search_result(
            "https://github.com/example/research", "https://github.com/example/second",
        ))
        manifests, record, run_dir, search, analyze, requests, processes = result
        self.assertEqual(record["status"], "completed")
        self.assertEqual(len(manifests), 2)
        search.assert_called_once()
        self.assertEqual(analyze.call_count, 2)
        self.assertEqual(len(processes), 3)
        self.assertEqual(search.call_args.kwargs["prompt_path"],
                         stage.PROJECT_ROOT / "src/agents/prompts/repo_discovery/repo_discovery_search.md")
        saved_search = RepoDiscoverySearchResult.model_validate_json((run_dir / "search_result.json").read_bytes())
        calls_by_source = {call.kwargs["repo_identity"].source_id: call
                           for call in analyze.call_args_list}
        for index, manifest in enumerate(manifests):
            call = calls_by_source[manifest.repo_identity.source_id]
            self.assertIsInstance(manifest, RepoManifest)
            self.assertEqual(manifest.commit_sha, COMMIT_SHA)
            self.assertEqual(manifest.repo_identity.owner, "canonical")
            workspace = Path(manifest.snapshot_ref)
            self.assertTrue(workspace.is_relative_to(self.temp / "snapshots"))
            self.assertTrue((workspace / "experiments/run.py").is_file())
            self.assertEqual(call.kwargs["workspace"], workspace)
            self.assertEqual(call.kwargs["commit_sha"], COMMIT_SHA)
            self.assertEqual(call.kwargs["search_candidate"], saved_search.candidates[index])
            self.assertEqual(call.kwargs["prompt_path"],
                             stage.PROJECT_ROOT / "src/agents/prompts/repo_discovery/repo_discovery_analysis.md")
            self.assertEqual(manifest.readme_files, ["README.md"])
            self.assertEqual(manifest.license_files, ["LICENSE"])
            self.assertEqual(manifest.dependency_files, ["requirements.txt"])
            self.assertEqual(manifest.analysis, self.analysis)
            saved = Path(record["candidates"][index]["manifest_ref"])
            self.assertEqual(RepoManifest.model_validate_json(saved.read_bytes()), manifest)
        for command, cwd in processes:
            self.assertIn('model_reasoning_effort="low"' if cwd == stage.PROJECT_ROOT
                          else 'model_reasoning_effort="medium"', command)
            if cwd != stage.PROJECT_ROOT:
                self.assertIn("--skip-git-repo-check", command)
        self.assertTrue((run_dir / "search_result.json").is_file())
        self.assertEqual(len(list((run_dir / "schemas").rglob("*.schema.json"))), 5)

    def test_reuse_deduplicates_canonical_ids_and_respects_limit(self):
        result = self.run_stage(self.search_result(
            "https://github.com/example/research", "https://github.com/example/research.git/",
            "https://github.com/old/research", "https://github.com/example/second",
            "https://github.com/example/overflow",
        ), reuse=True)
        manifests, record, _, search, analyze, requests, _ = result
        search.assert_not_called()
        self.assertEqual(analyze.call_count, 2)
        self.assertEqual([manifest.repo_identity.source_id for manifest in manifests], ["github:1", "github:2"])
        self.assertEqual([candidate.get("reason") for candidate in record["candidates"]],
                         [None, "duplicate_url", "duplicate_source_id", None, "max_candidates"])
        self.assertFalse(any("overflow" in path or ".git" in path for path in requests))

    def test_candidate_failures_preserve_artifacts_and_continue(self):
        for failure in ("identity", "download_snapshot", "extract_snapshot", "analysis"):
            with self.subTest(failure=failure), self.assertLogs(stage.LOGGER, level="WARNING"):
                manifests, record, run_dir, _, _, _, _ = self.run_stage(self.search_result(
                    "https://github.com/example/research", "https://github.com/example/second",
                ), reuse=True, failure=failure)
            self.assertEqual(record["status"], "partial")
            self.assertEqual(len(manifests), 1)
            self.assertEqual(record["candidates"][0]["error"]["step"], failure)
            self.assertTrue((run_dir / "candidates/0001/error.json").is_file())
            self.assertFalse((run_dir / "candidates/0001/repo_manifest.json").exists())
            if failure in {"extract_snapshot", "analysis"}:
                snapshot = json.loads((run_dir / "candidates/0001/snapshot.json").read_text())
                self.assertTrue(Path(snapshot["archive_path"]).is_file())

    def test_search_failure_is_recorded_and_raised(self):
        _, record, _, _, analyze, requests, _ = self.run_stage(self.search_result(), failure="search")
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error"]["kind"], "process_failed")
        self.assertTrue(Path(record["error"]["attempt_dir"]).is_dir())
        analyze.assert_not_called()
        self.assertEqual(requests, [])

    def test_empty_search_is_valid_and_skips_collection(self):
        manifests, record, _, _, analyze, requests, _ = self.run_stage(self.search_result())
        self.assertEqual(manifests, [])
        self.assertEqual(record["status"], "completed")
        self.assertEqual(requests, [])
        analyze.assert_not_called()
        self.assertFalse((self.temp / "snapshots").exists())

    def test_cli_reports_failures_with_nonzero_exit(self):
        with self.assertLogs(stage.LOGGER, level="WARNING"):
            _, record, _, _, _, _, _ = self.run_stage(
                self.search_result("https://github.com/example/research"), reuse=True, failure="analysis", cli=True,
            )
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["completed_count"], 0)

    def test_existing_runs_and_in_project_snapshots_are_not_written(self):
        existing = self.temp / "existing"
        existing.mkdir()
        (existing / "keep.txt").write_text("keep")
        with self.assertRaises(FileExistsError):
            stage.discover(self.spec, run_dir=existing, snapshot_root=self.temp / "snapshots")
        alias = self.temp / "project-alias"
        alias.symlink_to(stage.PROJECT_ROOT, target_is_directory=True)
        for snapshot_root in (stage.PROJECT_ROOT / "snapshots", alias / "snapshots"):
            with self.subTest(snapshot_root=snapshot_root), self.assertRaises(ValueError):
                stage.discover(self.spec, run_dir=self.temp / "not-created", snapshot_root=snapshot_root)
        self.assertFalse((self.temp / "not-created").exists())
        self.assertEqual((existing / "keep.txt").read_text(), "keep")

    def test_archive_cannot_write_outside_snapshot_directory(self):
        archive_path = self.temp / "unsafe.tar.gz"
        with tarfile.open(archive_path, mode="w:gz") as archive:
            entry = tarfile.TarInfo("../escaped.txt")
            entry.size = 1
            archive.addfile(entry, BytesIO(b"x"))
        with self.assertRaises(tarfile.FilterError):
            extract_snapshot(archive_path, self.temp / "snapshot")
        self.assertFalse((self.temp / "escaped.txt").exists())


if __name__ == "__main__":
    unittest.main()

