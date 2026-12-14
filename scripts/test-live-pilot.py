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

live.BUDGET_MIRROR = None  # tests never write outside their temp dirs unless a test opts in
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
        def state():  # a checkout that has run discovery or a pilot already holds real state
            return {p.name: p.read_bytes() for p in live.RUN_DIR.glob('*')} if live.RUN_DIR.exists() else None
        before = state()
        self.assertEqual(live.main(['plan']), 0)
        self.assertEqual(live.main(['discover']), 1)
        self.assertEqual(live.main(['run', '--live']), 1)
        self.assertEqual(state(), before)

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
            out = self.tmp / f'{mode}-replay.jsonl'
            live.export(d, out)
            m = json.loads(out.read_text())['metrics']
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
        dest = self.tmp / 'u-replay.jsonl'
        self.assertEqual(live.export(self.tmp / 'u', dest), 2)
        rows = [json.loads(line) for line in dest.read_text().splitlines()]
        self.assertIn('unfinished', rows[1]['metrics']['trial_error'])
        self.assertTrue(all(r['metrics']['end_to_end_latency_ms'] is None for r in rows))

    def test_provider_metadata_is_not_verified_identity_and_only_a_digest_is_a_pin_candidate(self):
        sha = 'a' * 64
        none = (None, False)
        cases = [({'id': 'x', 'quantization': 'Q4_K_M'}, none),
                 ({'id': 'x', 'digest': None}, none), ({'id': 'x', 'digest': ''}, none),
                 ({'id': 'x', 'revision': ''}, none), ({'id': 'x', 'revision': None}, none),
                 ({'id': 'x', 'revision': 'has space'}, none), ({'id': 'x', 'digest': 'abc'}, none),
                 ({'id': 'x', 'sha256': 'Z' * 64}, none), ({'id': 'x', 'digest': 7}, none),
                 ({'id': 'x', 'digest': sha, 'quantization': 'Q4'}, (f'provider-digest:{sha}', True)),
                 ({'id': 'x', 'digest': 'sha256:' + sha}, (f'provider-digest:sha256:{sha}', True)),
                 ({'id': 'x', 'sha256': sha}, (f'provider-sha256:{sha}', True)),
                 ({'id': 'x', 'revision': 'main'}, ('provider-revision-label:main', False))]  # may be mutable
        for entry, expected in cases:
            self.assertEqual(live.model_identity(entry), expected, entry)
        listing = json.dumps({'data': [{'id': live.MODEL_A, 'revision': 'main'}, {'id': live.MODEL_B, 'digest': sha}]})
        got = live.verify_models(listing.encode())
        self.assertEqual((got[live.MODEL_A]['pinned'], got[live.MODEL_B]['pinned']), (False, True))
        self.assertFalse(any(m['independently_verified'] for m in got.values()))

    def test_export_preserves_the_actual_provider_identifier_or_reports_alias_only(self):
        sha = 'b' * 64
        f = self.fake('ok', models={'data': [{'id': live.MODEL_A, 'revision': 'main', 'quantization': 'Q4'},
                                             {'id': live.MODEL_B, 'digest': sha}]})
        live.run(f.client(), self.tmp / 'p', self.calls(5))
        live.export(self.tmp / 'p', self.tmp / 'out.jsonl')
        rows = [json.loads(line) for line in (self.tmp / 'out.jsonl').read_text().splitlines()]
        revisions = {r['metrics']['model']: r['metrics']['model_revision'] for r in rows}
        self.assertEqual(revisions, {live.MODEL_A: 'provider-revision-label:main', live.MODEL_B: f'provider-digest:{sha}'})
        g = self.fake('ok', models={'data': [{'id': live.MODEL_A, 'quantization': 'Q4'}, {'id': live.MODEL_B}]})
        live.run(g.client(), self.tmp / 'q', self.calls(5))
        live.export(self.tmp / 'q', self.tmp / 'out2.jsonl')
        rows = [json.loads(line) for line in (self.tmp / 'out2.jsonl').read_text().splitlines()]
        self.assertTrue(all(r['metrics']['model_revision'] == 'alias-only:' + r['metrics']['model'] for r in rows))

    def test_export_refuses_targets_that_alias_pilot_state_and_leaves_it_unchanged(self):
        f = self.fake('ok')
        run = self.tmp / 'e'
        live.run(f.client(), run, self.calls(3))
        live.BUDGET_MIRROR = self.tmp / 'mirror' / 'highwater.json'
        live.Ledger(run / 'ledger.jsonl')  # state is complete; mirror written below
        live._atomic_write(live.BUDGET_MIRROR, (run / 'highwater.json').read_text())
        try:
            files = ['ledger.jsonl', 'manifest.json', 'models.json', 'highwater.json']
            before = {n: (run / n).read_bytes() for n in files}
            mirror_before = live.BUDGET_MIRROR.read_bytes()
            (self.tmp / 'link.jsonl').symlink_to(run / 'ledger.jsonl')
            (self.tmp / 'dirlink').symlink_to(run)
            existing = self.tmp / 'existing.jsonl'
            existing.write_text('keep')
            targets = [run / n for n in files] + [live.BUDGET_MIRROR, self.tmp / 'link.jsonl',
                                                  self.tmp / 'dirlink' / 'ledger.jsonl', run / 'fresh.jsonl',
                                                  existing, self.tmp / 'dangling.jsonl']
            (self.tmp / 'dangling.jsonl').symlink_to(self.tmp / 'nowhere')
            for target in targets:
                with self.assertRaises(live.Refused, msg=str(target)):
                    live.export(run, target)
            self.assertEqual({n: (run / n).read_bytes() for n in files}, before)
            self.assertEqual(live.BUDGET_MIRROR.read_bytes(), mirror_before)
            self.assertEqual(existing.read_text(), 'keep')
            self.assertFalse((run / 'run.lock').exists())
            fresh = self.tmp / 'fresh-export.jsonl'
            self.assertGreater(live.export(run, fresh), 0)  # a new file elsewhere still works
            with self.assertRaises(live.Refused):
                live.export(run, fresh)  # and is never overwritten
        finally:
            live.BUDGET_MIRROR = None

    def test_metadata_read_cap_matches_the_documented_ten(self):
        self.assertEqual(live.MAX_METADATA_READS, 10)
        self.assertIn('max 10 per run directory', (live.ROOT / 'docs/LIVE-PILOT.md').read_text())
        f = self.fake('ok')
        for _ in range(10):
            live.discover(f.client(), self.tmp / 'cap')
        with self.assertRaises(live.Refused):
            live.discover(f.client(), self.tmp / 'cap')

    def test_changed_plan_needs_new_directory(self):
        f = self.fake('ok')
        live.run(f.client(), self.tmp / 'm', self.calls(1))
        with self.assertRaises(live.Refused):
            live.run(f.client(), self.tmp / 'm', self.calls(2))


class CliTests(unittest.TestCase):
    """discover -> run -> resume through main() against a fake backend in a throwaway git repo."""

    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.git('init', '-q')
        self.git('config', 'user.email', 't@example.invalid')
        self.git('config', 'user.name', 't')
        (self.repo / 'src.txt').write_text('reviewed\n')
        self.git('add', '-A')
        self.git('commit', '-qm', 'reviewed')
        self.head = self.git('rev-parse', 'HEAD').strip()
        self.fake = Fake('ok')
        self.saved = {k: getattr(live, k) for k in ('ROOT', 'RUN_DIR', 'ALLOWED', 'MAX_CALLS', 'plan', 'build_probe', 'PROBE', 'BUDGET_MIRROR')}
        live.ROOT, live.RUN_DIR = self.repo, self.repo / 'docs/results/live-pilot'
        live.ALLOWED = self.fake.allowed
        calls = live.plan(['conflict'], 1)[:6]
        live.plan = lambda *a, **k: calls
        self.builds = []
        live.build_probe = lambda: self.builds.append(1)
        self.argv = ['run', '--live', '--reviewed-head', self.head, '--endpoint', self.fake.url]

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(live, k, v)
        self.fake.close()

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.repo, capture_output=True, text=True, check=True).stdout

    def attempts(self):
        return live.Ledger(live.RUN_DIR / 'ledger.jsonl').attempts

    def test_discover_run_resume_keeps_attempt_count_with_own_state_present(self):
        self.assertEqual(live.main(['discover', '--live', '--endpoint', self.fake.url]), 0)
        live.MAX_CALLS = 4
        self.assertEqual(live.main(self.argv), 1)  # cap stops it mid-plan
        self.assertEqual((self.attempts(), len(self.fake.posts)), (4, 4))
        self.assertIn('ledger.jsonl', self.git('status', '--porcelain', '-uall'))  # own state is untracked now
        live.MAX_CALLS = 6
        self.assertEqual(live.main(self.argv), 0)  # resume passes the gate and does not repeat calls
        self.assertEqual((self.attempts(), len(self.fake.posts)), (6, 6))
        self.assertEqual(live.main(self.argv), 0)  # nothing left to send
        self.assertEqual(len(self.fake.posts), 6)
        self.assertEqual(len(live.Ledger(live.RUN_DIR / 'ledger.jsonl').of('session')), 3)
        self.assertTrue(self.builds)

    def refused(self, argv=None):
        before = len(self.fake.posts)
        self.assertEqual(live.main(argv or self.argv), 1)
        self.assertEqual(len(self.fake.posts), before)

    def test_source_changes_are_rejected_before_any_call_or_build(self):
        (self.repo / 'src.txt').write_text('edited\n')
        self.refused()
        self.git('checkout', '--', 'src.txt')
        (self.repo / 'stray.txt').write_text('x')
        self.refused()
        (self.repo / 'stray.txt').unlink()
        self.refused(['run', '--live', '--reviewed-head', '0' * 40, '--endpoint', self.fake.url])
        self.assertEqual(self.builds, [])
        self.assertEqual(live.main(self.argv), 0)  # the same tree is accepted once clean

    def test_state_files_cannot_reset_or_shrink_the_committed_budget(self):
        live.MAX_CALLS = 3
        live.main(self.argv)
        self.git('add', '-A')
        self.git('commit', '-qm', 'ledger')
        head = self.git('rev-parse', 'HEAD').strip()
        argv = ['run', '--live', '--reviewed-head', head, '--endpoint', self.fake.url]
        ledger = live.RUN_DIR / 'ledger.jsonl'
        kept = ledger.read_bytes()
        ledger.write_bytes(kept[: len(kept) // 2])
        self.refused(argv)
        ledger.unlink()
        self.refused(argv)
        ledger.write_bytes(kept)
        (live.RUN_DIR / 'manifest.json').write_text('{}')
        self.refused(argv)
        self.git('checkout', '--', 'docs')
        live.MAX_CALLS = 6
        self.assertEqual(live.main(argv), 0)
        self.assertEqual((self.attempts(), len(self.fake.posts)), (6, 6))

    def test_untracked_manifest_without_ledger_is_refused(self):
        live.MAX_CALLS = 2
        live.main(self.argv)
        (live.RUN_DIR / 'ledger.jsonl').unlink()
        self.refused()

    def test_changed_request_rendering_is_refused_on_resume(self):
        live.MAX_CALLS = 2
        live.main(self.argv)
        real = live.request_bytes
        live.request_bytes = lambda case, arm: real(case, arm) + b' '
        try:
            live.MAX_CALLS = 6
            self.refused()
        finally:
            live.request_bytes = real

    def test_uncommitted_ledger_truncation_is_detected(self):
        live.MAX_CALLS = 2
        live.main(self.argv)
        ledger = live.RUN_DIR / 'ledger.jsonl'
        ledger.write_bytes(b'')  # manifest kept, ledger emptied: previously reset the budget
        self.refused()
        live.MAX_CALLS = 6
        self.refused()
        self.assertEqual(len(self.fake.posts), 2)

    def test_rewritten_ledger_with_same_length_is_detected(self):
        live.MAX_CALLS = 2
        live.main(self.argv)
        ledger = live.RUN_DIR / 'ledger.jsonl'
        lines = ledger.read_bytes().split(b'\n')
        lines[-2] = lines[-2].replace(b'"intent"', b'"intenT"') if b'"intent"' in lines[-2] else lines[-2] + b' '
        ledger.write_bytes(b'\n'.join(lines))
        live.MAX_CALLS = 6
        self.refused()

    def test_out_of_tree_mirror_survives_losing_the_whole_run_directory(self):
        live.BUDGET_MIRROR = pathlib.Path(tempfile.mkdtemp()) / 'highwater.json'
        try:
            live.MAX_CALLS = 2
            live.main(self.argv)
            self.assertTrue(live.BUDGET_MIRROR.exists())
            import shutil
            shutil.rmtree(live.RUN_DIR)
            live.MAX_CALLS = 6
            self.refused()
        finally:
            live.BUDGET_MIRROR = None

    def seeded(self, calls=2, mirror=True):
        live.BUDGET_MIRROR = (pathlib.Path(tempfile.mkdtemp()) / 'highwater.json') if mirror else None
        live.MAX_CALLS = calls
        live.main(self.argv)
        live.MAX_CALLS = 6

    def mark(self):
        return json.loads((live.RUN_DIR / 'highwater.json').read_text())

    def test_missing_run_dir_checkpoint_fails_closed(self):
        self.seeded()
        (live.RUN_DIR / 'highwater.json').unlink()
        self.refused()

    def test_missing_mirror_fails_closed_until_adopt_recreates_it(self):
        self.seeded(calls=2)
        live.BUDGET_MIRROR.unlink()  # e.g. the run directory was carried to another machine
        self.refused()  # never silently optional
        self.assertEqual(live.main(['adopt']), 0)
        self.assertTrue(live.BUDGET_MIRROR.exists())
        self.assertEqual(live.main(self.argv), 0)
        self.assertEqual(len(self.fake.posts), 6)

    def test_unreadable_or_inconsistent_checkpoint_fails_closed(self):
        self.seeded()
        hw = live.RUN_DIR / 'highwater.json'
        good = hw.read_text()
        for bad in ['{not json', json.dumps({**self.mark(), 'attempts': 0}),
                    json.dumps({**self.mark(), 'unresolved': 3}), json.dumps({'records': 1})]:
            hw.write_text(bad)
            self.refused()
        hw.write_text(good)
        self.assertEqual(live.main(self.argv), 0)

    def test_edit_to_an_earlier_row_breaks_the_chain(self):
        self.seeded(calls=3)
        ledger = live.RUN_DIR / 'ledger.jsonl'
        lines = ledger.read_bytes().split(b'\n')
        first = json.loads(lines[0])
        first['at'] = 0  # an early row rewritten; the tail and the last-row hash are untouched
        lines[0] = json.dumps(first, sort_keys=True, separators=(',', ':')).encode()
        ledger.write_bytes(b'\n'.join(lines))
        self.refused()

    def test_uncertainty_is_part_of_the_checkpoint_and_blocks_resume(self):
        self.fake.mode = 'slow'
        live.MAX_CALLS = 6
        saved, live.TIMEOUT_S = live.TIMEOUT_S, 0.3
        try:
            live.main(self.argv)
        finally:
            live.TIMEOUT_S = saved
        self.assertEqual((self.mark()['uncertain'], self.mark()['unresolved']), (1, 0))
        self.fake.mode = 'ok'
        self.refused()

    def test_crash_after_checkpoint_before_ledger_line_is_rolled_forward_and_refuses_resume(self):
        self.seeded(calls=1)
        before = live.Ledger(live.RUN_DIR / 'ledger.jsonl').attempts
        real = live.Ledger._write_line

        def boom(self, data):
            if b'"kind":"intent"' not in data:
                return real(self, data)
            raise OSError('simulated crash between checkpoint and ledger write')
        live.Ledger._write_line = boom
        try:
            self.refused()  # the intent could not be made durable, so nothing was sent
        finally:
            live.Ledger._write_line = real
        ahead = self.mark()
        ledger = live.Ledger(live.RUN_DIR / 'ledger.jsonl')
        self.assertEqual(ahead['records'], len(ledger.lines) + 1)  # checkpoint is one record ahead
        self.refused()  # recovery finishes the append; the unfinished call then blocks resume
        recovered = live.Ledger(live.RUN_DIR / 'ledger.jsonl')
        self.assertEqual(recovered.lines[ahead['records'] - 1].decode(), ahead['pending'])  # rolled forward
        self.assertEqual(recovered.attempts, before + 1)  # the pending attempt stays counted
        self.refused()

    def test_crash_before_any_checkpoint_changes_nothing(self):
        self.seeded(calls=1)
        snapshot = (live.RUN_DIR / 'ledger.jsonl').read_bytes(), self.mark()
        real = live._atomic_write

        def boom(path, text):
            raise OSError('simulated crash before the checkpoint write')
        live._atomic_write = boom
        try:
            self.refused()
        finally:
            live._atomic_write = real
        self.assertEqual(((live.RUN_DIR / 'ledger.jsonl').read_bytes(), self.mark()), snapshot)
        self.assertEqual(live.main(self.argv), 0)

    def test_crash_between_run_dir_and_mirror_checkpoint_is_repaired(self):
        self.seeded(calls=1)
        real = live._atomic_write

        def only_run_dir(path, text):
            if path == live.BUDGET_MIRROR and '\\"kind\\":\\"intent' in text:
                raise OSError('simulated crash before the mirror write')
            real(path, text)
        live._atomic_write = only_run_dir
        try:
            self.refused()
        finally:
            live._atomic_write = real
        self.assertLess(json.loads(live.BUDGET_MIRROR.read_text())['records'], self.mark()['records'])
        self.refused()  # unfinished call (rolled forward) still blocks resume ...
        self.assertEqual(json.loads(live.BUDGET_MIRROR.read_text()), self.mark())  # ... and the mirror caught up

    def test_export_takes_the_run_lock_and_cannot_recover_under_a_live_run(self):
        self.seeded(calls=1)
        dest = self.tmp_dest = pathlib.Path(tempfile.mkdtemp()) / 'replay.jsonl'
        with live.owned(live.RUN_DIR):  # a generation process holds the directory
            with self.assertRaises(live.Refused):
                live.export(live.RUN_DIR, dest)
        self.assertFalse(dest.exists())
        self.assertGreater(live.export(live.RUN_DIR, dest), 0)  # lock released afterwards
        self.assertFalse((live.RUN_DIR / 'run.lock').exists())

    def test_half_written_ledger_tail_is_replaced_by_the_pending_line(self):
        self.seeded(calls=1)
        real = live.Ledger._write_line

        def torn(self, data):
            if b'"kind":"intent"' not in data:
                return real(self, data)
            real(self, data[: len(data) // 2])  # half the record reaches the disk, no newline
            raise OSError('simulated crash mid-write')
        live.Ledger._write_line = torn
        try:
            self.refused()
        finally:
            live.Ledger._write_line = real
        ledger = live.RUN_DIR / 'ledger.jsonl'
        self.assertFalse(ledger.read_bytes().endswith(b'\n'))
        pending = self.mark()['pending'].encode()
        self.refused()  # recovery repairs the tail; the unfinished intent then blocks resume
        lines, tail = live.read_ledger(ledger)
        self.assertEqual((tail, pending in lines), (b'', True))
        live.Ledger(ledger)  # the persisted bytes load cleanly
        live.verify_budget(live.RUN_DIR)
        self.assertEqual(sum(line == pending for line in lines), 1)  # exactly one copy

    def test_unrecognised_ledger_tail_is_refused(self):
        self.seeded(calls=2)
        with (live.RUN_DIR / 'ledger.jsonl').open('ab') as fh:
            fh.write(b'{"kind":"intent"')
        self.refused()
        live.MAX_CALLS = 6
        self.refused()

    def test_probe_is_built_in_a_fresh_directory_and_replaced_binaries_are_not_used(self):
        live.build_probe = self.saved['build_probe']
        live.ROOT = self.saved['ROOT']  # the real crate; other tests point ROOT at a throwaway repo
        old = live.PROBE
        try:
            built = live.build_probe()
            self.assertNotEqual(built, old)
            self.assertFalse(str(built).startswith(str(live.ROOT / 'target')))
            self.assertEqual(live.request_bytes('conflict', 'json'), subprocess.run(
                [str(old), 'golden', 'request', 'conflict', live.CONTEXT, 'json'], capture_output=True).stdout)
        finally:
            live.PROBE = old


if __name__ == '__main__':
    unittest.main()
