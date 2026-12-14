# Live BaileyAi pilot runner — Mill Board #795 (phase 2)

`scripts/live-pilot.py` (stdlib only) is the thin live runner for the owner-approved
bounded pilot. It was run once on 2026-12-14 and used all 150 attempts; see
[results](LIVE-PILOT-RESULTS.md). Tests use a local fake server only; CI never reaches a
real endpoint.

## Access check (phase 1)
One metadata GET to `http://192.168.10.104:8080/v1/models` from the Claude Code cloud
session on 2026-12-13: connection refused immediately (curl exit 7, `--noproxy '*'`),
no HTTP response. The destination is a private address, so this sandbox most likely
has no route to it; this is not evidence about firewall, service or model state.
No retry, alternate route or security change. The model list and identity (alias-only
vs pinned) are therefore still unverified.

## Commands
- `plan` — print the call plan; no network.
- `discover --live` — one counted metadata read (max 10 per run directory, one per session, matching `MAX_METADATA_READS`); both
  `gpt-oss-120b` and `qwen3.6-35b-a3b` must be listed by exact alias, else refuse.
  Everything exposed is provider metadata, never independently verified identity (`independently_verified` is always false; confirming identities stays a separate gate before any live run). A well-formed `digest`/`sha256` (64 hex, optional `sha256:`) is reported as `provider-digest:<value>` and is a pin candidate; a `revision` may be a mutable label, so it is reported as `provider-revision-label:<value>` and is not a pin; quantization, null, empty or malformed fields assert nothing, and the identity is then `alias-only:<alias>`. The identifier goes verbatim into the export's `model_revision`. The first identity is kept in `models.json`; a resume whose exposed identity differs is refused.
- `run --live --reviewed-head SHA` — live generation. Requires the exact reviewed,
  clean git head. Resumable; never repeats a call.
- `adopt` — offline: re-create the out-of-tree checkpoint from a verified run directory.
- `export DIR --out replay.jsonl`, then `communications-probe golden replay ...` scores it
  as `imported_real` with the existing harness.

## Safety rules (each has a test)
Live actions always use the single run directory `docs/results/live-pilot` (no other directory is accepted, so a new directory cannot reset the budget); the ledger there must travel with any machine that resumes. An exclusive `run.lock` is held across discovery and generation; a second owner, or a stale lock after a crash, is refused. Origin pinned to `http://192.168.10.104:8080` (no other host/port/scheme/userinfo/path);
no proxies, credentials or redirects (3xx is a recorded error and is not followed);
150-attempt cap counted from an append-only ledger across resumes, failed and uncertain
attempts included; intent is fsynced before each send; a timeout or dropped reply is
`uncertain`, stops the run, and blocks any resume; a crash leaving intent without
outcome blocks resume; duplicate call ids refused; a changed plan needs a new directory.
Missing usage/cost/latency stay null. `end_to_end_latency_ms` is always null (the documented boundary is not measured); HTTP round-trip `wall_ms` stays in the ledger only. A crash-left intent is exported as failed/unknown evidence. Expected answers never leave the machine.

## Start-up gate and provenance
`run` needs `--reviewed-head SHA` equal to HEAD and a working tree with no other change
(untracked files included). Only the runner's own `ledger.jsonl`, `manifest.json` and
`models.json` in the fixed run directory are tolerated, and they are the budget: if any is
tracked at HEAD, the ledger may only be extended and the others must be unchanged; a
manifest without a ledger is refused. The probe binary is git-ignored build output that cargo may treat as fresh even if
replaced, so the runner builds it from the checked-out reviewed source into a **fresh
temporary `--target-dir`**, executes only that artifact, re-checks the tree, and pins what matters: the SHA-256 of all 12 requests it renders is
stored in the manifest and any later session whose probe renders different bytes is refused.
**Budget integrity (fail closed).** The ledger is hash-chained: every record carries the hash of the previous line, so an edit to any row breaks the chain. Each append is write-ahead: (1) a checkpoint of the post-append state (record count, tip hash, attempts, uncertain outcomes, unresolved intents, plus the pending line) is written to `highwater.json` and then to the out-of-tree mirror `~/.communications-live-pilot/highwater.json`; (2) the ledger line is fsynced; (3) only then can a call be sent. Before any discovery or generation the runner verifies the whole chain and that every checkpoint matches the prefix it claims. If any state exists, both checkpoints are required (a missing, unreadable or inconsistent one is refused, never treated as optional); the ledger may not be shorter than, differ from, or run ahead of the newest checkpoint. A crash between steps 1 and 2 leaves the ledger exactly one pending line behind: recovery appends that line (the attempt stays counted) and an intent without an outcome then still blocks resume. A half-written final line is cut back to the last complete record and replaced by the full pending line, but only if the fragment is a prefix of that pending line; any other trailing bytes are refused. Export takes the same exclusive lock, because verification can perform that recovery. A crash between the two checkpoint writes leaves the mirror one behind and it is brought forward. Moving to another machine: carry the run directory and run `adopt` (offline) to re-create the mirror from the verified directory. Losing both copies of the checkpoint together with the ledger cannot be detected locally; committing the state files adds the git prefix check. Each session appends its head and probe hash to the ledger. `export --out FILE` only creates a new file outside the run directory: an existing path, any link, the state files or the mirror are refused, and it never overwrites. Metadata reads are capped at 10 per run directory (one per session).

## Declared policy
Serial; temperature 0; `max_tokens` 4096; 600 s timeout; no retries; three cases
(conflict, unknown, ordering) x directions A→B, B→A (A=gpt-oss-120b, B=qwen3.6-35b-a3b)
x 5 repetitions = 30 sender + 120 receiver calls (four arms, order shuffled per
comparison with a string-seeded RNG). Requests are the unchanged `golden request`
bytes (context `model_model`), sent as one user message; full HTTP body bytes and hashes
are in the ledger.

The timeout covers a model swap: each reply is unstreamed, so the model load and the whole
generation must both fit inside it, and one timeout blocks the run for good. `max_tokens` is above
the server's 2048 Qwen reasoning budget (read from its config on 2026-12-14) so that reasoning
cannot use the whole reply. Avoid other llama-swap use during a run, since it can force a swap.

## Design decision to review
The existing replay import requires each request's digest to equal the harness request,
so a sender's output cannot be injected into a receiver request without a Rust change.
This runner therefore treats the sender call as the sending model's own run of the
conventional `model_model` request (scored and kept as the group baseline) and the four
receiver calls as the receiving model's runs of the four arms. If review wants true
sender→receiver chaining, that needs a contract-from-stdin path in the probe. Five
repetitions are descriptive only; #795 stays incomplete.
