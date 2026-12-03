import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

os.environ['APK_AUDIT_CODEX_MODEL'] = 'gpt-6-sol'  # fake CLIs cannot answer `codex debug models`
from unittest.mock import patch

from apk_audit.engines import CodexEngine


def fake_cli(directory, name, body):
    """Fake CLI chạy được trên Windows (file .cmd gọi Python, như codex.cmd thật) lẫn POSIX."""
    directory = Path(directory)
    (directory / f'{name}.py').write_text(body, encoding='utf-8')
    if os.name == 'nt':
        (directory / f'{name}.cmd').write_text(f'@"{sys.executable}" "%~dp0{name}.py" %*\r\n', encoding='utf-8')
    else:
        launcher = directory / name
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/{name}.py" "$@"\n')
        launcher.chmod(0o755)


def on_path(directory):
    return {'PATH': f"{directory}{os.pathsep}{os.environ['PATH']}"}


def process_alive(pid):
    if os.name == 'nt':
        import subprocess
        listed = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH'], capture_output=True, text=True).stdout
        return str(pid) in listed
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class CodexEngineTests(unittest.TestCase):
    def test_reads_json_stream_from_pipe_on_every_platform(self):
        # Windows select() only accepts sockets: reading the CLI pipe must not depend on it.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_cli(root, 'codex', '''import json, sys
from pathlib import Path
args = sys.argv[1:]
sys.stdin.read()
Path(args[args.index('--output-last-message') + 1]).write_text(json.dumps({'rule_id': 'R', 'status': 'PASS'}))
print(json.dumps({'type': 'item.started', 'item': {'type': 'command_execution', 'command': 'rg load'}}), flush=True)
print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 5, 'output_tokens': 1}}), flush=True)
''')
            tools = type('Tools', (), {'root': root})()
            with patch.dict(os.environ, on_path(root)):
                result = CodexEngine().run_agent('RULE', tools, 3, timeout=30)
            self.assertEqual(json.loads(result.text)['status'], 'PASS')
            self.assertEqual((result.tool_calls, result.usage['input_tokens']), (1, 5))

    def test_timeout_stops_silent_cli_and_temp_files_are_released(self):
        # Killing only the launcher leaves the real CLI holding codex.stderr (WinError 32 on Windows).
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_cli(root, 'codex', 'import os, sys, time\nfrom pathlib import Path\n'
                                    'Path(sys.argv[0]).with_name("pid.txt").write_text(str(os.getpid()))\n'
                                    'sys.stdin.read()\ntime.sleep(60)\n')
            tools = type('Tools', (), {'root': root})()
            started = time.monotonic()
            with patch.dict(os.environ, on_path(root)):
                with self.assertRaisesRegex(Exception, 'quá thời gian chờ'):
                    CodexEngine().run_agent('RULE', tools, 3, timeout=3)
            self.assertLess(time.monotonic() - started, 30)
            self.assertFalse(process_alive(int((root / 'pid.txt').read_text())))


    def test_budget_stop_preserves_bounded_completed_reads_for_followup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_cli(root, 'codex', '''#!/usr/bin/env python3
import json, sys
sys.stdin.read()
print(json.dumps({'type':'item.started','item':{'type':'command_execution'}}), flush=True)
print(json.dumps({'type':'item.completed','item':{'type':'command_execution','command':'read Flow.java','aggregated_output':'source line\\n' * 2000}}), flush=True)
print(json.dumps({'type':'item.started','item':{'type':'command_execution'}}), flush=True)
''')
            tools = type('Tools', (), {'root': root})()
            with patch.dict(os.environ, on_path(root)):
                result = CodexEngine().run_agent('TEST_RULE', tools, 1, timeout=5)
            self.assertTrue(result.exhausted_budget)
            self.assertEqual(result.text, '')
            reads = [e for e in result.events if e.get('type') == 'source_read']
            self.assertEqual(reads[0]['command'], 'read Flow.java')
            self.assertLessEqual(len(reads[0]['output']), 6000)

    def test_cli_pins_sol_medium_read_only_and_returns_structured_verdict(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_cli(root, 'codex', '''#!/usr/bin/env python3
import json
from pathlib import Path
import sys
args = sys.argv[1:]
assert args[args.index('--model') + 1] == 'gpt-6-sol'
assert args[args.index('--sandbox') + 1] == 'read-only'
assert 'model_reasoning_effort="low"' in args
assert '--profile' not in args
assert '--ephemeral' not in args and '--output-schema' in args  # sessions persist so repairs can resume
assert 'skills.include_instructions=false' in args and 'project_doc_max_bytes=0' in args
assert 'features.plugins=false' in args and '--ignore-rules' in args
assert args[-1] == '-'
assert 'TEST_RULE' in sys.stdin.read()
schema = json.loads(Path(args[args.index('--output-schema') + 1]).read_text())
assert schema['properties']['evidence']['type'] == 'array'
assert 'claims' in schema['required']
assert 'path' in schema['properties']['claims']['items']['required']
Path(args[args.index('--output-last-message') + 1]).write_text(json.dumps({
    'rule_id': 'TEST_RULE', 'status': 'UNKNOWN', 'evidence': [],
    'reasoning': 'insufficient code', 'hint': 'sources/',
}))
print(json.dumps({'type': 'thread.started', 'thread_id': 'abc-123'}), flush=True)
print(json.dumps({'type': 'item.started', 'item': {'type': 'command_execution'}}), flush=True)
print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 7, 'output_tokens': 2}}), flush=True)
''')
            tools = type("FakeTools", (), {"root": root})()
            with patch.dict(os.environ, on_path(root)):
                result = CodexEngine().run_agent('{"rule_id":"TEST_RULE"}', tools, 2, timeout=5)
            self.assertEqual(json.loads(result.text)["status"], "UNKNOWN")
            self.assertEqual(result.tool_calls, 1)
            self.assertEqual(result.usage, {'input_tokens': 7, 'output_tokens': 2})
            self.assertEqual(result.session_id, 'abc-123')
            self.assertFalse([e for e in result.events if e.get('type') == 'thread.started'])

    def test_quota_error_from_json_stream_is_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_cli(root, 'codex', '''#!/usr/bin/env python3
import json, sys
sys.stdin.read()
print(json.dumps({'type':'error','message':"You've hit your usage limit. Try again at 7:10 PM."}), flush=True)
print(json.dumps({'type':'turn.failed','error':{'message':"You've hit your usage limit. Try again at 7:10 PM."}}), flush=True)
sys.exit(1)
''')
            tools = type('Tools', (), {'root': root})()
            with patch.dict(os.environ, on_path(root)):
                with self.assertRaisesRegex(Exception, 'usage limit.*7:10 PM'):
                    CodexEngine().run_agent('TEST_RULE', tools, 2, timeout=5)

    def test_resume_continues_session_read_only_from_workspace_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_cli(root, 'codex', '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
assert args[:3] == ['exec', 'resume', 'abc-123'], args
assert 'sandbox_mode="read-only"' in args and '--sandbox' not in args and '--cd' not in args
assert '--output-schema' in args and 'skills.include_instructions=false' in args and args[-1] == '-'
assert Path(os.getcwd()).resolve() == Path(sys.argv[0]).resolve().parent
assert 'FOLLOWUP' in sys.stdin.read()
Path(args[args.index('--output-last-message') + 1]).write_text(json.dumps({'rule_id': 'R', 'status': 'UNKNOWN'}))
print(json.dumps({'type': 'thread.started', 'thread_id': 'abc-123'}), flush=True)
print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 3, 'output_tokens': 1}}), flush=True)
''')
            tools = type('Tools', (), {'root': root})()
            with patch.dict(os.environ, on_path(root)):
                result = CodexEngine().run_agent('FOLLOWUP', tools, 2, timeout=5, resume='abc-123')
            self.assertEqual((result.session_id, result.usage['input_tokens']), ('abc-123', 3))
            home = root / 'home' / 'sessions' / '2026' / '10'
            home.mkdir(parents=True)
            keep, drop = home / 'rollout-1-other.jsonl', home / 'rollout-2-abc-123.jsonl'
            keep.write_text('x'); drop.write_text('x')
            with patch.dict(os.environ, {'CODEX_HOME': str(root / 'home')}):
                CodexEngine.close_session('abc-123')
            self.assertTrue(keep.exists())
            self.assertFalse(drop.exists())


if __name__ == "__main__":
    unittest.main()


class CodexModelSelectionTests(unittest.TestCase):
    def test_picks_newest_terra_model(self):
        from apk_audit.engines import pick_codex_model
        models = ['gpt-6.2-astra', 'gpt-6.2-sol', 'gpt-5.6-terra', 'gpt-6.1-terra', 'gpt-6.10-terra-mini', 'gpt-6-luna']
        self.assertEqual(pick_codex_model(models), 'gpt-6.1-terra')

    def test_falls_back_to_newest_sol_without_terra(self):
        from apk_audit.engines import pick_codex_model
        models = ['gpt-6.2-astra', 'gpt-6-sol', 'gpt-6.2-sol', 'gpt-5.6-sol', 'gpt-6.10-sol-mini', 'gpt-6-luna']
        self.assertEqual(pick_codex_model(models), 'gpt-6.2-sol')

    def test_no_known_tier_lets_cli_choose(self):
        from apk_audit.engines import pick_codex_model
        self.assertIsNone(pick_codex_model(['gpt-6-luna']))
        self.assertIsNone(pick_codex_model([]))

    def test_engine_name_tracks_selected_model(self):
        engine = CodexEngine(model='gpt-7-sol')
        self.assertEqual(engine.name, 'codex:gpt-7-sol:low')

    def test_reads_model_list_from_cli(self):
        from apk_audit import engines
        with tempfile.TemporaryDirectory() as temp:
            # The real CLI prints UTF-8 descriptions; "”" (bytes e2 80 9d) is undecodable in cp1252.
            fake_cli(temp, 'codex', "import json, sys\nsys.stdout.buffer.write(json.dumps({'models':["
                     "{'slug':'gpt-6.3-sol','visibility':'list','description':'Model “nhanh”'},"
                     "{'slug':'gpt-hidden-sol','visibility':'hide'}]}, ensure_ascii=False).encode('utf-8'))\n")
            engines._codex_models_cache.update(at=0.0, models=None)
            with patch.dict(os.environ, on_path(temp)):
                self.assertEqual(engines.codex_models(), ['gpt-6.3-sol'])
            engines._codex_models_cache.update(at=0.0, models=None)
