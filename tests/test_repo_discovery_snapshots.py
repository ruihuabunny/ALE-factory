"""Offline snapshot regressions; no GitHub requests or Codex model calls.

Run: .venv/bin/python -m unittest discover -s tests -v
"""

from contextlib import chdir, nullcontext, redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import shutil
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import httpx

from scripts.manual_checks import manual_check_repo_discovery_analysis as check
from src.contracts.models.repo_discovery import RepoDiscoveryAnalysis, RepoDiscoverySearchResult
from src.runtime.codex_runner import CodexRunError


PROJECT_ROOT = check.PROJECT_ROOT
COMMIT_SHA = "a" * 40
ARCHIVE_ROOT = "example-research-aaaaaaa"


def source_archive() -> bytes:
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        content = b"# A pinned research repository\n"
        entry = tarfile.TarInfo(f"{ARCHIVE_ROOT}/README.md")
        entry.size = len(content)
        archive.addfile(entry, BytesIO(content))
    return buffer.getvalue()


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.temp = Path(temp).resolve()
        self.project = self.temp / "paper2ale-anon"
        self.project.mkdir()
        for name in (
            "configs/osqp/repo_discovery.yaml",
            "src/agents/prompts/repo_discovery/repo_discovery_search.md",
            "src/agents/prompts/repo_discovery/repo_discovery_analysis.md",
        ):
            target = self.project / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(PROJECT_ROOT / name, target)
        self.enterContext(patch.object(check, "PROJECT_ROOT", self.project))
        self.search_result = RepoDiscoverySearchResult.model_validate({
            "schema_version": "0.1",
            "candidates": [{
                "repo_url": "https://github.com/example/research",
                "readme": {
                    "read_status": "not_checked", "summary": None,
                    "evidence": [], "pending_checks": [],
                },
                "code_license": {
                    "read_status": "not_checked", "declarations": [], "pending_checks": [],
                },
                "paper_hints": [],
                "topic_match": {"status": "unknown", "reason": "Offline fixture."},
                "discovery_evidence": [], "scan_scope": [], "pending_checks": [],
            }],
            "search_scope": [], "pending_checks": [],
        })
        self.analysis_result = RepoDiscoveryAnalysis.model_validate(dict(
            schema_version="0.2", repo_probe={}, candidate_workflows=[],
            paper_hints=[], dataset_hints=[], scan_scope=["README.md"], pending_checks=[],
        ))
        self.search_path = self.temp / "search.json"
        self.search_path.write_text(self.search_result.model_dump_json(), encoding="utf-8")

    def run_check(self, *args, reuse=True, analysis_failure=False, archive=None):
        archive_bytes = source_archive() if archive is None else archive

        def respond(request):
            if request.url.path == "/repos/example/research":
                return httpx.Response(200, json={
                    "id": 1, "html_url": "https://github.com/example/research",
                    "owner": {"login": "example"}, "name": "research", "default_branch": "main",
                })
            if request.url.path.startswith("/repos/example/research/commits/"):
                return httpx.Response(200, json={"sha": COMMIT_SHA})
            self.assertEqual(request.url.path, f"/repos/example/research/tarball/{COMMIT_SHA}")
            return httpx.Response(200, content=archive_bytes)

        def start_process(command, **kwargs):
            is_search = kwargs["cwd"] == self.project
            if analysis_failure and not is_search:
                return Mock(returncode=1)
            result = self.search_result if is_search else self.analysis_result
            result_path = Path(command[command.index("--output-last-message") + 1])
            result_path.write_text(result.model_dump_json(), encoding="utf-8")
            kwargs["stdout"].write(b'{"type":"turn.completed"}\n')
            return Mock(returncode=0)

        http_client = httpx.Client(
            base_url="https://api.github.com", transport=httpx.MockTransport(respond),
        )
        run_root = self.project / "runs/analysis_smoke"
        previous = set(run_root.glob("check-*"))
        argv = ["--search-result", str(self.search_path)] if reuse else []
        argv.extend(args)
        expected_error = (
            CodexRunError if analysis_failure else tarfile.ReadError if archive is not None else None
        )
        output = StringIO()
        with (
            http_client,
            patch("src.integrations.github.httpx.Client", return_value=http_client),
            patch("src.runtime.codex_runner.shutil.which", return_value=sys.executable),
            patch("src.runtime.codex_runner.subprocess.Popen", side_effect=start_process),
            patch.object(check, "analyze_repository", wraps=check.analyze_repository) as analyze,
            patch.object(check, "search_repository", wraps=check.search_repository) as search,
            redirect_stdout(output),
            self.assertRaises(expected_error) if expected_error else nullcontext(),
        ):
            check.main(argv)
        self.assertTrue(http_client.is_closed)
        created = set(run_root.glob("check-*")) - previous
        self.assertEqual(len(created), 1)
        return created.pop(), analyze, search, output.getvalue()

    def assert_layout(self, log_dir, analyze, output, snapshot_root, timeout=900):
        record = json.loads((log_dir / "snapshot.json").read_text())
        workspace = Path(record["workspace"])
        work_dir = Path(record["snapshot_run_dir"])
        self.assertEqual(Path(record["snapshot_root"]), snapshot_root)
        self.assertEqual(work_dir.parent, snapshot_root)
        self.assertEqual(workspace, work_dir / "snapshot" / ARCHIVE_ROOT)
        self.assertFalse(workspace.is_relative_to(self.project))
        self.assertTrue((work_dir / "snapshot.tar.gz").is_file())
        self.assertEqual(Path(record["archive_path"]), work_dir / "snapshot.tar.gz")
        self.assertTrue((workspace / "README.md").is_file())
        self.assertFalse((workspace / ".git").exists())
        self.assertEqual(record["commit_sha"], COMMIT_SHA)
        self.assertIn(str(workspace), output)
        self.assertEqual(log_dir.parent, self.project / "runs/analysis_smoke")
        self.assertFalse((log_dir / "snapshot").exists())
        self.assertFalse((log_dir / "snapshot.tar.gz").exists())
        self.assertTrue((log_dir / "search_result.json").is_file())
        self.assertEqual(len(list((log_dir / "schemas").rglob("*.schema.json"))), 5)
        analyze.assert_called_once()
        kwargs = analyze.call_args.kwargs
        self.assertEqual(kwargs["workspace"], workspace)
        self.assertEqual(kwargs["run_dir"], log_dir / "analysis")
        self.assertEqual(kwargs["commit_sha"], COMMIT_SHA)
        self.assertEqual(kwargs["model"], "gpt-6-astra")
        self.assertEqual(kwargs["reasoning_effort"], "medium")
        self.assertEqual(kwargs["timeout_s"], timeout)
        metadata_path, = (log_dir / "analysis").glob("codex-*/run.json")
        metadata = json.loads(metadata_path.read_text())
        self.assertEqual(metadata["workspace"], str(workspace))
        self.assertEqual(metadata["timeout_s"], timeout)
        command = metadata["command"]
        self.assertEqual(command[command.index("--cd") + 1], str(workspace))
        self.assertIn("--skip-git-repo-check", command)
        prompt = (metadata_path.parent / "prompt.txt").read_text()
        self.assertIn("excludes `.git`", prompt)
        self.assertIn("Do not infer the source version using `git rev-parse HEAD`", prompt)
        self.assertIn("the caller-provided `commit_sha` determines the version", prompt)
        self.assertIn("Source evidence paths in the analysis remain relative to the snapshot_root above", prompt)
        return workspace, metadata

    def test_default_location_reuse_and_repeated_runs(self):
        expected = self.project.parent / "paper2ale-anon-workspaces/repo-discovery"
        first_log, analyze, search, output = self.run_check()
        first_workspace, metadata = self.assert_layout(first_log, analyze, output, expected)
        search.assert_not_called()
        self.assertEqual(metadata["status"], "completed")
        self.assertTrue(metadata["contract_validated"])
        self.assertTrue((first_log / "analysis_result.json").is_file())
        (first_workspace / "README.md").write_text("Keep the first snapshot.")
        second_log, analyze, _, output = self.run_check()
        second_workspace, _ = self.assert_layout(second_log, analyze, output, expected)
        self.assertNotEqual(first_log, second_log)
        self.assertNotEqual(first_workspace, second_workspace)
        self.assertEqual((first_workspace / "README.md").read_text(), "Keep the first snapshot.")
        self.assertEqual(len(list(expected.iterdir())), 2)

    def test_custom_relative_root_and_fresh_search(self):
        with chdir(self.project):
            log_dir, analyze, search, output = self.run_check(
                "--snapshot-root", "../custom-snapshots", "--timeout-s", "42", reuse=False,
            )
        self.assert_layout(log_dir, analyze, output, self.temp / "custom-snapshots", timeout=42)
        search.assert_called_once()
        self.assertEqual(search.call_args.kwargs["workspace"], self.project)
        self.assertEqual(search.call_args.kwargs["run_dir"], log_dir / "search")
        self.assertEqual(search.call_args.kwargs["timeout_s"], 42)
        self.assertEqual(search.call_args.kwargs["spec"].max_candidates, 1)
        self.assertTrue((log_dir / "analysis_result.json").is_file())
        self.assertEqual(len(list((log_dir / "search").glob("codex-*/run.json"))), 1)

    def test_analysis_failure_preserves_snapshot_and_logs(self):
        custom_root = self.temp / "retained-snapshots"
        log_dir, analyze, _, output = self.run_check(
            "--snapshot-root", str(custom_root), analysis_failure=True,
        )
        _, metadata = self.assert_layout(log_dir, analyze, output, custom_root)
        self.assertEqual(metadata["status"], "failed")
        self.assertEqual(metadata["error_kind"], "process_failed")
        self.assertFalse((log_dir / "analysis_result.json").exists())

    def test_extraction_failure_preserves_archive_and_path_record(self):
        log_dir, analyze, _, output = self.run_check(archive=b"invalid archive")
        analyze.assert_not_called()
        record = json.loads((log_dir / "snapshot.json").read_text())
        self.assertIsNone(record["workspace"])
        self.assertEqual(Path(record["archive_path"]).read_bytes(), b"invalid archive")
        self.assertTrue((Path(record["snapshot_run_dir"]) / "snapshot").is_dir())
        self.assertIn(record["snapshot_run_dir"], output)

    def test_in_repository_paths_and_symlink_alias_are_rejected_before_writes(self):
        alias = self.temp / "alias"
        alias.symlink_to(self.project, target_is_directory=True)
        for path in (self.project, self.project / "runs/snapshot", alias / "snapshot"):
            with self.subTest(path=path), redirect_stderr(StringIO()) as stderr:
                with self.assertRaises(SystemExit) as error:
                    check.main(["--snapshot-root", str(path)])
                self.assertEqual(error.exception.code, 2)
                self.assertIn("must be outside the paper2ale-anon Git repository", stderr.getvalue())
        self.assertFalse((self.project / "runs").exists())

    def test_tilde_relative_paths_and_actual_project_default(self):
        self.assertEqual(
            check.resolve_snapshot_root(Path("~/repo-discovery-snapshots")),
            (Path.home() / "repo-discovery-snapshots").resolve(),
        )
        with chdir(self.project):
            self.assertEqual(
                check.resolve_snapshot_root(Path("../paper2ale-anon-workspaces/repo-discovery")),
                self.temp / "paper2ale-anon-workspaces/repo-discovery",
            )
            with self.assertRaisesRegex(ValueError, "outside the paper2ale-anon Git repository"):
                check.resolve_snapshot_root(Path("../paper2ale-anon/runs/snapshots"))
        with patch.object(check, "PROJECT_ROOT", PROJECT_ROOT):
            default_root = check.resolve_snapshot_root(
                PROJECT_ROOT.parent / "paper2ale-anon-workspaces" / "repo-discovery"
            )
        self.assertFalse(default_root.is_relative_to(PROJECT_ROOT))
        self.assertEqual(default_root.parent.parent, PROJECT_ROOT.parent)


if __name__ == "__main__":
    unittest.main()
