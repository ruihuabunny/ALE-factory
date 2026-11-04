"""Fixed repo-relative environment bodies outside stage-5 material capture.

Keep these roots and cache-directory names in sync across checkpoint audits,
inventories, extra files and readers of older states. They are reserved for
installed runtimes and caches, never source, manifests, lockfiles, recipes or
experiment data. Do not infer exclusions from extensions, ignored status or a
``build*`` glob, or exclude arbitrary directories named ``cache``.
"""
from collections.abc import Iterable

ENVIRONMENT_DIRECTORY_ROOTS = (
    ".venv",                 # Python environments, including uv's default.
    "build.env-runtime",     # Installed native dependencies and runtimes.
    ".env-tools",            # Tool installations and download caches.
)

# Match directory components at any depth, including legacy build-env/uv-cache.
CACHE_DIRECTORY_NAMES = (
    "uv-cache", ".uv-cache", ".cache", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".ccache",
)


def under_roots(path: str, roots: Iterable[str]) -> bool:
    """Compare canonical POSIX relative paths without touching the filesystem."""
    return any(path == root or path.startswith(root + "/") for root in roots)


def is_environment_path(repo_relative_path: str) -> bool:
    return (under_roots(repo_relative_path, ENVIRONMENT_DIRECTORY_ROOTS)
            or any(part in CACHE_DIRECTORY_NAMES for part in repo_relative_path.split("/")))


def is_workspace_environment_path(path: str, repo_paths: Iterable[str]) -> bool:
    """Apply the same repo-relative policy to saved workspace material paths."""
    return any(path.startswith(repo + "/") and is_environment_path(path[len(repo) + 1:])
               for repo in repo_paths)


def workspace_environment_roots(repo_paths: Iterable[str]) -> tuple[str, ...]:
    return tuple(repo + "/" + root for repo in repo_paths for root in ENVIRONMENT_DIRECTORY_ROOTS)


# Preserve the existing all-depth .venv rule; other reserved roots are anchored.
ENVIRONMENT_GIT_EXCLUDES = tuple(
    "--exclude=" + ("" if root == ".venv" else "/") + root + "/"
    for root in ENVIRONMENT_DIRECTORY_ROOTS
) + tuple("--exclude=" + name + "/" for name in CACHE_DIRECTORY_NAMES)
