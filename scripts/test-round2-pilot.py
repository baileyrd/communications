"""Fake-server tests for the round 2 runner. Never touches a real endpoint.

Needs `cargo build --release --locked --manifest-path round2/Cargo.toml`, which CI runs first.
"""
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

here = pathlib.Path(__file__).parent
spec = importlib.util.spec_from_file_location('r2', here / 'round2-pilot.py')
r2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r2)
live = r2.live
live.BUDGET_MIRROR = None  # tests never write outside their temp dirs
SUITE = {c['id']: c for c in json.loads((live.ROOT / 'fixtures/golden/round2-suite.json').read_text())['cases']}


A, B = 'a' * 40, 'b' * 40


def perfect(case):
    c = SUITE[case]
    assertions = [dict(id=f['id'], subject=f['subject'], predicate=f['relation'], object=f['value'],
                       times=dict(event_ms=f['event_ms'], record_ms=f['recorded_ms'],
                                  interpretation_ms=f['interpreted_ms']),
                       provenance=dict(asserted_by=f['by'], method=f['method'], evidence=f['evidence']),
                       uncertainty={'kind': 'unknown'} if f['confidence_permille'] is None
                       else {'kind': 'confidence', 'permille': f['confidence_permille']}) for f in c['facts']]
    answers = lambda task: {q['id']: q['expected'] for q in c['questions'] if q['task'] == task}
    return json.dumps(dict(reconstruction=assertions, comprehension=answers('comprehension'),
                           application=answers('application')))


class Fake:
    """Senders echo a marker; receivers answer perfectly, with nothing right, or malformed."""

    def __init__(self, right=True, sender_status=200, malformed=False, malformed_receivers=0):
        self.right, self.sender_status, self.posts, self.gets = right, sender_status, [], 0
        self.extra = {}
        self.bad_left = malformed_receivers
        fake = self
        questions = {json.dumps([q['prompt'] for q in c['questions']]): case for case, c in SUITE.items()}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                fake.gets += 1
                self.send_response(200)
                self.end_headers()
                # The clock and the loaded state move between reads, as on the real server.
                self.wfile.write(json.dumps({'data': [
                    {'id': m, 'created': 1000 + fake.gets, 'status': {'value': 'loaded' if fake.gets % 2 else 'unloaded'},
                     **fake.extra} for m in (r2.A, r2.B)]}).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                fake.posts.append(body)
                text, status = body['messages'][0]['content'], 200
                if text.startswith('You are passing facts'):
                    reply, status = f'message {len(fake.posts)}', fake.sender_status
                else:
                    asked = json.loads(text.split('Questions: ', 1)[1].split('\n', 1)[0])
                    case = questions[json.dumps([q['prompt'] for q in asked])]
                    reply = perfect(case) if fake.right else json.dumps(
                        dict(json.loads(perfect(case)), reconstruction=[]))
                    if malformed or fake.bad_left > 0:
                        fake.bad_left -= 1
                        reply = '{}'
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps({
                    'model': '/home/someone/models/x.gguf',
                    'choices': [{'message': {'content': reply}, 'finish_reason': 'stop'}],
                    'usage': {'prompt_tokens': 7, 'completion_tokens': 2}}).encode())

        self.server = HTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        port = self.server.server_address[1]
        self.client = live.Client(f'http://127.0.0.1:{port}', ('127.0.0.1', port), 5)


class Round2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()) / 'run'
        self.fakes = []

    def tearDown(self):
        for f in self.fakes:
            f.server.shutdown()
            f.server.server_close()

    def fake(self, **k):
        self.fakes.append(Fake(**k))
        return self.fakes[-1]

    def test_fixtures_match_their_generator(self):
        subprocess.run([sys.executable, str(here / 'make-round2-cases.py'), '--check'], check=True,
                       capture_output=True)

    def test_plan_sizes_order_and_reuse_of_calibration(self):
        cal, full = r2.plan('calibration'), r2.plan('main')
        self.assertEqual((len(cal), len(full)), (24, 168))
        self.assertLessEqual(len(full), r2.MAX_CALLS)
        self.assertEqual(len({c['call_id'] for c in full}), 168)
        self.assertLessEqual({c['call_id'] for c in cal}, {c['call_id'] for c in full})
        for calls in (cal, full):
            position = {c['call_id']: i for i, c in enumerate(calls)}
            self.assertTrue(all(position[c['needs']] < i for i, c in enumerate(calls) if 'needs' in c))
            swaps = sum(a['model'] != b['model'] for a, b in zip(calls, calls[1:]))
            self.assertEqual(swaps, 2)

    def test_hard_run_completes_both_stages_and_hands_over_the_message(self):
        fake = self.fake(right=False)
        self.assertEqual(r2.run(fake.client, self.tmp, 'calibration', A), 24)
        self.assertEqual(r2.run(fake.client, self.tmp, 'main', A), 168)
        self.assertEqual(len(fake.posts), 168)
        self.assertNotIn('/home/', (self.tmp / 'ledger.jsonl').read_text())
        self.assertEqual(r2.run(fake.client, self.tmp, 'main', A), 168)
        self.assertEqual(len(fake.posts), 168)  # nothing is sent twice
        rows = r2.score(r2.replay_lines(self.tmp))
        self.assertEqual(len(rows), 168)
        self.assertTrue(any(r['role'] == 'receiver' and r['arm'] == 'json' and r['message_bytes'] for r in rows))
        out = self.tmp.parent / 'replay.jsonl'
        self.assertEqual(r2.export(self.tmp, out), 168)
        with self.assertRaises(live.Refused):
            r2.export(self.tmp, out)

    def test_main_needs_calibration_that_is_not_too_easy(self):
        fake = self.fake(right=True)
        with self.assertRaises(live.Refused):
            r2.run(fake.client, self.tmp, 'main', A)
        self.assertEqual(len(fake.posts), 0)
        r2.run(fake.client, self.tmp, 'calibration', A)
        with self.assertRaisesRegex(live.Refused, 'too easy'):
            r2.run(fake.client, self.tmp, 'main', A)
        self.assertEqual(len(fake.posts), 24)

    def test_malformed_answers_do_not_count_as_a_hard_calibration(self):
        fake = self.fake(malformed=True)
        r2.run(fake.client, self.tmp, 'calibration', A)
        with self.assertRaisesRegex(live.Refused, 'too few'):
            r2.run(fake.client, self.tmp, 'main', A)
        self.assertEqual(len(fake.posts), 24)

    def calibration_report(self, fake):
        r2.run(fake.client, self.tmp, 'calibration', A)
        rows = [r for r in r2.score(r2.replay_lines(self.tmp, 'calibration')) if r['role'] == 'receiver']
        return r2.calibration_report(rows)

    def test_report_and_gate_share_one_rule_for_mixed_answers(self):
        report = self.calibration_report(self.fake(right=False, malformed_receivers=6))
        self.assertEqual((report['valid'], report['malformed'], report['no_answer']), (10, 6, 0))
        self.assertIn('too few', report['decision'])
        with self.assertRaisesRegex(live.Refused, 'only 10 well-formed'):
            r2.run(self.fakes[-1].client, self.tmp, 'main', A)
        self.assertEqual(len(self.fakes[-1].posts), 24)

    def test_enough_valid_answers_proceed_and_malformed_ones_do_not_lower_accuracy(self):
        report = self.calibration_report(self.fake(right=False, malformed_receivers=3))
        self.assertEqual((report['valid'], report['malformed']), (13, 3))
        self.assertEqual((report['accuracy'], report['decision']), (0.0, 'proceed'))

    def test_resume_is_bound_to_the_head_the_run_started_on(self):
        fake = self.fake(right=False)
        r2.run(fake.client, self.tmp, 'calibration', A)
        before = {n: (self.tmp / n).read_bytes() for n in ('manifest.json', 'ledger.jsonl')}
        gets, posts = fake.gets, len(fake.posts)
        for head in (B, None, 'abc'):
            with self.assertRaises(live.Refused):
                r2.run(fake.client, self.tmp, 'main', head)
        self.assertEqual((fake.gets, len(fake.posts)), (gets, posts))  # no metadata, no model calls
        self.assertEqual(before, {n: (self.tmp / n).read_bytes() for n in before})
        manifest = json.loads((self.tmp / 'manifest.json').read_text())
        for broken in ({k: v for k, v in manifest.items() if k != 'head'}, {**manifest, 'head': 'zz'}):
            (self.tmp / 'manifest.json').write_text(json.dumps(broken))
            with self.assertRaisesRegex(live.Refused, 'does not record'):
                r2.run(fake.client, self.tmp, 'main', A)
        (self.tmp / 'manifest.json').write_text(json.dumps(manifest))
        self.assertEqual(r2.run(fake.client, self.tmp, 'main', A), 168)  # same head still resumes

    def test_missing_manifest_with_attempts_is_not_rebound(self):
        fake = self.fake(right=False)
        r2.run(fake.client, self.tmp, 'calibration', A)
        (self.tmp / 'manifest.json').unlink()
        ledger, gets, posts = (self.tmp / 'ledger.jsonl').read_bytes(), fake.gets, len(fake.posts)
        with self.assertRaisesRegex(live.Refused, 'manifest is missing'):
            r2.run(fake.client, self.tmp, 'calibration', B)
        self.assertFalse((self.tmp / 'manifest.json').exists())
        self.assertEqual((ledger, fake.gets, len(fake.posts)), ((self.tmp / 'ledger.jsonl').read_bytes(), gets, posts))

    def test_printed_decision_matches_the_gate_for_unfinished_calibration(self):
        fake = self.fake(right=False)
        saved, r2.MAX_CALLS = r2.MAX_CALLS, 20
        try:
            with self.assertRaisesRegex(live.Refused, 'cap'):
                r2.run(fake.client, self.tmp, 'calibration', A)
        finally:
            r2.MAX_CALLS = saved
        report = r2.assess_calibration(self.tmp)
        self.assertGreater(report['pending'], 0)
        self.assertIn('unfinished', report['decision'])
        with self.assertRaisesRegex(live.Refused, 'unfinished'):
            r2.check_calibration(self.tmp)

    def test_resume_ignores_clock_and_loaded_state_but_not_real_identity_changes(self):
        fake = self.fake(right=False)
        r2.run(fake.client, self.tmp, 'calibration', A)
        fake.extra = {'owned_by': 'someone-else'}
        with self.assertRaisesRegex(live.Refused, 'identity changed'):
            r2.run(fake.client, self.tmp, 'main', A)
        self.assertEqual(len(fake.posts), 24)
        fake.extra = {}
        self.assertEqual(r2.run(fake.client, self.tmp, 'main', A), 168)

    RUNNER = (
        "import json\nlive = object()\nTOO_EASY = 0.95\nMIN_SCORED = 12\nSETTINGS = {}\nMAX_CALLS = 1\n"
        "live.PROBE = 'p'\n"
        "def build_probe():\n    return ['cargo', 'build', '--locked']\n"
        "def request_bytes(case, role, arm, message=None):\n    return message\n"
        "def attempt(client, ledger, call):\n    body = message.encode()\n"
        "def plan(stage):\n    return []\n"
        "def check_calibration(outdir):\n    return 1\n"
        "def run(client, outdir, stage, head=None):\n"
        "    if stage == 'main':\n        check_calibration(outdir)\n"
        "    if old['models']['models'] != identity['models']:\n        raise SystemExit\n"
        "    return attempt(client, ledger, call)\n"
        "def main(argv=None):\n"
        "    ap.add_argument('action', choices=['plan', 'run'])\n"
        "    ap.add_argument('--stage')\n"
        "    if args.action == 'plan':\n        pass\n"
        "    elif args.action == 'adopt':\n        pass\n"
        "    else:\n        live.gate(args.reviewed_head)\n        run(client, d, args.stage)\n")

    PLUMBING = {
        "ap.add_argument('action', choices=['plan', 'run'])": "ap.add_argument('action', choices=['plan', 'run', 'rebind-head'])",
        "    ap.add_argument('--stage')\n": "    ap.add_argument('--stage')\n    ap.add_argument('--from-head')\n",
        "    elif args.action == 'adopt':": "    elif args.action == 'rebind-head':\n        print(1)\n    elif args.action == 'adopt':",
        "if old['models']['models'] != identity['models']:": "if stable_identity(old['models']['models']) != stable_identity(identity['models']):",
    }

    def with_plumbing(self):
        text = self.RUNNER
        for old, new in self.PLUMBING.items():
            assert old in text
            text = text.replace(old, new)
        return text

    def repo_with_commits(self, *files):
        repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ['rm', '-rf', str(repo)])

        def git(*a):
            return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *a], cwd=repo,
                                  check=True, capture_output=True, text=True).stdout.strip()
        git('init', '-q')
        heads = []
        for name, text in files:
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            git('add', '-A')
            git('commit', '-qm', text[-20:] or 'x')
            heads.append(git('rev-parse', 'HEAD'))
        return repo, heads

    def test_rebind_only_across_runner_and_notes_and_only_forward(self):
        runner = 'scripts/round2-pilot.py'
        repo, (a, b, c, d) = self.repo_with_commits(
            (runner, self.RUNNER), (runner, self.RUNNER + 'import re\n'),
            ('round2/src/lib.rs', 'x'), (runner, self.RUNNER))
        fake = self.fake(right=False)
        r2.run(fake.client, self.tmp, 'calibration', a)
        before = {n: (self.tmp / n).read_bytes() for n in ('ledger.jsonl', 'manifest.json')}
        for old, new in ((a, c), (a, d), (b, a), ('x', b), (a, a)):  # request code, backwards, malformed, same
            with self.assertRaises(live.Refused):
                r2.rebind(self.tmp, old, new, root=repo)
        self.assertEqual(before, {n: (self.tmp / n).read_bytes() for n in before})
        self.assertEqual(r2.rebind(self.tmp, a, b, root=repo), [runner])
        self.assertEqual(before['manifest.json'], (self.tmp / 'manifest.json').read_bytes())  # ledger only
        with self.assertRaisesRegex(live.Refused, 'not'):
            r2.rebind(self.tmp, a, b, root=repo)  # already moved on
        with self.assertRaises(live.Refused):
            r2.run(fake.client, self.tmp, 'main', a)  # the old head no longer resumes
        self.assertEqual(r2.run(fake.client, self.tmp, 'main', b), 168)

    def test_rebind_pins_everything_but_the_identity_and_rebind_mechanics(self):
        runner = 'scripts/round2-pilot.py'
        edits = {
            'message in the request body': ('message.encode()', 'message.upper().encode()'),
            'probe build inputs': ("'--locked'", "'--unlocked'"),
            'calibration threshold': ('TOO_EASY = 0.95', 'TOO_EASY = 1.01'),
            'calibration minimum': ('MIN_SCORED = 12', 'MIN_SCORED = 1'),
            'gate behavior': ('def check_calibration(outdir):\n    return 1', 'def check_calibration(outdir):\n    return 2'),
            'probe location': ("live.PROBE = 'p'", "live.PROBE = 'q'"),
            'call cap': ('MAX_CALLS = 1', 'MAX_CALLS = 9'),
            'call loop gate': ("    if stage == 'main':\n        check_calibration(outdir)\n", ''),
            'call loop dispatch': ('    return attempt(client, ledger, call)', '    return attempt(client, ledger, call) + attempt(client, ledger, call)'),
            'cli gate': ('        live.gate(args.reviewed_head)\n', ''),
            'cli stage handling': ("    ap.add_argument('--stage')\n", "    ap.add_argument('--stage', default='main')\n"),
        }
        repo, heads = self.repo_with_commits((runner, self.RUNNER),
                                             *[(runner, self.RUNNER.replace(*e)) for e in edits.values()])
        a, bad = heads[0], dict(zip(edits, heads[1:]))
        fake = self.fake(right=False)
        r2.run(fake.client, self.tmp, 'calibration', a)
        before = (self.tmp / 'ledger.jsonl').read_bytes()
        for name, head in bad.items():
            with self.assertRaisesRegex(live.Refused, 'pinned runner code differs', msg=name):
                r2.rebind(self.tmp, a, head, root=repo)
        self.assertEqual(before, (self.tmp / 'ledger.jsonl').read_bytes())  # nothing appended

    def test_rebind_allows_exactly_the_reviewed_plumbing(self):
        runner = 'scripts/round2-pilot.py'
        plumbing = self.with_plumbing()
        also_gate = plumbing.replace("        check_calibration(outdir)\n", "        pass\n")
        also_cli = plumbing.replace("    ap.add_argument('--stage')\n", "    ap.add_argument('--stage', default='main')\n")
        repo, (a, gate, cli, ok) = self.repo_with_commits(
            (runner, self.RUNNER), (runner, also_gate), (runner, also_cli), (runner, plumbing + 'import re\n'))
        fake = self.fake(right=False)
        r2.run(fake.client, self.tmp, 'calibration', a)
        for head in (gate, cli):
            with self.assertRaisesRegex(live.Refused, 'pinned runner code differs'):
                r2.rebind(self.tmp, a, head, root=repo)
        self.assertEqual(r2.rebind(self.tmp, a, ok, root=repo), [runner])

    def test_rebind_refuses_when_recorded_requests_would_render_differently(self):
        runner = 'scripts/round2-pilot.py'
        repo, (a, b) = self.repo_with_commits(
            (runner, self.RUNNER), (runner, self.RUNNER + 'import re\n'))
        fake = self.fake(right=False)
        r2.run(fake.client, self.tmp, 'calibration', a)
        real = r2.request_bytes
        r2.request_bytes = lambda case, role, arm, message=None: real(case, role, arm, message and message.upper())
        try:
            with self.assertRaisesRegex(live.Refused, 'different request'):
                r2.rebind(self.tmp, a, b, root=repo)
        finally:
            r2.request_bytes = real
        self.assertEqual(r2.rebind(self.tmp, a, b, root=repo), [runner])

    def test_failed_sender_skips_its_receiver(self):
        fake = self.fake(sender_status=500)
        self.assertEqual(r2.run(fake.client, self.tmp, 'calibration', A), 16)
        rows = r2.score(r2.replay_lines(self.tmp, 'calibration'))
        self.assertEqual(len(rows), 24)
        self.assertEqual(sum(r['metrics']['trial_error'] == 'sender failed; receiver not called' for r in rows), 8)
        with self.assertRaisesRegex(live.Refused, 'too few'):
            r2.run(fake.client, self.tmp, 'main', A)

    def test_cap_holds(self):
        saved, r2.MAX_CALLS = r2.MAX_CALLS, 5
        try:
            with self.assertRaisesRegex(live.Refused, 'cap'):
                r2.run(self.fake().client, self.tmp, 'calibration', A)
        finally:
            r2.MAX_CALLS = saved
        self.assertEqual(len(self.fakes[-1].posts), 5)

    def test_state_is_separate_from_round_1_and_live_needs_flags(self):
        self.assertEqual(live.RUN_DIR.name, 'round2-pilot')
        before = sorted(live.RUN_DIR.glob('*')) if live.RUN_DIR.exists() else None
        self.assertEqual(r2.main(['plan']), 0)
        self.assertEqual(r2.main(['run', '--stage', 'calibration']), 1)
        self.assertEqual(r2.main(['run', '--live', '--stage', 'calibration']), 1)
        self.assertEqual(sorted(live.RUN_DIR.glob('*')) if live.RUN_DIR.exists() else None, before)


if __name__ == '__main__':
    unittest.main()
