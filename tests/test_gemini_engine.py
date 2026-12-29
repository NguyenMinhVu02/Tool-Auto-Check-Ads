import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from apk_audit import gemini_api
from apk_audit.engines import detect_engines, get_engine
from apk_audit.errors import AuditError
from apk_audit.gemini_engine import GeminiEngine, SUBMIT
from apk_audit.scoped_cache import dependency_paths
sys.path.insert(0, str(Path(__file__).parent))  # also when run as tests.<module>
from fake_gemini import KEY, FakeGemini, call, error, rate_limit, text

MODEL = 'gemini-3.5-flash-lite'
VERDICT = {'rule_id': 'R', 'status': 'UNKNOWN'}


class GeminiCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'ws/sources/demo').mkdir(parents=True)
        (self.root / 'ws/sources/demo/App.java').write_text('class App {\n  void load() {}\n}\n', encoding='utf-8')
        (self.root / 'ws/sources/demo/Other.java').write_text('class Other {\n  void load() {}\n}\n', encoding='utf-8')
        env = patch.dict(os.environ, {'APK_AUDIT_DATA_DIR': str(self.root / 'data')})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('APK_AUDIT_GEMINI_MODEL', None)
        self.tools = SimpleNamespace(root=self.root / 'ws')

    def fake(self, *args, **kwargs):
        server = FakeGemini(*args, **kwargs)
        self.addCleanup(server.close)
        address = patch.object(gemini_api, 'API', server.url)
        address.start()
        self.addCleanup(address.stop)
        return server

    def engine(self, *args, **kwargs):
        server = self.fake(*args, **kwargs)
        gemini_api.save(KEY, MODEL)
        return GeminiEngine(), server


class KeyTests(GeminiCase):
    def test_key_is_saved_loaded_and_deleted(self):
        self.assertIsNone(gemini_api.load())
        gemini_api.save(KEY, MODEL)
        self.assertEqual(gemini_api.load(), {'key': KEY, 'model': MODEL})
        gemini_api.delete()
        self.assertIsNone(gemini_api.load())
        gemini_api.delete()

    @unittest.skipIf(os.name == 'nt', 'POSIX permissions')
    def test_key_file_is_private(self):
        gemini_api.save(KEY, MODEL)
        self.assertEqual(gemini_api.key_file().stat().st_mode & 0o077, 0)

    def test_check_picks_the_newest_stable_flash_lite_and_sends_the_key_only_in_a_header(self):
        server = self.fake([text('ok')], models=('gemini-3.1-flash-lite', 'gemini-3.10-flash-lite', 'gemini-3.5-flash-lite',
                                                 'gemini-4-flash-lite-preview', 'gemini-3.8-flash', 'gemini-9-pro'))
        self.assertEqual(gemini_api.check_key(KEY), 'gemini-3.10-flash-lite')
        self.assertTrue(all(KEY not in path for path, _, _ in server.requests))

    def test_check_skips_a_model_the_key_has_no_allowance_for(self):
        self.fake([rate_limit('X-FreeTier', message='Quota exceeded, limit: 0'), text('ok')],
                  models=('gemini-3.5-flash-lite', 'gemini-3.1-flash-lite'))
        self.assertEqual(gemini_api.check_key(KEY), 'gemini-3.1-flash-lite')

    def test_a_key_that_used_up_today_is_still_valid(self):
        self.fake([rate_limit('GenerateRequestsPerDayPerProjectPerModel-FreeTier')])
        self.assertEqual(gemini_api.check_key(KEY), MODEL)

    def test_wrong_key_is_explained_without_repeating_it(self):
        self.fake()
        for wrong in ('AIzaSyWrongKey0000000000000000000000', 'AIza sai 123 456 789 000 111', ''):
            with self.assertRaises(gemini_api.GeminiError) as caught:
                gemini_api.check_key(wrong)
            self.assertIn('không hợp lệ', str(caught.exception))
            if wrong:
                self.assertNotIn(wrong, str(caught.exception))

    def test_detection_lists_gemini_only_with_a_key(self):
        with patch('shutil.which', return_value=None):
            self.assertEqual(detect_engines(), {'engines': [], 'default': None})
            with self.assertRaisesRegex(AuditError, 'key'):
                get_engine('gemini')
            gemini_api.save(KEY, MODEL)
            found = detect_engines()
            self.assertEqual(found['default'], 'gemini')
            self.assertEqual(found['engines'][0]['model'], MODEL)
            self.assertNotIn(KEY, json.dumps(found))
            self.assertEqual(get_engine('gemini').name, f'gemini:{MODEL}:low')


class RunTests(GeminiCase):
    def test_reads_a_file_then_submits_the_verdict(self):
        engine, server = self.engine([
            call('read_files', {'ranges': [{'file': 'sources/demo/App.java', 'start': 1, 'end': 2}]}),
            call(SUBMIT, {**VERDICT, 'evidence': [{'line': 2.0}]})])
        result = engine.run_agent('PROMPT', self.tools, 5)
        self.assertEqual(json.loads(result.text)['evidence'], [{'line': 2}])
        self.assertIsInstance(json.loads(result.text)['evidence'][0]['line'], int)
        self.assertEqual(result.tool_calls, 1)
        self.assertFalse(result.exhausted_budget)
        self.assertEqual(result.usage, {'requests': 2, 'input_tokens': 120, 'cache_read_input_tokens': 80, 'output_tokens': 20})
        first, second = server.bodies
        self.assertEqual(first['generationConfig']['thinkingConfig'], {'thinkingLevel': 'LOW'})
        self.assertIn('PROMPT', first['contents'][0]['parts'][0]['text'])
        # The model's turn goes back untouched: its thought signature is required by the API.
        self.assertEqual(second['contents'][1]['parts'][0]['thoughtSignature'], 'SIG')
        answer = second['contents'][2]['parts'][0]['functionResponse']
        self.assertEqual((answer['name'], answer['id']), ('read_files', 'c-read_files'))
        self.assertIn('2\t  void load() {}', answer['response']['output'])
        finding = SimpleNamespace(evidence=[])
        self.assertEqual(dependency_paths(finding, {'attempts': [{'events': result.events}]}), ['sources/demo/App.java'])

    def test_every_file_read_stays_listed_as_a_dependency(self):
        for index in range(6):
            (self.root / f'ws/sources/demo/F{index}.java').write_text('x' * 900 + '\n' + ('y' * 900 + '\n') * 20, encoding='utf-8')
        engine, _ = self.engine([
            *[call('read_files', {'ranges': [{'file': f'sources/demo/F{i}.java', 'start': 1, 'end': 20}]}) for i in range(6)],
            call(SUBMIT, VERDICT)])
        result = engine.run_agent('P', self.tools, 9)
        paths = dependency_paths(SimpleNamespace(evidence=[]), {'attempts': [{'events': result.events}]})
        self.assertEqual(paths, [f'sources/demo/F{i}.java' for i in range(6)])
        self.assertLess(len(json.dumps(result.events)), 20000)

    def test_budget_is_never_exceeded_and_the_answer_is_then_required(self):
        read = {'ranges': [{'file': 'sources/demo/App.java', 'start': 1, 'end': 1}]}
        engine, server = self.engine([call('read_files', read), call('read_files', read), call(SUBMIT, VERDICT)])
        result = engine.run_agent('P', self.tools, 2)
        self.assertEqual(result.tool_calls, 2)
        self.assertEqual(json.loads(result.text), VERDICT)
        self.assertEqual(server.bodies[-1]['toolConfig']['functionCallingConfig'], {'mode': 'ANY', 'allowedFunctionNames': [SUBMIT]})
        self.assertNotIn('allowedFunctionNames', server.bodies[0]['toolConfig']['functionCallingConfig'])

    def test_a_model_that_keeps_reading_after_its_budget_is_stopped(self):
        read = {'ranges': [{'file': 'sources/demo/App.java', 'start': 1, 'end': 1}]}
        engine, server = self.engine(lambda path, body: call('read_files', read))
        with self.assertRaises(AuditError) as caught:
            engine.run_agent('P', self.tools, 2)
        self.assertEqual(caught.exception.tool_calls, 2)
        self.assertLessEqual(len(server.bodies), 6)

    def test_a_large_context_requires_the_answer_before_the_free_token_limit(self):
        read = {'ranges': [{'file': 'sources/demo/App.java', 'start': 1, 'end': 1}]}
        engine, server = self.engine([call('read_files', read, tokens=150_000), call(SUBMIT, VERDICT)])
        engine.run_agent('P', self.tools, 20)
        self.assertEqual(server.bodies[-1]['toolConfig']['functionCallingConfig']['allowedFunctionNames'], [SUBMIT])

    def test_paths_outside_the_workspace_are_refused(self):
        (self.root / 'secret.txt').write_text('TOP', encoding='utf-8')
        engine, server = self.engine([
            call('read_files', {'ranges': [{'file': '../secret.txt', 'start': 1, 'end': 1}]}),
            call('grep', {'pattern': 'TOP', 'path': '..'}), call('unknown_tool', {}), call(SUBMIT, VERDICT)])
        engine.run_agent('P', self.tools, 9)
        self.assertNotIn('TOP\\n', json.dumps(server.bodies[-1]))
        self.assertIn('error', server.bodies[-1]['contents'][4]['parts'][0]['functionResponse']['response'])

    def test_grep_and_find_files(self):
        engine, server = self.engine([call('grep', {'pattern': 'void load', 'path': 'sources/demo/App.java'}),
                                      call('find_files', {'pattern': 'Other'}), call(SUBMIT, VERDICT)])
        result = engine.run_agent('P', self.tools, 9)
        found = server.bodies[-1]['contents'][2]['parts'][0]['functionResponse']['response']['output']
        self.assertIn('sources/demo/App.java:2:', found)
        self.assertNotIn('Other', found)
        self.assertIn('sources/demo/Other.java', server.bodies[-1]['contents'][4]['parts'][0]['functionResponse']['response']['output'])
        self.assertEqual(result.tool_calls, 2)

    def test_search_ignores_links_that_leave_the_workspace(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'Secret.java').write_text('TOPSECRET', encoding='utf-8')
        link = self.root / 'ws/sources/link'
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(outside), str(link))
        else:
            link.symlink_to(outside, target_is_directory=True)
        engine, server = self.engine([call('grep', {'pattern': 'TOPSECRET', 'path': 'sources'}),
                                      call('read_files', {'ranges': [{'file': 'sources/link/Secret.java', 'start': 1, 'end': 1}]}),
                                      call(SUBMIT, VERDICT)])
        engine.run_agent('P', self.tools, 9)
        answers = [server.bodies[-1]['contents'][i]['parts'][0]['functionResponse']['response'] for i in (2, 4)]
        self.assertIn('0 dòng khớp', answers[0]['output'])
        self.assertIn('error', answers[1])

    def test_per_minute_limit_waits_and_continues(self):
        engine, server = self.engine([rate_limit('GenerateRequestsPerMinutePerProjectPerModel-FreeTier'),
                                      error(503, 'overloaded', 'UNAVAILABLE'), call(SUBMIT, VERDICT)])
        with patch('apk_audit.gemini_engine.time.sleep') as sleep:
            self.assertEqual(json.loads(engine.run_agent('P', self.tools, 3).text), VERDICT)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(len(server.bodies), 3)

    def test_daily_limit_stops_the_remaining_rules_at_once(self):
        engine, server = self.engine([rate_limit('GenerateRequestsPerDayPerProjectPerModel-FreeTier')])
        for _ in range(2):
            with self.assertRaisesRegex(AuditError, 'usage limit'):
                engine.run_agent('P', self.tools, 3)
        self.assertEqual(len(server.bodies), 1)

    def test_endless_per_minute_limit_gives_up(self):
        engine, server = self.engine(lambda path, body: rate_limit('PerMinute', delay='50s'))
        with patch('apk_audit.gemini_engine.time.sleep') as sleep, self.assertRaisesRegex(AuditError, 'usage limit'):
            engine.run_agent('P', self.tools, 3)
        self.assertLessEqual(sum(c.args[0] for c in sleep.call_args_list), 600)

    def test_follow_up_continues_the_same_conversation(self):
        engine, server = self.engine([call(SUBMIT, VERDICT), call(SUBMIT, VERDICT), call(SUBMIT, VERDICT)])
        first = engine.run_agent('FIRST', self.tools, 3)
        second = engine.run_agent('REPAIR', self.tools, 3, resume=first.session_id)
        self.assertEqual(second.session_id, first.session_id)
        roles = [item['role'] for item in server.bodies[1]['contents']]
        self.assertEqual(roles, ['user', 'model', 'user', 'user'])
        self.assertIn('functionResponse', server.bodies[1]['contents'][2]['parts'][0])
        self.assertIn('FIRST', json.dumps(server.bodies[1]))
        engine.close_session(first.session_id)
        with self.assertRaises(AuditError):
            engine.run_agent('AGAIN', self.tools, 3, resume=first.session_id)

    def test_rejected_schema_falls_back_to_unconstrained_answers(self):
        engine, server = self.engine([
            error(400, 'The specified schema produces a constraint that has too many states for serving.'),
            text('```json\n' + json.dumps(VERDICT) + '\n```')])
        self.assertEqual(json.loads(engine.run_agent('P', self.tools, 3).text), VERDICT)
        self.assertEqual(server.bodies[1]['toolConfig']['functionCallingConfig'], {'mode': 'AUTO'})

    def test_blocked_or_empty_answers_become_errors(self):
        for reply in ((200, {'promptFeedback': {'blockReason': 'OTHER'}}), (200, {'candidates': [{'finishReason': 'STOP'}]})):
            engine, _ = self.engine(lambda path, body, reply=reply: reply)
            with self.assertRaises(AuditError):
                engine.run_agent('P', self.tools, 3)

    def test_errors_never_contain_the_key(self):
        engine, _ = self.engine([error(403, f'Key {KEY} has no access', 'PERMISSION_DENIED')])
        with self.assertRaises(AuditError) as caught:
            engine.run_agent('P', self.tools, 3)
        self.assertNotIn(KEY, str(caught.exception))

    def test_document_mapping_offers_no_reading_tools(self):
        engine, server = self.engine([call(SUBMIT, {'decision': 'ok'})])
        result = engine.map_document('MAP', self.tools, {'type': 'object'}, timeout=5)
        self.assertEqual((json.loads(result.text), result.tool_calls, result.exhausted_budget), ({'decision': 'ok'}, 0, False))
        self.assertEqual([d['name'] for d in server.bodies[0]['tools'][0]['functionDeclarations']], [SUBMIT])

    def test_full_audit_runs_one_rule_at_a_time_and_never_writes_the_key(self):
        from apk_audit.pipeline import run
        busy, most = [], []

        def reply(path, body):
            busy.append(1)
            most.append(len(busy))
            rule_id = json.loads(body['contents'][0]['parts'][0]['text'].split('\n\n', 1)[1].split('\n', 1)[0])['rule_id']
            busy.pop()
            return call(SUBMIT, {'rule_id': rule_id, 'status': 'UNKNOWN', 'evidence': [], 'claims': [], 'reasoning': 'thiếu căn cứ',
                                 'hint': '', 'marketing_summary': '', 'screen_report': {'load': '', 'show': '', 'requirements': [], 'loads': []}})
        self.engine(reply)
        out = self.root / 'out'
        report = run(Path(__file__).parent.parent / 'examples/workspace', out=out, engine='gemini', workers=6,
                     cache_dir=self.root / 'cache', trace=True)
        self.assertGreater(report['summary']['agent'], 0)
        self.assertEqual(max(most), 1)
        written = [p for base in (out, self.root / 'cache') for p in base.rglob('*') if p.is_file()]
        self.assertTrue(written)
        self.assertFalse([p for p in written if KEY.encode() in p.read_bytes()])


if __name__ == '__main__':
    unittest.main()
