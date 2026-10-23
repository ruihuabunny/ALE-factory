"""Fixed repo-relative environment bodies outside stage-5 material capture.

Keep these exact roots in sync across checkpoint audits, inventories, extra
files and readers of older states. They are reserved for installed runtimes and
download caches, never source, manifests, lockfiles, recipes or experiment data.
Do not infer exclusions from extensions, ignored status or a ``build*`` glob.
"""
from collections.abc import Iterable

ENVIRONMENT_DIRECTORY_ROOTS = (".venv", "build.env-runtime", ".env-tools")


def under_roots(path: str, roots: Iterable[str]) -> bool:
    """Compare canonical POSIX relative paths without touching the filesystem."""
    return any(path == root or path.startswith(root + "/") for root in roots)


def is_environment_path(repo_relative_path: str) -> bool:
    return under_roots(repo_relative_path, ENVIRONMENT_DIRECTORY_ROOTS)


def workspace_environment_roots(repo_paths: Iterable[str]) -> tuple[str, ...]:
    return tuple(repo + "/" + root for repo in repo_paths for root in ENVIRONMENT_DIRECTORY_ROOTS)


# Preserve the existing all-depth .venv rule; other reserved roots are anchored.
ENVIRONMENT_GIT_EXCLUDES = tuple(
    "--exclude=" + ("" if root == ".venv" else "/") + root + "/"
    for root in ENVIRONMENT_DIRECTORY_ROOTS
)
