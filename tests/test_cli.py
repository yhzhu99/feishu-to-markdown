import json
import tempfile
import unittest
from pathlib import Path

from feishu_to_markdown.cli import document_sources, enforce_output_policy, inventory_wiki, local_path, parse_json_envelope, run_export
from feishu_to_markdown.verify import verify_archive


class FakeWikiClient:
    def call(self, args, timeout=150):
        parent = args[args.index('--parent-node-token') + 1] if '--parent-node-token' in args else ''
        if parent == 'parent':
            return {'nodes': [{
                'node_token': 'child', 'obj_token': 'doc-child', 'obj_type': 'docx',
                'title': 'Child', 'has_child': False, 'parent_node_token': 'parent'
            }]}
        return {'nodes': [{
            'node_token': 'parent', 'obj_token': 'doc-parent', 'obj_type': 'docx',
            'title': 'Parent', 'has_child': True, 'parent_node_token': ''
        }]}


class FakeExportClient:
    def __init__(self, cwd):
        self.cwd = cwd

    def call(self, args, timeout=150):
        if args[:2] == ['docs', '+fetch']:
            if args[args.index('--doc-format') + 1] == 'markdown':
                return {'document': {'content': '<source token="asset123" name="Paper.pdf" />', 'revision_id': 1}}
            return {'document': {'content': '<source token="asset123" name="Paper.pdf" />', 'revision_id': 1}}
        if args[:2] == ['docs', '+media-download']:
            output = self.cwd / args[args.index('--output') + 1]
            output = output.with_suffix('.pdf')
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b'%PDF-1.7\nfixture')
            return {'saved_path': str(output)}
        raise AssertionError(args)


class FakeXmlFailureClient(FakeExportClient):
    def call(self, args, timeout=150):
        if args[:2] == ['docs', '+fetch'] and args[args.index('--doc-format') + 1] == 'xml':
            raise RuntimeError('full XML unavailable')
        return super().call(args, timeout)


class CliTests(unittest.TestCase):
    def test_cli_json_parser_tolerates_first_run_notice(self):
        payload = parse_json_envelope('lark-cli installed successfully\n{\n  "ok": true, "data": {"value": 1}\n}\n')
        self.assertTrue(payload['ok'])

    def test_wiki_inventory_preserves_parent_child_path(self):
        items = inventory_wiki(
            FakeWikiClient(),
            {'space_id': 'space', 'name': 'Research', 'space_type': 'team'},
            'tenant.feishu.cn',
        )
        self.assertEqual(items[1]['path'], ['Parent', 'Child'])
        self.assertEqual(items[1]['identity'], 'wiki:space:child')
        self.assertEqual(local_path(items[1]), Path('Knowledge Bases/Research/Parent/Child.md'))

    def test_full_xml_enriches_markdown_media_token(self):
        markdown = '[attachment](https://tenant.feishu.cn/drive/file/token123)'
        xml = '<source token="token123" name="Original Paper.pdf" href="https://download.example/x" />'
        sources = document_sources(markdown, xml)
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]['name'], 'Original Paper.pdf')
        self.assertEqual(sources[0]['href'], 'https://download.example/x')

    def test_document_export_is_self_contained(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = {
                'identity': 'wiki:space:page', 'source': 'wiki', 'space_id': 'space',
                'space_name': 'Research', 'personal_library': False, 'title': 'Page',
                'type': 'docx', 'path': ['Page'], 'url': 'https://tenant.feishu.cn/wiki/page',
                'node_token': 'page', 'obj_token': 'doc',
            }
            inventory = {'items': [item], 'coverage_warnings': []}
            (root / 'inventory.json').write_text(json.dumps(inventory))
            rows = run_export(FakeExportClient(root), root, inventory, workers=1)
            (root / 'final-inventory.json').write_text(json.dumps(inventory))
            (root / 'live-check.json').write_text(json.dumps({
                'documents': [{'identity': item['identity'], 'status': 'unchanged', 'expected': 1, 'actual': 1}]
            }))
            report = verify_archive(root, write=False)
            page = root / rows[0]['local_path']
            self.assertTrue(report['offline_ready'])
            self.assertIn('[📎 Paper.pdf](assets/Paper.pdf)', page.read_text())
            self.assertTrue((page.parent / 'assets' / 'Paper.pdf').is_file())

    def test_unsupported_type_is_manifested_as_exception(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = {
                'identity': 'wiki:space:mind', 'source': 'wiki', 'space_id': 'space',
                'space_name': 'Research', 'personal_library': False, 'title': 'Mind',
                'type': 'mindnote', 'path': ['Mind'], 'url': '', 'node_token': 'mind', 'obj_token': 'obj',
            }
            inventory = {'items': [item], 'coverage_warnings': []}
            (root / 'inventory.json').write_text(json.dumps(inventory))
            rows = run_export(FakeExportClient(root), root, inventory, workers=1)
            (root / 'final-inventory.json').write_text(json.dumps(inventory))
            (root / 'live-check.json').write_text(json.dumps({'documents': []}))
            self.assertEqual(rows[0]['status'], 'unsupported')
            self.assertFalse(verify_archive(root, write=False)['offline_ready'])

    def test_existing_output_requires_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'existing.md').write_text('user data')
            with self.assertRaises(RuntimeError):
                enforce_output_policy(root, 'all', resume=False)
            with self.assertRaises(RuntimeError):
                enforce_output_policy(root, 'all', resume=True)

    def test_full_xml_failure_blocks_document_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = {
                'identity': 'wiki:space:page', 'source': 'wiki', 'space_id': 'space',
                'space_name': 'Research', 'personal_library': False, 'title': 'Page',
                'type': 'docx', 'path': ['Page'], 'url': 'https://tenant.feishu.cn/wiki/page',
                'node_token': 'page', 'obj_token': 'doc',
            }
            inventory = {'items': [item], 'coverage_warnings': []}
            (root / 'inventory.json').write_text(json.dumps(inventory))
            rows = run_export(FakeXmlFailureClient(root), root, inventory, workers=1)
            self.assertEqual(rows[0]['status'], 'failed')


if __name__ == '__main__':
    unittest.main()
