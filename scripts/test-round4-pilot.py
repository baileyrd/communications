"""Fake-server tests for the round 4 runner. Never touches a real endpoint.

Needs `cargo build --release --locked --manifest-path round3/Cargo.toml`, which CI runs first.
"""
import importlib.util
import json
import pathlib
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

here = pathlib.Path(__file__).parent
spec = importlib.util.spec_from_file_location('r4', here / 'round4-pilot.py')
r4 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r4)
live, r2 = r4.live, r4.r2
live.BUDGET_MIRROR = None  # tests never write outside their temp dirs
SUITE = {c['id']: c for c in json.loads(r4.SUITE.read_text())['cases']}
HEAD = 'a' * 40


def answer(case):
    c = SUITE[case]
    assertions = [dict(id=f['id'], subject=f['subject'], predicate=f['relation'], object=f['value'],
                       times=dict(event_ms=f['event_ms'], record_ms=f['recorded_ms'],
                                  interpretation_ms=f['interpreted_ms']),
                       provenance=dict(asserted_by=f['by'], method=f['method'], evidence=f['evidence']),
                       uncertainty={'kind': 'confidence', 'permille': f['confidence_permille']}
                       if f['confidence_permille'] is not None else {'kind': 'unknown'})
                  for f in c['facts']]
    answers = lambda task: {q['id']: q['expected'] for q in c['questions'] if q['task'] == task}
    return json.dumps(dict(reconstruction=assertions, comprehension=answers('comprehension'),
                           application=answers('application')))


class Fake:
    """Answers correctly; low reasoning effort uses fewer output tokens unless `flat_effort`."""

    def __init__(self, malformed=False, flat_effort=False):
        self.posts, self.malformed = [], malformed
        fake = self
        questions = {json.dumps([q['prompt'] for q in c['questions']]): case for case, c in SUITE.items()}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'data': [{'id': r4.A}, {'id': r4.B}]}).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                fake.posts.append(body)
                text = body['messages'][0]['content']
                asked = json.loads(text.split('Questions: ', 1)[1].split('\n', 1)[0])
                case = questions[json.dumps([q['prompt'] for q in asked])]
                low = body.get('chat_template_kwargs', {}).get('reasoning_effort') == 'low' and not flat_effort
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({
                    'model': '/home/someone/models/x.gguf',
                    'choices': [{'message': {'content': '{}' if fake.malformed else answer(case)},
                                 'finish_reason': 'stop'}],
                    'usage': {'prompt_tokens': 7, 'completion_tokens': 100 if low else 1000}}).encode())

        self.server = HTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        port = self.server.server_address[1]
        self.client = live.Client(f'http://127.0.0.1:{port}', ('127.0.0.1', port), 5)


class Round4Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()) / 'run'
        self.fakes = []
        self.addCleanup(subprocess.run, ['rm', '-rf', str(self.tmp.parent)])

    def tearDown(self):
        for f in self.fakes:
            f.server.shutdown()
            f.server.server_close()

    def fake(self, **k):
        self.fakes.append(Fake(**k))
        return self.fakes[-1]

    def test_plan_is_every_call_once_under_the_cap(self):
        cal, full = r4.plan('calibration'), r4.plan('main')
        self.assertEqual((len(cal), len(full)), (20, 60))
        self.assertEqual(len({c['call_id'] for c in full}), 60)
        self.assertLessEqual({c['call_id'] for c in cal}, {c['call_id'] for c in full})
        self.assertEqual([c['model'] for c in full], [r4.A] * 48 + [r4.B] * 12)
        self.assertLessEqual(len(full), r4.MAX_CALLS)
        self.assertLessEqual(r4.MAX_CALLS, 100)  # the approved ceiling

    def test_schema_accepts_the_expected_answer_for_every_case(self):
        for case in r4.CASES:
            schema, reply = r4.answer_schema(case), json.loads(answer(case))
            self.assertEqual(set(schema['properties']), set(reply))
            for task in ('comprehension', 'application'):
                self.assertEqual(set(schema['properties'][task]['properties']), set(reply[task]))
            self.assertEqual(len(schema['properties']['reconstruction']['items']['required']), 7)

    def test_variants_change_only_the_body(self):
        extras = {v: r4.body_extras(dict(case='dock-pumps', variant=v)) for v in r4.VARIANTS[r4.A]}
        self.assertEqual(set(extras['structured']), {'response_format'})
        self.assertEqual(extras['low'], {'chat_template_kwargs': {'reasoning_effort': 'low'}})
        self.assertEqual(extras['high'], {'chat_template_kwargs': {'reasoning_effort': 'high'}})
        self.assertEqual(set(extras['structured_low']), {'response_format', 'chat_template_kwargs'})

    def test_full_fake_run_applies_the_rules_and_never_resends(self):
        fake = self.fake()
        with self.assertRaises(live.Refused):
            r4.run(fake.client, self.tmp, 'main', HEAD)
        self.assertEqual(len(fake.posts), 0)
        self.assertEqual(r4.run(fake.client, self.tmp, 'calibration', HEAD), 20)
        self.assertEqual(r4.run(fake.client, self.tmp, 'main', HEAD), 60)
        self.assertEqual(r4.run(fake.client, self.tmp, 'main', HEAD), 60)
        self.assertEqual(len(fake.posts), 60)
        self.assertEqual(sum('response_format' in p for p in fake.posts), 36)
        self.assertNotIn('/home/', (self.tmp / 'ledger.jsonl').read_text())
        rows = r4.r3.score(r2.replay_lines(self.tmp))
        verdict = r4.decide(rows)
        self.assertTrue(verdict['effort'].startswith('worthwhile'), verdict)
        self.assertEqual(r2.export(self.tmp, self.tmp.parent / 'replay.jsonl'), 60)

    def test_malformed_check_stage_blocks_the_main_stage(self):
        fake = self.fake(malformed=True)
        r4.run(fake.client, self.tmp, 'calibration', HEAD)
        with self.assertRaisesRegex(live.Refused, 'well-formed'):
            r4.run(fake.client, self.tmp, 'main', HEAD)
        self.assertEqual(len(fake.posts), 20)

    def test_an_effort_setting_with_no_effect_blocks_the_main_stage(self):
        fake = self.fake(flat_effort=True)
        r4.run(fake.client, self.tmp, 'calibration', HEAD)
        with self.assertRaisesRegex(live.Refused, 'no effect'):
            r4.run(fake.client, self.tmp, 'main', HEAD)

    def test_another_head_cannot_resume(self):
        fake = self.fake()
        r4.run(fake.client, self.tmp, 'calibration', HEAD)
        with self.assertRaises(live.Refused):
            r4.run(fake.client, self.tmp, 'main', 'b' * 40)
        self.assertEqual(len(fake.posts), 20)

    def test_state_is_separate_and_live_needs_flags(self):
        self.assertEqual(live.RUN_DIR.name, 'round4-pilot')
        self.assertEqual(r4.main(['run', '--stage', 'calibration']), 1)
        self.assertEqual(r4.main(['run', '--live', '--stage', 'calibration']), 1)


if __name__ == '__main__':
    unittest.main()
