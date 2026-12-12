"""Freeze public materials for one synthesis invocation before starting its VM."""
from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
import tarfile
from tempfile import TemporaryDirectory

from ...contracts.models.ablation.single_rollout_synth import SingleRolloutSourceRepository
from ...integrations.git import run_git
from ...integrations.taskspaces import _copy_tree, _snapshot_source
from ...sandbox.resources import paths_overlap


def identifier(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", value) or ".." in value:
        raise ValueError(f"Invalid path identifier: {value!r}")
    return value


def _freeze_repo(source, repo, dest, git_timeout_s):
    discovery_record = source.name == "snapshot.json" and source.is_file()
    if discovery_record:
        record = json.loads(source.read_bytes())
        if (record["commit_sha"] != repo.commit_sha or
                record["repo_identity"]["repo_url"].rstrip("/").removesuffix(".git") !=
                repo.url.rstrip("/").removesuffix(".git")):
            raise ValueError(f"Discovery snapshot identity differs for {repo.repo_id}")
        source = Path(record["archive_path"]).resolve(strict=True)
        if not source.is_file():
            raise ValueError("Discovery archive_path must be a file")

    with TemporaryDirectory(dir=dest.parent) as tmp:
        tmp = Path(tmp)
        if (source / ".git").exists():
            archive = tmp / "source.tar"
            run_git(["archive", "--format=tar", "--prefix=source/", f"--output={archive}",
                     repo.commit_sha], cwd=source, timeout_s=git_timeout_s)
            source = archive
            provenance = "git_archive_at_commit"
        elif discovery_record:
            provenance = "discovery_record"
        else:
            # Extracted discovery directories may have been edited. Read their
            # original adjacent archive when its Git pax header binds the SHA.
            if source.is_dir() and source.parent.name == "snapshot":
                source = source.parent.parent / "snapshot.tar.gz"
            hint = f"Use a Git checkout or the Stage 1 snapshot.json for {repo.repo_id}"
            if not source.is_file():
                raise ValueError(hint)
            with tarfile.open(source) as archive:
                if archive.pax_headers.get("comment") != repo.commit_sha:
                    raise ValueError(f"Archive lacks a matching full commit SHA. {hint}")
            provenance = "archive_at_commit"
        with _snapshot_source(source, tmp) as directory:
            _copy_tree(directory, dest)
    return provenance


def prepare(config, *, project, frozen, work, private_roots, git_timeout_s):
    """Local paths are project-relative or absolute. HTTP(S) material refs stay URLs."""
    payload = deepcopy(config)
    def local(ref):
        source = (project / Path(ref).expanduser()).resolve(strict=True)
        if any(paths_overlap(source, root) for root in private_roots):
            raise ValueError(f"Input and ablation output paths overlap: {source}")
        return source

    (frozen / "repos").mkdir(parents=True)
    (work / "repos").mkdir(parents=True)
    provenance = {}
    for item in payload["repository_and_revision"]:
        repo = SingleRolloutSourceRepository.model_validate(item)
        name = identifier(repo.repo_id)
        if name in provenance:
            raise ValueError(f"Duplicate repo_id: {name}")
        source = local(repo.snapshot_ref.ref)
        dest = frozen / "repos" / name
        provenance[name] = _freeze_repo(source, repo, dest, git_timeout_s)
        _copy_tree(dest, work / "repos" / name)
        item["snapshot_ref"]["ref"] = str(dest)

    def freeze_ref(ref, label):
        if ref["ref"].startswith(("https://", "http://")):
            return
        source = local(ref["ref"])
        dest = frozen / "inputs" / label / source.name
        dest.parent.mkdir(parents=True)
        if source.is_dir():
            _copy_tree(source, dest)
        elif source.is_file():
            shutil.copy2(source, dest)
        else:
            raise ValueError(f"Unsupported material: {source}")
        ref["ref"] = str(dest)

    freeze_ref(payload["paper"], "paper")
    for n, ref in enumerate(payload["target_experiment"].get("data_refs", []), 1):
        freeze_ref(ref, f"data-{n}")
    return payload, provenance


def guest_inputs(payload, session, frozen):
    payload = deepcopy(payload)
    refs = [payload["paper"], *(r["snapshot_ref"] for r in payload["repository_and_revision"]),
            *payload["target_experiment"].get("data_refs", [])]
    for ref in refs:
        if Path(ref["ref"]).is_absolute():
            ref["ref"] = session.guest_path(Path(ref["ref"]))
    context = payload["execution_context"]
    context["environment"] += (
        f"\nRead-only root for public inputs: {session.guest_path(frozen)}. "
        "The repos/<repo_id>/ directories under the current working directory are editable source copies. "
        "Paths to delivered private files are relative to the current working directory. The candidate uses the same repos/ and inputs/ layout; "
        "use candidate-relative paths in public task instructions. For environment copy_files.source, use paths under the read-only root."
    )
    return payload
