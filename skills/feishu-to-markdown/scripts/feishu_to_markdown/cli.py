from __future__ import annotations

import argparse
import concurrent.futures
import csv
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections import Counter, deque
from pathlib import Path

from .core import attributes, dump_json, extension_from_data, filename_from_disposition, markdown_target, safe_component, unique_path
from .verify import verify_archive


EXPORT_EXTENSIONS = {"doc": "md", "docx": "md", "sheet": "xlsx", "bitable": "base", "base": "base", "slides": "pptx"}
REMOTE_URL = re.compile(r"https?://[^\s)>\]}]+")
FILE_TOKEN = re.compile(r"/(?:file|drive/file)/([A-Za-z0-9_-]+)")
MEDIA_TAG = re.compile(r"<(?P<tag>img|source|whiteboard|video|audio|object|embed)\b(?P<attrs>[^>]*)/?>", re.I)
STRUCTURED_TAG = re.compile(r"<(?P<tag>sheet|bitable|cite)\b(?P<attrs>[^>]*)/?>", re.I)
MARKDOWN_IMAGE = re.compile(r"!\[(?P<label>[^\]]*)\]\(<?(?P<url>https?://[^)>]+)>?\)")
MARKDOWN_LINK = re.compile(r"(?<!!)\[(?P<label>[^\]]+)\]\(<?(?P<url>https?://[^)>]+)>?\)")
DOC_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+/(?:docx|wiki)/([A-Za-z0-9_-]+)[^)]*)\)")
ASSET_LOCK = threading.Lock()


def parse_json_envelope(text: str) -> dict | None:
    decoder = json.JSONDecoder()
    for index, character in enumerate(text):
        if character != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and "ok" in value:
            return value
    return None


class LarkClient:
    def __init__(self, command: str, cwd: Path, retries: int = 4):
        cleaned = command.strip()
        unquoted = cleaned[1:-1] if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] == '"' else cleaned
        self.command = [unquoted] if Path(unquoted).exists() else shlex.split(cleaned, posix=os.name != "nt")
        if not self.command:
            raise ValueError("empty CLI command")
        self.cwd = cwd
        self.retries = retries

    def call(self, args: list[str], timeout: int = 150) -> dict:
        environment = {
            **os.environ,
            "LARKSUITE_CLI_NO_UPDATE_NOTIFIER": "1",
            "LARKSUITE_CLI_NO_SKILLS_NOTIFIER": "1",
        }
        last: dict = {}
        for attempt in range(self.retries):
            try:
                process = subprocess.run(
                    [*self.command, *args], cwd=self.cwd, env=environment, text=True,
                    encoding="utf-8", errors="replace", stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, timeout=timeout,
                )
            except subprocess.TimeoutExpired as exc:
                last = {"kind": "timeout", "message": str(exc), "args": args}
            else:
                payload = None
                for channel in (process.stdout.strip(), process.stderr.strip()):
                    payload = parse_json_envelope(channel)
                    if payload is not None:
                        break
                if process.returncode == 0 and payload and payload.get("ok") is True:
                    return payload.get("data", {})
                last = {
                    "args": args, "returncode": process.returncode, "payload": payload,
                    "stdout": process.stdout[-1200:], "stderr": process.stderr[-1200:],
                }
            rendered = json.dumps(last, ensure_ascii=False)
            retryable = any(value in rendered.lower() for value in ("rate_limit", "99991400", "429", "temporarily", "timeout"))
            if retryable and attempt + 1 < self.retries:
                time.sleep(min(30, 2 ** attempt * 3))
                continue
            raise RuntimeError(rendered)
        raise RuntimeError(json.dumps(last, ensure_ascii=False))


def wiki_children(client: LarkClient, space_id: str, parent: str = "") -> list[dict]:
    args = ["wiki", "+node-list", "--space-id", space_id, "--as", "user", "--page-all", "--page-limit", "0", "--format", "json"]
    if parent:
        args.extend(["--parent-node-token", parent])
    return client.call(args).get("nodes", [])


def inventory_wiki(client: LarkClient, space: dict, domain: str) -> list[dict]:
    space_id = space["space_id"]
    space_name = (space.get("name") or "Untitled Wiki").strip()
    personal = space.get("space_type") == "my_library" or space_id == "my_library"
    queue = deque([("", [], 0)])
    seen: set[str] = set()
    items: list[dict] = []
    while queue:
        parent_token, parents, depth = queue.popleft()
        for node in wiki_children(client, space_id, parent_token):
            node_token = node.get("node_token", "")
            identity = f"wiki:{space_id}:{node_token}"
            if not node_token or identity in seen:
                continue
            seen.add(identity)
            title = (node.get("title") or "Untitled").strip()
            path = [*parents, title]
            item = {
                "source": "wiki", "space_id": space_id, "space_name": space_name,
                "personal_library": personal, "title": title, "type": node.get("obj_type", ""),
                "path": path, "depth": depth + 1,
                "url": f"https://{domain.removeprefix('https://').removeprefix('http://').rstrip('/')}/wiki/{node_token}",
                "node_token": node_token, "obj_token": node.get("obj_token", ""),
                "node_type": node.get("node_type", ""), "origin_node_token": node.get("origin_node_token", ""),
                "parent_token": node.get("parent_node_token", ""), "has_child": bool(node.get("has_child")),
                "updated_at": node.get("obj_edit_time") or node.get("updated_at") or node.get("modified_time", ""),
                "identity": identity,
            }
            items.append(item)
            if item["has_child"]:
                queue.append((node_token, path, depth + 1))
    return items


def inventory_drive(client: LarkClient) -> list[dict]:
    queue = deque([("", [], 0)])
    seen: set[str] = set()
    items: list[dict] = []
    while queue:
        folder, parents, depth = queue.popleft()
        page_token = ""
        while True:
            args = ["drive", "files", "list", "--as", "user", "--page-size", "200", "--format", "json"]
            if folder:
                args.extend(["--folder-token", folder])
            if page_token:
                args.extend(["--page-token", page_token])
            data = client.call(args)
            for entry in data.get("files", []):
                token, kind = entry.get("token", ""), entry.get("type", "")
                identity = f"drive:{kind}:{token}"
                if not token or identity in seen:
                    continue
                seen.add(identity)
                title = (entry.get("name") or "Untitled").strip()
                item = {
                    "source": "drive", "space_id": "", "space_name": "Drive", "personal_library": False,
                    "title": title, "type": kind, "path": [*parents, title], "depth": depth + 1,
                    "url": entry.get("url", ""), "node_token": "", "obj_token": token,
                    "node_type": "", "origin_node_token": "", "parent_token": entry.get("parent_token", folder),
                    "has_child": kind == "folder", "identity": identity,
                    "updated_at": entry.get("modified_time") or entry.get("updated_at", ""),
                }
                items.append(item)
                if kind == "folder":
                    queue.append((token, item["path"], depth + 1))
            if not data.get("has_more"):
                break
            page_token = data.get("next_page_token") or data.get("page_token", "")
            if not page_token:
                raise RuntimeError("Drive pagination returned has_more without a page token")
    return items


def search_supplement(client: LarkClient, known_items: list[dict]) -> tuple[list[dict], list[str]]:
    known_wiki = {item["node_token"] for item in known_items if item.get("node_token")}
    known_objects = {item["obj_token"] for item in known_items if item.get("obj_token")}
    results: list[dict] = []
    page = ""
    try:
        while True:
            args = ["drive", "+search", "--page-size", "20", "--as", "user", "--format", "json"]
            if page:
                args.extend(["--page-token", page])
            data = client.call(args)
            results.extend(data.get("results", []))
            if not data.get("has_more"):
                break
            page = data.get("next_page_token") or data.get("page_token", "")
            if not page:
                raise RuntimeError("search pagination returned has_more without page_token")
    except Exception as exc:
        return [], [f"Search reconciliation failed: {exc}"]
    type_map = {"DOC": "doc", "DOCX": "docx", "SHEET": "sheet", "BITABLE": "bitable", "SLIDES": "slides", "FILE": "file"}
    supplement = []
    warnings = []
    for result in results:
        meta = result.get("result_meta", {})
        token, entity = meta.get("token", ""), result.get("entity_type", "")
        if not token or token in (known_wiki if entity == "WIKI" else known_objects):
            continue
        resolved = {}
        if entity == "WIKI":
            try:
                resolved = client.call(["wiki", "+node-get", "--node-token", token, "--as", "user", "--format", "json"])
            except Exception as exc:
                resolved = {}
                warnings.append(f"Could not resolve search Wiki node {token}: {exc}")
        node_token = (resolved.get("node_token") or token) if entity == "WIKI" else ""
        obj_token = resolved.get("obj_token", "") if entity == "WIKI" else token
        kind = resolved.get("obj_type") or type_map.get(str(meta.get("doc_types", "")).upper(), "")
        title = re.sub(r"<[^>]+>", "", result.get("title_highlighted", "")).strip() or "Untitled"
        owner = meta.get("owner_name") or "Unknown owner"
        supplement.append({
            "source": "search", "space_id": resolved.get("space_id", ""), "space_name": "Shared Standalone",
            "personal_library": False, "title": title, "type": kind, "path": [owner, title], "depth": 2,
            "url": meta.get("url", ""), "node_token": node_token, "obj_token": obj_token,
            "node_type": resolved.get("node_type", ""), "origin_node_token": resolved.get("origin_node_token", ""),
            "parent_token": resolved.get("parent_node_token", ""), "has_child": False,
            "identity": f"search:{entity}:{node_token or obj_token}",
            "updated_at": meta.get("edit_time") or meta.get("modified_time", ""),
            "discovery_note": "Search-visible standalone resource; original hierarchy unavailable",
        })
    return supplement, warnings


def run_inventory(client: LarkClient, output: Path, domain: str, workers: int, filename: str = "inventory.json") -> dict:
    spaces = list(client.call(["wiki", "+space-list", "--as", "user", "--page-all", "--page-limit", "0", "--format", "json"]).get("spaces", []))
    personal = client.call(["wiki", "spaces", "get", "--space-id", "my_library", "--lang", "zh", "--as", "user", "--format", "json"]).get("space", {})
    if personal and personal.get("space_id") not in {space.get("space_id") for space in spaces}:
        spaces.append(personal)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(workers, 5))) as pool:
        wiki_groups = list(pool.map(lambda space: inventory_wiki(client, space, domain), spaces))
    items = [item for group in wiki_groups for item in group]
    items.extend(inventory_drive(client))
    supplement, search_warnings = search_supplement(client, items)
    identities = {item["identity"] for item in items}
    for item in supplement:
        if item["identity"] not in identities:
            items.append(item)
            identities.add(item["identity"])
    inventory = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "domain": domain,
        "scope": "all accessible Wiki spaces, personal library, Drive tree, and search-visible standalone resources",
        "spaces": spaces, "items": items,
        "summary": {"spaces": len(spaces), "items": len(items), "types": dict(Counter(i["type"] for i in items)), "search_supplements": len(supplement)},
        "coverage_warnings": search_warnings,
    }
    output.mkdir(parents=True, exist_ok=True)
    dump_json(output / filename, inventory)
    return inventory


def local_path(item: dict) -> Path:
    if item["source"] == "wiki":
        prefix = ["Personal Library"] if item.get("personal_library") else ["Knowledge Bases", safe_component(item["space_name"], 70)]
    elif item["source"] == "search":
        prefix = ["Shared Standalone"]
    else:
        prefix = ["Drive"]
    parts = [safe_component(value, 80) for value in item["path"]]
    title = parts[-1]
    kind = item["type"]
    extension = EXPORT_EXTENSIONS.get(kind, "")
    if kind == "file" or kind == "folder":
        filename = title
    elif extension and not title.lower().endswith("." + extension):
        filename = f"{title}.{extension}"
    else:
        filename = title
    return Path(*prefix, *parts[:-1], filename)


def frontmatter(item: dict) -> str:
    fields = {
        "title": item.get("title", ""), "source_url": item.get("url", ""),
        "source_type": item.get("type", ""), "node_token": item.get("node_token", ""),
        "obj_token": item.get("obj_token", ""), "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    return "---\n" + "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in fields.items()) + "\n---\n\n"


def inspect_url(url: str) -> tuple[str, str]:
    for method, extra in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        try:
            request = urllib.request.Request(url, method=method, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity", **extra})
            with urllib.request.urlopen(request, timeout=45) as response:
                filename = filename_from_disposition(response.headers.get("Content-Disposition", ""))
                content_type = response.headers.get("Content-Type", "")
                if filename or method == "GET":
                    return filename, content_type
        except Exception:
            pass
    return "", ""


def resolve_saved(path_value: str, cwd: Path) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else cwd / path


def download_cli_media(client: LarkClient, token: str, kind: str, stage: Path) -> Path:
    relative = stage.relative_to(client.cwd).as_posix()
    args = ["docs", "+media-download", "--token", token, "--output", relative, "--as", "user", "--format", "json"]
    if kind == "whiteboard":
        args.extend(["--type", "whiteboard"])
    try:
        data = client.call(args, timeout=90)
    except Exception:
        if kind == "whiteboard":
            raise
        data = client.call(["docs", "+media-preview", "--token", token, "--output", relative, "--as", "user", "--format", "json"], timeout=90)
    saved = resolve_saved(data.get("saved_path", str(stage)), client.cwd)
    if not saved.is_file() or saved.stat().st_size == 0:
        raise RuntimeError(f"media download missing or empty: {saved}")
    return saved


def save_remote(url: str, destination_base: Path, preferred_name: str = "") -> Path:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"})
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read()
        content_type = response.headers.get("Content-Type", "")
        header_name = filename_from_disposition(response.headers.get("Content-Disposition", ""))
    if not data:
        raise RuntimeError("empty remote media response")
    detected = extension_from_data(data, content_type)
    name = safe_component(header_name or preferred_name or destination_base.name, 110)
    if not Path(name).suffix:
        name += detected
    with ASSET_LOCK:
        destination = unique_path(destination_base.parent / name, hashlib.sha256(data).hexdigest())
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    return destination


def document_sources(markdown: str, xml: str) -> list[dict]:
    sources: dict[str, dict] = {}
    combined = markdown + "\n" + xml
    for match in list(MEDIA_TAG.finditer(combined)) + list(STRUCTURED_TAG.finditer(combined)):
        attrs = attributes(match.group("attrs"))
        token = attrs.get("token", "")
        if token:
            kind = match.group("tag").lower()
            source = sources.setdefault(token, {"token": token, "kind": kind, "tags": []})
            for key, value in attrs.items():
                if value and not source.get(key):
                    source[key] = value
            if kind in {"img", "whiteboard"}:
                source["kind"] = kind
            source["tags"].append(match.group(0))
    for url in dict.fromkeys(REMOTE_URL.findall(markdown)):
        match = FILE_TOKEN.search(url)
        if match:
            token = match.group(1)
            source = sources.setdefault(token, {"token": token, "kind": "source", "tags": []})
            source.setdefault("url", url)
    return list(sources.values())


def export_document(client: LarkClient, item: dict, destination: Path, work: Path) -> dict:
    document = item.get("node_token") or item.get("obj_token") or item.get("url")
    simple = client.call(["docs", "+fetch", "--doc", document, "--doc-format", "markdown", "--detail", "simple", "--as", "user", "--format", "json"], timeout=180)
    content = simple["document"]["content"]
    full = client.call(["docs", "+fetch", "--doc", document, "--doc-format", "xml", "--detail", "full", "--as", "user", "--format", "json"], timeout=180)
    xml = full["document"]["content"]
    simple_revision = simple["document"].get("revision_id")
    full_revision = full["document"].get("revision_id")
    if simple_revision is None or full_revision is None:
        raise RuntimeError("document fetch did not return revision_id; cannot prove a stable snapshot")
    if simple_revision != full_revision:
        raise RuntimeError(f"document changed during export: Markdown revision {simple_revision}, XML revision {full_revision}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    assets = destination.parent / "assets"
    doc_work = work / hashlib.sha1(item["identity"].encode()).hexdigest()[:12]
    replacements: dict[str, str] = {}
    downloaded = []
    for source in document_sources(content, xml):
        token, kind = source["token"], source.get("kind", "source")
        source_url = source.get("href") or source.get("url", "")
        header_name, _ = inspect_url(source_url) if source_url else ("", "")
        label = source.get("name") or header_name or ("image" if kind in {"img", "whiteboard"} else "attachment")
        file_type = (source.get("file-type") or source.get("type") or "").lower()
        structured_type = {
            "sheet": "sheet", "sheets": "sheet", "bitable": "bitable", "base": "bitable",
        }.get(kind) or {
            "sheet": "sheet", "sheets": "sheet", "bitable": "bitable", "base": "bitable",
        }.get(file_type)
        if structured_type:
            extension = EXPORT_EXTENSIONS[structured_type]
            name = safe_component(source.get("name") or f"embedded-{structured_type}", 110)
            if not name.lower().endswith("." + extension):
                name += "." + extension
            with ASSET_LOCK:
                target = unique_path(assets / name, token)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()
            embedded = {
                "identity": f"embedded:{structured_type}:{token}", "source": "drive",
                "type": structured_type, "obj_token": token, "node_token": "",
            }
            try:
                export_binary(client, embedded, target, work)
            except Exception:
                target.unlink(missing_ok=True)
                if structured_type != "bitable":
                    raise
                with ASSET_LOCK:
                    target = unique_path(target.with_suffix(".xlsx"), token)
                    target.touch()
                try:
                    export_binary(client, embedded, target, work, extension_override="xlsx")
                except Exception:
                    target.unlink(missing_ok=True)
                    raise
            relative = f"assets/{target.name}"
            rendered = f"[{source.get('name') or structured_type}]({markdown_target(relative)})"
            for tag in source.get("tags", []):
                replacements[tag] = rendered
            downloaded.append({"token": token, "kind": f"embedded_{structured_type}", "filename": target.name, "local_path": relative, "size_bytes": target.stat().st_size})
            continue
        if kind == "cite":
            continue
        staged = download_cli_media(client, token, kind, doc_work / f"media__{token[:12]}")
        name = safe_component(header_name or source.get("name") or label, 110)
        if not Path(name).suffix:
            name += staged.suffix or ".bin"
        with ASSET_LOCK:
            target = unique_path(assets / name, token)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(staged, target)
        relative = f"assets/{target.name}"
        rendered = f"![{label}]({markdown_target(relative)})" if kind in {"img", "whiteboard"} else f"[📎 {label}]({markdown_target(relative)})"
        for tag in source.get("tags", []):
            replacements[tag] = rendered
        if source_url:
            replacements[source_url] = markdown_target(relative)
        downloaded.append({"token": token, "kind": kind, "filename": target.name, "local_path": relative, "size_bytes": target.stat().st_size})
    for old, new in sorted(replacements.items(), key=lambda pair: len(pair[0]), reverse=True):
        content = content.replace(old, new)

    # Localize every remaining remote Markdown image, including signed authcode URLs.
    for match in list(MARKDOWN_IMAGE.finditer(content)):
        label, url = match.group("label"), match.group("url")
        digest = hashlib.sha256(url.encode()).hexdigest()[:12]
        try:
            target = save_remote(url, assets / f"image__{digest}", preferred_name=label or f"image__{digest}")
        except Exception as exc:
            raise RuntimeError(f"could not localize remote image {url}: {exc}") from exc
        relative = f"assets/{target.name}"
        content = content.replace(match.group(0), f"![{label}]({markdown_target(relative)})")
        downloaded.append({"token": "", "kind": "remote_image", "filename": target.name, "local_path": relative, "size_bytes": target.stat().st_size})

    # Fetch remote media in HTML blocks that did not expose a CLI media token.
    for match in list(MEDIA_TAG.finditer(content)):
        attrs = attributes(match.group("attrs"))
        url = attrs.get("src") or attrs.get("href") or attrs.get("data") or attrs.get("poster") or ""
        if not url.startswith(("http://", "https://")):
            continue
        kind = match.group("tag").lower()
        label = attrs.get("alt") or attrs.get("name") or kind
        digest = hashlib.sha256(url.encode()).hexdigest()[:12]
        target = save_remote(url, assets / f"{safe_component(label, 50)}__{digest}", preferred_name=label)
        relative = f"assets/{target.name}"
        rendered = f"![{label}]({markdown_target(relative)})" if kind == "img" else f"[{label}]({markdown_target(relative)})"
        content = content.replace(match.group(0), rendered)
        downloaded.append({"token": "", "kind": f"remote_{kind}", "filename": target.name, "local_path": relative, "size_bytes": target.stat().st_size})

    # Signed Feishu attachment links expire even when they are not images.
    for match in list(MARKDOWN_LINK.finditer(content)):
        label, url = match.group("label"), match.group("url")
        if not re.search(r"internal-api-drive-stream|/download/authcode/", url, re.I):
            continue
        digest = hashlib.sha256(url.encode()).hexdigest()[:12]
        target = save_remote(url, assets / f"{safe_component(label, 50)}__{digest}", preferred_name=label)
        relative = f"assets/{target.name}"
        content = content.replace(match.group(0), f"[{label}]({markdown_target(relative)})")
        downloaded.append({"token": "", "kind": "remote_attachment", "filename": target.name, "local_path": relative, "size_bytes": target.stat().st_size})
    destination.write_text(frontmatter(item) + content.lstrip("\ufeff"), encoding="utf-8")
    return {"assets": downloaded, "revision_id": simple_revision}


def export_binary(client: LarkClient, item: dict, destination: Path, work: Path, extension_override: str = "") -> dict:
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = work / item["identity"].replace(":", "_")[:100] / destination.name
    staging.parent.mkdir(parents=True, exist_ok=True)
    if item["type"] == "file":
        data = client.call(["drive", "+download", "--file-token", item["obj_token"], "--output", staging.relative_to(client.cwd).as_posix(), "--as", "user", "--format", "json"], timeout=180)
        saved = resolve_saved(data.get("saved_path", str(staging)), client.cwd)
    else:
        extension = extension_override or EXPORT_EXTENSIONS[item["type"]]
        args = ["drive", "+export"]
        if item["source"] == "wiki":
            args.extend(["--token", item["node_token"], "--doc-type", "wiki"])
        else:
            args.extend(["--token", item["obj_token"], "--doc-type", item["type"]])
        args.extend(["--file-extension", extension, "--file-name", staging.name, "--output-dir", staging.parent.relative_to(client.cwd).as_posix(), "--as", "user", "--format", "json"])
        data = client.call(args, timeout=180)
        if data.get("saved_path"):
            saved = resolve_saved(data["saved_path"], client.cwd)
        else:
            ticket = data.get("ticket")
            source_token = data.get("wiki_node", {}).get("obj_token") or item["obj_token"]
            ready = None
            for _ in range(24):
                time.sleep(5)
                state = client.call(["drive", "+task_result", "--scenario", "export", "--ticket", ticket, "--file-token", source_token, "--as", "user", "--format", "json"], timeout=60)
                if state.get("failed"):
                    raise RuntimeError(f"export task failed: {json.dumps(state, ensure_ascii=False)}")
                if state.get("ready") and state.get("file_token"):
                    ready = state
                    break
            if not ready:
                raise RuntimeError(f"export task did not finish: {ticket}")
            downloaded = client.call(["drive", "+export-download", "--file-token", ready["file_token"], "--file-name", staging.name, "--output-dir", staging.parent.relative_to(client.cwd).as_posix(), "--overwrite", "--as", "user", "--format", "json"], timeout=180)
            saved = resolve_saved(downloaded.get("saved_path", str(staging)), client.cwd)
    if not saved.is_file() or saved.stat().st_size == 0:
        raise RuntimeError(f"exported file missing or empty: {saved}")
    shutil.copy2(saved, destination)
    return {"assets": []}


def rewrite_document_links(output: Path, manifest: list[dict]) -> int:
    token_paths: dict[str, Path] = {}
    for row in manifest:
        if row.get("status") not in {"exported", "exported_fallback", "skipped_existing", "historical_preserved"}:
            continue
        local = output / row["local_path"]
        for token in (row.get("node_token", ""), row.get("obj_token", "")):
            if token:
                token_paths[token] = local
    changed = 0
    for markdown in output.rglob("*.md"):
        content = markdown.read_text("utf-8", errors="replace")
        original = content
        def replace(match: re.Match) -> str:
            target = token_paths.get(match.group(3))
            if not target:
                return match.group(0)
            relative = os.path.relpath(target, markdown.parent)
            return f"[{match.group(1)}]({markdown_target(relative)})"
        content = DOC_LINK.sub(replace, content)
        content = re.sub(r"\[([^\]]+)\]\(https?://[^)\s]+/minutes/[^)]*\)", r"\1", content)
        if content != original:
            markdown.write_text(content, encoding="utf-8")
            changed += 1
    return changed


def run_live_revision_check(client: LarkClient, output: Path, rows: list[dict], workers: int) -> dict:
    documents = [
        row for row in rows
        if row.get("type") in {"doc", "docx"} and row.get("status") in {"exported", "exported_fallback", "skipped_existing"}
    ]

    def check(row: dict) -> dict:
        selector = row.get("node_token") or row.get("obj_token") or row.get("source_url")
        expected = row.get("revision_id")
        if expected is None:
            return {"identity": row.get("identity", ""), "status": "revision_unavailable", "expected": None, "actual": None}
        try:
            data = client.call([
                "docs", "+fetch", "--doc", selector, "--doc-format", "xml", "--detail", "simple",
                "--scope", "outline", "--max-depth", "1", "--as", "user", "--format", "json",
            ], timeout=120)
            actual = data["document"].get("revision_id")
            return {
                "identity": row.get("identity", ""), "status": "unchanged" if actual == expected else "changed_after_export",
                "expected": expected, "actual": actual,
            }
        except Exception as exc:
            return {"identity": row.get("identity", ""), "status": "live_check_failed", "expected": expected, "actual": None, "error": str(exc)[:2000]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(workers, 2))) as pool:
        checks = list(pool.map(check, documents))
    report = {
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "documents_checked": len(checks),
        "unchanged": sum(item["status"] == "unchanged" for item in checks), "documents": checks,
    }
    dump_json(output / "live-check.json", report)
    return report


def resolution_for_error(text: str) -> str:
    lowered = text.lower()
    if "bitable_no_table_permission" in lowered:
        return "Ask the source owner to grant table-data view/copy/export permission or provide a BASE/XLSX export."
    if "1069902" in lowered or "no permission" in lowered or "forbidden" in lowered:
        return "Ask the source owner or tenant administrator to allow content download/export for the current user."
    if "missing_scope" in lowered or "99991679" in lowered:
        return "Authorize the exact missing scope reported by the CLI with user identity, then resume."
    if "rate_limit" in lowered or "99991400" in lowered:
        return "Wait, reduce --workers, and resume the failed item."
    return "Review the CLI error, correct access or format support, and resume; do not treat this item as exported."


def write_manifest(output: Path, rows: list[dict]) -> None:
    dump_json(output / "manifest.json", rows)
    fields = ["status", "source", "space_name", "remote_path", "local_path", "type", "source_url", "node_token", "obj_token", "size_bytes", "error", "resolution"]
    with (output / "manifest.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: row.get(key, "") for key in fields} for row in rows)
    dump_json(output / "exceptions.json", [row for row in rows if row["status"] not in {"exported", "exported_fallback", "skipped_existing", "historical_preserved", "container"}])


def run_export(client: LarkClient, output: Path, inventory: dict, workers: int, resume: bool = False) -> list[dict]:
    output.mkdir(parents=True, exist_ok=True)
    work = output / ".work"
    work.mkdir(exist_ok=True)
    prior_path = output / "manifest.json"
    prior = {row.get("identity"): row for row in json.loads(prior_path.read_text("utf-8"))} if resume and prior_path.exists() else {}
    used: set[str] = set()
    destinations: dict[str, Path] = {}
    for item in inventory["items"]:
        previous = prior.get(item["identity"], {})
        if previous.get("local_path"):
            relative = Path(previous["local_path"])
        else:
            relative = local_path(item)
            candidate = output / relative
            if candidate.exists() or str(relative).casefold() in used:
                suffix = item.get("node_token") or item.get("obj_token", "")
                relative = Path(unique_path(candidate, suffix)).relative_to(output)
        used.add(str(relative).casefold())
        destinations[item["identity"]] = relative

    def export_one(item: dict) -> dict:
        relative = destinations[item["identity"]]
        destination = output / relative
        existing = prior.get(item["identity"], {})
        if existing.get("status") in {"exported", "exported_fallback", "container"}:
            existing_destination = output / existing.get("local_path", relative.as_posix())
            if existing.get("status") == "container" and existing_destination.is_dir():
                return existing
            if existing_destination.is_file() and existing_destination.stat().st_size:
                return {**existing, "status": "skipped_existing"}
        base = {
            "identity": item["identity"], "source": item["source"], "space_name": item["space_name"],
            "remote_path": "/".join(item["path"]), "local_path": relative.as_posix(), "type": item["type"],
            "source_url": item.get("url", ""), "node_token": item.get("node_token", ""), "obj_token": item.get("obj_token", ""),
            "source_updated_at": item.get("updated_at", ""),
        }
        if item["type"] == "folder":
            destination.mkdir(parents=True, exist_ok=True)
            return {**base, "status": "container", "size_bytes": 0, "assets": [], "error": ""}
        if item["type"] not in {*EXPORT_EXTENSIONS, "file"}:
            return {
                **base, "local_path": "", "status": "unsupported", "size_bytes": 0, "assets": [],
                "error": f"Unsupported discovered Feishu object type: {item['type'] or '(empty)'}",
                "resolution": "Export this object with its type-specific Feishu capability, add it to the archive, and update the manifest.",
            }
        try:
            detail = export_document(client, item, destination, work) if item["type"] in {"doc", "docx"} else export_binary(client, item, destination, work)
            row = {
                **base, "status": "exported", "size_bytes": destination.stat().st_size,
                "assets": detail["assets"], "revision_id": detail.get("revision_id"), "error": "", "resolution": "",
            }
        except Exception as exc:
            text = str(exc)
            if item["type"] in {"bitable", "base"} and "bitable_no_table_permission" not in text:
                fallback = destination.with_suffix(".xlsx")
                try:
                    detail = export_binary(client, item, fallback, work, extension_override="xlsx")
                    row = {
                        **base, "local_path": fallback.relative_to(output).as_posix(),
                        "status": "exported_fallback", "size_bytes": fallback.stat().st_size,
                        "assets": detail["assets"],
                        "error": f"BASE export failed; XLSX fallback succeeded. Original error: {text[:1000]}",
                        "resolution": "No action required unless native BASE fidelity is needed.",
                    }
                    print(json.dumps({"status": row["status"], "path": row["remote_path"]}, ensure_ascii=False), flush=True)
                    return row
                except Exception as fallback_exc:
                    text += f" | XLSX fallback failed: {fallback_exc}"
            blocked = any(value in text for value in ("1069902", "no permission", "bitable_no_table_permission", "forbidden"))
            row = {
                **base, "status": "permission_blocked" if blocked else "failed", "size_bytes": 0,
                "assets": [], "error": text[:4000], "resolution": resolution_for_error(text),
            }
        print(json.dumps({"status": row["status"], "path": row["remote_path"]}, ensure_ascii=False), flush=True)
        return row

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        rows = list(pool.map(export_one, inventory["items"]))
    current_ids = {item["identity"] for item in inventory["items"]}
    rows.extend(
        {**row, "status": "container" if row.get("status") == "container" else "historical_preserved"}
        for identity, row in prior.items()
        if identity and identity not in current_ids and row.get("local_path") and (output / row["local_path"]).exists()
    )
    rewrite_document_links(output, rows)
    write_manifest(output, rows)
    shutil.rmtree(work, ignore_errors=True)
    return rows


def default_cli() -> str:
    for candidate in ("lark-cli", "lark-cli.exe", "lark"):
        if shutil.which(candidate):
            return candidate
    return "npx --yes @larksuite/cli@latest"


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Export Feishu into an offline, agent-friendly Markdown archive")
    result.add_argument("command", choices=("inventory", "export", "verify", "all"))
    result.add_argument("--output", required=True, type=Path)
    result.add_argument("--cli", default=default_cli(), help="Official CLI command or executable path")
    result.add_argument("--domain", default=os.environ.get("FEISHU_DOMAIN", ""), help="Tenant host used to form Wiki provenance URLs (or FEISHU_DOMAIN)")
    result.add_argument("--workers", type=int, default=2)
    result.add_argument("--resume", action="store_true", help="Resume an archive created by this tool; preserve completed files")
    result.add_argument(
        "--accept-exception", action="append", default=[], metavar="IDENTITY=REASON",
        help="Explicitly accept a named permission/export exception after review (repeatable)",
    )
    return result


def enforce_output_policy(output: Path, command: str, resume: bool) -> None:
    if command == "verify":
        return
    if resume and not output.exists():
        raise RuntimeError(f"--resume requires an existing archive created by this tool: {output}")
    if not output.exists():
        return
    entries = list(output.iterdir())
    if resume and command in {"inventory", "export", "all"}:
        required = [output / "inventory.json", output / "manifest.json", output / "SHA256SUMS.txt"]
        missing = [path.name for path in required if not path.is_file()]
        if missing:
            raise RuntimeError(f"--resume requires an archive created and checksummed by this tool; missing: {', '.join(missing)}")
        return
    if command in {"inventory", "all"} and entries and not resume:
        raise RuntimeError(f"output directory is not empty: {output}; choose a new directory or pass --resume")
    if command == "export" and not resume:
        unexpected = [entry for entry in entries if entry.name != "inventory.json"]
        if unexpected:
            raise RuntimeError(f"output already contains export data: {output}; pass --resume to preserve completed files")


def write_accepted_exceptions(output: Path, values: list[str]) -> None:
    path = output / "accepted-exceptions.json"
    accepted = json.loads(path.read_text("utf-8")) if path.exists() else []
    by_identity = {entry.get("identity"): entry for entry in accepted}
    for value in values:
        if "=" not in value:
            raise ValueError(f"--accept-exception must be IDENTITY=REASON: {value}")
        identity, reason = value.split("=", 1)
        if not identity.strip() or not reason.strip():
            raise ValueError(f"--accept-exception must include identity and reason: {value}")
        by_identity[identity.strip()] = {"identity": identity.strip(), "reason": reason.strip(), "accepted_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    if values:
        dump_json(path, list(by_identity.values()))


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    output = args.output.resolve()
    if args.command == "inventory" and args.resume:
        print("--resume is not valid with inventory; use all --resume for an existing archive", file=sys.stderr)
        return 2
    if args.command in {"inventory", "all"} and not args.domain:
        print("--domain is required for inventory/all (for example tenant.feishu.cn)", file=sys.stderr)
        return 2
    try:
        enforce_output_policy(output, args.command, args.resume)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.resume and args.command in {"export", "all"} and (output / "SHA256SUMS.txt").exists():
        preflight = verify_archive(output, write=False)
        if preflight.get("checksum_mismatches") or preflight.get("checksum_missing_files"):
            print("existing archive failed checksum verification; refusing to resume", file=sys.stderr)
            return 2
    if args.command == "verify":
        try:
            write_accepted_exceptions(output, args.accept_exception)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        report = verify_archive(output)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["offline_ready"] or report.get("complete_with_accepted_exceptions") else 2
    output.mkdir(parents=True, exist_ok=True)
    try:
        write_accepted_exceptions(output, args.accept_exception)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    client = LarkClient(args.cli, output)
    if args.command in {"inventory", "all"}:
        inventory = run_inventory(client, output, args.domain, args.workers)
        print(json.dumps(inventory["summary"], ensure_ascii=False))
    else:
        inventory_path = output / "inventory.json"
        if not inventory_path.exists():
            print("inventory.json is missing; run inventory first", file=sys.stderr)
            return 2
        inventory = json.loads(inventory_path.read_text("utf-8"))
    if args.command in {"export", "all"}:
        rows = run_export(client, output, inventory, args.workers, resume=args.resume)
        final_domain = args.domain or inventory.get("domain", "")
        if not final_domain:
            print("tenant domain is missing; cannot perform final live inventory", file=sys.stderr)
            return 2
        run_inventory(client, output, final_domain, args.workers, filename="final-inventory.json")
        run_live_revision_check(client, output, rows, args.workers)
        report = verify_archive(output, refresh_checksums=True)
        summary = {
            "discovered_items": report["discovered_items"],
            "manifest_entries": report["manifest_entries"],
            "statuses": dict(Counter(row["status"] for row in rows)),
            "markdown_files": report["markdown_files"],
            "original_format_files": report["original_format_files"],
            "image_assets": report["image_assets"],
            "attachment_assets": report["attachment_assets"],
            "asset_bytes": report["asset_bytes"],
            "inventory_reconciled": report["inventory_reconciled"],
            "offline_ready": report["offline_ready"],
            "complete_with_accepted_exceptions": report["complete_with_accepted_exceptions"],
            "exceptions": len(report["permission_or_export_exceptions"]),
            "verification_report": str(output / "verification-report.json"),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0 if report["offline_ready"] or report.get("complete_with_accepted_exceptions") else 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
