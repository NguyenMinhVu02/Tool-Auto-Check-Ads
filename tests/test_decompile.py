"""`apk-audit decompile` and the reading guide give every machine the same way to read an APK."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from apk_audit import decompile as module
from apk_audit.errors import AuditError


class DecompileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.apk = self.root / "Caller&Tracker 1.7(V17).apks"
        self.apk.write_bytes(b"PK")
        self.commands = []
        self.sources = True
        for patcher in (mock.patch.object(module, "ready_jadx", return_value=("jadx", "1.5.7")),
                        mock.patch.object(module.subprocess, "run", side_effect=self.fake_jadx)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake_jadx(self, command, **kwargs):
        self.commands.append(command)
        out = Path(command[command.index("-d") + 1])
        if self.sources:
            java = out / "sources/com/demo/app/Main.java"
            java.parent.mkdir(parents=True)
            java.write_text("class Main {}")
            manifest = out / "resources/AndroidManifest.xml"
            manifest.parent.mkdir(parents=True)
            manifest.write_text('<manifest package="com.demo.app"/>')
        return subprocess.CompletedProcess(command, 1)

    def run_it(self, **kwargs):
        return module.decompile(self.apk, out=self.root / "re", log=lambda _: None, **kwargs)

    def test_writes_sources_and_summary_even_when_some_methods_fail(self):
        work = self.run_it()
        info = (work / "INFO.md").read_text(encoding="utf-8")
        self.assertIn("com.demo.app", info)
        self.assertIn("com.demo: 1", info)
        self.assertTrue((work / "out/sources/com/demo/app/Main.java").is_file())

    def test_shell_characters_in_the_file_name_never_reach_jadx(self):
        # jadx is a .bat on Windows, where cmd would treat & as a second command.
        self.run_it()
        self.assertNotIn("&", " ".join(str(part) for part in self.commands[0]).replace(str(self.root), ""))

    def test_second_run_reuses_the_result_unless_forced(self):
        self.run_it()
        self.run_it()
        self.assertEqual(len(self.commands), 1)
        self.run_it(force=True)
        self.assertEqual(len(self.commands), 2)

    def test_interrupted_run_is_done_again(self):
        self.sources = False
        with self.assertRaises(AuditError):
            self.run_it()
        self.sources = True
        self.assertTrue((self.run_it() / "INFO.md").is_file())

    def test_never_touches_a_folder_it_did_not_create(self):
        mine = self.root / "re/photos/out"
        mine.mkdir(parents=True)
        (mine / "keep.txt").write_text("x")
        with self.assertRaises(AuditError):
            self.run_it(name="photos", force=True)
        self.assertTrue((mine / "keep.txt").is_file())

    def test_rejects_missing_and_unsupported_files(self):
        for name in ("none.apk", "note.txt"):
            (self.root / "note.txt").write_text("x")
            with self.assertRaises(AuditError):
                module.decompile(self.root / name, out=self.root / "re", log=lambda _: None)


class OutputEncodingTests(unittest.TestCase):
    def test_vietnamese_output_survives_a_pipe_with_a_legacy_code_page(self):
        # Claude/Codex read the command through a pipe; Windows then defaults to cp1252.
        env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
        done = subprocess.run([sys.executable, "-m", "apk_audit", "rules", "list"], cwd=module.PROJECT_ROOT, env=env, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr[-500:])
        self.assertIn("quảng cáo", done.stdout.decode("utf-8"))


class ReadingGuideTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.root / "claude"), "CODEX_HOME": str(self.root / "codex")})
        env.start()
        self.addCleanup(env.stop)

    def test_guide_is_written_only_for_installed_ai(self):
        with mock.patch.object(module.shutil, "which", side_effect=lambda name: name if name in {"claude", "uv"} else None):
            paths = module.install_reading_guide()
        self.assertEqual(paths, [self.root / "claude/skills/doc-apk/SKILL.md"])
        text = paths[0].read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: doc-apk\n"))
        self.assertIn("apk-audit decompile", text)
        self.assertIn(str(module.PROJECT_ROOT), text)

    def test_guide_can_be_refreshed_but_keeps_a_users_own_skill(self):
        with mock.patch.object(module.shutil, "which", side_effect=lambda name: name):
            self.assertEqual(len(module.install_reading_guide()), 2)
            self.assertEqual(len(module.install_reading_guide()), 2)
            own = self.root / "codex/skills/doc-apk/SKILL.md"
            own.write_text("của tôi", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                module.install_reading_guide()
        self.assertEqual(own.read_text(encoding="utf-8"), "của tôi")

    def test_no_ai_is_a_clear_error(self):
        with mock.patch.object(module.shutil, "which", return_value=None), self.assertRaises(RuntimeError):
            module.install_reading_guide()


if __name__ == "__main__":
    unittest.main()
