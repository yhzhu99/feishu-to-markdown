---
name: feishu-to-markdown
description: Export and migrate Feishu/Lark Docs, personal document libraries, Drive files, shared documents, and Wiki knowledge bases into a self-contained, agent-friendly offline archive. Use when leaving Feishu, backing up a workspace, converting cloud documents to Markdown, preserving Wiki hierarchy, downloading embedded images or attachments into assets/ folders, keeping spreadsheets and other binary formats intact, eliminating Feishu runtime links, or validating that an archive works without the source account.
---

# Feishu to Markdown

Create a portable archive whose text is easy for agents to read and whose content does not depend on a live Feishu account.

## Non-negotiable outcome

Produce one self-contained directory with these properties:

- Convert Doc/Docx pages to Markdown.
- Preserve Wiki and personal-library parent/child hierarchy.
- Store each page's embedded images and attachments in a sibling `assets/` directory.
- Use relative Markdown links to local assets.
- Keep Sheets, Base/Bitable, PDF, CSV, PPTX, ZIP, audio, video, and ordinary files in their best exportable original format.
- Keep provenance URLs only as metadata; never require them to render or open exported content.
- Report permission-blocked items explicitly. Never call a link-only shortcut a successful content export.
- Finish only when the offline verifier passes or the user accepts a named exception.

## Workflow

1. Read [references/workflow.md](references/workflow.md) completely before exporting.
2. Read the official CLI's version-matched embedded guidance before running live commands. At minimum run `lark-cli skills read lark-shared`, `lark-cli skills read lark-doc references/lark-doc-fetch.md`, `lark-cli skills read lark-drive references/lark-drive-export.md`, and `lark-cli skills read lark-wiki references/lark-wiki-node-list.md`. Follow newer CLI guidance when it conflicts with examples in this Skill.
3. Install and authenticate the official Feishu/Lark CLI if needed. Use user identity (`--as user`) for every read/export request. Verify it with `lark-cli auth status --json --verify`.
4. Agree on the output directory. Never overwrite an existing archive without confirmation; prefer a new timestamped directory. The exporter refuses non-empty output by default. Use `--resume` only for a directory previously created by this tool, after its checksum preflight passes.
5. Run a read-only inventory before downloading:

   Replace `/path/to/skills/feishu-to-markdown` with this Skill's actual directory. On Windows, use `py -3` when `python3` is unavailable.

   ```bash
   python3 /path/to/skills/feishu-to-markdown/scripts/export.py inventory --output /path/to/archive --domain tenant.feishu.cn
   ```

6. Review inventory scope and unresolved shortcuts. Confirm that team Wikis, `my_library`, Drive, and search-visible standalone resources are represented.
7. Export directly to the final agent-friendly structure:

   ```bash
   python3 /path/to/skills/feishu-to-markdown/scripts/export.py export --output /path/to/archive --domain tenant.feishu.cn
   ```

   Use `all` to inventory, export, and verify in one resumable run:

   ```bash
   python3 /path/to/skills/feishu-to-markdown/scripts/export.py all --output /path/to/archive --domain tenant.feishu.cn
   ```

8. Let the exporter finish its post-export live inventory and document-revision check. It must create `final-inventory.json` and `live-check.json`; new resources or changed revisions make the run incomplete. Then run the verifier independently after any manual edits:

   ```bash
   python3 /path/to/skills/feishu-to-markdown/scripts/verify.py /path/to/archive
   ```

9. Read `verification-report.json`, `manifest.json`, and `exceptions.json`. Treat any remote media, broken relative link, corrupt file, missing manifest entry, or unacknowledged permission error as incomplete. If the user knowingly accepts an unavoidable item, record it by exact manifest identity with `--accept-exception 'IDENTITY=REASON'`; report `complete_with_accepted_exceptions`, never `offline_ready`.
10. Copy the finished directory to a second storage location before disconnecting the Feishu account.

## Format policy

Use this mapping unless the user explicitly requests otherwise:

| Feishu content | Offline representation |
|---|---|
| Doc / Docx page | `.md` plus sibling `assets/` |
| Embedded image / whiteboard | Original or preview image in `assets/` |
| Embedded attachment | Original binary in `assets/`, linked by recovered filename |
| Sheet | `.xlsx` |
| Base / Bitable | `.base`; try `.xlsx` only as a documented fallback |
| Slides | `.pptx` |
| PDF / CSV / ZIP / ordinary Drive file | Original format |
| Permission-blocked resource | Failure record; optional `.url` is an exception, not an export |

Do not convert spreadsheets, databases, PDFs, presentations, or archives into Markdown merely for uniformity. Markdown is the reading layer, not a replacement for formats whose structure it cannot preserve.

## Safety and integrity rules

- Perform discovery and download only. Do not move, edit, share, or delete remote content.
- Do not request passwords, OTPs, or session cookies. Let the user complete browser/device authorization.
- Never commit tokens, CLI profiles, inventory data, exported content, or private URLs to this repository.
- Deduplicate paths case-insensitively and append a short stable token on collision.
- Preserve duplicate shortcuts by node location; do not deduplicate Wiki nodes only by underlying document token.
- Recover attachment names from full document XML and HTTP `Content-Disposition`; sanitize only filesystem-invalid characters.
- Download signed `authcode` media immediately because it expires.
- Rewrite matching document links to local relative Markdown links after the full manifest exists.
- Remove runtime-only Minutes timestamp navigation while preserving timestamps and transcript text.
- Retry rate limits with bounded exponential backoff and resume completed items.

## Completion report

State:

- Discovered, exported, failed, and permission-blocked item counts.
- Markdown and original-format counts.
- Image and attachment counts and total bytes.
- Broken links, remote media references, corrupt files, and orphan assets.
- Whether live inventory was reconciled against the local manifest.
- Every remaining exception and exactly what permission is needed to resolve it.

Use the scripts in this Skill rather than recreating ad hoc export code. For errors or unusual Feishu objects, read [references/troubleshooting.md](references/troubleshooting.md).
