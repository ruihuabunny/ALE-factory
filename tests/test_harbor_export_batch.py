"""Offline multi-task export and scoring against the real Harbor parser."""
import json
from pathlib import Path
import tempfile
import unittest

try:
    from harbor.models.task.task import Task
except ImportError:
    raise unittest.SkipTest("install Harbor 0.25.0 to run the Harbor export tests")

import yaml
from src.stages.harbor_export.batch import run_batch
from src.stages.harbor_export.package import dump, export_one
from src.stages.harbor_export.scoring import score
from src.contracts.models.task_construction.eval.agent_judge import JudgeEvaluationResult
from src.contracts.models.task_construction.eval.judge_rubrics import JudgeRubricsConstructionResult


def fixture(root: Path, task_id: str):
    task = root / "workflow-a" / task_id
    for name in ["candidate/repos/source/reproduction", "verifier/reference/repos/source/reproduction", "environment"]:
        (task / name).mkdir(parents=True)
    (task / "candidate/TASK.md").write_text("Use repos/source and report both numerical results.")
    (task / "candidate/repos/source/input.txt").write_text("public input")
    dockerfile = task / "environment/Dockerfile"
    dockerfile.write_text("FROM python:3.12-slim\n")
    (task / "task.toml").write_text("[environment]\ncpus=2\nmemory_mb=4096\n")
    source = task / "verifier/reference/repos/source"
    ref = source / "reproduction/results.json"
    dump(ref, {"reference": 4.0})
    (source / "unused-private.txt").write_text("must not be packaged")
    ref_obj = {"ref": str(ref), "pointer": "/reference"}
    condition = dict(name="stopping", reference_setting="unlimited", candidate_requirement="unlimited",
                     comparison_instructions="Compare actual setting.", reference_refs=[ref_obj])
    metric = dict(name="ratio", scope="low", reference_value=4, reference_ref=ref_obj,
                  absolute_tolerance=0.1, relative_tolerance=0, uncertainty_assessment="test",
                  tolerance_basis="test", candidate_evidence="reported ratio")
    criteria = [dict(criterion_id=k, score_group="final_result", objective=k, reference_summary="fixed",
                     evaluation_instructions="Check result; penalize the affected contribution by 20%.",
                     metrics=[metric], protocol_conditions=[condition]) for k in ("one", "two")]
    spec = dict(summary="fixed reference", criteria=criteria, score_allocation=dict(
        final_result=1, intermediate_qualitative=0, intermediate_quantitative=0))
    dump(task / "verifier/judge_rubrics.json", dict(input_id="selected-rubrics", rubrics=spec))
    dump(task / "verifier/find_reproduction_results.json", dict(result_files=[{"path": str(ref)}]))
    manifest = task / "construction_manifest.json"
    dump(manifest, dict(invocation_id="abc123", status="constructed", environment_status="collected",
                        environment_path=str(dockerfile.parent), environment_file_paths=[str(dockerfile)],
                        task_prompt_path=str(task / "candidate/TASK.md"), workflow_id="workflow-a",
                        task_id=task_id, repositories=[dict(repo_id="source", candidate_relative_path="repos/source",
                        reference_path=str(source), reference_source_path="/external/stage5/" + task_id)]))
    return manifest


def judged(second="pass"):
    return JudgeEvaluationResult(input_id="trial", criterion_results=[dict(
        criterion_id=id_, verdict=v, reason="fixture", candidate_evidence=[], protocol_penalty_share=1 if idx==0 else 0.5,
        metric_observations=[dict(metric_index=0, candidate_value=4, candidate_evidence=[], note="")],
        protocol_observations=[dict(condition_index=0, observed_setting="4000", candidate_evidence=[], impact="fixture")]
    ) for idx, (id_, v) in enumerate([("one","pass"),("two",second)])])


class HarborExportTests(unittest.TestCase):
    def test_selected_environment_directory_preserves_its_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = fixture(root / "inputs", "a")
            env = manifest.parent / "environment"
            assets = env / "repos/source"
            (assets / "empty").mkdir(parents=True)
            (assets / "binary").write_bytes(b"\x00input")
            (assets / "link").symlink_to("binary")
            (env / "unlisted").write_text("not selected")
            state = json.loads(manifest.read_bytes())
            state["environment_directory_paths"] = [str(assets)]
            dump(manifest, state)
            dataset = root / "dataset"
            dataset.mkdir()
            package = export_one(manifest, dataset, {"verifier_base_image": "private/judge-base:1"})
            copied = package / "environment/repos/source"
            self.assertTrue((copied / "empty").is_dir())
            self.assertEqual((copied / "link").readlink(), Path("binary"))
            self.assertEqual((copied / "binary").read_bytes(), b"\x00input")
            self.assertFalse((package / "environment/unlisted").exists())

    def test_batch_isolation_and_reward(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sources = root / "inputs"
            for task_id in ("a", "b", "c"):
                fixture(sources, task_id)
            (sources / "workflow-a/b/verifier/reference/repos/source/reproduction/results.json").unlink()
            cfg = root / "export.yaml"
            cfg.write_text(yaml.safe_dump(dict(taskspaces_root=str(sources), output_root=str(root / "output"),
                                               verifier_base_image="private/judge-base:1")))
            batch, summary = run_batch(cfg)
            self.assertEqual(summary["counts"], {"exported":2, "failed":1})
            self.assertEqual(sorted(p.name for p in (batch / "tasks").iterdir()), ["workflow-a--a","workflow-a--c"])
            pkg=Path(summary["items"][0]["task"])
            self.assertEqual(Task(pkg).config.environment.cpus,2)
            self.assertFalse(list((pkg / "environment").rglob("judge_rubrics.json")))
            self.assertFalse(list(pkg.rglob("unused-private.txt")))
            raw=(pkg / "tests/private/judge_rubrics.json").read_text()
            self.assertNotIn(str(sources),raw)
            source=json.loads(raw)["rubrics"]["criteria"][0]["metrics"][0]["reference_ref"]
            self.assertEqual(source["pointer"],"/reference")
            self.assertTrue((pkg / source["ref"].removeprefix("/")).is_file())
            spec=JudgeRubricsConstructionResult.model_validate_json(raw).rubrics
            self.assertAlmostEqual(score(spec,judged())["score"], .85)
            self.assertAlmostEqual(score(spec,judged("fail"))["score"], .4)
            self.assertIsNone(score(spec,judged("unassessable"))["score"])
            invalid=judged()
            invalid.criterion_results.pop()
            with self.assertRaises(ValueError):
                score(spec,invalid)
