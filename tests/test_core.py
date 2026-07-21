import unittest
import io
import zipfile
from pathlib import Path

from feishu_to_markdown.core import extension_from_data, filename_from_disposition, markdown_target, safe_component, unique_path


class CoreTests(unittest.TestCase):
    def test_safe_component_handles_windows_rules(self):
        self.assertEqual(safe_component('a<b>:c?.md'), 'a_b__c_.md')
        self.assertEqual(safe_component('CON'), '_CON')

    def test_markdown_target_encodes_significant_characters(self):
        self.assertEqual(markdown_target('assets/My Paper (2026).pdf'), 'assets/My%20Paper%20%282026%29.pdf')

    def test_content_disposition_filename(self):
        value = "attachment; filename*=UTF-8''%E8%AE%BA%E6%96%87.pdf"
        self.assertEqual(filename_from_disposition(value), '论文.pdf')

    def test_file_signatures(self):
        self.assertEqual(extension_from_data(b'%PDF-1.7'), '.pdf')
        self.assertEqual(extension_from_data(b'\x89PNG\r\n\x1a\n'), '.png')

    def test_ooxml_signature_recovers_xlsx(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr('[Content_Types].xml', '<Types/>')
            archive.writestr('xl/workbook.xml', '<workbook/>')
        self.assertEqual(extension_from_data(stream.getvalue()), '.xlsx')

    def test_unique_path_uses_stable_suffix(self):
        used = set()
        first = unique_path(Path('Page.md'), 'abc12345', used)
        second = unique_path(Path('Page.md'), 'abc12345', used)
        self.assertEqual(first, Path('Page.md'))
        self.assertEqual(second, Path('Page__abc12345.md'))


if __name__ == '__main__':
    unittest.main()
