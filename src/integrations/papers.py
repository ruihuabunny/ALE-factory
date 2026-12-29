"""获取论文 PDF，并记录可追溯的本地材料；不修改 repo_manifest。

stage 决定 cache_root，例如 <repo_workspace>/papers（与 snapshot 同级）。
本模块负责 PDF 链接、DOI/论文主页解析、固定版本 arXiv、本地文件和缓存；collection
负责将 PaperMaterial 汇总成 paper_materials.json。这里的 cache.json 仅供
缓存复用，不是新的 discovery / license / quality 结论。

只依赖已有 httpx 和项目 contracts；不需要 pypdf，也不提取正文。
ready 仅表示文件已准备好；文件头检查不证明完整可解析性或论文身份。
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
    """现有身份线索不足以确定下载地址或固定版本。"""


class PDFContentError(ValueError):
    """响应/文件没有通过大小、文件头或固定版本来源检查。"""


@dataclass
class PaperMaterial:
    """材料准备结果；manifest_sha256 + paper_id 绑定所属 manifest。

    requested_version 保留输入要求（也可来自 arXiv 标识内的 vN）；
    resolved_version 仅在最终 arXiv URL 确认固定版本时填写，不能由期望值
    直接推定。本地 PDF / 普通 PDF 链接的正文版本由后续检查确认。
    retrieved_at 为带时区的 UTC 时间，复用缓存时保留原值。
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
    # 请求、跳转和失败线索；不把抓取失败当成论文质量结论。
    resolution_attempts: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """将 Path / datetime 转为 JSON 可保存的字符串。"""

        payload = asdict(self)
        payload["local_path"] = str(self.local_path) if self.local_path else None
        payload["retrieved_at"] = (
            self.retrieved_at.isoformat() if self.retrieved_at else None
        )
        return payload


@dataclass(frozen=True)
class DownloadedPDF:
    """一次成功下载；哈希和大小对应实际保存字节，失败通过异常表达。"""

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
    """识别新/旧 arXiv ID、arXiv: 前缀及官方 abs/pdf URL；不请求网络。"""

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
    """有 arXiv 身份时优先固定官方版本；普通来源只接受路径以 .pdf 结尾。"""

    url = str(identity.url) if identity.url else None
    refs: list[_ArxivRef] = []
    if identity.arxiv_id:
        ref = _parse_arxiv(identity.arxiv_id)
        if ref is None:
            raise PaperResolutionError("arxiv_id 格式无法识别，请补充明确的 arXiv ID。")
        refs.append(ref)
    if url and urlsplit(url).hostname in _ARXIV_HOSTS:
        ref = _parse_arxiv(url)
        if ref is None:
            raise PaperResolutionError("需要 arXiv /abs/ 或 /pdf/ 链接及固定版本。")
        refs.append(ref)
    if refs:
        if len({ref.identifier for ref in refs}) != 1:
            raise PaperResolutionError("arxiv_id 与 URL 指向不同论文，请先消除冲突。")
        versions = {ref.version for ref in refs if ref.version is not None}
        if identity.version:
            match = re.fullmatch(
                r"(?:arxiv[\s:]+)?(v[1-9]\d*)", identity.version, re.IGNORECASE
            )
            if match is None:
                raise PaperResolutionError("arXiv 来源需要 vN 或 arXiv vN 格式的版本。")
            versions.add(match[1].lower())
        if not versions:
            raise PaperResolutionError("arXiv 版本未固定；请指定 vN，不自动采用最新版。")
        if len(versions) != 1:
            raise PaperResolutionError("arXiv ID、URL 与 version 的版本要求冲突。")
        ref = _ArxivRef(refs[0].identifier, versions.pop())
        return _PDFSource(f"https://arxiv.org/pdf/{ref.identifier}{ref.version}", ref)
    if url and urlsplit(url).path.lower().endswith(".pdf"):
        return _PDFSource(url)
    raise PaperResolutionError("离线解析需要明确 PDF 链接或固定版本 arXiv；DOI/论文主页由 prepare_paper 在线解析。")


def _http_url(value: str, base: str = "") -> str | None:
    """解析相对地址，去掉页码等 fragment；只保留无内嵌凭据的 HTTP(S) URL。"""
    try:
        parts = urlsplit(urljoin(base, value.strip()))
        if (
            parts.scheme not in {"http", "https"} or not parts.hostname
            or parts.username is not None or parts.password is not None
        ):
            return None
        _ = parts.port  # 同时检查非法端口。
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
        raise PaperResolutionError("doi 格式无法识别，请提供 10.xxxx/... 或 doi.org URL。")
    url_doi = _normalize_doi(str(identity.url)) if identity.url else None
    if doi and url_doi and doi != url_doi:
        raise PaperResolutionError("doi 与 URL 指向不同论文，请先消除冲突。")
    return doi or url_doi


def _looks_like_pdf(url: str) -> bool:
    path = unquote(urlsplit(url).path).lower()
    return path.endswith(".pdf") or re.search(r"/(?:pdf|epdf|pdffull)(?:/|$)", path) is not None


def _candidate_sources(
    paper: CandidatePaper, candidate_urls: Iterable[str] = (),
) -> list[_PDFSource]:
    """只消费本篇论文的线索；arXiv 身份/版本冲突不能用备用地址绕过。"""
    identity = paper.paper_identity
    url = str(identity.url) if identity.url else None
    if identity.arxiv_id or (url and urlsplit(url).hostname in _ARXIV_HOSTS):
        return [_resolve_source(identity)]
    doi = _expected_doi(identity)
    values = [url] if url else []
    if doi:
        values.append("https://doi.org/" + quote(doi, safe="/:()"))
    values.extend(candidate_urls)
    # EvidenceRef.location 可带页码或 Markdown 包装。不解析 summary，也不扫描
    # 全 manifest 的 evidence，避免将其他论文/补充材料当成本篇正文。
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
        # 出版版本与 arXiv 版本不能静默互换；arXiv 必须走上面的固定身份分支。
        if parsed and urlsplit(parsed).hostname not in _ARXIV_HOSTS:
            sources.setdefault(parsed, _PDFSource(parsed))
    if not sources:
        raise PaperResolutionError("需要论文 URL、有效 DOI、本篇 evidence 中的 PDF 链接或显式本地 PDF。")
    return list(sources.values())


class _PaperPage(HTMLParser):
    """读取当前 HTML 的正文 PDF 线索；不执行脚本或通用网页爬取。"""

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
            raise PaperResolutionError("论文主页 DOI 与输入不一致或包含多篇论文，不能自动选取 PDF。")
        # DOI 一致时容许标题排版差异；没有 DOI 可核对时拒绝明确的标题冲突。
        titles = self.meta.get("citation_title", []) + self.meta.get("bepress_citation_title", [])
        def normalize(value: str) -> str:
            return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())

        if identity.title and titles and not (expected_doi and page_dois == {expected_doi}):
            if any(normalize(title) != normalize(identity.title) for title in titles):
                raise PaperResolutionError("论文主页标题与输入不一致，需核对论文身份后提供 PDF。")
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
                raise PaperResolutionError("论文主页有多个正文 PDF 候选，需明确目标文件；未自动选择第一个。")
            if urls:
                return urls
        raise PaperResolutionError("论文主页未提供可识别的正文 PDF 链接；需补充 PDF URL 或本地文件。")


@dataclass(eq=False)
class PaperClient:
    """复用 HTTP 连接；PDF 默认最大 64 MiB，主页最多 2 MiB。

    每篇最多尝试 8 个地址，每次最多 5 次 HTTP 跳转；HTML 链接最多跟进两层。
    不执行 JavaScript、不绕过登录/付费墙。建议 with 管理。
    """

    timeout_s: float = 30.0
    max_bytes: int = 64 * 1024 * 1024
    max_page_bytes: int = 2 * 1024 * 1024
    max_resolution_attempts: int = 8
    _client: httpx.Client = field(init=False, repr=False)

    def __post_init__(self) -> None:
        # 配置错误直接抛出，不转成单篇论文下载失败。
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
        """关闭连接池。timeout_s 是 HTTP 操作超时，不是整批任务总时限。"""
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
        """保留离线快捷接口；DOI/论文主页请用 prepare_paper 在线解析并下载。"""
        try:
            return _resolve_source(identity).url
        except PaperResolutionError:
            return None

    def _fingerprint(
        self, chunks: Iterable[bytes], sink: IO[bytes] | None = None,
    ) -> tuple[str, int]:
        """对下载、本地复制、缓存核验使用同样的大小/文件头/哈希检查。"""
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
        """同目录临时文件 + 原子替换；失败清理临时文件，保留已有 destination。"""
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path | None = None
        try:
            with NamedTemporaryFile(
                dir=destination.parent, prefix=".paper-", suffix=".part", delete=False,
            ) as handle:
                temporary = Path(handle.name)
                fingerprint = self._fingerprint(chunks, handle.file)
            # 关闭句柄后再替换，也能在 Windows 上使用。
            temporary.replace(destination)
            return fingerprint
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def download_pdf(self, url: str, destination: Path) -> DownloadedPDF:
        """流式下载，成功才替换 destination；HTTP/文件系统/内容错误直接抛出。

        Content-Type 只用于拒绝明确 HTML 错误页，实际内容必须通过 PDF 文件头
        检查。大小上限针对解压后的实际保存字节；本方法不确认论文身份。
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
        """同一请求内识别 PDF 或读取有大小上限的 HTML，避免把响应下载两遍。"""
        if urlsplit(url).hostname in _ARXIV_HOSTS and source.arxiv is None:
            raise PaperResolutionError("普通论文来源不能静默替换为 arXiv；请显式指定论文及固定版本。")
        with self._client.stream("GET", url) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise PDFContentError(f"Expected a complete HTTP 200 response, got {response.status_code}")
            final_url = str(response.url)
            if source.arxiv is not None:
                if _parse_arxiv(final_url) != source.arxiv:
                    raise PDFContentError("Final URL does not confirm the requested arXiv paper and version")
            elif urlsplit(final_url).hostname in _ARXIV_HOSTS:
                raise PaperResolutionError("最终地址是 arXiv，尚未确认与目标出版版本一致。")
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
                raise PaperResolutionError("论文地址解析达到尝试上限；请查看 resolution_attempts 并补充直接 PDF 或本地文件。")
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
                    raise PaperResolutionError("PDF 链接仍返回多层网页；需提供直接 PDF 或本地文件。")
                attempt["outcome"] = "page"
                # 先跟进当前论文页明确的正文链接，再尝试其他已知来源。
                queue.extendleft((source, link, depth + 1) for link in reversed(links))
            except PaperResolutionError as exc:
                attempt.update(outcome="needs_resolution", detail=str(exc))
            except (httpx.HTTPError, httpx.InvalidURL, PDFContentError) as exc:
                attempt.update(outcome="failed", detail=f"{type(exc).__name__}: {exc}")
                errors.append(exc)
        if errors:
            raise errors[-1]
        detail = next((item["detail"] for item in reversed(attempts) if "detail" in item), "没有找到可用正文 PDF，可能存在循环链接。")
        raise PaperResolutionError(detail)

    @staticmethod
    def _cache_directory(cache_root: Path, manifest_sha256: str, paper: CandidatePaper) -> Path:
        """路径安全的可读前缀；完整绑定仍保存在 cache.json 内并在读取时核对。"""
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
        """损坏/过期/不匹配的缓存视为未命中；不复用仅有同名 PDF 的目录。"""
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
            # 元数据只接受本目录中的内容哈希文件名，不能通过路径跳到外部文件。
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
            # 仅包围缓存读取/解码；不掩盖下载流程或调用方的程序错误。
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
        allow_download: bool = True,
    ) -> PaperMaterial:
        """优先复制显式本地 PDF，否则校验缓存，再解析地址并下载。

        本地文件的实际版本仍未知，可 ready 并保留待核验项；自动下载 arXiv
        必须固定版本。不能解析为 needs_resolution；可预期的获取失败为
        failed；错误配置/程序错误抛出。不会修改 paper 或输入 manifest。

        allow_download=False 时只使用本地文件或校验通过的缓存。
        允许下载时自动读取 paper_identity 的 URL/DOI，以及本篇
        paper.evidence 中的 PDF URL。candidate_urls 是可选的本篇备用来源，
        例如调用方已按 paper_id 归属的 workflow 证据；不自动搜索全 manifest。
        requested_url 记录成功来源的入口，resolved_url 记录最终 PDF 地址，
        resolution_attempts 记录中间解析和失败。下载成功仍不代表正文已读取。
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
                if not allow_download:
                    raise PaperResolutionError("缺少可用的论文 PDF 或已校验的缓存，请提供本地 PDF。")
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
                    material.pending_checks.append("本地 PDF 的论文身份及版本需要核验；未根据文件名认定版本。")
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
                        material.pending_checks.append("普通来源 PDF 不能单凭 URL 或网页元数据核实正文身份及版本。")
                    digest, size = downloaded.sha256, downloaded.size_bytes
                    retrieved_at = downloaded.retrieved_at
                # 内容寻址：重新提供本地 PDF 时，先前记录指向的旧文件仍保留。
                saved_path = directory / f"{digest}.pdf"
                destination.replace(saved_path)
            material.status = "ready"
            material.resolved_url = resolved_url
            material.resolved_version = resolved_version
            material.local_path = saved_path
            material.sha256 = digest
            material.retrieved_at = retrieved_at
            material.pending_checks.append("仅检查 PDF 文件头；完整可解析性与正文身份仍需后续核验。")
            material.pending_checks = list(dict.fromkeys(material.pending_checks))
            self._write_cache(directory, paper, material, size)
            return material
        except PaperResolutionError as exc:
            material.pending_checks = list(dict.fromkeys([*material.pending_checks, str(exc)]))
            return material
        except (httpx.HTTPError, httpx.InvalidURL, OSError, PDFContentError) as exc:
            material.status = "failed"
            material.error = f"{type(exc).__name__}: {exc}"
            # 即使文件已写完而元数据保存失败，也不把这次结果标为可用缓存。
            material.local_path = None
            material.sha256 = None
            material.retrieved_at = None
            material.resolved_version = None
            return material


__all__ = [
    "PaperMaterialStatus", "PaperMaterial", "DownloadedPDF", "PaperClient",
    "PaperResolutionError", "PDFContentError",
]
