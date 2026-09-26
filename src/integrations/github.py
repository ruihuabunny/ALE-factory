"""Goal: Collect versioned repository metadata and source artifacts through a GitHub client.

Planned inputs:
    Repository identities, discovery filters, pinned revisions, and client configuration.
Planned outputs:
    Repository metadata, source snapshots, license evidence, and dependency-file references.

Responsibilities:
    Resolve and retain exact source revisions and evidence locations.
    Retrieve objective data for discovery, license gating, and environment preparation.
    Report access and retrieval failures without treating unavailable data as a negative research result.
    Leave relevance judgments to agents and resource admission decisions to stages.

Related modules:
    src/stages/repo_discovery/discover.py
    src/contracts/models/repo_discovery/
    src/storage/artifacts.py
    src/runtime/codex_runner.py
    src/agents/

This module is a documentation scaffold; its types and runtime behavior are not implemented yet.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote
from tempfile import TemporaryDirectory
import httpx

@dataclass(eq=False)
class GitHubClient:
    token: str | None = field(default=None, repr=False)
    timeout_s: float = 30.0
    base_url: str = "https://api.github.com"

    _client: httpx.Client = field(init=False, repr=False)


    def __post_init__(self):
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "data-synthesis",
        }

        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        self._client = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=self.timeout_s,
        )
    
    def close(self) -> None:
        self._client.close()

    def get_repository(self, owner: str, repo: str) -> dict[str, Any]:
        """Fetch repository metadata from GitHub."""
        response = self._client.get(
            f"/repos/{owner}/{repo}",
            follow_redirects=True,
        )
        response.raise_for_status()
        return response.json()

    def resolve_commit(self, owner: str, repo: str, ref: str | None = None) -> str:
        """Resolve a Git reference to a full commit SHA."""

        if ref is None:
            repository = self.get_repository(owner, repo)
            ref = f"heads/{repository['default_branch']}"

        encoded_ref = quote(ref, safe="")

        response = self._client.get(
            f"/repos/{owner}/{repo}/commits/{encoded_ref}",
            follow_redirects=True,
        )
        response.raise_for_status()

        return response.json()["sha"]

    def download_snapshot(self, owner: str, repo: str, commit_sha: str, destination: Path) -> Path:
        """Download a resolved commit as a tar.gz source archive."""
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)

        # 下载完成后，再将临时文件移动到目标位置。
        with TemporaryDirectory(dir=destination.parent) as temporary_dir:
            temporary_path = Path(temporary_dir) / "snapshot.tar.gz"

            with self._client.stream(
                "GET",
                f"/repos/{owner}/{repo}/tarball/{commit_sha}",
                follow_redirects=True,
            ) as response:
                response.raise_for_status()

                with temporary_path.open("wb") as file:
                    for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                        file.write(chunk)

            temporary_path.replace(destination)

        return destination
            
