import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from feishu_to_markdown.verify import verify_archive


class VerifyTests(unittest.TestCase):
    def make_archive(self, root: Path):
        page = root / 'Knowledge Bases' / 'Space' / 'Page.md'
        asset = page.parent / 'assets' / 'image.png'
        asset.parent.mkdir(parents=True)
        asset.write_bytes(b'\x89PNG\r\n\x1a\n' + b'payload')
        page.write_text('---\nsource_url: "https://tenant.feishu.cn/wiki/abc"\n---\n\n![local](assets/image.png)\n', encoding='utf-8')
        identity = 'wiki:space:page'
        inventory = {
            'items': [{'identity': identity}], 'coverage_warnings': []
        }
        (root / 'inventory.json').write_text(json.dumps(inventory), encoding='utf-8')
        (root / 'final-inventory.json').write_text(json.dumps(inventory), encoding='utf-8')
        (root / 'manifest.json').write_text(json.dumps([{
            'identity': identity, 'status': 'exported', 'type': 'docx',
            'local_path': page.relative_to(root).as_posix()
        }]), encoding='utf-8')
        (root / 'live-check.json').write_text(json.dumps({
            'documents': [{'identity': identity, 'status': 'unchanged'}]
        }), encoding='utf-8')

    def test_complete_archive_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_archive(root)
            report = verify_archive(root)
            self.assertTrue(report['offline_ready'])
            self.assertTrue((root / 'SHA256SUMS.txt').is_file())

    def test_remote_image_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_archive(root)
            page = next(root.rglob('Page.md'))
            page.write_text(page.read_text() + '![](https://internal-api-drive-stream.feishu.cn/download/authcode/x)\n')
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertTrue(report['remote_media_references'])
            self.assertTrue(report['temporary_feishu_urls'])

    def test_permission_block_is_not_offline_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.mkdir(exist_ok=True)
            (root / 'inventory.json').write_text(json.dumps({'items': [{'identity': 'blocked'}], 'coverage_warnings': []}))
            (root / 'final-inventory.json').write_text(json.dumps({'items': [{'identity': 'blocked'}], 'coverage_warnings': []}))
            (root / 'live-check.json').write_text(json.dumps({'documents': []}))
            (root / 'manifest.json').write_text(json.dumps([{
                'identity': 'blocked', 'status': 'permission_blocked', 'local_path': '', 'error': 'bitable_no_table_permission'
            }]))
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertTrue(report['complete_except_permission_blocks'])

    def test_inventory_coverage_warning_blocks_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_archive(root)
            (root / 'inventory.json').write_text(json.dumps({
                'coverage_warnings': ['Search reconciliation failed']
            }))
            (root / 'final-inventory.json').write_text(json.dumps({
                'items': [{'identity': 'wiki:space:page'}], 'coverage_warnings': ['Search reconciliation failed']
            }))
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertTrue(report['inventory_coverage_warnings'])

    def test_empty_directory_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            report = verify_archive(Path(directory), write=False)
            self.assertFalse(report['offline_ready'])
            self.assertTrue(report['missing_inventory'])
            self.assertTrue(report['missing_manifest'])

    def test_inventory_item_missing_from_manifest_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'inventory.json').write_text(json.dumps({'items': [{'identity': 'missing'}], 'coverage_warnings': []}))
            (root / 'final-inventory.json').write_text(json.dumps({'items': [{'identity': 'missing'}], 'coverage_warnings': []}))
            (root / 'manifest.json').write_text('[]')
            (root / 'live-check.json').write_text(json.dumps({'documents': []}))
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertEqual(report['inventory_items_missing_from_manifest'], ['missing (1 occurrence(s) missing)'])

    def test_missing_local_html_image_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_archive(root)
            page = next(root.rglob('Page.md'))
            page.write_text(page.read_text() + '<img src="assets/missing.png">\n')
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertTrue(any(item['target'] == 'assets/missing.png' for item in report['broken_local_links']))

    def test_corrupt_base_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = root / 'Drive' / 'Table.base'
            base.parent.mkdir(parents=True)
            base.write_bytes(b'not a base archive')
            identity = 'drive:bitable:table'
            (root / 'inventory.json').write_text(json.dumps({'items': [{'identity': identity}], 'coverage_warnings': []}))
            (root / 'final-inventory.json').write_text(json.dumps({'items': [{'identity': identity}], 'coverage_warnings': []}))
            (root / 'live-check.json').write_text(json.dumps({'documents': []}))
            (root / 'manifest.json').write_text(json.dumps([{
                'identity': identity, 'status': 'exported', 'local_path': 'Drive/Table.base'
            }]))
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertEqual(report['invalid_files'], ['Drive/Table.base'])

    def test_checksum_baseline_detects_later_change(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_archive(root)
            first = verify_archive(root)
            self.assertTrue(first['offline_ready'])
            asset = next(root.rglob('image.png'))
            asset.write_bytes(asset.read_bytes() + b'tampered')
            second = verify_archive(root, write=False)
            self.assertFalse(second['offline_ready'])
            self.assertTrue(second['checksum_mismatches'])

    def test_named_exception_can_be_explicitly_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity = 'search:BITABLE:blocked'
            (root / 'inventory.json').write_text(json.dumps({'items': [{'identity': identity}], 'coverage_warnings': []}))
            (root / 'final-inventory.json').write_text(json.dumps({'items': [{'identity': identity}], 'coverage_warnings': []}))
            (root / 'live-check.json').write_text(json.dumps({'documents': []}))
            (root / 'manifest.json').write_text(json.dumps([{
                'identity': identity, 'status': 'permission_blocked', 'local_path': '',
                'error': 'bitable_no_table_permission'
            }]))
            (root / 'accepted-exceptions.json').write_text(json.dumps([{
                'identity': identity, 'reason': 'Owner denied export'
            }]))
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertTrue(report['complete_with_accepted_exceptions'])

    def test_manifest_path_cannot_escape_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            root = parent / 'archive'
            root.mkdir()
            (parent / 'outside.txt').write_text('outside')
            identity = 'drive:file:outside'
            inventory = {'items': [{'identity': identity}], 'coverage_warnings': []}
            (root / 'inventory.json').write_text(json.dumps(inventory))
            (root / 'final-inventory.json').write_text(json.dumps(inventory))
            (root / 'live-check.json').write_text(json.dumps({'documents': []}))
            (root / 'manifest.json').write_text(json.dumps([{
                'identity': identity, 'status': 'exported', 'type': 'file', 'local_path': '../outside.txt'
            }]))
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertEqual(report['manifest_paths_outside_archive'], ['../outside.txt'])

    def test_success_row_requires_local_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity = 'drive:file:empty'
            inventory = {'items': [{'identity': identity}], 'coverage_warnings': []}
            (root / 'inventory.json').write_text(json.dumps(inventory))
            (root / 'final-inventory.json').write_text(json.dumps(inventory))
            (root / 'live-check.json').write_text(json.dumps({'documents': []}))
            (root / 'manifest.json').write_text(json.dumps([{
                'identity': identity, 'status': 'exported', 'type': 'file', 'local_path': ''
            }]))
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertEqual(report['invalid_success_rows'], [identity])

    def test_manifest_declared_asset_must_exist(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_archive(root)
            manifest = json.loads((root / 'manifest.json').read_text())
            manifest[0]['assets'] = [{'kind': 'source', 'local_path': 'assets/missing.pdf'}]
            (root / 'manifest.json').write_text(json.dumps(manifest))
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertEqual(report['missing_declared_assets'][0]['asset'], 'assets/missing.pdf')

    def test_all_html_media_attributes_are_checked(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_archive(root)
            page = next(root.rglob('Page.md'))
            video = page.parent / 'assets' / 'video.mp4'
            video.write_bytes(b'\x00\x00\x00\x18ftypmp42payload')
            page.write_text(page.read_text() + '<video src="assets/video.mp4" poster="assets/missing.jpg"></video>')
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertTrue(any(item['target'] == 'assets/missing.jpg' for item in report['broken_local_links']))

    def test_duplicate_inventory_identity_fails_cardinality_check(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_archive(root)
            inventory = json.loads((root / 'final-inventory.json').read_text())
            inventory['items'].append(dict(inventory['items'][0]))
            (root / 'final-inventory.json').write_text(json.dumps(inventory))
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertEqual(report['inventory_duplicate_identities'], {'wiki:space:page': 2})

    def test_structurally_invalid_xlsx_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            xlsx = root / 'Drive' / 'Bad.xlsx'
            xlsx.parent.mkdir(parents=True)
            with zipfile.ZipFile(xlsx, 'w') as archive:
                archive.writestr('[Content_Types].xml', '<Types/>')
                archive.writestr('xl/not-a-workbook.txt', 'bad')
            identity = 'drive:sheet:bad'
            inventory = {'items': [{'identity': identity}], 'coverage_warnings': []}
            (root / 'inventory.json').write_text(json.dumps(inventory))
            (root / 'final-inventory.json').write_text(json.dumps(inventory))
            (root / 'live-check.json').write_text(json.dumps({'documents': []}))
            (root / 'manifest.json').write_text(json.dumps([{
                'identity': identity, 'status': 'exported', 'type': 'sheet', 'local_path': 'Drive/Bad.xlsx'
            }]))
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertEqual(report['invalid_files'], ['Drive/Bad.xlsx'])

    def test_final_inventory_detects_source_change(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_archive(root)
            initial = json.loads((root / 'inventory.json').read_text())
            initial['items'][0]['updated_at'] = '1'
            final = json.loads(json.dumps(initial))
            final['items'][0]['updated_at'] = '2'
            (root / 'inventory.json').write_text(json.dumps(initial))
            (root / 'final-inventory.json').write_text(json.dumps(final))
            report = verify_archive(root, write=False)
            self.assertFalse(report['offline_ready'])
            self.assertEqual(report['live_inventory_changes'][0]['change'], 'source changed during export')


if __name__ == '__main__':
    unittest.main()
