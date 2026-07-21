# Troubleshooting

## CLI cannot see personal documents

Verify every command uses `--as user`, then reauthorize document, Drive, Wiki, and search scopes. Bot identity and user identity expose different content.

## Rate-limit error `99991400`

Reduce concurrency to one or two workers, wait, and resume only failed entries. Do not restart successful exports. The included exporter uses bounded backoff and an on-disk manifest.

## `1069902 no permission`

The page may be readable but native export is prohibited. Fetch Markdown as a documented fallback. If Markdown fetch also fails, record the item as permission-blocked.

## `bitable_no_table_permission`

The app entry is visible but table data is unavailable. Try BASE and then XLSX only once. The source owner must grant table-data view/copy/export permission or provide an exported file. A `.url` shortcut does not preserve content.

## DOCX opens but attachments are missing

Inspect the DOCX ZIP for `word/embeddings/`. Feishu often omits attachments or leaves only online links. Fetch the document's full XML, download every `source` token, recover names from `Content-Disposition`, and link the local files from Markdown.

## Images work now but fail after logout

Search for `internal-api-drive-stream`, `/download/authcode/`, and remote media syntax. These are signed temporary URLs. Download them before authorization expires and replace the URL with `assets/<name>`.

## Markdown viewer cannot open local files

Use standard links without HTML `<figure>` wrappers. Encode spaces and Markdown-significant URL characters, for example `[paper](assets/My%20Paper%20%282026%29.pdf)`. Keep the actual filename readable on disk.

## Wiki hierarchy is flattened

Rebuild paths by recursively listing children with the current `parent_node_token`. Do not use global search order, and do not deduplicate solely by `obj_token`.

## Verification still reports Feishu links

Distinguish provenance from runtime dependencies. `source_url` in front matter may remain. Body links to another exported document should become relative local links; Minutes timestamp links should lose navigation while retaining visible timestamp text. Ordinary cited web links can remain unless the migration policy requires web-page capture.
