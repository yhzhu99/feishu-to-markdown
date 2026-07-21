# Export workflow

## Contents

1. Success criteria
2. Authentication and scope
3. Inventory model
4. Directory layout
5. Document and asset export
6. Non-document export
7. Search reconciliation
8. Offline verification

## 1. Success criteria

An export is complete only when the local archive contains every discoverable item or records a precise permission exception, preserves every recoverable hierarchy, opens all local assets through relative links, and contains no remote media dependency. A source URL in YAML front matter is provenance, not a dependency.

## 2. Authentication and scope

Install the official CLI with `npx @larksuite/cli@latest install`. Complete device authorization yourself. Use `--as user`; bot identity commonly misses personal documents and resources shared directly with the user.

Before live work, read the CLI's embedded `lark-shared`, document fetch, Drive export, and Wiki node-list instructions with `lark-cli skills read ...`. They are versioned with the installed CLI and take precedence over stale command examples.

Request only document, Drive, Wiki, and search permissions. Confirm the identity before export. Do not treat a successful login as proof that every resource is exportable: tenant policy and table-level permissions still apply.

## 3. Inventory model

Inventory these surfaces separately:

- Every Wiki returned by `wiki +space-list`.
- The personal document library returned as `my_library`.
- Every descendant node, recursively, with both `node_token` and `obj_token`.
- The Drive root and all descendant folders.
- Unfiltered Drive search results, to catch standalone shared resources that lack a recoverable folder path.
- Owned-resource search as an optional audit when the CLI exposes the current owner ID.

Identify a Wiki occurrence by `space_id + node_token`. The same `obj_token` may legitimately appear at multiple locations through shortcuts. Keep each occurrence and record the origin token when available.

## 4. Directory layout

Use stable top-level buckets:

```text
archive/
├── Knowledge Bases/
│   └── Space Name/original/parent/path/Page.md
├── Personal Library/original/path/Page.md
├── Drive/original/path/file.xlsx
├── Shared Standalone/Owner/Title.md
├── manifest.json
├── exceptions.json
├── verification-report.json
└── SHA256SUMS.txt
```

For a document with embedded content:

```text
Page.md
assets/
├── original-image-name.png
├── attached-paper.pdf
└── data.xlsx
```

Several Markdown files in the same directory may share `assets/`. Add a short source token when names collide; never overwrite a different file.

## 5. Document and asset export

Fetch each document as Markdown and fetch its full XML representation. The Markdown is the body; the XML supplies source tokens, attachment URLs, MIME types, and sometimes names.

Localize all of the following:

- Markdown image URLs.
- HTML `img`, `source`, `video`, `audio`, `object`, and `embed` sources.
- Feishu `whiteboard` elements.
- File links and attachment `source` elements.
- Signed `internal-api-drive-stream.../download/authcode/` URLs.

Prefer the original attachment filename in this order:

1. HTTP `Content-Disposition`.
2. Full XML `name` attribute.
3. Human-readable Markdown label.
4. Deterministic `attachment__<token>.<ext>` fallback.

Determine extensions from file signatures before trusting URL suffixes. Percent-encode Markdown targets for spaces, parentheses, `%`, `#`, `?`, `[` and `]`, while keeping readable Unicode filenames on disk.

## 6. Non-document export

Keep non-document nodes in original or best supported export format. Export Sheets to XLSX, Base/Bitable to BASE, Slides to PPTX, and ordinary files by direct download. If BASE export fails, try XLSX and record the fallback. If table data access is denied, do not infer content from a visible title or app entry.

DOCX export is optional as a fidelity backup, not the primary agent layer. Feishu DOCX exports may omit embedded attachments (`word/embeddings` can be empty), so never use DOCX presence as proof that attachments were preserved.

## 7. Search reconciliation

Tree APIs can omit Wiki home pages, externally shared objects, and standalone shared documents. Reconcile unfiltered search results against both Wiki node tokens and object tokens. Put unmatched readable resources under `Shared Standalone/<owner>/` because their source hierarchy is unavailable.

Classify each unmatched resource as one of:

- Exported content.
- Readable Markdown fallback.
- Permission-blocked content with a precise API error.
- Link-only pointer requested by the user. Mark it incomplete for account-disconnection purposes.

## 8. Offline verification

Scan every Markdown and HTML media syntax. Decode percent-encoded local targets and assert that each resolves inside the archive to a non-empty file. Reject:

- `http://` or `https://` image/audio/video/embed sources.
- Feishu `authcode` and internal stream URLs.
- Missing assets.
- Invalid common image, PDF, or ZIP-container signatures.
- Manifest rows without local files.
- Unrecorded failed exports.

Generate SHA-256 checksums for every payload and report orphan assets. Orphans are warnings because shared `assets/` directories and manual references can make intent ambiguous; inspect them before deletion.

After downloads finish, inventory all live surfaces again and compare occurrence counts and update metadata against the starting snapshot. Re-fetch each exported Doc/Docx revision and compare it with the revision captured during export. Do not claim completion when a resource appeared or changed during the run; resume until the final live check is stable.
