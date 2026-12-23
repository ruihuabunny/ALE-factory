"""Build one self-contained Harbor task from the selected Stage 6 invocation."""
from collections.abc import Set
import fcntl
import json
import math
from itertools import chain
import os
from pathlib import Path
import re
import shutil
import tempfile
import tomllib

import toml
from harbor.models.task.task import Task

from ...contracts.models.task_construction.eval.judge_rubrics import JudgeRubricsConstructionResult
from .scoring import check_rubric
from .verifier_runtime import install as install_verifier_runtime

PROJECT = Path(__file__).resolve().parents[3]
CANDIDATE = "/workspace/candidate"
OMIT = {".git", ".venv", "__pycache__", ".pytest_cache"}
IDENT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]*\Z")


def tree(src: Path, dst: Path, *, omit: Set[str] = frozenset(), writable: bool = False) -> None:
    """Copy regular files and portable internal symlinks, never dereference external links."""
    if not src.is_dir() or src.is_symlink():
        raise ValueError(f"Expected directory: {src}")
    def ignore(parent, names):
        for name in set(names) - set(omit):
            p = Path(parent) / name
            if p.is_symlink():
                if Path(os.readlink(p)).is_absolute() or not p.resolve().is_relative_to(src.resolve()):
                    raise ValueError(f"Nonportable symlink: {p}")
            elif not (p.is_file() or p.is_dir()):
                raise ValueError(f"Unsupported file type: {p}")
        return set(names) & set(omit)
    shutil.copytree(src, dst, symlinks=True, ignore=ignore)
    if writable:
        # The final image may run as an arbitrary non-root user.
        for p in chain((dst,), dst.rglob("*")):
            if not p.is_symlink():
                p.chmod((p.stat().st_mode & 0o777) | (0o777 if p.is_dir() else 0o666))


def member(root: Path, relative) -> Path:
    p = Path(relative)
    if p.is_absolute() or ".." in p.parts or not (root / p).resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Path outside {root}: {relative}")
    return root / p


def dump(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def private_material(task: Path, private: Path, state: dict, extras):
    private.mkdir()
    public = private / "public"
    public.mkdir()
    shutil.copy2(member(task, "candidate/TASK.md"), public / "TASK.md")
    for name in ("documents", "task_prompt.json"):
        p = member(task, "candidate/" + name)
        if p.is_dir():
            tree(p, public / name)
        elif p.is_file():
            shutil.copy2(p, public / name)
    verifier = member(task, "verifier")
    rubric_path = member(verifier, "judge_rubrics.json")
    raw = json.loads(rubric_path.read_bytes())
    parsed = JudgeRubricsConstructionResult.model_validate(raw)
    if parsed.rubrics is None:
        raise ValueError("Stage 6 rubric is still a draft.")
    check_rubric(parsed.rubrics)

    # Resolve from Stage 6's frozen copies; only carry selected files into the build.
    reference = member(verifier, "reference")
    old_task = Path(state["task_prompt_path"]).parent.parent
    invocation = state["invocation_id"]
    if not IDENT.fullmatch(invocation) or ".." in invocation:
        raise ValueError("Invalid construction invocation ID.")
    context_rel = Path("contexts") / invocation
    context = member(verifier, context_rel)
    aliases = [(old_task / "verifier/reference", reference, Path("reference")),
               (reference, reference, Path("reference")),
               (old_task / "candidate", member(task, "candidate"), Path("public")),
               (old_task / "verifier" / context_rel, context, Path("context"))]
    repos = []
    for repo in state["repositories"]:
        rel = Path(repo["reference_path"]).relative_to(old_task / "verifier/reference")
        actual = member(reference, rel)
        repos.append((actual, Path("reference") / rel))
        aliases.append((Path(repo["reference_source_path"]), actual, Path("reference") / rel))
    for name in ("reproducibility_report_context.json", "find_reproduction_results.json"):
        aliases.append((old_task / "verifier" / name, member(verifier, name), Path(name)))
    copied = set()

    def copy_file(source, relative):
        dest = member(private, relative)
        if relative not in copied:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest)
            copied.add(relative)
        return "/tests/private/" + relative.as_posix()

    def bind(ref, *, required):
        p = Path(ref)
        if ".." in p.parts:
            raise ValueError(f"Unsafe reference: {ref}")
        matches = set()
        if p.is_absolute():
            for prefix, source, target in sorted(aliases, key=lambda a: len(a[0].parts), reverse=True):
                if p.is_relative_to(prefix):
                    suffix = p.relative_to(prefix)
                    matches.add((member(source, suffix), target / suffix))
                    break
        elif not re.match(r"^[a-z][a-z0-9+.-]*://", ref, re.I):
            bases = [(reference, Path("reference")), (member(task, "candidate"), Path("public")), *repos]
            for prefix, source, target in (("verifier/reference", reference, Path("reference")),
                                            ("candidate", task / "candidate", Path("public"))):
                if p.is_relative_to(prefix):
                    suffix = p.relative_to(prefix)
                    matches.add((member(source, suffix), target / suffix))
            for source, target in bases:
                if member(source, p).is_file():
                    matches.add((member(source, p), target / p))
        files = {(s, t) for s, t in matches if s.is_file()}
        if len(files) == 1:
            return copy_file(*files.pop())
        if required or p.is_absolute() or matches:
            raise ValueError(f"Missing or ambiguous Stage 6 reference: {ref!r}")
        return ref

    finder = member(verifier, "find_reproduction_results.json")
    rebound_finder = None
    if finder.is_file():
        rebound_finder = json.loads(finder.read_bytes())
        for entry in rebound_finder.get("result_files", []):
            entry["path"] = bind(entry["path"], required=True)
    for relative in extras:
        p = Path(relative)
        src = member(reference, p)
        if not src.is_file():
            raise ValueError(f"Missing supplementary reference file {p}")
        copy_file(src, Path("reference") / p)
    for c in raw["rubrics"]["criteria"]:
        for ref in c.get("target_refs", []):
            ref["ref"] = bind(ref["ref"], required=False)
        evidence = list(c.get("reference_refs", []))
        evidence.extend(m["reference_ref"] for m in c.get("metrics", []))
        for cond in c.get("protocol_conditions", []):
            evidence.extend(cond.get("reference_refs", []))
        for ref in evidence:
            ref["ref"] = bind(ref["ref"], required=True)
    if rebound_finder is not None:
        dump(private / "find_reproduction_results.json", rebound_finder)
        # Rubrics can cite the guest-context alias of this same selected index.
        if (private / "context/find_reproduction_results.json").is_file():
            dump(private / "context/find_reproduction_results.json", rebound_finder)
    dump(private / "judge_rubrics.json", raw)


def bundle_runtime(dest: Path):
    # Ship only this verifier's code and imports. No run directories, credentials or Git history.
    for pkg in ("src/contracts/models/task_construction", "src/contracts/models/repo_discovery"):
        tree(PROJECT / pkg, dest / pkg, omit=OMIT)
    files = ["src/__init__.py", "src/agents/__init__.py", "src/agents/task_construction.py",
             "src/runtime/__init__.py", "src/runtime/codex_runner.py", "src/contracts/__init__.py",
             "src/contracts/models/__init__.py", "src/contracts/models/quality_suitability_triage/__init__.py",
             "src/contracts/models/quality_suitability_triage/common.py", "src/stages/harbor_export/__init__.py",
             "src/stages/harbor_export/scoring.py", "src/stages/harbor_export/verifier.py",
             "src/stages/harbor_export/verifier_runtime.py",
             "src/agents/prompts/task_construction/judge_candidate.md",
             "schemas/task_construction/judge_evaluation_result.schema.json"]
    for name in files:
        output = dest / name
        output.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(PROJECT / name, output)


def build(task: Path, out: Path, state: dict, name: str, cfg: dict):
    if state["status"] != "constructed" or state.get("environment_status") != "collected":
        raise ValueError("Stage 6 requires constructed status and a collected environment.")
    candidate = member(task, "candidate")
    for repo in state["repositories"]:
        if not member(candidate, repo["candidate_relative_path"]).is_dir():
            raise ValueError(f"Missing candidate repo {repo['repo_id']}")
    if not state["repositories"]:
        raise ValueError("No candidate repository.")
    env = out / "environment"
    env.mkdir()
    old_env = Path(state["environment_path"])
    source_env = member(task, "environment")
    for item in state.get("environment_directory_paths", []):
        rel = Path(item).relative_to(old_env)
        if not rel.parts:
            raise ValueError("An environment directory asset must be a child of environment/.")
        dst = member(env, rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tree(member(source_env, rel), dst)
    for item in state["environment_file_paths"]:
        rel = Path(item).relative_to(old_env)
        src = member(source_env, rel)
        if not src.is_file() or src.is_symlink():
            raise ValueError(f"Missing regular Stage 6 environment asset: {src}")
        dst = member(env, rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    if any((env / n).exists() for n in ("docker-compose.yaml", "docker-compose.yml", "compose.yaml", "compose.yml")):
        raise ValueError("This exporter supports single-container Dockerfile environments.")
    dockerfile = env / "Dockerfile"
    if dockerfile.is_symlink() or not dockerfile.is_file():
        raise ValueError("No regular Stage 6 environment/Dockerfile.")
    assets = env / "ale-public"
    assets.mkdir()
    tree(candidate, assets / "candidate", omit=OMIT, writable=True)
    for dockerignore in [env / ".dockerignore", env / "Dockerfile.dockerignore"]:
        if dockerignore.is_file():
            with dockerignore.open("a") as f:
                f.write("\n!ale-public/\n!ale-public/**\n")
    with dockerfile.open("a") as f:
        f.write("\nCOPY ale-public/ /workspace/\nWORKDIR /workspace/candidate\n")
    shutil.copy2(member(candidate, "TASK.md"), out / "instruction.md")
    tests = out / "tests"
    tests.mkdir()
    private = tests / "private"
    private_material(task, private, state, cfg.get("reference_extras", {}).get(name, []))
    bundle_runtime(tests / "runtime")
    judge_budget = float(cfg.get("judge_timeout_s", 1800))
    agent_budget = float(cfg.get("agent_timeout_s", 36000))
    if not all(math.isfinite(v) and v > 0 for v in (agent_budget, judge_budget)):
        raise ValueError("Agent and judge timeouts must be finite and positive.")
    dump(private / "judge_config.json", dict(task_name=name, timeout_s=judge_budget,
         model=cfg.get("judge_model", "gpt-6.1-sol"),
         reasoning_effort=cfg.get("judge_reasoning_effort", cfg.get("reasoning_effort", "high"))))
    base = cfg["verifier_base_image"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/:@-]*", base):
        raise ValueError("Invalid verifier base image reference.")
    (tests / "Dockerfile").write_text(f"""FROM {base}
USER root
RUN command -v codex && python3 -m venv /opt/ale-verifier && /opt/ale-verifier/bin/pip install --no-cache-dir pydantic==2.13.5
COPY . /tests/
RUN mkdir -p /workspace /logs/verifier /opt/ale-judge-work
WORKDIR /opt/ale-judge-work
""")
    entry = tests / "test.sh"
    entry.write_text("#!/bin/sh\nset -eu\ncd /opt/ale-judge-work\nexport PYTHONPATH=/tests/runtime\nexec /opt/ale-verifier/bin/python -P -m src.stages.harbor_export.verifier\n")
    entry.chmod(0o755)
    install_verifier_runtime(tests, cfg.get("verifier_apparmor_profile"))
    supplied = tomllib.loads(member(task, "task.toml").read_text())
    environment = dict(supplied["environment"])
    if environment.get("os", "linux") != "linux":
        raise ValueError("This exporter targets Linux.")
    # A prebuilt image bypasses the Dockerfile, including the candidate COPY layer.
    environment.pop("docker_image", None)
    environment["workdir"] = CANDIDATE
    env_names = cfg.get("verifier_env", [])
    if not isinstance(env_names, list) or any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) for k in env_names):
        raise ValueError("verifier_env must contain environment variable names.")
    # Allow optional host-injected verifier secrets, keeping secret values out of the task.
    verifier_env = {k: "${" + k + ":-}" for k in env_names}
    verifier_environment = dict(cfg.get("verifier_environment", {}))
    if set(verifier_environment) - {"network_mode", "allowed_hosts", "cpus", "memory_mb", "storage_mb", "build_timeout_sec"}:
        raise ValueError("Unsupported verifier_environment key; its image must be built from tests/.")
    verifier_environment["workdir"] = "/opt/ale-judge-work"
    config = dict(schema_version="1.3", task={"name": "paper2ale-anon/" + name},
                  metadata={"stage6_invocation_id": state["invocation_id"]},
                  environment=environment, agent={"timeout_sec": agent_budget},
                  verifier=dict(environment_mode="separate", timeout_sec=judge_budget + 120,
                                environment=verifier_environment,
                                env=verifier_env),
                  artifacts=[dict(source=CANDIDATE, exclude=sorted(OMIT))])
    (out / "task.toml").write_text(toml.dumps(config))
    loaded = Task(out)
    artifact_sources = [a if isinstance(a, str) else a.source for a in loaded.config.artifacts]
    if loaded.config.verifier.environment_mode != "separate" or artifact_sources != [CANDIDATE]:
        raise ValueError("Exported Harbor task lost its verifier or artifact binding.")


def export_one(manifest: Path, dataset: Path, cfg: dict) -> Path:
    task = manifest.parent.resolve(strict=True)
    if manifest.name != "construction_manifest.json" or manifest.is_symlink():
        raise ValueError(f"Expected a Stage 6 construction_manifest.json: {manifest}")
    if dataset.resolve().is_relative_to(task) or task.is_relative_to(dataset.resolve()):
        raise ValueError("Output dataset must be separate from its source taskspace.")
    # Match Stage 6's advisory lock to avoid packaging mixed invocations.
    with (task / ".construction.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        state = json.loads(manifest.read_bytes())
        parts = [state["workflow_id"], state["task_id"]]
        if not all(IDENT.fullmatch(s) and ".." not in s for s in parts):
            raise ValueError("Invalid workflow or task ID.")
        name = "--".join(parts)
        dest = dataset / name
        if dest.exists():
            raise ValueError(f"Duplicate task name in batch: {name}")
        with tempfile.TemporaryDirectory(dir=dataset.parent) as tmp:
            package = Path(tmp) / name
            package.mkdir()
            build(task, package, state, name, cfg)
            package.rename(dest)
        return dest
