"""The model downloader.

A model is one of:

- a Hugging Face repository at a fixed revision: ``{repo, revision, files?}``. Without
  ``files``, all files of the repository. The file list comes from the API of Hugging Face.
- a list of file URLs: ``{files: [{url, sha256?}]}``.
- a list of file paths of the machine: ``{files: [{path, sha256?}]}``. The files are copied.

Each model has its own folder in the models folder. A file keeps its path in the repository.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict
from urllib.parse import quote, unquote, urlparse

import aiohttp

from gustav_voice_code_voice_client import logs, tls
from gustav_voice_code_voice_client.jsontypes import JsonObject, JsonValue

log = logs.get("downloader")
CHUNK = 1024 * 1024
HF = "https://huggingface.co"
MANIFEST = ".manifest.json"


class DownloadError(RuntimeError):
    pass


class RepoFile(TypedDict):
    """A file of a repository, as the API of Hugging Face lists it."""
    size: int | None
    sha256: str | None


@dataclass(frozen=True)
class ModelFile:
    model: str
    url: str
    rel: str                       # the path in the folder of the model
    sha256: str | None = None
    size: int | None = None
    source: Path | None = None     # a file of the machine: it is copied, and the url is empty

    @property
    def name(self) -> str:
        return f"{self.model}/{self.rel}"


def path_of(folder: Path, model_file: ModelFile) -> Path:
    return Path(folder) / model_file.model / model_file.rel


def url_files(name: str, entry: JsonObject) -> list[ModelFile]:
    """The files of a model that gives file URLs or file paths."""
    files = entry.get("files")
    if not isinstance(files, list):
        raise DownloadError(f"{name}: the model has no list of files")
    out: list[ModelFile] = []
    for item in files:
        if not isinstance(item, dict):
            raise DownloadError(f"{name}: a file has no URL and no path")
        url, path, sha256 = item.get("url"), item.get("path"), item.get("sha256")
        if isinstance(path, str):
            source = Path(path)
            out.append(ModelFile(model=name, url="", rel=source.name,
                                 sha256=sha256 if isinstance(sha256, str) else None, source=source))
            continue
        if not isinstance(url, str):
            raise DownloadError(f"{name}: a file has no URL and no path")
        out.append(ModelFile(name, url, Path(unquote(urlparse(url).path)).name,
                             sha256 if isinstance(sha256, str) else None))
    return out


def repo_url(repo: str, revision: str, path: str) -> str:
    return f"{HF}/{repo}/resolve/{revision}/{quote(path)}"


async def repo_files(http: aiohttp.ClientSession, name: str, entry: JsonObject, folder: Path,
                     headers: dict[str, str]) -> list[ModelFile]:
    """The files of a model in a Hugging Face repository at its revision.

    The list comes from the API and is saved in the folder of the model. Without the API,
    the saved list is used.
    """
    repo, revision = str(entry["repo"]), str(entry["revision"])
    files = entry.get("files")
    wanted = [p for p in files if isinstance(p, str)] if isinstance(files, list) else []
    manifest = Path(folder) / name / MANIFEST
    try:
        url: str | None = f"{HF}/api/models/{repo}/tree/{revision}?recursive=1"
        tree: list[JsonObject] = []
        while url:                            # the API gives a large list in pages
            async with http.get(url, headers=headers) as response:
                if response.status >= 400:
                    raise DownloadError(f"{repo}@{revision}: the file list gives {response.status}")
                tree += await response.json()
                following = response.links.get("next")
                url = str(following["url"]) if following else None
        listing: dict[str, RepoFile] = {}
        for item in tree:
            if item.get("type") == "file":
                lfs, size = item.get("lfs"), item.get("size")
                oid = lfs.get("oid") if isinstance(lfs, dict) else None
                listing[str(item["path"])] = {"size": size if isinstance(size, int) else None,
                                              "sha256": oid if isinstance(oid, str) else None}
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps({"repo": repo, "revision": revision, "files": listing}, indent=1),
                            encoding="utf-8")
    except (aiohttp.ClientError, asyncio.TimeoutError, DownloadError) as exc:
        try:
            saved = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise DownloadError(f"{repo}@{revision}: no file list: {exc}") from None
        if saved.get("repo") != repo or saved.get("revision") != revision:
            raise DownloadError(f"{repo}@{revision}: no file list: {exc}") from None
        log.warning("%s: the file list could not be read (%s); the saved list is used", name, exc)
        listing = saved["files"]
    paths = wanted or sorted(p for p in listing if not p.startswith(".") and "/." not in p)
    missing = [p for p in paths if p not in listing]
    if missing:
        raise DownloadError(f"{repo}@{revision}: no such files: {', '.join(missing)}")
    return [ModelFile(name, repo_url(repo, revision, p), p, listing[p]["sha256"], listing[p]["size"])
            for p in paths]


async def resolve(http: aiohttp.ClientSession, models: JsonObject, names: Iterable[str], folder: Path,
                  headers: dict[str, str] | None = None) -> list[ModelFile]:
    out: list[ModelFile] = []
    for name in dict.fromkeys(names):
        entry = models[name]
        if not isinstance(entry, dict):
            raise DownloadError(f"{name}: the model entry is no mapping")
        if "repo" in entry:
            out += await repo_files(http, name, entry, folder, headers or {})
        else:
            out += url_files(name, entry)
    return out


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


async def _remote_size(http: aiohttp.ClientSession, url: str, headers: dict[str, str]) -> int | None:
    async with http.head(url, allow_redirects=True, headers=headers) as response:
        if response.status >= 400:
            raise DownloadError(f"{url}: the server answered {response.status}")
        length = response.headers.get("Content-Length")
        return int(length) if length and length.isdigit() else None


def _marker(target: Path) -> Path:
    """The marker of a complete download: it holds the size of the file in bytes."""
    return target.with_name(target.name + ".done")


def _mark(target: Path) -> None:
    _marker(target).write_text(str(target.stat().st_size), encoding="ascii")


def _marked(target: Path) -> bool:
    """True if a complete download made the file and the file did not change size since."""
    try:
        return target.is_file() and int(_marker(target).read_text(encoding="ascii")) == target.stat().st_size
    except (OSError, ValueError):
        return False


def _hash_ok(model_file: ModelFile, path: Path) -> bool:
    return model_file.sha256 is None or _sha256(path) == model_file.sha256.lower()


def _headers_for(url: str, headers: dict[str, str]) -> dict[str, str]:
    """Send the Hugging Face token only to the host of Hugging Face."""
    return headers if urlparse(url).hostname == urlparse(HF).hostname else {}


async def fetch(http: aiohttp.ClientSession, model_file: ModelFile, folder: Path,
                headers: dict[str, str] | None = None) -> Path:
    """Make sure that one file is complete. Download it if necessary.

    A download goes to "<name>.download". The rename to "<name>" and the marker
    "<name>.done" follow only a complete download. If the size is not known, the local
    file is used only with a correct marker.
    """
    target = path_of(folder, model_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    auth = _headers_for(model_file.url, headers or {})
    size = model_file.size
    if size is None:
        try:
            size = await _remote_size(http, model_file.url, auth)
        except (aiohttp.ClientError, asyncio.TimeoutError, DownloadError) as exc:
            if _marked(target) and _hash_ok(model_file, target):
                log.warning("%s: the size could not be checked (%s); the completed download is used",
                            model_file.name, exc)
                return target
            raise DownloadError(f"{model_file.name}: no completed download, and the size check failed: {exc}") from None
    if target.is_file() and (size is None or target.stat().st_size == size):
        if _marked(target) or _hash_ok(model_file, target):
            if not _marked(target):
                _mark(target)
            log.debug("%s is present", model_file.name)
            return target
        log.warning("%s has a wrong SHA-256; download again", model_file.name)
    _marker(target).unlink(missing_ok=True)
    part = target.with_name(target.name + ".download")
    start = part.stat().st_size if part.is_file() else 0
    if size is not None and start > size:
        part.unlink()
        start = 0
    request_headers = dict(auth)
    if start:
        request_headers["Range"] = f"bytes={start}-"
    async with http.get(model_file.url, headers=request_headers, allow_redirects=True) as response:
        if response.status == 200:
            start = 0
        elif response.status != 206:
            raise DownloadError(f"{model_file.name}: the server answered {response.status}")
        total = size or (start + int(response.headers.get("Content-Length", "0")) or None)
        log.info("Download of %s starts%s", model_file.name, f" at {start // CHUNK} MB" if start else "")
        done = start
        next_report = 10
        with part.open("ab" if start else "wb") as handle:
            async for block in response.content.iter_chunked(CHUNK):
                handle.write(block)
                done += len(block)
                if total:
                    percent = done * 100 // total
                    if percent >= next_report:
                        log.info("%s: %d%% (%d of %d MB)", model_file.name, percent, done // CHUNK, total // CHUNK)
                        next_report = (percent // 10 + 1) * 10
    if size is not None and part.stat().st_size != size:
        raise DownloadError(f"{model_file.name}: incomplete download ({part.stat().st_size} of {size} bytes)")
    if not _hash_ok(model_file, part):
        part.unlink()
        raise DownloadError(f"{model_file.name}: wrong SHA-256")
    part.replace(target)
    _mark(target)
    log.info("%s is complete", model_file.name)
    return target


def copy_file(model_file: ModelFile, source: Path, folder: Path) -> Path:
    """Make sure that the file is a copy of ``source``. Copy it if the content differs.

    Without a readable source, a completed copy is used.
    """
    target = path_of(folder, model_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        digest = _sha256(source)
    except OSError as exc:
        if _marked(target) and _hash_ok(model_file, target):
            log.warning("%s: the source could not be read (%s); the completed copy is used", model_file.name, exc)
            return target
        raise DownloadError(f"{model_file.name}: no completed copy, and the source could not be read: {exc}") from None
    if model_file.sha256 is not None and digest != model_file.sha256.lower():
        raise DownloadError(f"{model_file.name}: wrong SHA-256 of {source}")
    if _marked(target) and _sha256(target) == digest:
        log.debug("%s is present", model_file.name)
        return target
    part = target.with_name(target.name + ".download")
    try:
        shutil.copyfile(source, part)
        copied = _sha256(part)
    except OSError as exc:
        part.unlink(missing_ok=True)
        raise DownloadError(f"{model_file.name}: the copy of {source} failed: {exc}") from None
    if copied != digest:
        part.unlink()
        raise DownloadError(f"{model_file.name}: {source} changed during the copy")
    _marker(target).unlink(missing_ok=True)
    part.replace(target)
    _mark(target)
    log.info("%s is copied from %s", model_file.name, source)
    return target


async def fetch_all(models: JsonValue, names: Iterable[str], folder: Path, token: str | None = None,
                    attempts: int = 3) -> dict[ModelFile, Path]:
    """Make sure that all files of the models are complete. Try each download up to ``attempts`` times.

    A file with a source on the machine is copied one time, with no new attempt.
    """
    if not isinstance(models, dict):
        raise DownloadError("the section models is no mapping")
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=120)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    result: dict[ModelFile, Path] = {}
    connector = aiohttp.TCPConnector(ssl=tls.public_context())
    async with aiohttp.ClientSession(timeout=timeout, connector=connector) as http:
        files = await resolve(http, models, names, folder, headers)
        for model_file in files:
            if model_file.source is not None:
                result[model_file] = copy_file(model_file=model_file, source=model_file.source, folder=folder)
                continue
            for attempt in range(1, attempts + 1):
                try:
                    result[model_file] = await fetch(http, model_file, folder, headers)
                    break
                except (aiohttp.ClientError, asyncio.TimeoutError, DownloadError) as exc:
                    log.error("%s: download failed (attempt %d of %d): %s",
                              model_file.name, attempt, attempts, exc)
                    if attempt == attempts:
                        raise DownloadError(f"{model_file.name}: {exc}") from None
                    await asyncio.sleep(5 * attempt)
    return result
