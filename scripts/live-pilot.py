#!/usr/bin/env python3
"""Bounded live BaileyAi pilot runner (#795). Standard library only.

No network unless `--live` is given together with the reviewed git head. The only
destination is the approved BaileyAi llama-swap host; redirects, proxies, other
hosts and credentials are never used. Every generation attempt is written to an
append-only ledger *before* it is sent; the total across resumes is capped, and
an unknown outcome stops the run for good (no retry, no duplicate).
"""
import argparse
import contextlib
import hashlib
import http.client
import json
import os
import pathlib
import random
import subprocess
import sys
import tempfile
import time
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROBE = ROOT / 'target/release/communications-probe'
BUDGET_MIRROR = pathlib.Path.home() / '.communications-live-pilot' / 'highwater.json'  # out-of-tree copy
RUN_DIR = ROOT / 'docs/results/live-pilot'  # the one budget identity; the CLI accepts no other
ALLOWED = ('192.168.10.104', 8080)
DEFAULT_ENDPOINT = 'http://192.168.10.104:8080'
MODEL_A, MODEL_B = 'gpt-oss-120b', 'qwen3.6-35b-a3b'
CASES = ['conflict', 'unknown', 'ordering']
ARMS = ['conventional', 'json', 'cbor', 'records']
CONTEXT = 'model_model'
REPETITIONS = 5
MAX_CALLS = 150  # sender + receiver attempts, all phases and resumes, failures included
MAX_METADATA_READS = 10  # one per session (discover or run/resume); generation is capped separately
SETTINGS = {'temperature': 0, 'max_tokens': 2048, 'stream': False}
TIMEOUT_S = 60
MAX_RESPONSE_BYTES = 4 << 20
PROVIDER = 'baileyai-llama-swap'


class Refused(Exception):
    """A safety rule stopped the run before or between calls."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def parse_endpoint(url: str, allowed=None) -> tuple[str, int]:
    """Return (host, port) only for the exact approved http origin."""
    allowed = allowed or ALLOWED
    parts = urllib.parse.urlsplit(url)
    ok = (parts.scheme == 'http' and not parts.username and not parts.password
          and (parts.hostname, parts.port) == allowed
          and parts.path in ('', '/') and not parts.query and not parts.fragment)
    if not ok:
        raise Refused(f'endpoint {url!r} is not the approved origin http://{allowed[0]}:{allowed[1]}')
    return allowed


def plan(cases=CASES, repetitions=REPETITIONS) -> list[dict]:
    """Serial call plan: per comparison one sender call, then four matched receiver calls."""
    calls = []
    for rep in range(repetitions):
        for case in cases:
            for direction, sender, receiver in (('AB', MODEL_A, MODEL_B), ('BA', MODEL_B, MODEL_A)):
                group = f'live/{direction}/{case}/{rep}'
                arms = ARMS.copy()
                random.Random(group).shuffle(arms)  # str seed: stable across runs
                calls.append(dict(call_id=f'{group}/sender', group=group, role='sender',
                                  case=case, arm='conventional', model=sender))
                calls += [dict(call_id=f'{group}/{arm}', group=group, role='receiver',
                               case=case, arm=arm, model=receiver) for arm in arms]
    return calls


class Client:
    """One-origin HTTP client: no redirects, no proxies, no credentials."""

    def __init__(self, endpoint: str, allowed=None, timeout=TIMEOUT_S):
        self.host, self.port = parse_endpoint(endpoint, allowed)
        self.timeout = timeout

    def _conn(self) -> http.client.HTTPConnection:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        conn.connect()
        return conn

    def get_models(self) -> bytes:
        conn = self._conn()
        try:
            conn.request('GET', '/v1/models')
            resp = conn.getresponse()
            body = resp.read(MAX_RESPONSE_BYTES)
        finally:
            conn.close()
        if resp.status != 200:
            raise Refused(f'model list returned HTTP {resp.status}')
        return body

    def post_chat(self, body: bytes) -> tuple[str, int | None, bytes]:
        """('not_sent'|'uncertain'|'received', status, data); never retries."""
        try:
            conn = self._conn()
        except OSError as exc:
            return 'not_sent', None, repr(exc).encode()
        try:
            conn.request('POST', '/v1/chat/completions', body,
                         {'Content-Type': 'application/json', 'Accept': 'application/json'})
            resp = conn.getresponse()
            return 'received', resp.status, resp.read(MAX_RESPONSE_BYTES)
        except (OSError, http.client.HTTPException) as exc:
            return 'uncertain', None, repr(exc).encode()
        finally:
            conn.close()


def _atomic_write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    with tmp.open('w', encoding='utf-8') as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class Ledger:
    """Append-only JSONL: intent is durable before the send, outcome after.

    After every append a high-water mark (record count and hash of the last line) is written
    next to the ledger and to an out-of-tree mirror, so a truncated or deleted ledger is detected.
    """

    def __init__(self, path: pathlib.Path):
        self.path = path
        self.records = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def append(self, record: dict) -> None:
        line = (dumps(record) + '\n').encode()
        with self.path.open('ab') as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())
        self.records.append(record)
        mark = dumps({'attempts': self.attempts, 'records': len(self.records), 'tip_sha256': digest(line[:-1])})
        for target in (self.path.parent / 'highwater.json', BUDGET_MIRROR):
            if target:
                _atomic_write(target, mark + '\n')

    def of(self, kind: str) -> list[dict]:
        return [r for r in self.records if r['kind'] == kind]

    @property
    def attempts(self) -> int:
        return len(self.of('intent'))

    def outcome(self, call_id: str) -> dict | None:
        found = [r for r in self.of('outcome') if r['call_id'] == call_id]
        return found[0] if found else None

    def check_resumable(self) -> None:
        ids = [r['call_id'] for r in self.of('intent')]
        if len(ids) != len(set(ids)):
            raise Refused('duplicate call id in ledger')
        if any(r['status'] == 'uncertain' for r in self.of('outcome')):
            raise Refused('a previous call has an uncertain outcome; not resuming or retrying')
        if set(ids) - {r['call_id'] for r in self.of('outcome')}:
            raise Refused('a call has intent but no recorded outcome (crash?); not resuming')


def verify_budget(outdir: pathlib.Path) -> None:
    """Refuse a ledger shorter than, or different from, what any high-water mark recorded."""
    path = outdir / 'ledger.jsonl'
    lines = path.read_bytes().split(b'\n')[:-1] if path.exists() else []
    for mark_path in (outdir / 'highwater.json', BUDGET_MIRROR):
        if not mark_path or not mark_path.exists():
            continue
        mark = json.loads(mark_path.read_text())
        n = mark['records']
        if len(lines) < n or (n and digest(lines[n - 1]) != mark['tip_sha256']):
            raise Refused(f'ledger is shorter than or differs from the high-water mark in {mark_path} '
                          f'({n} records, {mark["attempts"]} attempts); not resuming')


@contextlib.contextmanager
def owned(outdir: pathlib.Path):
    """Exclusive run ownership (portable O_EXCL lock). A stale lock fails closed."""
    outdir.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(outdir / 'run.lock', os.O_CREAT | os.O_EXCL | os.O_RDWR)
    except FileExistsError:
        raise Refused('run directory is owned by another process (or a crashed one); '
                      'inspect the ledger, then remove run.lock by hand') from None
    try:
        verify_budget(outdir)
        yield
    finally:
        os.close(fd)
        (outdir / 'run.lock').unlink(missing_ok=True)


def request_bytes(case: str, arm: str) -> bytes:
    return subprocess.run([str(PROBE), 'golden', 'request', case, CONTEXT, arm],
                          capture_output=True, check=True).stdout


def verify_models(listing: bytes, wanted=(MODEL_A, MODEL_B)) -> dict:
    """Exact aliases only; records what the service exposes about each."""
    entries = {m.get('id'): m for m in json.loads(listing).get('data', [])}
    missing = [m for m in wanted if m not in entries]
    if missing:
        raise Refused(f'requested models not listed: {missing}')
    pin_keys = ('digest', 'revision', 'sha256', 'quantization')
    return {m: {'entry': entries[m], 'pinned': any(k in entries[m] for k in pin_keys)} for m in wanted}


def discover(client: Client, outdir: pathlib.Path) -> dict:
    with owned(outdir):
        return _discover(client, outdir)


def _discover(client: Client, outdir: pathlib.Path) -> dict:
    """One metadata-only model-list read; counted, bounded, never loads a model."""
    ledger = Ledger(outdir / 'ledger.jsonl')
    if len(ledger.of('metadata_read')) >= MAX_METADATA_READS:
        raise Refused('metadata read cap reached')
    ledger.append({'kind': 'metadata_read', 'at': time.time()})
    listing = client.get_models()
    identity = {'listing_sha256': digest(listing), 'models': verify_models(listing)}
    if not (outdir / 'models.json').exists():  # first identity is kept; later reads are compared, never overwritten
        (outdir / 'models.json').write_text(json.dumps(identity, indent=2, sort_keys=True) + '\n')
    return identity


def parse_reply(data: bytes) -> tuple[str | None, dict, str | None]:
    """(content, usage, error) from an OpenAI-style chat completion body."""
    try:
        reply = json.loads(data)
        content = reply['choices'][0]['message']['content']
        if not isinstance(content, str):
            raise TypeError('content is not text')
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        return None, {}, f'invalid model response: {exc!r}'
    usage = reply.get('usage') if isinstance(reply.get('usage'), dict) else {}
    if reply.get('model') is not None:
        usage = {'model': reply['model'], **usage}
    return content, usage, None


def attempt(client: Client, ledger: Ledger, call: dict, cap: int) -> None:
    if ledger.attempts >= cap:
        raise Refused(f'call cap {cap} reached')
    req = request_bytes(call['case'], call['arm'])
    body = dumps({'model': call['model'], 'messages': [{'role': 'user', 'content': req.decode()}],
                  **SETTINGS}).encode()
    ledger.append({'kind': 'intent', 'call_id': call['call_id'], 'n': ledger.attempts + 1,
                   'model': call['model'], 'request_sha256': digest(req), 'body_bytes': len(body),
                   'body_sha256': digest(body), 'at': time.time()})
    start = time.monotonic()
    state, status, data = client.post_chat(body)
    ms = (time.monotonic() - start) * 1000
    out = {'kind': 'outcome', 'call_id': call['call_id'], 'wall_ms': ms, 'http_status': status,
           'response_bytes': len(data), 'response_sha256': digest(data), 'content': None,
           'usage': {}, 'error': None}
    if state == 'uncertain':
        out.update(status='uncertain', error=data.decode())
    elif state == 'not_sent':
        out.update(status='error', error='not sent: ' + data.decode())
    elif status != 200:
        out.update(status='error', error=f'HTTP {status} (redirects are refused)' if status // 100 == 3
                   else f'HTTP {status}')
    else:
        content, usage, error = parse_reply(data)
        out.update(status='error' if error else 'ok', content=content, usage=usage, error=error)
    ledger.append(out)
    if out['status'] == 'uncertain':
        raise Refused(f"uncertain outcome for {call['call_id']}: {out['error']}")


GENERATED = ('ledger.jsonl', 'manifest.json', 'models.json', 'highwater.json')  # the runner's own state in RUN_DIR


def _git(*args: str, root: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(['git', *args], cwd=root, capture_output=True)


def gate(reviewed_head: str, root: pathlib.Path = None, run_dir: pathlib.Path = None) -> None:
    """Live mode only on the exact reviewed head with no unrelated working-tree change.

    The runner's own state files in the fixed run directory are tolerated, but they are the
    budget, so they are checked against HEAD: a committed ledger may only be extended, and
    the other committed state files must be unchanged.
    """
    root, run_dir = root or ROOT, run_dir or RUN_DIR
    head = _git('rev-parse', 'HEAD', root=root).stdout.decode().strip()
    if head != reviewed_head:
        raise Refused(f'HEAD {head} is not the reviewed head {reviewed_head}')
    rel = run_dir.relative_to(root).as_posix()
    allowed = {f'{rel}/{name}' for name in GENERATED}
    status = _git('status', '--porcelain=v1', '-z', '--untracked-files=all', root=root).stdout.decode()
    tokens = [t for t in status.split('\0') if t]
    foreign = [t for t in tokens if t[3:] not in allowed or t[0] in 'RC']
    if foreign:
        raise Refused(f'working tree has unrelated changes: {foreign[:5]}')
    for name in GENERATED[:3]:  # highwater.json moves with every append; verify_budget checks it
        shown = _git('show', f'HEAD:{rel}/{name}', root=root)
        if shown.returncode:
            continue  # not tracked at the reviewed head
        now = run_dir / name
        data = now.read_bytes() if now.exists() else None
        ok = data is not None and (data.startswith(shown.stdout) if name == 'ledger.jsonl' else data == shown.stdout)
        if not ok:
            raise Refused(f'{rel}/{name} was removed or rewritten relative to the reviewed head')


def build_probe() -> pathlib.Path:
    """Build the probe from the checked-out source into a fresh directory and use only that artifact.

    A reused target/ could hand back a replaced executable as 'fresh', so nothing is reused.
    """
    global PROBE
    target = pathlib.Path(tempfile.mkdtemp(prefix='live-pilot-probe-'))
    subprocess.run(['cargo', 'build', '--release', '--locked', '--target-dir', str(target)],
                   cwd=ROOT, check=True, capture_output=True)
    PROBE = target / 'release' / PROBE.name
    return PROBE


def provenance() -> dict:
    """Request bytes are produced by the probe, so pin them: they must match across sessions."""
    requests = {f'{case}/{arm}': digest(request_bytes(case, arm)) for case in CASES for arm in ARMS}
    return {'probe_sha256': digest(PROBE.read_bytes()), 'requests_sha256': requests}


def run(client: Client, outdir: pathlib.Path, calls: list[dict], cap: int = MAX_CALLS, head: str = None) -> int:
    with owned(outdir):
        return _run(client, outdir, calls, cap, head)


def _run(client: Client, outdir: pathlib.Path, calls: list[dict], cap: int, head: str = None) -> int:
    if (outdir / 'manifest.json').exists() and not (outdir / 'ledger.jsonl').exists():
        raise Refused('manifest exists but the ledger is missing; the budget cannot be verified')
    identity = _discover(client, outdir)
    manifest = {'plan_sha256': digest(dumps(calls).encode()), 'cap': cap, 'settings': SETTINGS,
                'timeout_s': TIMEOUT_S, 'context': CONTEXT, 'models': identity,
                'provider': PROVIDER, 'cases': sorted({c['case'] for c in calls}),
                'provenance': provenance()}
    path = outdir / 'manifest.json'
    if path.exists():
        old = json.loads(path.read_text())
        if old['plan_sha256'] != manifest['plan_sha256']:
            raise Refused('plan differs from the existing run')
        if old['models']['models'] != identity['models']:
            raise Refused('exposed model identity changed since the run began; not resuming')
        if old['provenance']['requests_sha256'] != manifest['provenance']['requests_sha256']:
            raise Refused('the probe now renders different requests than at the start of the run')
    if not path.exists():
        path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    ledger = Ledger(outdir / 'ledger.jsonl')
    ledger.check_resumable()
    ledger.append({'kind': 'session', 'head': head, 'probe_sha256': manifest['provenance']['probe_sha256'],
                   'at': time.time()})
    for call in calls:
        if not ledger.outcome(call['call_id']):
            attempt(client, ledger, call, cap)
    return ledger.attempts


def export(outdir: pathlib.Path, dest: pathlib.Path) -> int:
    """Ledger -> replay JSONL for `communications-probe golden replay` (imported_real)."""
    manifest = json.loads((outdir / 'manifest.json').read_text())
    ledger = Ledger(outdir / 'ledger.jsonl')
    calls = {c['call_id']: c for c in plan(manifest['cases'])}
    lines = []
    for intent in ledger.of('intent'):
        call = calls[intent['call_id']]
        out = ledger.outcome(intent['call_id']) or {  # crash left an intent: keep it as unknown evidence
            'content': None, 'usage': {}, 'wall_ms': None,
            'error': 'unfinished attempt: intent recorded, no outcome (crash)'}
        pinned = manifest['models']['models'][call['model']]['pinned']
        usage = out['usage'] or {}
        tokens = {k: usage.get(f) for k, f in (('actual_input_tokens', 'prompt_tokens'),
                                              ('actual_output_tokens', 'completion_tokens'))}
        has_usage = any(v is not None for v in tokens.values())
        lines.append(dumps({
            'version': 1, 'trial_id': call['call_id'], 'case_id': call['case'], 'context': CONTEXT,
            'arm': call['arm'], 'request_sha256': intent['request_sha256'], 'origin': 'imported_real',
            'response_json': out['content'] or '',
            'metrics': {'provider': PROVIDER, 'model': call['model'],
                        'model_revision': ('pinned' if pinned else 'alias-only') + ':' + call['model'],
                        'settings': {**SETTINGS, 'timeout_s': TIMEOUT_S},
                        'usage_evidence': 'provider response usage field (unverified)' if has_usage else None,
                        **tokens, 'actual_cached_input_tokens': None, 'retry_count': 0,
                        'trial_error': out['error'], 'model_latency_ms': None,
                        'end_to_end_latency_ms': None, 'cost_usd': None, 'cost_evidence': None,
                        'cpu_time_ns': None, 'peak_rss_bytes': None}}))
    dest.write_text(''.join(line + '\n' for line in lines))
    return len(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=['plan', 'discover', 'run', 'export'])
    ap.add_argument('directory', type=pathlib.Path, nargs='?',
                    help='export only: the run directory (live actions always use docs/results/live-pilot)')
    ap.add_argument('--live', action='store_true', help='allow network access')
    ap.add_argument('--reviewed-head', help='exact reviewed git head required for live runs')
    ap.add_argument('--endpoint', default=DEFAULT_ENDPOINT)
    ap.add_argument('--out', type=pathlib.Path, help='export destination')
    args = ap.parse_args(argv)
    try:
        if args.action == 'plan':
            calls = plan()
            print(f'{len(calls)} planned calls ({sum(c["role"] == "sender" for c in calls)} sender); no network')
        elif args.action == 'export':
            print(f'exported {export(args.directory or RUN_DIR, args.out)} trials')
        else:
            if not args.live:
                raise Refused('network actions need --live')
            if args.action == 'run':
                if not args.reviewed_head:
                    raise Refused('--reviewed-head is required for live generation')
                gate(args.reviewed_head)
                build_probe()
                gate(args.reviewed_head)  # the build must not have changed the checked-out tree
            client = Client(args.endpoint)
            if args.action == 'discover':
                print(json.dumps(discover(client, RUN_DIR), indent=2, sort_keys=True))
            else:
                print(f'attempts used: {run(client, RUN_DIR, plan(), MAX_CALLS, args.reviewed_head)}')
    except (Refused, OSError, ValueError) as exc:
        print(f'refused/failed: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
