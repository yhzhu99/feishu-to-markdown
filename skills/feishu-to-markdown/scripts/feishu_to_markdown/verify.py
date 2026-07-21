from __future__ import annotations

import argparse
import hashlib
import json
import re
import urllib.parse
import zipfile
from collections import Counter
from pathlib import Path

from .core import IMAGE_EXTENSIONS, attributes, dump_json


LINK = re.compile(r"!?\[[^\]]*\]\(<?([^)>]+)>?\)")
REMOTE_MEDIA = re.compile(
    r"!\[[^\]]*\]\(\s*<?https?://|<(?:img|video|audio|source|object|embed)\b[^>]*(?:src|poster|data)\s*=\s*['\"]https?://|url\(\s*['\"]?https?://",
    re.I | re.S,
)
HTML_MEDIA = re.compile(r"<(?:img|video|audio|source|object|embed)\b(?P<attrs>[^>]*)>", re.I | re.S)
HTML_LINK = re.compile(r"<a\b(?P<attrs>[^>]*)>", re.I | re.S)


def valid_signature(path: Path) -> bool:
    data = path.read_bytes()[:32]
    extension = path.suffix.lower()
    if extension == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if extension in {".jpg", ".jpeg"}:
        return data.startswith(b"\xff\xd8\xff")
    if extension == ".gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    if extension == ".webp":
        return data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    if extension == ".bmp":
        return data.startswith(b"BM")
    if extension in {".tif", ".tiff"}:
        return data.startswith((b"II*\x00", b"MM\x00*"))
    if extension == ".svg":
        return b"<svg" in data.lower() or data.lstrip().startswith(b"<?xml")
    if extension == ".pdf":
        return data.startswith(b"%PDF-")
    if extension == ".mp4":
        return len(data) >= 12 and data[4:8] == b"ftyp"
    if extension == ".mp3":
        return data.startswith(b"ID3") or data.startswith((b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"))
    if extension == ".wav":
        return data.startswith(b"RIFF") and data[8:12] == b"WAVE"
    if extension in {".zip", ".docx", ".pptx", ".xlsx", ".base"}:
        try:
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                if not names or archive.testzip() is not None:
                    return False
                if extension == ".docx":
                    return "[Content_Types].xml" in names and "word/document.xml" in names
                if extension == ".xlsx":
                    return "[Content_Types].xml" in names and "xl/workbook.xml" in names
                if extension == ".pptx":
                    return "[Content_Types].xml" in names and "ppt/presentation.xml" in names
                return True
        except zipfile.BadZipFile:
            return False
    return bool(data)


def checksum_state(root: Path, refresh: bool) -> dict:
    checksum_path = root / "SHA256SUMS.txt"
    excluded_names = {"SHA256SUMS.txt", "verification-report.json", "accepted-exceptions.json"}
    current = {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*") if path.is_file() and path.name not in excluded_names
    }
    expected = {}
    if checksum_path.exists() and not refresh:
        for line in checksum_path.read_text("utf-8", errors="replace").splitlines():
            if "  " in line:
                digest, relative = line.split("  ", 1)
                expected[relative] = digest
    mismatches = [
        {"path": path, "expected": expected.get(path, "(not in baseline)"), "actual": digest}
        for path, digest in current.items() if expected and expected.get(path) != digest
    ]
    missing = sorted(path for path in expected if path not in current)
    if refresh or not checksum_path.exists():
        checksum_path.write_text("\n".join(f"{digest}  {path}" for path, digest in sorted(current.items())) + "\n", encoding="utf-8")
    return {
        "checksum_baseline_found": bool(expected),
        "checksum_files": len(current),
        "checksum_mismatches": mismatches,
        "checksum_missing_files": missing,
    }


def verify_archive(root: Path, write: bool = True, refresh_checksums: bool = False) -> dict:
    root = root.resolve()
    manifest_path = root / "manifest.json"
    inventory_path = root / "inventory.json"
    manifest_exists = manifest_path.exists()
    inventory_exists = inventory_path.exists()
    manifest = json.loads(manifest_path.read_text("utf-8")) if manifest_exists else []
    inventory = json.loads(inventory_path.read_text("utf-8")) if inventory_exists else {}
    final_inventory_path = root / "final-inventory.json"
    final_inventory_exists = final_inventory_path.exists()
    final_inventory = json.loads(final_inventory_path.read_text("utf-8")) if final_inventory_exists else {}
    missing_manifest_files: list[str] = []
    empty_manifest_files: list[str] = []
    manifest_paths_outside_archive: list[str] = []
    invalid_success_rows: list[str] = []
    missing_declared_assets: list[dict] = []
    broken_links: list[dict] = []
    escaped_links: list[dict] = []
    remote_media: list[str] = []
    transient_urls: list[str] = []
    feishu_body_links: list[str] = []
    invalid_files: list[str] = []
    referenced: set[Path] = set()

    for row in manifest:
        relative = row.get("local_path", "")
        status = row.get("status")
        if status in {"exported", "exported_fallback", "skipped_existing", "historical_preserved", "container"} and not relative:
            invalid_success_rows.append(row.get("identity", "(missing identity)"))
            continue
        target = (root / relative).resolve() if relative else root
        if relative:
            try:
                target.relative_to(root)
            except ValueError:
                manifest_paths_outside_archive.append(relative)
                continue
        if status in {"exported", "exported_fallback", "skipped_existing", "historical_preserved"} and relative:
            if not target.is_file():
                missing_manifest_files.append(relative)
            elif target.stat().st_size == 0:
                empty_manifest_files.append(relative)
            elif target.suffix.lower() in IMAGE_EXTENSIONS | {".pdf", ".zip", ".docx", ".pptx", ".xlsx", ".base", ".mp3", ".mp4", ".wav"} and not valid_signature(target):
                invalid_files.append(relative)
        if status == "container" and relative and not (root / relative).is_dir():
            missing_manifest_files.append(relative + "/")
        if status in {"exported", "exported_fallback", "skipped_existing", "historical_preserved"} and target.is_file():
            for asset in row.get("assets", []):
                asset_relative = asset.get("local_path", "")
                if not asset_relative:
                    missing_declared_assets.append({"identity": row.get("identity", ""), "asset": "(empty path)"})
                    continue
                asset_path = (target.parent / asset_relative).resolve()
                try:
                    asset_path.relative_to(root)
                except ValueError:
                    manifest_paths_outside_archive.append(f"{relative} -> {asset_relative}")
                    continue
                if not asset_path.is_file() or asset_path.stat().st_size == 0:
                    missing_declared_assets.append({"identity": row.get("identity", ""), "asset": asset_relative})

    markdown_files = list(root.rglob("*.md"))
    for markdown in markdown_files:
        content = markdown.read_text("utf-8", errors="replace")
        relative_markdown = markdown.relative_to(root).as_posix()
        body = content
        if content.startswith("---\n"):
            closing = content.find("\n---\n", 4)
            if closing >= 0:
                body = content[closing + 5 :]
        if REMOTE_MEDIA.search(body):
            remote_media.append(relative_markdown)
        if re.search(r"internal-api-drive-stream|/download/authcode/", body, re.I):
            transient_urls.append(relative_markdown)
        if re.search(r"\]\(<?https?://[^)>]*(?:feishu\.cn|larksuite\.com|larkoffice\.com)[^)>]*>?\)", body, re.I):
            feishu_body_links.append(relative_markdown)
        if re.search(r"<a\b[^>]*href\s*=\s*['\"]https?://[^'\"]*(?:feishu\.cn|larksuite\.com|larkoffice\.com)", body, re.I):
            feishu_body_links.append(relative_markdown)
        for match in LINK.finditer(body):
            target = match.group(1).strip()
            if re.match(r"^(?:https?|mailto):", target, re.I) or target.startswith("#"):
                continue
            decoded = urllib.parse.unquote(target.split("#", 1)[0])
            candidate = (markdown.parent / decoded).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                escaped_links.append({"markdown": relative_markdown, "target": target})
                continue
            referenced.add(candidate)
            if not candidate.is_file() or candidate.stat().st_size == 0:
                broken_links.append({"markdown": relative_markdown, "target": target})
        for match in HTML_MEDIA.finditer(body):
            attrs = attributes(match.group("attrs"))
            for target in (attrs.get("src"), attrs.get("poster"), attrs.get("data"), attrs.get("href")):
                if not target or re.match(r"^https?://", target, re.I):
                    continue
                decoded = urllib.parse.unquote(target.split("#", 1)[0])
                candidate = (markdown.parent / decoded).resolve()
                referenced.add(candidate)
                try:
                    candidate.relative_to(root)
                except ValueError:
                    escaped_links.append({"markdown": relative_markdown, "target": target})
                    continue
                if not candidate.is_file() or candidate.stat().st_size == 0:
                    broken_links.append({"markdown": relative_markdown, "target": target})
        for match in HTML_LINK.finditer(body):
            target = attributes(match.group("attrs")).get("href", "")
            if not target or re.match(r"^(?:https?|mailto):", target, re.I) or target.startswith("#"):
                continue
            candidate = (markdown.parent / urllib.parse.unquote(target.split("#", 1)[0])).resolve()
            referenced.add(candidate)
            try:
                candidate.relative_to(root)
            except ValueError:
                escaped_links.append({"markdown": relative_markdown, "target": target})
                continue
            if not candidate.is_file() or candidate.stat().st_size == 0:
                broken_links.append({"markdown": relative_markdown, "target": target})

    assets = [p for d in root.rglob("assets") if d.is_dir() for p in d.iterdir() if p.is_file()]
    for path in assets:
        if path.suffix.lower() in IMAGE_EXTENSIONS | {".pdf", ".zip", ".docx", ".pptx", ".xlsx", ".base", ".mp3", ".mp4", ".wav"} and not valid_signature(path):
            invalid_files.append(path.relative_to(root).as_posix())
    orphans = sorted(p.relative_to(root).as_posix() for p in assets if p.resolve() not in referenced)
    blocked = [row for row in manifest if row.get("status") in {"permission_blocked", "link_only", "failed", "unsupported"}]
    effective_inventory = final_inventory if final_inventory_exists else inventory
    coverage_warnings = [*inventory.get("coverage_warnings", []), *final_inventory.get("coverage_warnings", [])]
    inventory_counter = Counter(item.get("identity") for item in effective_inventory.get("items", []) if item.get("identity"))
    manifest_counter = Counter(row.get("identity") for row in manifest if row.get("identity"))
    inventory_duplicate_identities = {identity: count for identity, count in inventory_counter.items() if count > 1}
    manifest_duplicate_identities = {identity: count for identity, count in manifest_counter.items() if count > 1}
    inventory_missing_from_manifest = sorted(
        f"{identity} ({count - manifest_counter[identity]} occurrence(s) missing)"
        for identity, count in inventory_counter.items() if manifest_counter[identity] < count
    )
    manifest_not_in_inventory = sorted(identity for identity in manifest_counter if identity not in inventory_counter)
    initial_by_id = {item.get("identity"): item for item in inventory.get("items", []) if item.get("identity")}
    final_by_id = {item.get("identity"): item for item in final_inventory.get("items", []) if item.get("identity")}
    live_inventory_changes = []
    for identity, final_item in final_by_id.items():
        initial_item = initial_by_id.get(identity)
        if initial_item is None:
            live_inventory_changes.append({"identity": identity, "change": "added during export"})
            continue
        tracked = ("type", "obj_token", "updated_at")
        changes = {key: {"before": initial_item.get(key, ""), "after": final_item.get(key, "")} for key in tracked if initial_item.get(key, "") != final_item.get(key, "")}
        if changes:
            live_inventory_changes.append({"identity": identity, "change": "source changed during export", "fields": changes})
    live_check_path = root / "live-check.json"
    live_check_exists = live_check_path.exists()
    live_check = json.loads(live_check_path.read_text("utf-8")) if live_check_exists else {}
    live_revision_failures = [item for item in live_check.get("documents", []) if item.get("status") != "unchanged"]
    expected_live_ids = {
        row.get("identity") for row in manifest
        if row.get("type") in {"doc", "docx"} and row.get("status") in {"exported", "exported_fallback", "skipped_existing"}
    }
    actual_live_counter = Counter(item.get("identity") for item in live_check.get("documents", []) if item.get("identity"))
    live_check_missing_documents = sorted(identity for identity in expected_live_ids if actual_live_counter[identity] != 1)
    live_check_duplicate_identities = {identity: count for identity, count in actual_live_counter.items() if count > 1}
    accepted_path = root / "accepted-exceptions.json"
    accepted = json.loads(accepted_path.read_text("utf-8")) if accepted_path.exists() else []
    accepted_ids = {entry.get("identity") for entry in accepted}
    unaccepted = [row for row in blocked if row.get("identity") not in accepted_ids]
    staging_artifacts = [
        path.relative_to(root).as_posix()
        for path in (root / ".work").rglob("*")
        if path.is_file()
    ] if (root / ".work").exists() else []
    checksum = checksum_state(root, refresh_checksums) if root.exists() and (manifest_exists or inventory_exists) else {
        "checksum_baseline_found": False, "checksum_files": 0, "checksum_mismatches": [], "checksum_missing_files": [],
    }
    failures = {
        "missing_inventory": [] if inventory_exists else ["inventory.json"],
        "missing_manifest": [] if manifest_exists else ["manifest.json"],
        "missing_final_inventory": [] if final_inventory_exists else ["final-inventory.json"],
        "missing_live_check": [] if live_check_exists else ["live-check.json"],
        "empty_inventory": [] if effective_inventory.get("items") else ["inventory contains no items"],
        "inventory_duplicate_identities": inventory_duplicate_identities,
        "manifest_duplicate_identities": manifest_duplicate_identities,
        "inventory_items_missing_from_manifest": inventory_missing_from_manifest,
        "live_inventory_changes": live_inventory_changes,
        "live_revision_failures": live_revision_failures,
        "live_check_missing_documents": live_check_missing_documents,
        "live_check_duplicate_identities": live_check_duplicate_identities,
        "manifest_paths_outside_archive": manifest_paths_outside_archive,
        "invalid_success_rows": invalid_success_rows,
        "missing_declared_assets": missing_declared_assets,
        "missing_manifest_files": missing_manifest_files,
        "empty_manifest_files": empty_manifest_files,
        "broken_local_links": broken_links,
        "links_outside_archive": escaped_links,
        "remote_media_references": remote_media,
        "temporary_feishu_urls": transient_urls,
        "feishu_links_in_markdown_body": feishu_body_links,
        "invalid_files": invalid_files,
        "inventory_coverage_warnings": coverage_warnings,
        "checksum_mismatches": checksum["checksum_mismatches"],
        "checksum_missing_files": checksum["checksum_missing_files"],
        "staging_artifacts": staging_artifacts,
    }
    assets_from_manifest = [asset for row in manifest for asset in row.get("assets", [])]
    image_kinds = {"img", "whiteboard", "remote_image", "remote_img"}
    images = [asset for asset in assets_from_manifest if asset.get("kind") in image_kinds]
    attachments = [asset for asset in assets_from_manifest if asset.get("kind") not in image_kinds]
    status_counts = dict(Counter(row.get("status", "") for row in manifest))
    no_integrity_failures = not any(failures.values())
    report = {
        "offline_ready": no_integrity_failures and not blocked,
        "complete_with_accepted_exceptions": no_integrity_failures and bool(blocked) and not unaccepted,
        "complete_except_permission_blocks": no_integrity_failures and bool(blocked) and all(row.get("status") == "permission_blocked" for row in blocked),
        "inventory_reconciled": inventory_exists and final_inventory_exists and manifest_exists and not inventory_missing_from_manifest and not inventory_duplicate_identities and not manifest_duplicate_identities and not live_inventory_changes,
        "discovered_items": len(effective_inventory.get("items", [])),
        "manifest_entries": len(manifest),
        "status_counts": status_counts,
        "markdown_files": len(markdown_files),
        "original_format_files": sum(
            row.get("status") in {"exported", "exported_fallback", "skipped_existing", "historical_preserved"} and Path(row.get("local_path", "")).suffix.lower() != ".md"
            for row in manifest
        ),
        "asset_files": len(assets),
        "image_assets": len(images),
        "attachment_assets": len(attachments),
        "asset_bytes": sum(asset.get("size_bytes", 0) for asset in assets_from_manifest),
        "asset_extension_counts": dict(Counter(p.suffix.lower() or "(none)" for p in assets)),
        **failures,
        "permission_or_export_exceptions": blocked,
        "accepted_exceptions": accepted,
        "unaccepted_exceptions": unaccepted,
        "manifest_items_not_in_current_inventory": manifest_not_in_inventory,
        "orphan_assets": orphans,
        "checksum_baseline_found": checksum["checksum_baseline_found"],
        "checksum_files": checksum["checksum_files"],
        "note": "source_url in YAML front matter is provenance and is not a runtime dependency",
    }
    if write:
        dump_json(root / "verification-report.json", report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify a Feishu Markdown archive for offline use")
    parser.add_argument("archive", type=Path)
    args = parser.parse_args(argv)
    report = verify_archive(args.archive)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["offline_ready"] or report["complete_with_accepted_exceptions"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
