"""Fake-server tests for the live pilot runner. Never touches a real endpoint."""
import importlib.util
import json
import pathlib
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

spec = importlib.util.spec_from_file_location('live', pathlib.Path(__file__).with_name('live-pilot.py'))
live = importlib.util.module_from_spec(spec)
spec.loader.exec_module(live)

MODELS = {'data': [{'id': live.MODEL_A}, {'id': live.MODEL_B}, {'id': 'other'}]}


class Fake:
    """Local HTTP server; `mode` picks the chat behaviour."""

    def __init__(self, mode='ok', models=MODELS):
        self.mode, self.models, self.posts = mode, models, []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(fake.models).encode())

            def do_POST(self):
                fake.posts.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                if fake.mode == 'redirect':
                    self.send_response(302)
                    self.send_header('Location', 'http://example.invalid/')
                    self.end_headers()
                    return
                if fake.mode == 'slow':
                    time.sleep(1.5)
                body = {'ok': {'model': 'm', 'choices': [{'message': {'content': '{}'}}],
                               'usage': {'prompt_tokens': 7, 'completion_tokens': 2}},
                        'nousage': {'choices': [{'message': {'content': '{}'}}]},
                        'garbage': {'nope': 1}}.get(fake.mode, {})
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(json.dumps(body).encode())
                except BrokenPipeError:  # client gave up (timeout test)
                    pass

        self.server = HTTPServer(('127.0.0.1', 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.allowed = ('127.0.0.1', self.port)
        self.url = f'http://127.0.0.1:{self.port}'

    def client(self, timeout=5):
        return live.Client(self.url, self.allowed, timeout)

    def close(self):
        self.server.shutdown()


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.fakes = []

    def tearDown(self):
        for f in self.fakes:
            f.close()

    def fake(self, *a, **k):
        f = Fake(*a, **k)
        self.fakes.append(f)
        return f

    def calls(self, n=None):
        c = live.plan(['conflict'], 1)
        return c if n is None else c[:n]

    def test_plan_matches_approved_budget(self):
        calls = live.plan()
        self.assertEqual((len(calls), sum(c['role'] == 'sender' for c in calls)), (150, 30))
        self.assertEqual(len({c['call_id'] for c in calls}), 150)
        self.assertEqual(calls, live.plan())

    def test_endpoint_allowlist(self):
        live.parse_endpoint(live.DEFAULT_ENDPOINT)
        for bad in ['https://192.168.10.104:8080', 'http://192.168.10.104:8081', 'http://192.168.10.120:8080',
                    'http://u:p@192.168.10.104:8080', 'http://192.168.10.104:8080/x', 'http://localhost:8080',
                    'http://192.168.10.104:8080?a=1']:
            with self.assertRaises(live.Refused, msg=bad):
                live.parse_endpoint(bad)

    def test_no_network_without_live_flag_or_reviewed_head(self):
        self.assertEqual(live.main(['plan']), 0)
        self.assertEqual(live.main(['discover']), 1)
        self.assertEqual(live.main(['run', '--live']), 1)
        self.assertFalse(live.RUN_DIR.exists())

    def test_discover_requires_both_exact_models(self):
        f = self.fake(models={'data': [{'id': live.MODEL_A}]})
        with self.assertRaises(live.Refused):
            live.discover(f.client(), self.tmp / 'd')
        ok = self.fake()
        ident = live.discover(ok.client(), self.tmp / 'e')
        self.assertEqual(set(ident['models']), {live.MODEL_A, live.MODEL_B})
        self.assertFalse(ident['models'][live.MODEL_A]['pinned'])  # alias-only, never claimed pinned

    def test_full_group_runs_serially_and_exports_for_scoring(self):
        f = self.fake('ok')
        n = live.run(f.client(), self.tmp / 'r', self.calls(5))
        self.assertEqual((n, len(f.posts)), (5, 5))
        self.assertFalse((self.tmp / 'r/run.lock').exists())
        self.assertEqual(f.posts[0]['model'], live.MODEL_A)
        self.assertEqual({p['model'] for p in f.posts[1:]}, {live.MODEL_B})
        self.assertNotIn('expected', json.dumps(f.posts))  # expected answers stay local
        self.assertEqual(live.run(f.client(), self.tmp / 'r', self.calls(5)), 5)  # resume: no re-send
        self.assertEqual(len(f.posts), 5)
        dest = self.tmp / 'replay.jsonl'
        self.assertEqual(live.export(self.tmp / 'r', dest), 5)
        row = json.loads(dest.read_text().splitlines()[0])
        self.assertEqual((row['origin'], row['metrics']['actual_input_tokens'], row['metrics']['cost_usd']),
                         ('imported_real', 7, None))
        self.assertTrue(row['metrics']['model_revision'].startswith('alias-only:'))
        if live.PROBE.exists():
            subprocess.run([str(live.PROBE), 'golden', 'replay', str(dest), str(self.tmp / 'o.jsonl'),
                            str(self.tmp / 'o.csv')], check=True, capture_output=True)

    def test_cap_holds_across_resumes(self):
        f = self.fake('ok')
        with self.assertRaises(live.Refused):
            live.run(f.client(), self.tmp / 'c', self.calls(5), cap=3)
        with self.assertRaises(live.Refused):
            live.run(f.client(), self.tmp / 'c', self.calls(5), cap=3)
        self.assertEqual(len(f.posts), 3)

    def test_timeout_is_uncertain_not_retried_and_blocks_resume(self):
        f = self.fake('slow')
        with self.assertRaises(live.Refused):
            live.run(f.client(timeout=0.3), self.tmp / 't', self.calls(2))
        self.assertEqual(len(f.posts), 1)
        with self.assertRaises(live.Refused):
            live.run(self.fake('ok').client(), self.tmp / 't', self.calls(2))
        self.assertEqual(live.Ledger(self.tmp / 't/ledger.jsonl').attempts, 1)

    def test_crash_with_intent_only_refuses_resume(self):
        d = self.tmp / 'x'
        d.mkdir()
        live.Ledger(d / 'ledger.jsonl').append({'kind': 'intent', 'call_id': 'live/AB/conflict/0/sender'})
        f = self.fake('ok')
        with self.assertRaises(live.Refused):
            live.run(f.client(), d, self.calls(2))
        self.assertEqual(f.posts, [])

    def test_duplicate_ids_in_ledger_refused(self):
        led = live.Ledger(self.tmp / 'l.jsonl')
        for _ in range(2):
            led.append({'kind': 'intent', 'call_id': 'a'})
        with self.assertRaises(live.Refused):
            led.check_resumable()

    def test_redirect_is_error_and_not_followed(self):
        f = self.fake('redirect')
        live.run(f.client(), self.tmp / 'rd', self.calls(2))
        out = live.Ledger(self.tmp / 'rd/ledger.jsonl').of('outcome')
        self.assertTrue(all(o['status'] == 'error' and 'redirect' in o['error'] for o in out))
        self.assertEqual(len(f.posts), 2)  # no follow-up request to the Location

    def test_invalid_and_usage_less_responses_are_retained_as_unknown(self):
        for mode, status in [('garbage', 'error'), ('nousage', 'ok')]:
            f = self.fake(mode)
            d = self.tmp / mode
            live.run(f.client(), d, self.calls(1))
            out = live.Ledger(d / 'ledger.jsonl').of('outcome')[0]
            self.assertEqual((out['status'], out['usage']), (status, {}))
            live.export(d, d / 'replay.jsonl')
            m = json.loads((d / 'replay.jsonl').read_text())['metrics']
            self.assertIsNone(m['actual_input_tokens'])
            self.assertIsNone(m['usage_evidence'])

    def test_concurrent_owner_is_refused_before_any_state_is_read(self):
        f = self.fake('ok')
        with live.owned(self.tmp / 'o'):
            with self.assertRaises(live.Refused):
                live.run(f.client(), self.tmp / 'o', self.calls(1))
            with self.assertRaises(live.Refused):
                live.discover(f.client(), self.tmp / 'o')
        self.assertEqual(f.posts, [])
        live.run(f.client(), self.tmp / 'o', self.calls(1))  # released after the owner exits

    def test_changed_model_identity_blocks_resume(self):
        f = self.fake('ok')
        live.run(f.client(), self.tmp / 'i', self.calls(1))
        f.models = {'data': [{'id': live.MODEL_A, 'digest': 'new'}, {'id': live.MODEL_B}]}
        with self.assertRaisesRegex(live.Refused, 'model identity changed'):
            live.run(f.client(), self.tmp / 'i', self.calls(1))  # same plan: only identity differs
        self.assertEqual(len(f.posts), 1)

    def test_export_keeps_unfinished_intent_and_leaves_end_to_end_null(self):
        f = self.fake('ok')
        live.run(f.client(), self.tmp / 'u', self.calls(1))
        live.Ledger(self.tmp / 'u/ledger.jsonl').append(
            {'kind': 'intent', 'call_id': self.calls()[1]['call_id'], 'request_sha256': 'x'})
        dest = self.tmp / 'u/replay.jsonl'
        self.assertEqual(live.export(self.tmp / 'u', dest), 2)
        rows = [json.loads(line) for line in dest.read_text().splitlines()]
        self.assertIn('unfinished', rows[1]['metrics']['trial_error'])
        self.assertTrue(all(r['metrics']['end_to_end_latency_ms'] is None for r in rows))

    def test_changed_plan_needs_new_directory(self):
        f = self.fake('ok')
        live.run(f.client(), self.tmp / 'm', self.calls(1))
        with self.assertRaises(live.Refused):
            live.run(f.client(), self.tmp / 'm', self.calls(2))


if __name__ == '__main__':
    unittest.main()
