"""Entrypoint executed inside the separate Harbor verifier image."""
import base64
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

from ...agents.task_construction import judge_candidate
from ...contracts.models.task_construction.eval.judge_rubrics import JudgeRubricsConstructionResult
from .scoring import check_rubric, score
from .verifier_runtime import check_read_only


def write_json(path: Path, value) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)


def verify(private: Path, candidate: Path, logs: Path, work: Path) -> None:
    logs.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    for name in ("reward.json", "reward.txt", "judge_result.json", "score_breakdown.json", "evaluation_status.json"):
        (logs / name).unlink(missing_ok=True)
    run_id = uuid4().hex
    status = logs / "evaluation_status.json"
    try:
        cfg = json.loads((private / "judge_config.json").read_text())
        run_id = f"{cfg['task_name']}:{run_id}"
        rubrics = private / "judge_rubrics.json"
        spec = JudgeRubricsConstructionResult.model_validate_json(rubrics.read_bytes()).rubrics
        if spec is None:
            raise ValueError("Missing frozen rubrics.")
        check_rubric(spec)
        with tempfile.TemporaryDirectory(prefix="judge-auth-") as auth:
            env = {}
            credential = os.environ.pop("ALE_JUDGE_AUTH_B64", "")
            if credential:
                secret = Path(auth) / "auth.json"
                secret.write_bytes(base64.b64decode(credential, validate=True))
                secret.chmod(0o600)
                env["CODEX_HOME"] = auth
            check_read_only(rubrics, private / "public" / "TASK.md", candidate, work,
                            log=logs / "sandbox_preflight.log", env=env)
            result = judge_candidate(work, logs / "calls", cfg["timeout_s"], input_id=run_id,
                                     task_path=private / "public" / "TASK.md", rubrics_path=rubrics,
                                     candidate_root=candidate, model=cfg["model"],
                                     reasoning_effort=cfg["reasoning_effort"], env=env)
        write_json(logs / "judge_result.json", result.model_dump(mode="json"))
        breakdown = score(spec, result)
        write_json(logs / "score_breakdown.json", breakdown)
        if breakdown["score"] is None:
            write_json(status, {"input_id": run_id, "status": "unassessable"})
            raise RuntimeError("At least one criterion is unassessable; see judge_result.json.")
        write_json(status, {"input_id": run_id, "status": "scored"})
        write_json(logs / "reward.json", {"score": breakdown["score"]})
    except Exception as exc:
        if not status.exists() or json.loads(status.read_text())["status"] != "unassessable":
            write_json(status, {"input_id": run_id, "status": "error", "error": str(exc)})
        raise


if __name__ == "__main__":
    verify(Path("/tests/private"), Path("/workspace/candidate"), Path("/logs/verifier"), Path("/opt/ale-judge-work"))
