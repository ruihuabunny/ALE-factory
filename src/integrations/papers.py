"""获取论文 PDF，并记录可追溯的本地材料；不修改 repo_manifest。

stage 决定 cache_root，例如 <repo_workspace>/papers（与 snapshot 同级）。
本模块负责明确 PDF 链接、固定版本 arXiv、本地文件和缓存；collection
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
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from types import TracebackType
from typing import Any, BinaryIO, Iterable, Literal, Self
from urllib.parse import unquote, urlsplit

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
_CACHE_SCHEMA_VERSION = 1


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
    raise PaperResolutionError("需要明确 PDF 链接、固定版本 arXiv 或本地 PDF；不自动解析 DOI/论文主页。")


@dataclass(eq=False)
class PaperClient:
    """复用 HTTP 连接；建议 with 管理。单文件默认最大 64 MiB，可由调用方调整。"""

    timeout_s: float = 30.0
    max_bytes: int = 64 * 1024 * 1024
    _client: httpx.Client = field(init=False, repr=False)

    def __post_init__(self) -> None:
        # 配置错误直接抛出，不转成单篇论文下载失败。
        if not math.isfinite(self.timeout_s) or self.timeout_s <= 0:
            raise ValueError("timeout_s must be finite and positive")
        if not isinstance(self.max_bytes, int) or isinstance(self.max_bytes, bool) or self.max_bytes <= 0:
            raise ValueError("max_bytes must be a positive integer")
        self._client = httpx.Client(
            timeout=self.timeout_s,
            follow_redirects=True,
            headers={"User-Agent": "ALE-factory", "Accept": "application/pdf, */*;q=0.8"},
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
        """纯解析函数；无法固定地址/版本或线索冲突时返回 None，不下载文件。"""
        try:
            return _resolve_source(identity).url
        except PaperResolutionError:
            return None

    def _fingerprint(
        self, chunks: Iterable[bytes], sink: BinaryIO | None = None,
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
                fingerprint = self._fingerprint(chunks, handle)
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
    ) -> PaperMaterial | None:
        """损坏/过期/不匹配的缓存视为未命中；不复用仅有同名 PDF 的目录。"""
        try:
            data = json.loads((directory / "cache.json").read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("cache_schema_version") != _CACHE_SCHEMA_VERSION:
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
                source = _resolve_source(paper.paper_identity)
                if record.get("requested_url") != source.url:
                    return None
                if source.arxiv is not None:
                    if (
                        _parse_arxiv(resolved_url) != source.arxiv
                        or record.get("resolved_version") != source.arxiv.version
                    ):
                        return None
                elif record.get("resolved_version") is not None:
                    return None
            checks = record["pending_checks"]
            if not isinstance(checks, list) or not all(isinstance(item, str) for item in checks):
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
    ) -> PaperMaterial:
        """优先复制显式本地 PDF，否则校验缓存，再解析地址并下载。

        本地文件的实际版本仍未知，可 ready 并保留待核验项；自动下载 arXiv
        必须固定版本。不能解析为 needs_resolution；可预期的获取失败为
        failed；错误配置/程序错误抛出。不会修改 paper 或输入 manifest。
        """
        if _SHA256.fullmatch(manifest_sha256) is None:
            raise ValueError("manifest_sha256 must be a lowercase 64-character SHA-256 hex digest")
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
            source = None
            if local_pdf is None:
                cached = self._load_cache(directory, paper, manifest_sha256)
                if cached is not None:
                    return cached
                try:
                    source = _resolve_source(identity)
                except PaperResolutionError as exc:
                    material.pending_checks.append(str(exc))
                    return material
                material.requested_url = source.url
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
                    assert source is not None
                    downloaded = self.download_pdf(source.url, destination)
                    resolved_url = downloaded.resolved_url
                    resolved_version = None
                    if source.arxiv is not None:
                        final_ref = _parse_arxiv(resolved_url)
                        if final_ref != source.arxiv:
                            raise PDFContentError("Final URL does not confirm the requested arXiv paper and version")
                        resolved_version = final_ref.version
                    else:
                        material.pending_checks.append("普通 PDF 链接不能单凭 URL 核实正文版本。")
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