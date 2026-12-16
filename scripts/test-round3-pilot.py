"""Fake-server tests for the round 3 runner. Never touches a real endpoint.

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
spec = importlib.util.spec_from_file_location('r3', here / 'round3-pilot.py')
r3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r3)
live = r3.live
live.BUDGET_MIRROR = None  # tests never write outside their temp dirs
SUITE = {c['id']: c for c in json.loads((live.ROOT / 'fixtures/golden/round2-suite.json').read_text())['cases']}
HEAD = 'a' * 40


def answer(case, keep_confidence):
    c = SUITE[case]
    assertions = [dict(id=f['id'], subject=f['subject'], predicate=f['relation'], object=f['value'],
                       times=dict(event_ms=f['event_ms'], record_ms=f['recorded_ms'],
                                  interpretation_ms=f['interpreted_ms']),
                       provenance=dict(asserted_by=f['by'], method=f['method'], evidence=f['evidence']),
                       uncertainty={'kind': 'confidence', 'permille': f['confidence_permille']}
                       if keep_confidence and f['confidence_permille'] is not None else {'kind': 'unknown'})
                  for f in c['facts']]
    answers = lambda task: {q['id']: q['expected'] for q in c['questions'] if q['task'] == task}
    return json.dumps(dict(reconstruction=assertions, comprehension=answers('comprehension'),
                           application=answers('application')))


class Fake:
    """A receiver that copies the schema example: it keeps confidences only under neutral wording
    or when the message already has the answer's shape."""

    def __init__(self, malformed=False):
        self.posts, self.malformed = [], malformed
        fake = self
        questions = {json.dumps([q['prompt'] for q in c['questions']]): case for case, c in SUITE.items()}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'data': [{'id': r3.A}, {'id': r3.B}]}).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                fake.posts.append(body)
                text = body['messages'][0]['content']
                asked = json.loads(text.split('Questions: ', 1)[1].split('\n', 1)[0])
                case = questions[json.dumps([q['prompt'] for q in asked])]
                keep = 'UNCERTAINTY' in text or '{"assertions":' in text.split('MESSAGE:\n', 1)[1]
                reply = '{}' if fake.malformed else answer(case, keep)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({
                    'model': '/home/someone/models/x.gguf',
                    'choices': [{'message': {'content': reply}, 'finish_reason': 'stop'}],
                    'usage': {'prompt_tokens': 7, 'completion_tokens': 2}}).encode())

        self.server = HTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        port = self.server.server_address[1]
        self.client = live.Client(f'http://127.0.0.1:{port}', ('127.0.0.1', port), 5)


class Round3Tests(unittest.TestCase):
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

    def test_plan_is_every_combination_once_and_contains_the_check_stage(self):
        cal, full = r3.plan('calibration'), r3.plan('main')
        self.assertEqual((len(cal), len(full)), (48, 144))
        self.assertEqual(len({c['call_id'] for c in full}), 144)
        self.assertLessEqual({c['call_id'] for c in cal}, {c['call_id'] for c in full})
        self.assertEqual([c['model'] for c in full], [r3.A] * 72 + [r3.B] * 72)

    def test_full_fake_run_applies_both_rules(self):
        fake = self.fake()
        with self.assertRaises(live.Refused):
            r3.run(fake.client, self.tmp, 'main', HEAD)
        self.assertEqual(len(fake.posts), 0)
        self.assertEqual(r3.run(fake.client, self.tmp, 'calibration', HEAD), 48)
        self.assertEqual(r3.run(fake.client, self.tmp, 'main', HEAD), 144)
        self.assertEqual(r3.run(fake.client, self.tmp, 'main', HEAD), 144)
        self.assertEqual(len(fake.posts), 144)  # nothing is sent twice
        self.assertNotIn('/home/', (self.tmp / 'ledger.jsonl').read_text())
        rows = r3.score(r3.r2.replay_lines(self.tmp))
        verdict = r3.decide(rows)
        self.assertTrue(verdict['schema_example'].startswith('confirmed'), verdict)
        self.assertTrue(verdict['json'].startswith('no JSON advantage'), verdict)
        out = self.tmp.parent / 'replay.jsonl'
        self.assertEqual(r3.r2.export(self.tmp, out), 144)

    def test_malformed_check_stage_blocks_the_main_stage(self):
        fake = self.fake(malformed=True)
        r3.run(fake.client, self.tmp, 'calibration', HEAD)
        with self.assertRaisesRegex(live.Refused, 'well-formed'):
            r3.run(fake.client, self.tmp, 'main', HEAD)
        self.assertEqual(len(fake.posts), 48)

    def test_another_head_cannot_resume(self):
        fake = self.fake()
        r3.run(fake.client, self.tmp, 'calibration', HEAD)
        with self.assertRaises(live.Refused):
            r3.run(fake.client, self.tmp, 'main', 'b' * 40)
        self.assertEqual(len(fake.posts), 48)

    def test_state_is_separate_and_live_needs_flags(self):
        self.assertEqual(live.RUN_DIR.name, 'round3-pilot')
        self.assertEqual(r3.main(['run', '--stage', 'calibration']), 1)
        self.assertEqual(r3.main(['run', '--live', '--stage', 'calibration']), 1)
        self.assertEqual(r3.r2.MAX_CALLS, 144)


if __name__ == '__main__':
    unittest.main()
