"""JADX/Java are installed on demand, so testers never have to set them up by hand."""
import os
import subprocess
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from apk_audit import setup_tools, unpack as unpack_module
from apk_audit.errors import AuditError


class EnsureDecompilerTests(unittest.TestCase):
    def ensure(self, java, jadx, installers):
        """``java``/``jadx`` are mutable one-item lists the fake installers can change."""
        with mock.patch.object(setup_tools, "activate"), \
                mock.patch.object(setup_tools, "_java_version", side_effect=lambda: ("java", java[0])), \
                mock.patch("apk_audit.config.find_jadx", side_effect=lambda: jadx[0]), \
                mock.patch.dict(setup_tools.INSTALLERS, installers):
            return setup_tools.ensure_decompiler(lambda _: None)

    def test_installs_only_what_is_missing(self):
        java, jadx = [21], [None]
        forbidden = mock.Mock(side_effect=AssertionError("must not install"))
        installed = self.ensure(java, jadx, {"java": forbidden, "jadx": lambda log: jadx.__setitem__(0, "jadx")})
        self.assertEqual(installed, ["jadx"])
        self.assertEqual(self.ensure(java, jadx, {"java": forbidden, "jadx": forbidden}), [])

    def test_old_java_is_replaced(self):
        java = [8]
        self.assertEqual(self.ensure(java, ["jadx"], {"java": lambda log: java.__setitem__(0, 17)}), ["java"])

    def test_parallel_audits_install_once(self):
        java, jadx, calls = [21], [None], []

        def install(log):
            calls.append(1)
            threading.Event().wait(0.1)
            jadx[0] = "jadx"

        with mock.patch.object(setup_tools, "activate"), \
                mock.patch.object(setup_tools, "_java_version", return_value=("java", 21)), \
                mock.patch("apk_audit.config.find_jadx", side_effect=lambda: jadx[0]), \
                mock.patch.dict(setup_tools.INSTALLERS, {"jadx": install}):
            threads = [threading.Thread(target=setup_tools.ensure_decompiler, args=(lambda _: None,)) for _ in range(3)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(len(calls), 1)

    def test_setup_job_does_not_reinstall_a_tool_that_just_arrived(self):
        install = mock.Mock()
        jobs = setup_tools.SetupJobs({"jadx": install})
        jobs.jobs["x"] = {"id": "x", "tool": "jadx", "state": "running", "log": [], "error": None}
        with mock.patch.object(setup_tools, "missing_decompiler", return_value=[]), \
                mock.patch.object(setup_tools, "activate"):
            jobs._run("x")
        install.assert_not_called()
        self.assertEqual(jobs.get("x")["state"], "done")


class UnpackInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.apk = self.root / "app.apk"
        with zipfile.ZipFile(self.apk, "w") as z:
            z.writestr("AndroidManifest.xml", "x")
            z.writestr("classes.dex", "x")

    def fake_run(self, command, **kwargs):
        if "--version" in command:
            if command[0] == "broken":
                raise subprocess.CalledProcessError(1, command)
            return subprocess.CompletedProcess(command, 0, "1.5.7", "")
        manifest = Path(command[command.index("-d") + 1]) / "resources/AndroidManifest.xml"
        manifest.parent.mkdir(parents=True)
        manifest.write_text("<manifest/>")
        return subprocess.CompletedProcess(command, 0, "", "")

    def unpack(self, found, ensure):
        with mock.patch.object(unpack_module, "find_jadx", side_effect=found), \
                mock.patch.object(unpack_module, "ensure_decompiler", ensure), \
                mock.patch.object(unpack_module.subprocess, "run", side_effect=self.fake_run):
            return unpack_module.unpack(self.apk, self.root / "cache")

    def test_missing_jadx_is_installed_and_the_audit_continues(self):
        ensure = mock.Mock(return_value=["jadx"])
        workspace, _ = self.unpack([None, "jadx"], ensure)
        ensure.assert_called_once()
        self.assertTrue((workspace / "resources/AndroidManifest.xml").is_file())

    def test_jadx_that_cannot_start_triggers_java_install(self):
        ensure = mock.Mock(return_value=["java"])
        self.unpack(["broken", "jadx"], ensure)
        ensure.assert_called_once()

    def test_working_jadx_never_installs(self):
        ensure = mock.Mock()
        self.unpack(["jadx"], ensure)
        ensure.assert_not_called()

    def test_failed_install_is_a_clear_error(self):
        with self.assertRaises(AuditError) as caught:
            self.unpack([None], mock.Mock(side_effect=RuntimeError("mất mạng")))
        self.assertEqual(caught.exception.code, 4)
        self.assertIn("mất mạng", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
