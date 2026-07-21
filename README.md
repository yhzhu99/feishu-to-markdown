# Feishu to Markdown

[简体中文](README.zh-CN.md)

Export Feishu/Lark Docs and Wiki spaces into a self-contained, agent-friendly offline archive.

Cloud-native office exports optimize for visual fidelity. Agents need something different: readable Markdown, stable hierarchy, local attachments, deterministic paths, and no expiring login-bound media URLs. This project preserves both needs by converting document pages to Markdown while keeping spreadsheets, databases, PDFs, presentations, archives, and ordinary files in their native export formats.

## What it preserves

- Team Wiki hierarchy and personal document-library hierarchy
- Drive folders and standalone search-visible shared resources
- Doc/Docx page content as Markdown
- Embedded images, whiteboards, and attachments in sibling `assets/` folders
- Original attachment filenames when Feishu exposes them
- Sheets as XLSX, Base/Bitable as BASE, Slides as PPTX, and ordinary files unchanged
- Provenance metadata, export manifests, exceptions, and SHA-256 checksums
- A post-export live inventory and document-revision check, so completion is not based only on the pre-export snapshot

The verifier fails an archive that still contains remote media, temporary Feishu `authcode` URLs, broken relative links, corrupt common file formats, missing manifest files, or unresolved permission blocks.

## Requirements

- Python 3.10+
- Node.js and the official [Feishu/Lark CLI](https://www.feishu.cn/feishu-cli)
- A Feishu account authorized for the documents, Drive, Wiki, and search scopes you intend to export

Install and authorize the official CLI:

```bash
npx @larksuite/cli@latest install
```

Complete authentication in the browser yourself. Do not give passwords, OTPs, cookies, or tokens to an agent.

## Quick start

Clone and install locally:

```bash
git clone https://github.com/yhzhu99/feishu-to-markdown.git
cd feishu-to-markdown
python3 -m pip install -e .
```

Inventory first, review `inventory.json`, then export:

```bash
feishu-to-markdown inventory --output ~/Desktop/feishu-archive --domain your-tenant.feishu.cn
feishu-to-markdown export --output ~/Desktop/feishu-archive --domain your-tenant.feishu.cn
```

Or run the resumable end-to-end workflow:

```bash
feishu-to-markdown all --output ~/Desktop/feishu-archive --domain your-tenant.feishu.cn
```

Run directly without installing the Python package:

```bash
python3 skills/feishu-to-markdown/scripts/export.py all \
  --output ~/Desktop/feishu-archive \
  --domain your-tenant.feishu.cn
```

On Windows, replace `python3` with `py -3` if that is the available launcher.

The exporter refuses to write into a non-empty export directory by default. Resume a directory previously created by this tool with `--resume`; it verifies the existing checksum baseline before continuing and preserves completed files.

Permission or unsupported-format exceptions keep the command in a failed state. After reviewing an unavoidable exception, record a human decision explicitly:

```bash
feishu-to-markdown verify --output ./archive \
  --accept-exception 'search:BITABLE:token=Source owner denied table-data export'
```

The report then uses `complete_with_accepted_exceptions`; it does not relabel missing content as `offline_ready`.

If the executable is not discoverable, pass it explicitly:

```bash
feishu-to-markdown all --output ./archive --cli "/path/to/lark-cli"
```

## Output

```text
feishu-archive/
├── Knowledge Bases/Space/original/parent/path/Page.md
├── Personal Library/original/path/Page.md
├── Drive/original/path/data.xlsx
├── Shared Standalone/Owner/Shared Page.md
├── manifest.json
├── manifest.csv
├── exceptions.json
├── final-inventory.json
├── live-check.json
├── verification-report.json
└── SHA256SUMS.txt
```

Embedded content sits beside its Markdown page:

```text
Page.md
assets/
├── figure.png
├── attached-paper.pdf
└── data.xlsx
```

Markdown uses portable relative links such as `[paper](assets/attached-paper.pdf)`.

## Codex Skill

The reusable Skill is at [`skills/feishu-to-markdown`](skills/feishu-to-markdown). Install that directory with your preferred Codex skill installer, or copy it into your local skills directory. Invoke it as `$feishu-to-markdown`.

The Skill encodes the full migration contract, format decisions, permission failure handling, attachment-name recovery, rate-limit behavior, and offline completion criteria—not merely a CLI command sequence.

## Important limitations

- Feishu permissions are authoritative. A visible title or app entry does not imply access to the underlying data.
- `bitable_no_table_permission` requires the source owner to grant table-data access or provide an exported file. A `.url` is not an offline backup.
- Markdown does not preserve comments, version history, permissions, audit logs, or every proprietary interactive block.
- The official CLI surface may evolve. This implementation is based on commands verified with `@larksuite/cli` 1.0.73; inspect `exceptions.json` and open an issue if a later version changes a response.
- Search APIs may not expose a source folder for standalone shared resources, so those files are grouped by owner.

## Safety and privacy

The exporter performs read and download operations only. It does not move, edit, share, or delete Feishu content. Exported archives can contain sensitive private data; keep them out of Git, encrypt backups when appropriate, and review manifests before sharing logs.

## Development

```bash
python3 -m unittest discover -s tests -v
python3 /path/to/skill-creator/scripts/quick_validate.py skills/feishu-to-markdown
```

Licensed under Apache-2.0.
