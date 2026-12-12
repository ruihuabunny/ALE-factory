"""Retrieve paper PDFs and record traceable local materials without modifying repo_manifest.

The stage selects cache_root, e.g. <repo_workspace>/papers (alongside the snapshot).
This module handles PDF links, DOI/paper homepage resolution, version-pinned arXiv, local files, and cache; collection
aggregates PaperMaterial into paper_materials.json. cache.json is only for
cache reuse, not a new discovery / license / quality conclusion.

Only existing httpx and project contracts are required; pypdf and body extraction are not needed.
ready only means the file is prepared; a header check does not establish full parseability or paper identity.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from itertools import chain
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from types import TracebackType
from typing import Any, IO, Iterable, Literal, Self
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

import httpx

from src.contracts.models.repo_discovery.common import PaperIdentity
from src.contracts.models.repo_discovery.repo_discovery_analysis import CandidatePaper


PaperMaterialStatus = Literal["ready", "needs_resolution", "failed"]
_ARXIV_HOSTS = {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}
_ARXIV_ID = re.compile(
    r"(?P<identifier>(?:\d{4}\.\d{4,5}|[A-Za-z][A-Za-z0-9.-]*/\d{7}))"
    r"(?P<version>v[1-9]\d*)?"
)
_SHA256 = re.compile(r"[0-9a-f]{64}")
_CHUNK_SIZE = 64 * 1024
_CACHE_SCHEMA_VERSION = 2
_DOI_HOSTS = {"doi.org", "www.doi.org", "dx.doi.org"}
_DOI = re.compile(r"10\.\d{4,9}/\S+", re.IGNORECASE)
_SUPPLEMENT = re.compile(
    r"\b(?:supplement(?:al|ary)?|supporting|appendix|erratum|correction)\b"
    r"|(?:^|[/_.-])(?:supp|esm)\d*(?:[/_.-]|$)", re.IGNORECASE,
)


class PaperResolutionError(ValueError):
    """Existing identity clues are insufficient to determine a download URL or pinned version."""


class PDFContentError(ValueError):
    """The response/file failed a size, header, or version-pinned provenance check."""


@dataclass
class PaperMaterial:
    """Material preparation result; manifest_sha256 + paper_id binds the owning manifest.

    requested_version retains the input requirement (possibly vN in the arXiv identifier);
    resolved_version is populated only when the final arXiv URL confirms a fixed version; it cannot be inferred
    from the expected value. Subsequent checks confirm versions of local PDFs / ordinary PDF links.
    retrieved_at is timezone-aware UTC; retain its original value on cache reuse.
    """

    manifest_sha256: str
    paper_id: str
    status: PaperMaterialStatus
    requested_url: str | None = None
    resolved_url: str | None = None
    requested_version: str | None = None
    resolved_version: str | None = None
    local_path: Path | None = None
    sha256: str | None = None
    retrieved_at: datetime | None = None
    error: str | None = None
    pending_checks: list[str] = field(default_factory=list)
    # Request, redirect, and failure clues; retrieval failure is not a paper-quality conclusion.
    resolution_attempts: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Convert Path / datetime to JSON-storable strings."""

        payload = asdict(self)
        payload["local_path"] = str(self.local_path) if self.local_path else None
        payload["retrieved_at"] = (
            self.retrieved_at.isoformat() if self.retrieved_at else None
        )
        return payload


@dataclass(frozen=True)
class DownloadedPDF:
    """One successful download; hash and size refer to actual saved bytes; failures raise exceptions."""

    local_path: Path
    sha256: str
    requested_url: str
    resolved_url: str
    size_bytes: int
    retrieved_at: datetime


@dataclass(frozen=True)
class _ArxivRef:
    identifier: str
    version: str | None


@dataclass(frozen=True)
class _PDFSource:
    url: str
    arxiv: _ArxivRef | None = None


def _parse_arxiv(value: str) -> _ArxivRef | None:
    """Recognize new/old arXiv IDs, arXiv: prefixes, and official abs/pdf URLs without network requests."""

    value = value.strip()
    if "://" in value:
        try:
            parts = urlsplit(value)
            hostname = parts.hostname
        except ValueError:
            return None
        if parts.scheme not in {"http", "https"} or hostname not in _ARXIV_HOSTS:
            return None
        path = unquote(parts.path)
        if not path.startswith(("/abs/", "/pdf/")):
            return None
        value = path[5:].removesuffix(".pdf")
    else:
        value = re.sub(r"^arxiv:\s*", "", value, flags=re.IGNORECASE)
    match = _ARXIV_ID.fullmatch(value)
    if match is None:
        return None
    return _ArxivRef(match["identifier"], match["version"])


def _requested_version(identity: PaperIdentity) -> str | None:
    if identity.version:
        return identity.version
    for value in (identity.arxiv_id, str(identity.url) if identity.url else None):
        if value:
            ref = _parse_arxiv(value)
            if ref is not None and ref.version:
                return ref.version
    return None


def _resolve_source(identity: PaperIdentity) -> _PDFSource:
    """When an arXiv identity exists prefer the pinned official version; ordinary sources require a .pdf path suffix."""

    url = str(identity.url) if identity.url else None
    refs: list[_ArxivRef] = []
    if identity.arxiv_id:
        ref = _parse_arxiv(identity.arxiv_id)
        if ref is None:
            raise PaperResolutionError("Unrecognized arxiv_id format; supply an explicit arXiv ID.")
        refs.append(ref)
    if url and urlsplit(url).hostname in _ARXIV_HOSTS:
        ref = _parse_arxiv(url)
        if ref is None:
            raise PaperResolutionError("An arXiv /abs/ or /pdf/ link and pinned version are required.")
        refs.append(ref)
    if refs:
        if len({ref.identifier for ref in refs}) != 1:
            raise PaperResolutionError("arxiv_id and URL identify different papers; resolve the conflict first.")
        versions = {ref.version for ref in refs if ref.version is not None}
        if identity.version:
            match = re.fullmatch(
                r"(?:arxiv[\s:]+)?(v[1-9]\d*)", identity.version, re.IGNORECASE
            )
            if match is None:
                raise PaperResolutionError("An arXiv source requires a version in vN or arXiv vN format.")
            versions.add(match[1].lower())
        if not versions:
            raise PaperResolutionError("The arXiv version is unpinned; specify vN. The latest version is not selected automatically.")
        if len(versions) != 1:
            raise PaperResolutionError("Version requirements in the arXiv ID, URL, and version conflict.")
        ref = _ArxivRef(refs[0].identifier, versions.pop())
        return _PDFSource(f"https://arxiv.org/pdf/{ref.identifier}{ref.version}", ref)
    if url and urlsplit(url).path.lower().endswith(".pdf"):
        return _PDFSource(url)
    raise PaperResolutionError("Offline resolution requires an explicit PDF link or version-pinned arXiv; prepare_paper resolves DOI/paper homepages online.")


def _http_url(value: str, base: str = "") -> str | None:
    """Resolve relative URLs, strip fragments such as page numbers, and retain only HTTP(S) URLs without embedded credentials."""
    try:
        parts = urlsplit(urljoin(base, value.strip()))
        if (
            parts.scheme not in {"http", "https"} or not parts.hostname
            or parts.username is not None or parts.password is not None
        ):
            return None
        _ = parts.port  # Also check for invalid ports.
        return urlunsplit(parts._replace(fragment=""))
    except ValueError:
        return None


def _normalize_doi(value: str) -> str | None:
    value = value.strip()
    if "://" in value:
        url = _http_url(value)
        if url is None or urlsplit(url).hostname not in _DOI_HOSTS:
            return None
        value = unquote(urlsplit(url).path).lstrip("/")
    else:
        value = re.sub(r"^doi:\s*", "", value, flags=re.IGNORECASE)
    return value.casefold() if _DOI.fullmatch(value) else None


def _expected_doi(identity: PaperIdentity) -> str | None:
    doi = _normalize_doi(identity.doi) if identity.doi else None
    if identity.doi and doi is None:
        raise PaperResolutionError("Unrecognized doi format; provide 10.xxxx/... or a doi.org URL.")
    url_doi = _normalize_doi(str(identity.url)) if identity.url else None
    if doi and url_doi and doi != url_doi:
        raise PaperResolutionError("doi and URL identify different papers; resolve the conflict first.")
    return doi or url_doi


def _looks_like_pdf(url: str) -> bool:
    path = unquote(urlsplit(url).path).lower()
    return path.endswith(".pdf") or re.search(r"/(?:pdf|epdf|pdffull)(?:/|$)", path) is not None


def _candidate_sources(
    paper: CandidatePaper, candidate_urls: Iterable[str] = (),
) -> list[_PDFSource]:
    """Use clues for this paper only; alternative addresses cannot bypass arXiv identity/version conflicts."""
    identity = paper.paper_identity
    url = str(identity.url) if identity.url else None
    if identity.arxiv_id or (url and urlsplit(url).hostname in _ARXIV_HOSTS):
        return [_resolve_source(identity)]
    doi = _expected_doi(identity)
    values = [url] if url else []
    if doi:
        values.append("https://doi.org/" + quote(doi, safe="/:()"))
    values.extend(candidate_urls)
    # EvidenceRef.location may contain page numbers or Markdown wrappers. Do not parse summary or scan
    # evidence across the entire manifest, to avoid mistaking other papers/supplements for this paper's body.
    for evidence in paper.evidence:
        for match in re.finditer(r"https?://[^\s<>\"']+", evidence.location):
            hint = match[0].rstrip(".,;")
            for left, right in (("(", ")"), ("[", "]")):
                while hint.endswith(right) and hint.count(right) > hint.count(left):
                    hint = hint[:-1]
            parsed = _http_url(hint)
            if parsed and _looks_like_pdf(parsed) and not _SUPPLEMENT.search(unquote(parsed)):
                values.append(parsed)
    sources: dict[str, _PDFSource] = {}
    for value in values:
        parsed = _http_url(value)
        # Published and arXiv versions must not be silently interchanged; arXiv must use the pinned identity branch above.
        if parsed and urlsplit(parsed).hostname not in _ARXIV_HOSTS:
            sources.setdefault(parsed, _PDFSource(parsed))
    if not sources:
        raise PaperResolutionError("A paper URL, valid DOI, PDF link in this paper's evidence, or explicit local PDF is required.")
    return list(sources.values())


class _PaperPage(HTMLParser):
    """Read main-text PDF clues from current HTML; do not execute scripts or perform general web crawling."""

    def __init__(self, url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.url = url
        self.base = url
        self.meta: dict[str, list[str]] = {}
        self.links: list[str] = []
        self.anchors: list[str] = []
        self._anchor: tuple[str, list[str]] | None = None
        self._has_base = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = dict(attrs)
        if tag == "base" and not self._has_base:
            base = _http_url(data.get("href") or "", self.url)
            if base:
                self.base, self._has_base = base, True
        elif tag == "meta":
            name = (data.get("name") or data.get("property") or "").casefold()
            content = data.get("content")
            if name and content:
                self.meta.setdefault(name, []).append(content.strip())
        elif tag == "link" and (data.get("type") or "").lower() == "application/pdf":
            href = data.get("href")
            if href:
                self.links.append(href)
        elif tag == "a":
            label = " ".join(data.get(key) or "" for key in ("title", "aria-label", "class", "id"))
            self._anchor = (data.get("href") or "", [label])

    def handle_data(self, data: str) -> None:
        if self._anchor is not None:
            self._anchor[1].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._anchor is not None:
            href, labels = self._anchor
            label = " ".join(labels)
            url = _http_url(href, self.base) if href else None
            if (
                url and (_looks_like_pdf(url) or re.search(r"\bpdf\b", label, re.IGNORECASE))
                and re.search(r"\b(?:pdf|download|full[\s_-]*text)\b", label, re.IGNORECASE)
                and not re.search(r"\b(?:references?|cited|bibliograph\w*)\b", label, re.IGNORECASE)
                and not _SUPPLEMENT.search(unquote(url) + " " + label)
            ):
                self.anchors.append(href)
            self._anchor = None

    def pdf_urls(self, identity: PaperIdentity) -> list[str]:
        expected_doi = _expected_doi(identity)
        page_dois = {
            doi for name in ("citation_doi", "dc.identifier", "dc.identifier.doi", "prism.doi")
            for value in self.meta.get(name, []) if (doi := _normalize_doi(value))
        }
        if expected_doi and page_dois and page_dois != {expected_doi}:
            raise PaperResolutionError("The paper homepage DOI conflicts with input or contains multiple papers; a PDF cannot be selected automatically.")
        # Allow title formatting differences when DOI matches; reject clear title conflicts when DOI cannot be checked.
        titles = self.meta.get("citation_title", []) + self.meta.get("bepress_citation_title", [])
        def normalize(value: str) -> str:
            return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())

        if identity.title and titles and not (expected_doi and page_dois == {expected_doi}):
            if any(normalize(title) != normalize(identity.title) for title in titles):
                raise PaperResolutionError("The paper homepage title conflicts with input; verify paper identity and supply a PDF.")
        metadata = [
            value for name in ("citation_pdf_url", "bepress_citation_pdf_url", "wkhealth_pdf_url")
            for value in self.meta.get(name, [])
        ]
        for group in (metadata, self.links, self.anchors):
            urls = list(dict.fromkeys(
                url for value in group if (url := _http_url(value, self.base))
                and not _SUPPLEMENT.search(unquote(url))
            ))
            if len(urls) > 1:
                raise PaperResolutionError("The paper homepage has multiple main-text PDF candidates; specify the target file. The first is not automatically selected.")
            if urls:
                return urls
        raise PaperResolutionError("The paper homepage has no recognizable main-text PDF link; supply a PDF URL or local file.")


@dataclass(eq=False)
class PaperClient:
    """Reuse HTTP connections; the default PDF maximum is 64 MiB and homepage maximum is 2 MiB.

    Try up to 8 addresses per paper, with up to 5 HTTP redirects each; follow HTML links up to two levels.
    Do not execute JavaScript or bypass login/paywalls. Prefer a with statement for lifecycle management.
    """

    timeout_s: float = 30.0
    max_bytes: int = 64 * 1024 * 1024
    max_page_bytes: int = 2 * 1024 * 1024
    max_resolution_attempts: int = 8
    _client: httpx.Client = field(init=False, repr=False)

    def __post_init__(self) -> None:
        # Raise configuration errors directly instead of converting them to per-paper download failures.
        if not math.isfinite(self.timeout_s) or self.timeout_s <= 0:
            raise ValueError("timeout_s must be finite and positive")
        for name in ("max_bytes", "max_page_bytes", "max_resolution_attempts"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        self._client = httpx.Client(
            timeout=self.timeout_s,
            follow_redirects=True,
            max_redirects=5,
            headers={"User-Agent": "data-synthesis", "Accept": "application/pdf, text/html;q=0.9, */*;q=0.8"},
        )

    def close(self) -> None:
        """Close the connection pool. timeout_s is an HTTP operation timeout, not the full batch time limit."""
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    @staticmethod
    def resolve_pdf_url(identity: PaperIdentity) -> str | None:
        """Retain the offline convenience interface; use prepare_paper for online DOI/homepage resolution and download."""
        try:
            return _resolve_source(identity).url
        except PaperResolutionError:
            return None

    def _fingerprint(
        self, chunks: Iterable[bytes], sink: IO[bytes] | None = None,
    ) -> tuple[str, int]:
        """Use the same size/header/hash checks for downloads, local copies, and cache validation."""
        digest = hashlib.sha256()
        size = 0
        header = b""
        for chunk in chunks:
            size += len(chunk)
            if size > self.max_bytes:
                raise PDFContentError(f"PDF exceeds max_bytes={self.max_bytes}")
            if len(header) < 8:
                header += chunk[:8 - len(header)]
            digest.update(chunk)
            if sink is not None:
                sink.write(chunk)
        if re.fullmatch(rb"%PDF-\d\.\d", header) is None:
            raise PDFContentError("File does not start with a PDF version header")
        return digest.hexdigest(), size

    def _save_pdf(self, chunks: Iterable[bytes], destination: Path) -> tuple[str, int]:
        """Use a same-directory temporary file and atomic replacement; on failure remove the temporary file and retain the existing destination."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path | None = None
        try:
            with NamedTemporaryFile(
                dir=destination.parent, prefix=".paper-", suffix=".part", delete=False,
            ) as handle:
                temporary = Path(handle.name)
                fingerprint = self._fingerprint(chunks, handle.file)
            # Close the handle before replacement for Windows compatibility.
            temporary.replace(destination)
            return fingerprint
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def download_pdf(self, url: str, destination: Path) -> DownloadedPDF:
        """Stream the download and replace destination only on success; raise HTTP/filesystem/content errors directly.

        Content-Type only rejects explicit HTML error pages; actual content must pass the PDF header
        check. The size limit applies to decompressed bytes actually saved; this method does not confirm paper identity.
        """
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("download_pdf requires an absolute HTTP(S) URL")
        destination = destination.expanduser().resolve()
        with self._client.stream("GET", url) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise PDFContentError(f"Expected a complete HTTP 200 response, got {response.status_code}")
            content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if content_type in {"text/html", "application/xhtml+xml"}:
                raise PDFContentError("Server returned an HTML page instead of a PDF")
            digest, size = self._save_pdf(response.iter_bytes(_CHUNK_SIZE), destination)
            resolved_url = str(response.url)
        return DownloadedPDF(
            local_path=destination, sha256=digest, requested_url=url,
            resolved_url=resolved_url, size_bytes=size,
            retrieved_at=datetime.now(timezone.utc),
        )

    def _fetch_candidate(
        self, url: str, source: _PDFSource, destination: Path,
    ) -> DownloadedPDF | _PaperPage:
        """Detect a PDF or read size-limited HTML in one request to avoid downloading the response twice."""
        if urlsplit(url).hostname in _ARXIV_HOSTS and source.arxiv is None:
            raise PaperResolutionError("An ordinary paper source cannot be silently replaced by arXiv; explicitly specify the paper and pinned version.")
        with self._client.stream("GET", url) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise PDFContentError(f"Expected a complete HTTP 200 response, got {response.status_code}")
            final_url = str(response.url)
            if source.arxiv is not None:
                if _parse_arxiv(final_url) != source.arxiv:
                    raise PDFContentError("Final URL does not confirm the requested arXiv paper and version")
            elif urlsplit(final_url).hostname in _ARXIV_HOSTS:
                raise PaperResolutionError("The final address is arXiv; correspondence to the target published version has not been confirmed.")
            content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
            chunks = iter(response.iter_bytes(_CHUNK_SIZE))
            first = next(chunks, b"")
            if first.startswith(b"%PDF-"):
                digest, size = self._save_pdf(chain((first,), chunks), destination)
                return DownloadedPDF(
                    local_path=destination, sha256=digest, requested_url=source.url,
                    resolved_url=final_url, size_bytes=size,
                    retrieved_at=datetime.now(timezone.utc),
                )
            is_html = content_type in {"text/html", "application/xhtml+xml"} or first.lstrip().lower().startswith(
                (b"<!doctype html", b"<html", b"<head", b"<meta"),
            )
            if not is_html or content_type == "application/pdf":
                raise PDFContentError("Response is neither a PDF nor a supported HTML paper page")
            body = bytearray()
            for chunk in chain((first,), chunks):
                if len(body) + len(chunk) > self.max_page_bytes:
                    raise PDFContentError(f"Paper page exceeds max_page_bytes={self.max_page_bytes}")
                body.extend(chunk)
            page = _PaperPage(final_url)
            page.feed(body.decode(response.encoding or "utf-8", errors="replace"))
            page.close()
            return page

    def _download_from_sources(
        self, sources: list[_PDFSource], identity: PaperIdentity, destination: Path,
        attempts: list[dict[str, str]],
    ) -> DownloadedPDF:
        queue = deque((source, source.url, 0) for source in sources)
        visited: set[str] = set()
        errors: list[Exception] = []
        request_count = 0
        while queue:
            source, url, depth = queue.popleft()
            if url in visited:
                continue
            if request_count >= self.max_resolution_attempts:
                raise PaperResolutionError("Paper URL resolution reached the attempt limit; inspect resolution_attempts and supply a direct PDF or local file.")
            request_count += 1
            visited.add(url)
            attempt = {"url": url}
            attempts.append(attempt)
            try:
                result = self._fetch_candidate(url, source, destination)
                if isinstance(result, DownloadedPDF):
                    attempt.update(resolved_url=result.resolved_url, outcome="pdf")
                    return result
                attempt["resolved_url"] = result.url
                visited.add(result.url)
                links = result.pdf_urls(identity)
                if depth >= 2:
                    raise PaperResolutionError("The PDF link still returns nested web pages; provide a direct PDF or local file.")
                attempt["outcome"] = "page"
                # First follow explicit main-text links on the current paper page, then try other known sources.
                queue.extendleft((source, link, depth + 1) for link in reversed(links))
            except PaperResolutionError as exc:
                attempt.update(outcome="needs_resolution", detail=str(exc))
            except (httpx.HTTPError, httpx.InvalidURL, PDFContentError) as exc:
                attempt.update(outcome="failed", detail=f"{type(exc).__name__}: {exc}")
                errors.append(exc)
        if errors:
            raise errors[-1]
        detail = next((item["detail"] for item in reversed(attempts) if "detail" in item), "No usable main-text PDF found; links may be cyclic.")
        raise PaperResolutionError(detail)

    @staticmethod
    def _cache_directory(cache_root: Path, manifest_sha256: str, paper: CandidatePaper) -> Path:
        """Path-safe readable prefix; the complete binding remains in cache.json and is checked on read."""
        identity = paper.paper_identity.model_dump(mode="json")
        binding = json.dumps(
            {"paper_id": paper.paper_id, "identity": identity}, sort_keys=True, ensure_ascii=False,
        ).encode("utf-8")
        key = hashlib.sha256(binding).hexdigest()
        label = re.sub(r"[^A-Za-z0-9_-]+", "_", paper.paper_id)[:48] or "paper"
        return cache_root / manifest_sha256 / f"{label}-{key}"

    def _load_cache(
        self, directory: Path, paper: CandidatePaper, manifest_sha256: str,
        candidate_urls: Iterable[str] = (),
    ) -> PaperMaterial | None:
        """Treat damaged/stale/mismatched cache as a miss; do not reuse a directory merely because a PDF has the same name."""
        try:
            data = json.loads((directory / "cache.json").read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("cache_schema_version") not in {1, _CACHE_SCHEMA_VERSION}:
                return None
            if data.get("identity") != paper.paper_identity.model_dump(mode="json"):
                return None
            record = data["material"]
            if not isinstance(record, dict):
                return None
            if (
                record.get("manifest_sha256") != manifest_sha256
                or record.get("paper_id") != paper.paper_id
                or record.get("status") != "ready"
                or record.get("error") is not None
                or record.get("requested_version") != _requested_version(paper.paper_identity)
            ):
                return None
            digest = record.get("sha256")
            if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
                return None
            # Metadata accepts only content-hash filenames in this directory; paths must not escape to external files.
            if record.get("local_path") != f"{digest}.pdf":
                return None
            pdf_path = directory / f"{digest}.pdf"
            if pdf_path.is_symlink():
                return None
            with pdf_path.open("rb") as handle:
                actual_digest, size = self._fingerprint(iter(lambda: handle.read(_CHUNK_SIZE), b""))
            if actual_digest != digest or data.get("size_bytes") != size:
                return None
            for name in ("requested_url", "resolved_url", "requested_version", "resolved_version"):
                if record.get(name) is not None and not isinstance(record[name], str):
                    return None
            resolved_url = record.get("resolved_url")
            if not resolved_url:
                return None
            if urlsplit(resolved_url).scheme == "file":
                if record.get("resolved_version") is not None:
                    return None
            else:
                sources = (
                    [_resolve_source(paper.paper_identity)] if data["cache_schema_version"] == 1
                    else _candidate_sources(paper, candidate_urls)
                )
                source = next((item for item in sources if item.url == record.get("requested_url")), None)
                if source is None or _http_url(resolved_url) is None:
                    return None
                if source.arxiv is not None:
                    if (
                        _parse_arxiv(resolved_url) != source.arxiv
                        or record.get("resolved_version") != source.arxiv.version
                    ):
                        return None
                elif record.get("resolved_version") is not None or urlsplit(resolved_url).hostname in _ARXIV_HOSTS:
                    return None
            checks = record["pending_checks"]
            if not isinstance(checks, list) or not all(isinstance(item, str) for item in checks):
                return None
            attempts = record.get("resolution_attempts", [])
            if not isinstance(attempts, list) or not all(
                isinstance(item, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in item.items())
                for item in attempts
            ):
                return None
            retrieved_at = datetime.fromisoformat(record["retrieved_at"])
            if retrieved_at.tzinfo is None or retrieved_at.utcoffset() is None:
                return None
            material = PaperMaterial(**{
                **record, "local_path": pdf_path,
                "retrieved_at": retrieved_at.astimezone(timezone.utc),
            })
            material.pending_checks = list(dict.fromkeys([*paper.pending_checks, *checks]))
            return material
        except (OSError, ValueError, KeyError, TypeError):
            # Catch only cache reading/decoding; do not mask download or caller programming errors.
            return None

    @staticmethod
    def _write_cache(directory: Path, paper: CandidatePaper, material: PaperMaterial, size: int) -> None:
        record = material.to_dict()
        assert material.local_path is not None
        record["local_path"] = material.local_path.name
        data = {
            "cache_schema_version": _CACHE_SCHEMA_VERSION,
            "identity": paper.paper_identity.model_dump(mode="json"),
            "size_bytes": size,
            "material": record,
        }
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=directory,
            prefix=".cache-", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
        try:
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(directory / "cache.json")
        finally:
            temporary.unlink(missing_ok=True)

    def prepare_paper(
        self,
        paper: CandidatePaper,
        *,
        manifest_sha256: str,
        cache_root: Path,
        local_pdf: Path | None = None,
        candidate_urls: Iterable[str] = (),
    ) -> PaperMaterial:
        """Prefer copying an explicit local PDF; otherwise validate cache, resolve the address, and download.

        The actual version of a local file remains unknown; it may be ready with pending checks retained. Automatically downloaded arXiv
        must be version-pinned. Unresolvable inputs become needs_resolution; expected retrieval failures become
        failed; configuration/programming errors raise. Does not modify paper or the input manifest.

        No new stage parameters: automatically read URL/DOI from paper_identity and this paper's
        PDF URLs in paper.evidence. candidate_urls are optional alternative sources for this paper,
        e.g. workflow evidence assigned to paper_id by the caller; do not search the entire manifest automatically.
        requested_url records the successful source entry point; resolved_url records the final PDF URL;
        resolution_attempts records intermediate resolutions and failures. A successful download does not mean the body was read.
        """
        if _SHA256.fullmatch(manifest_sha256) is None:
            raise ValueError("manifest_sha256 must be a lowercase 64-character SHA-256 hex digest")
        if isinstance(candidate_urls, (str, bytes)):
            raise ValueError("candidate_urls must be an iterable of URLs, not a single string")
        candidate_urls = tuple(candidate_urls)
        if not all(isinstance(url, str) for url in candidate_urls):
            raise ValueError("candidate_urls must contain strings")
        identity = paper.paper_identity
        material = PaperMaterial(
            manifest_sha256=manifest_sha256, paper_id=paper.paper_id,
            status="needs_resolution",
            requested_url=str(identity.url) if identity.url else None,
            requested_version=_requested_version(identity),
            pending_checks=list(dict.fromkeys(paper.pending_checks)),
        )
        try:
            directory = self._cache_directory(cache_root.expanduser().resolve(), manifest_sha256, paper)
            sources: list[_PDFSource] = []
            if local_pdf is None:
                cached = self._load_cache(directory, paper, manifest_sha256, candidate_urls)
                if cached is not None:
                    return cached
                sources = _candidate_sources(paper, candidate_urls)
                material.requested_url = sources[0].url
            directory.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=directory, prefix=".prepare-") as temporary:
                destination = Path(temporary) / "paper.pdf"
                if local_pdf is not None:
                    original = local_pdf.expanduser().resolve()
                    with original.open("rb") as handle:
                        digest, size = self._save_pdf(
                            iter(lambda: handle.read(_CHUNK_SIZE), b""), destination,
                        )
                    resolved_url = original.as_uri()
                    resolved_version = None
                    retrieved_at = datetime.now(timezone.utc)
                    material.pending_checks.append("The local PDF's paper identity and version require verification; its version was not inferred from the filename.")
                else:
                    downloaded = self._download_from_sources(
                        sources, identity, destination, material.resolution_attempts,
                    )
                    material.requested_url = downloaded.requested_url
                    resolved_url = downloaded.resolved_url
                    resolved_version = None
                    source = next(item for item in sources if item.url == downloaded.requested_url)
                    if source.arxiv is not None:
                        final_ref = _parse_arxiv(resolved_url)
                        if final_ref is None or final_ref != source.arxiv:
                            raise PDFContentError("Final URL does not confirm the requested arXiv paper and version")
                        resolved_version = final_ref.version
                    else:
                        material.pending_checks.append("A PDF from an ordinary source cannot have its main-text identity and version verified from URL or page metadata alone.")
                    digest, size = downloaded.sha256, downloaded.size_bytes
                    retrieved_at = downloaded.retrieved_at
                # Content-addressed: when a local PDF is supplied again, files referenced by previous records remain.
                saved_path = directory / f"{digest}.pdf"
                destination.replace(saved_path)
            material.status = "ready"
            material.resolved_url = resolved_url
            material.resolved_version = resolved_version
            material.local_path = saved_path
            material.sha256 = digest
            material.retrieved_at = retrieved_at
            material.pending_checks.append("Only the PDF header was checked; full parseability and main-text identity require subsequent verification.")
            material.pending_checks = list(dict.fromkeys(material.pending_checks))
            self._write_cache(directory, paper, material, size)
            return material
        except PaperResolutionError as exc:
            material.pending_checks = list(dict.fromkeys([*material.pending_checks, str(exc)]))
            return material
        except (httpx.HTTPError, httpx.InvalidURL, OSError, PDFContentError) as exc:
            material.status = "failed"
            material.error = f"{type(exc).__name__}: {exc}"
            # If metadata saving fails after the file is written, do not mark this result as usable cache.
            material.local_path = None
            material.sha256 = None
            material.retrieved_at = None
            material.resolved_version = None
            return material


__all__ = [
    "PaperMaterialStatus", "PaperMaterial", "DownloadedPDF", "PaperClient",
    "PaperResolutionError", "PDFContentError",
]
