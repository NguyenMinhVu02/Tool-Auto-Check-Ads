"""Bước facts: không băm lại workspace đã cache, và đọc mỗi file một lần cho cả băm lẫn quét chuỗi."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from apk_audit import facts as facts_module
from apk_audit.facts import build_facts
from apk_audit.unpack import WorkspaceHash
from apk_audit.utils import digest_file, digest_json, source_files

EXTRACT = {'string_patterns': {'admob_app_id': r'^ca-app-pub-\d+~\d+$'}}


class FactsSpeedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.ws = self.base / 'run-abc'
        (self.ws / 'resources').mkdir(parents=True)
        (self.ws / 'resources' / 'AndroidManifest.xml').write_text('<manifest package="com.app"/>')
        (self.ws / 'sources' / 'com' / 'app').mkdir(parents=True)
        (self.ws / 'sources' / 'com' / 'app' / 'A.java').write_text('String id = "ca-app-pub-1~2";\r\n')
        (self.ws / 'resources' / 'logo.png').write_bytes(b'\x89PNG\x00\xff')
        self.files = list(source_files(self.ws))

    def old_hash(self):
        return digest_json([(p.relative_to(self.ws.resolve()).as_posix(), digest_file(p)) for p in self.files])

    def test_merged_read_gives_the_same_workspace_hash_and_strings(self):
        facts = build_facts(self.ws, {}, EXTRACT, files=self.files).to_dict()
        self.assertEqual(facts['workspace']['content_sha256'], self.old_hash())
        self.assertEqual(facts['strings']['candidates']['admob_app_id'][0]['value'], 'ca-app-pub-1~2')

    def test_text_files_are_not_read_twice(self):
        calls = []
        real = facts_module.digest_file
        with patch.object(facts_module, 'digest_file', side_effect=lambda p: calls.append(Path(p).name) or real(p)):
            build_facts(self.ws, {}, EXTRACT, files=self.files)
        self.assertEqual(sorted(calls), ['logo.png'])  # .java/.xml were hashed while scanning strings

    def test_known_hash_skips_hashing(self):
        with patch.object(facts_module, 'digest_file', side_effect=AssertionError('không được băm lại')):
            facts = build_facts(self.ws, {}, EXTRACT, files=self.files, content_hash='known').to_dict()
        self.assertEqual(facts['workspace']['content_sha256'], 'known')

    def test_cache_workspace_hash_is_stored_once_and_refreshed_when_files_change(self):
        (self.base / 'current.json').write_text(json.dumps({'directory': 'run-abc', 'jadx': '1.5.7'}))
        stored = WorkspaceHash(self.ws, self.files)
        self.assertIsNone(stored.known)  # first audit: build_facts hashes during its merged read
        stored.remember('sha-1')
        saved = json.loads((self.base / 'current.json').read_text())
        self.assertEqual((saved['jadx'], saved['content']['sha256']), ('1.5.7', 'sha-1'))
        self.assertEqual(WorkspaceHash(self.ws, self.files).known, 'sha-1')
        (self.ws / 'sources' / 'com' / 'app' / 'A.java').write_text('String id = "changed";\n')
        self.assertIsNone(WorkspaceHash(self.ws, self.files).known)

    def test_workspace_outside_the_unpack_cache_has_no_stored_hash(self):
        stored = WorkspaceHash(self.ws, self.files)
        stored.remember('sha-1')
        self.assertIsNone(stored.known)
        self.assertFalse((self.base / 'current.json').exists())


if __name__ == '__main__':
    unittest.main()
