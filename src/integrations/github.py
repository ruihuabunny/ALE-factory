"""GitHub API integration: repository metadata, immutable archives, forks and private task repos.

Fork operations are remote HTTP requests. Local Git commands live in git.py.
Workspace IDs, manifests, budgets and lifecycle remain stage/runtime concerns.
"""


from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote
from tempfile import TemporaryDirectory
import time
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
            "X-GitHub-Api-Version": "2026-03-10",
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

        # After the download completes, move the temporary file to its destination.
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

    def create_fork(
        self,
        owner: str,
        repo: str,
        *,
        organization: str | None = None,
        name: str | None = None,
    ) -> dict[str, Any]:
        """Request a GitHub fork; 202 only means accepted, not necessarily clone-ready."""
        if not self.token:
            raise ValueError("Creating a fork requires an authenticated GitHub token.")

        # All branches preserve source history; post-clone checks still enforce the fixed SHA.
        body: dict[str, Any] = {"default_branch_only": False}
        if organization is not None:
            body["organization"] = organization
        if name is not None:
            body["name"] = name
        response = self._client.post(
            f"/repos/{owner}/{repo}/forks",
            json=body,
            follow_redirects=True,
        )
        response.raise_for_status()
        return response.json()

    def ensure_fork(
        self,
        owner: str,
        repo: str,
        *,
        organization: str | None = None,
        name: str | None = None,
        wait_timeout_s: float = 180.0,
        poll_interval_s: float = 2.0,
    ) -> dict[str, Any]:
        """Reuse a target repo in the same fork network, or create it and wait within a bound.

        With organization=None, fork to the token owner; specify an organization target explicitly.
        Return GitHub repository metadata; clone_url can be used by local Git.
        A same-named repo with a different source raises an error and is not overwritten.
        """
        if not self.token:
            raise ValueError("ensure_fork requires an authenticated GitHub token.")
        if wait_timeout_s <= 0 or poll_interval_s <= 0:
            raise ValueError("Timeout and polling interval must be positive.")

        source = self.get_repository(owner, repo)
        if organization is None:
            response = self._client.get("/user")
            response.raise_for_status()
            fork_owner = response.json()["login"]
        else:
            fork_owner = organization
        fork_name = name or source["name"]

        if source["owner"]["login"].casefold() == fork_owner.casefold():
            raise ValueError(
                "The source already belongs to the destination owner; "
                "clone it directly instead of trying to fork it again."
            )

        # The source in GET repository details points to the root repository of the fork network.
        source_root_id = (source.get("source") or source)["id"]

        def read_target(timeout_s: float) -> dict[str, Any] | None:
            response = self._client.get(
                f"/repos/{fork_owner}/{fork_name}",
                follow_redirects=True,
                timeout=timeout_s,
            )
            if response.status_code == 404:
                return None
            response.raise_for_status()
            return response.json()

        def check_identity(target: dict[str, Any]) -> None:
            target_root = target.get("source") or target.get("parent") or {}
            matches = (
                target.get("fork") is True
                and target_root.get("id") == source_root_id
                and target["owner"]["login"].casefold() == fork_owner.casefold()
                and target["name"].casefold() == fork_name.casefold()
            )
            if not matches:
                raise ValueError(
                    f"{fork_owner}/{fork_name} exists, but is not a matching fork."
                )

        existing = read_target(self.timeout_s)
        creation_error: httpx.HTTPStatusError | None = None
        if existing is not None:
            check_identity(existing)
        else:
            try:
                self.create_fork(
                    owner, repo, organization=organization, name=fork_name,
                )
            except httpx.HTTPStatusError as exc:
                # Another worker may have just created the same fork.
                # Allow only a target subsequently read and verified; pass other errors to the caller immediately.
                if exc.response.status_code != 422:
                    raise
                creation_error = exc

        deadline = time.monotonic() + wait_timeout_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"Fork {fork_owner}/{fork_name} was not ready within "
                    f"{wait_timeout_s} seconds."
                ) from creation_error

            target = read_target(min(self.timeout_s, remaining))
            if target is not None:
                check_identity(target)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    continue
                # Existing metadata does not imply Git objects are available; also check the default branch commit.
                # Only wait for the fork to become available; do not substitute its default branch for the discovery SHA.
                branch = quote(target["default_branch"], safe="")
                response = self._client.get(
                    f"/repos/{fork_owner}/{fork_name}/commits/{branch}",
                    follow_redirects=True,
                    timeout=min(self.timeout_s, remaining),
                )
                if response.status_code == 200:
                    return target
                if response.status_code not in (404, 409):
                    response.raise_for_status()

            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(poll_interval_s, remaining))


    def get_authenticated_user(self) -> dict[str, Any]:
        """Return the account used for personal repository creation."""
        response = self._client.get("/user")
        response.raise_for_status()
        return response.json()

    def create_private_repository(
        self,
        name: str,
        *,
        organization: str | None = None,
        description: str = "",
    ) -> dict[str, Any]:
        """Create an independent, empty private repository (not a fork).

        A name collision is an error; this method never takes over a repository
        or changes the visibility of an existing one.
        """
        if not self.token:
            raise ValueError("Creating a private repository requires a GitHub token.")
        endpoint = (
            f"/orgs/{quote(organization, safe='')}/repos"
            if organization is not None else "/user/repos"
        )
        response = self._client.post(
            endpoint,
            json={"name": name, "private": True, "auto_init": False,
                  "description": description},
        )
        response.raise_for_status()
        repository = response.json()
        if repository.get("private") is not True or repository.get("fork"):
            raise ValueError("GitHub did not return an independent private repository.")
        return repository

    def ensure_private_repository(
        self,
        name: str,
        *,
        publication_key: str,
        organization: str | None = None,
        description: str = "paper2ale-anon candidate snapshot",
    ) -> dict[str, Any]:
        """Create or resume this publication's private repository.

        The stage persists publication_key BEFORE the request. An opaque marker
        in the description lets a retry recover creation whose HTTP response was
        lost. An unrelated same-name repository is never reused. The marker is
        an operation identifier, not a token or reference answer.
        """
        if not self.token:
            raise ValueError("Private repository publication requires a GitHub token.")
        if not publication_key or any(c in publication_key for c in "\r\n[]"):
            raise ValueError("publication_key must be a nonempty single-line identifier.")
        owner = organization or self.get_authenticated_user()["login"]
        marker = f"[ale-publication:{publication_key}]"

        def read_existing() -> dict[str, Any] | None:
            try:
                return self.get_repository(owner, name)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 404:
                    raise
                return None

        def owned_target(repository: dict[str, Any]) -> dict[str, Any]:
            if (repository.get("private") is not True
                    or repository.get("fork")
                    or marker not in (repository.get("description") or "")):
                raise FileExistsError(
                    f"{owner}/{name} exists but is not this private publication."
                )
            return repository

        existing = read_existing()
        if existing is not None:
            return owned_target(existing)
        try:
            return owned_target(self.create_private_repository(
                name, organization=organization,
                description=f"{description} {marker}".strip(),
            ))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 422:
                raise
            # Another attempt with the same persisted key may have created it.
            existing = read_existing()
            if existing is None:
                raise
            return owned_target(existing)