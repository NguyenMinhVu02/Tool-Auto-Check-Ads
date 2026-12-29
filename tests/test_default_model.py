"""Audits use the model each AI CLI has as its own default, always at low effort."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from apk_audit import claude_engine, engines
from test_codex_engine import fake_cli, on_path


class DefaultModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = patch.dict(os.environ, {"CODEX_HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        for name in ("APK_AUDIT_CODEX_MODEL", "APK_AUDIT_CLAUDE_MODEL"):
            os.environ.pop(name, None)
        self.reset()
        self.addCleanup(self.reset)

    @staticmethod
    def reset():
        engines._codex_models_cache.update(at=0.0, models=None)
        claude_engine._default_model_cache.update(at=0.0, model=None)

    def test_codex_uses_the_model_from_its_own_config(self):
        (self.root / "config.toml").write_text('model = "gpt-7-astra"\nmodel_reasoning_effort = "high"\n', encoding="utf-8")
        self.assertEqual(engines.CodexEngine().name, "codex:gpt-7-astra:low")

    def test_codex_profile_model_wins(self):
        (self.root / "config.toml").write_text('model = "a"\nprofile = "work"\n[profiles.work]\nmodel = "b"\n', encoding="utf-8")
        self.assertEqual(engines.CodexEngine().model, "b")

    def test_codex_without_config_uses_the_first_model_the_cli_offers(self):
        for config in (None, "not [valid toml"):
            if config:
                (self.root / "config.toml").write_text(config, encoding="utf-8")
            with patch.object(engines, "codex_models", return_value=["gpt-6.3-astra", "gpt-6.1-terra"]):
                self.assertEqual(engines.CodexEngine().model, "gpt-6.3-astra")

    def test_claude_asks_the_cli_once_and_stops_before_any_answer(self):
        fake_cli(self.root, "claude", "import json, sys, time\nfrom pathlib import Path\n"
                 f"p = Path({str(self.root / 'calls')!r}); p.write_text(p.read_text() + 'x' if p.exists() else 'x')\n"
                 "assert '--safe-mode' in sys.argv and '--model' not in sys.argv\n"
                 "print(json.dumps({'type':'system','subtype':'init','model':'claude-opus-9'}), flush=True)\ntime.sleep(30)\n")
        with patch.dict(os.environ, on_path(self.root)):
            self.assertEqual(claude_engine.ClaudeEngine().name, "claude:claude-opus-9:low")
            self.assertEqual(claude_engine.ClaudeEngine().model, "claude-opus-9")
        self.assertEqual((self.root / "calls").read_text(), "x")

    def test_unknown_claude_default_leaves_the_choice_to_the_cli(self):
        seen = []

        def popen(command, **kwargs):
            seen.append(command)
            raise OSError("stop here")

        with patch.object(claude_engine, "default_claude_model", return_value=None):
            engine = claude_engine.ClaudeEngine()
        self.assertEqual((engine.model, engine.name), (None, "claude:cli-default:low"))
        with patch.object(claude_engine.subprocess, "Popen", popen), self.assertRaises(Exception):
            engine.run_agent("x", SimpleNamespace(root=self.root), 3)
        self.assertNotIn("--model", seen[0])
        self.assertEqual(seen[0][seen[0].index("--effort") + 1], "low")
        self.assertNotIn("availableModels", json.loads(seen[0][seen[0].index("--settings") + 1]))

    def test_environment_override_still_wins(self):
        with patch.dict(os.environ, {"APK_AUDIT_CLAUDE_MODEL": "haiku", "APK_AUDIT_CODEX_MODEL": "gpt-x"}):
            self.assertEqual(claude_engine.ClaudeEngine().model, "haiku")
            self.assertEqual(engines.CodexEngine().model, "gpt-x")


if __name__ == "__main__":
    unittest.main()
