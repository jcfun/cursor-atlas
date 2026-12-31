"""Upstream release check. The configured Git repository is the only update source."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import quote, urlparse

from . import __version__
from .project_info import repository_url, update_api_url


@dataclass
class UpdateAsset:
    name: str
    url: str
    size: int = 0
    digest: str = ""
    api_url: str = ""


@dataclass
class UpdateResult:
    status: str
    current_version: str
    latest_version: str = ""
    release_url: str = ""
    notes: str = ""
    published_at: str = ""
    source_url: str = ""
    message: str = ""
    assets: tuple[UpdateAsset, ...] = ()


def parse_version(text: str) -> tuple[int, ...]:
    value = str(text).strip().lstrip("vV")
    match = re.match(r"(\d+(?:\.\d+)*)", value)
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    length = max(len(a), len(b))
    return bool(a) and a + (0,) * (length - len(a)) > b + (0,) * (length - len(b))


def summarize_release_notes(notes: str, *, max_items: int = 5, max_chars: int = 96) -> list[str]:
    """Turn a Markdown release body into a few short, plain-language bullets."""

    result: list[str] = []
    link = re.compile(r"!?\[([^\]]+)\]\([^)]+\)")
    for raw in str(notes or "").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "```", "~~~", "---", "***", "!", "<", "|")):
            continue
        if re.fullmatch(r"\[[^\]]+\]\([^)]+\)[.。]?", line):
            continue
        line = re.sub(r"^[-*+]\s+(?:\[[ xX]\]\s*)?", "", line)
        line = re.sub(r"^\d+[.)]\s+", "", line)
        if re.fullmatch(r"!?\[[^\]]+\]\([^)]+\)[.。]?", line):
            continue
        line = link.sub(r"\1", line)
        line = line.replace("**", "").replace("__", "").replace("`", "")
        line = re.sub(r"\s+", " ", line).strip()
        if not line or line.startswith(("http://", "https://")):
            continue
        if len(line) > max_chars:
            line = line[: max(1, max_chars - 1)].rstrip() + "…"
        if line not in result:
            result.append(line)
        if len(result) >= max_items:
            break
    return result


def repository_parts(url: str) -> tuple[str, str, str]:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").casefold()
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        return host, "", ""
    owner, repo = parts[0], re.sub(r"\.git$", "", parts[1])
    return host, owner, repo


def api_endpoint(url: str | None = None, api: str | None = None) -> str:
    explicit = update_api_url() if api is None else api.strip()
    if explicit and "【" not in explicit and "待补充" not in explicit:
        return explicit
    repo = repository_url() if url is None else url.strip()
    if not repo or "【" in repo or "待补充" in repo:
        return ""
    host, owner, name = repository_parts(repo)
    if not owner or not name:
        return ""
    if host in ("github.com", "www.github.com"):
        return f"https://api.github.com/repos/{owner}/{name}/releases/latest"
    if host in ("gitee.com", "www.gitee.com"):
        return f"https://gitee.com/api/v5/repos/{owner}/{name}/releases/latest"
    if host in ("gitlab.com", "www.gitlab.com"):
        return f"https://gitlab.com/api/v4/projects/{quote(owner + '/' + name, safe='')}/releases?per_page=1"
    return ""


def _fetch_json(endpoint: str, timeout: float) -> Any:
    request = urllib.request.Request(endpoint, headers={"Accept": "application/json", "User-Agent": f"CursorAtlas/{__version__}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read(1_000_000).decode("utf-8"))


def _tags_fallback(endpoint: str) -> str:
    match = re.fullmatch(r"(https://api\.github\.com/repos/[^/]+/[^/]+)/releases/latest", endpoint)
    return f"{match.group(1)}/tags" if match else ""


def check_for_update(
    current_version: str = __version__,
    repo_url: str | None = None,
    api_url: str | None = None,
    timeout: float = 8.0,
    fetcher: Callable[[str, float], Any] | None = None,
) -> UpdateResult:
    endpoint = api_endpoint(repo_url, api_url)
    if not endpoint:
        return UpdateResult("unconfigured", current_version, message="开源仓库 URL 待补充：请在 project_info.py 配置 REPOSITORY_URL 或 UPDATE_API_URL。")
    active_endpoint = endpoint
    fetch = fetcher or _fetch_json
    try:
        payload = fetch(endpoint, timeout)
    except urllib.error.HTTPError as exc:
        fallback = _tags_fallback(endpoint) if exc.code == 404 else ""
        if not fallback:
            return UpdateResult("error", current_version, source_url=endpoint, message=f"上游仓库返回 HTTP {exc.code}；若仓库尚无 Release，请以仓库提交记录为准。")
        active_endpoint = fallback
        try:
            payload = fetch(fallback, timeout)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as nested:
            return UpdateResult("error", current_version, source_url=fallback, message=f"上游仓库尚无 Release，且无法读取标签：{nested}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        return UpdateResult("error", current_version, source_url=endpoint, message=f"无法连接上游仓库：{exc}")
    if isinstance(payload, list) and not payload:
        repo = repository_url() if repo_url is None else repo_url.strip()
        return UpdateResult(
            "up_to_date", current_version, current_version, repo, "",
            source_url=active_endpoint,
            message=f"上游仓库尚未发布 Release 或版本标签，当前 v{current_version} 为最新开发版本。",
        )
    release = payload[0] if isinstance(payload, list) else payload
    if not isinstance(release, dict):
        return UpdateResult("error", current_version, source_url=active_endpoint, message="上游仓库返回了无法识别的版本信息。")
    raw = str(release.get("tag_name") or release.get("version") or release.get("name") or "")
    latest = raw.lstrip("vV")
    if not parse_version(latest):
        return UpdateResult("error", current_version, source_url=active_endpoint, message="上游仓库没有可解析的语义版本号。")
    repo = repository_url() if repo_url is None else repo_url.strip()
    release_url = str(release.get("html_url") or release.get("url") or repo)
    result = UpdateResult(
        "update_available" if is_newer(latest, current_version) else "up_to_date",
        current_version, latest, release_url,
        str(release.get("body") or release.get("description") or ""),
        str(release.get("published_at") or release.get("created_at") or ""),
        active_endpoint if not release.get("html_url") else endpoint,
    )
    assets: list[UpdateAsset] = []
    if isinstance(release.get("assets"), list):
        for item in release["assets"]:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            url = str(item.get("browser_download_url") or "")
            if not name or not url:
                continue
            assets.append(UpdateAsset(name, url, int(item.get("size") or 0), str(item.get("digest") or ""), str(item.get("url") or "")))
    result.assets = tuple(assets)
    result.message = f"发现新版本 v{latest}，可前往上游仓库获取。" if result.status == "update_available" else f"当前已是最新版本 v{current_version}。"
    return result
