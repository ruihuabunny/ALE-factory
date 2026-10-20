"""Pure directory and whole-workspace capture consistency rules.

All Git inventories and patches are repo-local. Extra material paths belong to
the shared workspace. Bytes, actual Git objects and live capture locks are not
read or acquired here; validation.run verifies saved material references.
"""
from __future__ import annotations

import re
from collections.abc import Sequence

from ...environment_capture import is_environment_path, under_roots, workspace_environment_roots
from ...models.workspace import WorkspaceRef, WorkspaceStateRef
from ...models.env_building_and_baseline_reproduction.workspace_manifest import DirectoryManifest, WorkspaceStateManifest
from .common import ManifestIssue
from .workspace_semantics import validate_workspace

def _under(path: str, parent: str) -> bool:
    return path == parent or path.startswith(parent + "/")


def _path(value: str, label: str, issues: list[ManifestIssue], *, root: bool = False) -> None:
    if root and value == ".":
        return
    parts = value.split("/")
    if (not value or value.startswith("/") or "\\" in value or "\x00" in value
            or re.match(r"^[A-Za-z]:", value) or any(p in ("", ".", "..") for p in parts)):
        issues.append(ManifestIssue("path.invalid", label, "Expected a canonical relative POSIX path."))
    if any(p.casefold() == ".git" for p in parts):
        issues.append(ManifestIssue("path.git_metadata", label, "Material/deletion paths cannot target .git metadata."))


def _unique(paths: Sequence[str], label: str, issues: list[ManifestIssue]) -> None:
    seen: set[str] = set()
    for index, value in enumerate(paths):
        _path(value, f"{label}/{index}", issues)
        if value in seen:
            issues.append(ManifestIssue("path.duplicate", f"{label}/{index}", value))
        seen.add(value)


def validate_directory_semantics(manifest: DirectoryManifest) -> list[ManifestIssue]:
    issues: list[ManifestIssue] = []
    _path(manifest.root_path, "/root_path", issues, root=True)
    _unique([e.path for e in manifest.entries], "/entries", issues)
    _unique(list(manifest.omitted_paths), "/omitted_paths", issues)
    entries = {e.path: e for e in manifest.entries}
    for index, entry in enumerate(manifest.entries):
        label = f"/entries/{index}"
        if entry.kind == "file":
            if entry.content_ref is None or entry.symlink_target is not None:
                issues.append(ManifestIssue("entry.file_fields", label, "A file requires content_ref and no symlink_target."))
        elif entry.kind == "directory":
            if entry.content_ref is not None or entry.symlink_target is not None:
                issues.append(ManifestIssue("entry.directory_fields", label, "A directory has no content_ref or symlink_target."))
        elif entry.content_ref is not None or entry.mode is not None or entry.symlink_target is None:
            issues.append(ManifestIssue("entry.symlink_fields", label, "A symlink requires only its literal target, with no content_ref/mode."))
        if entry.symlink_target is not None and "\x00" in entry.symlink_target:
            issues.append(ManifestIssue("entry.symlink_nul", label, "A link target cannot contain NUL."))
        if entry.kind != "symlink" and entry.mode is None and not manifest.capture_gaps:
            issues.append(ManifestIssue("entry.mode_gap", label, "Uncaptured permissions require a capture gap."))
        components = entry.path.split("/")
        for length in range(1, len(components)):
            ancestor = entries.get("/".join(components[:length]))
            if ancestor is not None and ancestor.kind != "directory":
                issues.append(ManifestIssue("entry.ancestor_conflict", label, ancestor.path))
        for omitted in manifest.omitted_paths:
            if _under(entry.path, omitted) or (entry.kind != "directory" and _under(omitted, entry.path)):
                issues.append(ManifestIssue("entry.omission_conflict", label, omitted))
    if manifest.omitted_paths and not manifest.capture_gaps:
        issues.append(ManifestIssue("directory.omission_gap", "/capture_gaps", "Summarise the scope/impact of omitted material."))
    return issues


def validate_state_semantics(
    manifest: WorkspaceStateManifest, *, workspace: WorkspaceRef,
    state_ref: WorkspaceStateRef, files: DirectoryManifest | None = None,
    required_extra_paths: Sequence[str] = (),
) -> list[ManifestIssue]:
    """Check one state; required_extra_paths is a runtime-supplied material requirement.

    It is not inferred from model prose, ignored status or a successful exit code.
    These paths must be directly saved file/symlink entries; tracked code is
    represented by Git and must not be passed as an extra-material requirement.
    """
    issues: list[ManifestIssue] = []
    if manifest.workspace_id != workspace.workspace_id or manifest.workspace_id != state_ref.workspace_id:
        issues.append(ManifestIssue("state.workspace_mismatch", "/workspace_id", "Manifest, ref and registered workspace disagree."))
    if manifest.state_id != state_ref.state_id:
        issues.append(ManifestIssue("state.id_mismatch", "/state_id", "Manifest and ref disagree."))
    if (manifest.files_manifest_ref is None) != (files is None):
        issues.append(ManifestIssue("state.files_binding", "/files_manifest_ref", "Supply exactly the referenced directory manifest."))
    if files is not None:
        issues.extend(validate_directory_semantics(files))
        if files.root_path != ".":
            issues.append(ManifestIssue("state.files_root", "/files_manifest_ref", "State material paths must be workspace relative (root_path='.')."))
        if files.capture_gaps and not manifest.capture_gaps:
            issues.append(ManifestIssue("state.files_gap", "/capture_gaps", "Retain the referenced directory capture limitations."))
    saved = {e.path: e for e in files.entries} if files is not None else {}
    omissions = files.omitted_paths if files is not None else {}
    _unique(required_extra_paths, "/required_extra_paths", issues)
    environment_roots = workspace_environment_roots(r.repo_path for r in workspace.repositories)
    for required in required_extra_paths:
        if under_roots(required, environment_roots):
            issues.append(ManifestIssue("state.environment_body", "/required_extra_paths", "Save required manifests/results outside reserved environment roots."))
        if required not in saved or saved[required].kind == "directory":
            issues.append(ManifestIssue("state.required_material", "/files_manifest_ref", f"Required material is not saved: {required}"))

    current_extra: set[str] = set()
    tracked_deleted: set[str] = set()
    catalog = {repo.repo_id: repo for repo in workspace.repositories}
    try:
        validate_workspace(workspace)
    except ValueError as exc:
        issues.append(ManifestIssue("workspace.binding", "/workspace", str(exc)))
    ids = [repo.repo_id for repo in manifest.repositories]
    if len(ids) != len(set(ids)) or set(ids) != set(catalog):
        issues.append(ManifestIssue("state.repo_coverage", "/repositories", "Must include each registered repo exactly once."))
    for position, repo in enumerate(manifest.repositories):
        label = f"/repositories/{position}"
        if repo.capture_gaps and not manifest.capture_gaps:
            issues.append(ManifestIssue("state.repo_gap", "/capture_gaps", "Preserve repo capture limitations in the overall state."))
        if repo.environment_manifest_ref is None and not repo.capture_gaps:
            issues.append(ManifestIssue("environment.missing_gap", label, "Missing environment capture needs a repo-local gap."))
        git = repo.git
        if git is not None and repo.repo_id in catalog and git.repo_path != catalog[repo.repo_id].repo_path:
            issues.append(ManifestIssue("git.repo_path", label + "/git/repo_path", "Git path differs from its registered repo."))
        if git is None:
            if not repo.capture_gaps:
                issues.append(ManifestIssue("git.missing_gap", f"{label}/git", "Missing Git capture needs an explicit gap."))
        else:
            _path(git.repo_path, f"{label}/git/repo_path", issues)
            if git.tracked_changes in ("clean", "unknown") and git.diff_ref is not None:
                issues.append(ManifestIssue("git.patch_status", f"{label}/git/diff_ref", "Only modified tracked content has an applicable patch."))
            if (git.tracked_changes == "unknown" or (git.tracked_changes == "modified" and git.diff_ref is None)) and not repo.capture_gaps:
                issues.append(ManifestIssue("git.patch_gap", label + "/capture_gaps", "Missing/unknown tracked differences need an explicit gap."))
            history = git.history
            if history is None:
                if not repo.capture_gaps:
                    issues.append(ManifestIssue("git.history_gap", f"{label}/git/history", "Missing object history needs an explicit gap."))
            elif history.kind == "repository":
                if history.repository_ref is None or history.retained_ref is None or history.bundle_ref is not None:
                    issues.append(ManifestIssue("git.repository_fields", f"{label}/git/history", "Repository history requires repository_ref and retained_ref only."))
                elif (not history.retained_ref.startswith("refs/") or history.retained_ref.endswith(("/", "."))
                      or any(not p or p.endswith(".lock") for p in history.retained_ref.split("/"))
                      or re.search(r"[\x00-\x20\x7f~^:?*\[\\]|\.\.|@\{", history.retained_ref)):
                    issues.append(ManifestIssue("git.retained_ref", f"{label}/git/history/retained_ref", "Expected a full fixed Git ref; runtime must also check its target/retention."))
            elif history.bundle_ref is None or history.repository_ref is not None or history.retained_ref is not None:
                issues.append(ManifestIssue("git.bundle_fields", f"{label}/git/history", "Bundle history requires only bundle_ref."))
    
            inventory = git.file_inventory
            if inventory is None:
                if not repo.capture_gaps:
                    issues.append(ManifestIssue("inventory.missing_gap", f"{label}/git/file_inventory", "Missing classification is not an empty inventory."))
            else:
                for field in ("untracked_paths", "ignored_paths", "deleted_tracked_paths"):
                    _unique(getattr(inventory, field), f"{label}/git/file_inventory/{field}", issues)
                if set(inventory.untracked_paths) & set(inventory.ignored_paths):
                    issues.append(ManifestIssue("inventory.class_overlap", f"{label}/git/file_inventory", "Nonignored untracked and ignored paths must be disjoint."))
                if inventory.status == "complete":
                    if inventory.capture_gaps:
                        issues.append(ManifestIssue("inventory.complete_gap", f"{label}/git/file_inventory", "A complete scan cannot have unresolved scan gaps."))
                elif not inventory.capture_gaps or not repo.capture_gaps:
                    issues.append(ManifestIssue("inventory.partial_gap", f"{label}/git/file_inventory", "Partial/unknown capture needs local and state gaps."))
                if inventory.status == "unknown" and (inventory.untracked_paths or inventory.ignored_paths or inventory.deleted_tracked_paths or inventory.ignore_sources):
                    issues.append(ManifestIssue("inventory.unknown_data", f"{label}/git/file_inventory", "Use partial for any reliably captured classification."))
                if inventory.status != "unknown" and inventory.evidence_ref is None:
                    issues.append(ManifestIssue("inventory.evidence", f"{label}/git/file_inventory/evidence_ref", "Observed classification requires runtime evidence."))
                if inventory.deleted_tracked_paths and git.tracked_changes == "clean":
                    issues.append(ManifestIssue("inventory.deleted_clean", f"{label}/git/tracked_changes", "HEAD-relative tracked deletions imply modified content."))
                seen_rules: set[tuple[str, str]] = set()
                for index, source in enumerate(inventory.ignore_sources):
                    rule_label = f"{label}/git/file_inventory/ignore_sources/{index}"
                    key = (source.kind, source.location)
                    if key in seen_rules:
                        issues.append(ManifestIssue("ignore.duplicate", rule_label, "Duplicate rule source."))
                    seen_rules.add(key)
                    if source.kind == "gitignore":
                        _path(source.location, rule_label + "/location", issues)
                        if source.location.split("/")[-1] != ".gitignore":
                            issues.append(ManifestIssue("ignore.filename", rule_label, "gitignore sources must identify a .gitignore file."))
                        captured = saved.get(git.repo_path + "/" + source.location)
                        if captured is not None and (captured.kind != "file" or captured.content_ref is None or captured.content_ref.sha256 != source.content_ref.sha256):
                            issues.append(ManifestIssue("ignore.version", rule_label, "Rule bytes disagree with the separately captured file version."))
                # Reserved environment roots are outside Git material capture. Older
                # records may enumerate its body; those rows do not require a
                # per-package snapshot or prevent reuse after a package install.
                material_paths = {git.repo_path + "/" + p
                    for p in [*inventory.untracked_paths, *inventory.ignored_paths]
                    if not is_environment_path(p)}
                current_extra.update(material_paths)
                tracked_deleted.update({git.repo_path + "/" + p for p in inventory.deleted_tracked_paths})
                for path in sorted(material_paths):
                    preserved = path in saved and saved[path].kind != "directory"
                    omitted = any(_under(path, parent) for parent in omissions)
                    if not preserved and not omitted:
                        if files is not None or not repo.capture_gaps:
                            issues.append(ManifestIssue("inventory.unaccounted", "/files_manifest_ref", f"Save or explicitly explain omission: {path}"))
    

    _unique([d.path for d in manifest.deleted_paths], "/deleted_paths", issues)
    for index, deleted in enumerate(manifest.deleted_paths):
        label = f"/deleted_paths/{index}"
        previous = deleted.previous_state_ref
        if (previous.workspace_id, previous.state_id) == (manifest.workspace_id, manifest.state_id):
            issues.append(ManifestIssue("deletion.self_reference", label, "Deletion must refer to an earlier saved state."))
        if previous.workspace_id != workspace.workspace_id and previous != workspace.parent_state_ref:
            issues.append(ManifestIssue("deletion.unrelated_workspace", label, "Cross-workspace basis must be the registered creation parent state."))
        if deleted.path in tracked_deleted:
            issues.append(ManifestIssue("deletion.tracked_duplicate", label, "Tracked deletions belong to the Git patch/inventory."))
        if any(_under(p, deleted.path) for p in current_extra):
            issues.append(ManifestIssue("deletion.still_present", label, "Inventory still observes this path or its children."))
        for entry in saved.values():
            if _under(entry.path, deleted.path) or (entry.kind != "directory" and _under(deleted.path, entry.path)):
                issues.append(ManifestIssue("deletion.saved_conflict", label, entry.path))
        if any(_under(p, deleted.path) or _under(deleted.path, p) for p in omissions):
            issues.append(ManifestIssue("deletion.omission_conflict", label, "Omission is not evidence of deletion."))
        if any(other.path != deleted.path and _under(deleted.path, other.path) for other in manifest.deleted_paths):
            issues.append(ManifestIssue("deletion.ancestor_duplicate", label, "Parent deletion already covers this path."))
    return issues


def repo_material_signature(manifest: WorkspaceStateManifest, files: DirectoryManifest | None,
                            repo_id: str, repo_path: str) -> dict:
    """Describe captured code/material only, not environment identity or readiness.

    Capture-gap presence remains in the signature; wording is not material.
    Equality is not proof of a complete
    backup or of live process isolation. Git retained-ref names and capture log
    locations may differ without changing the represented repo content. This is
    a diagnostic helper, not a continuity gate; reserved environment bodies and environment
    manifest identities are outside its comparison scope.
    """
    row = next(repo for repo in manifest.repositories if repo.repo_id == repo_id)
    git = row.git
    code = None
    if git is not None:
        inventory = git.file_inventory
        code = dict(head=git.tree_sha or git.head_commit_sha, path=git.repo_path, changes=git.tracked_changes,
                    patch=None if git.diff_ref is None else git.diff_ref.sha256,
                    history_preserved=git.history is not None,
                    inventory=None if inventory is None else dict(
                        status=inventory.status,
                        untracked=sorted(p for p in inventory.untracked_paths if not is_environment_path(p)),
                        ignored=sorted(p for p in inventory.ignored_paths if not is_environment_path(p)),
                        deleted=sorted(inventory.deleted_tracked_paths),
                        rules=[(rule.kind, rule.location, rule.content_ref.sha256) for rule in inventory.ignore_sources
                               if not (rule.kind == "gitignore" and is_environment_path(rule.location))],
                        gaps=bool(inventory.capture_gaps)))
    entries = {} if files is None else {entry.path: dict(kind=entry.kind, mode=entry.mode,
        content=None if entry.content_ref is None else entry.content_ref.sha256, target=entry.symlink_target)
        for entry in files.entries if _under(entry.path, repo_path)
        and not under_roots(entry.path, workspace_environment_roots((repo_path,)))}
    omitted = [] if files is None else sorted(path for path in files.omitted_paths
        if (_under(path, repo_path) or _under(repo_path, path)) and not under_roots(path, workspace_environment_roots((repo_path,))))
    return dict(git=code,
                entries=entries, omitted=omitted, files_captured=files is not None, gaps=bool(row.capture_gaps))
