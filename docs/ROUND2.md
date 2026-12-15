# Round 2: sender-to-receiver handoff, Mill Board #795

**Built and tested offline. No model call has been made, and none is approved.** A live run needs
a reviewed commit and the owner's approval of the call budget.

A sender model reads a report and rewrites it as a message. A receiver model answers from that
message alone. The question is which message format keeps the most meaning per token.

| Arm | Message | Extra text the receiver needs |
|---|---|---|
| prose | Ordinary English sentences | none |
| json | `{"assertions":[...]}` with the contract's assertion fields | none |
| compact | One `a ...` line per assertion (`round2/src/compact.rs`) | the line grammar |
| direct (control) | No sender: the receiver reads the report | none |

## Cases
Twelve cases with 8 to 20 assertions (`fixtures/golden/round2/`), with look-alike ids, conflicts,
same-reporter corrections, unknown confidence, unknown event times and out-of-order reports. Each
has five questions. Report, ledger and expected answers are generated from one seeded spec by
`scripts/make-round2-cases.py`; CI fails if the files drift from it. This is synthetic material
with one author, not independent human gold.

The code is its own crate in `round2/`, so the files that older evidence pins by hash are
untouched.

## Plan and limits
| Stage | Calls | Content |
|---|---|---|
| calibration | 24 | 4 cases, both directions: prose sender and receiver, plus direct |
| main | 144 | the rest of 12 cases x 2 directions x 3 arms, plus direct |

168 calls in total, under a hard cap of 192 that counts failures. Calibration calls are reused by
the main stage. The main stage is refused if calibration answers get 95% or more of assertions
right, or if fewer than 12 of the 16 answers are well-formed structured responses. Malformed
answers are left out of that percentage.
`calibration-score` prints the same counts (well-formed, malformed, no answer) and the same decision the
main stage will apply.

A run is bound to the exact reviewed commit it started on: the commit is recorded in the manifest,
and a resume on any other commit, or on a manifest without one, is refused inside the run lock
before any replay, model-list read or call.
`rebind-head --from-head OLD --reviewed-head NEW` (offline) moves a run to a later reviewed commit, but only
across commits that changed nothing except the runner, its tests and these notes, and only if the
runner is syntactically identical in both commits everywhere except the identity and rebind mechanics
themselves. `run` and `main`, the call loop and its CLI, are compared after removing exactly the
reviewed plumbing (the stable-identity wrapper, and the rebind-head action, argument and choice), so their
gates and dispatch are pinned too: the probe build, request building, plan, settings,
calibration rules and call cap are pinned, imports may only be added, and
every request already in the ledger still renders to the same digest. The move is one appended ledger
record, and the binding is derived from the ledger, so an interrupted rebind cannot half-apply.

On resume the model list is compared without its `created` clock and loaded/unloaded `status`,
which change between reads of the same models. Any other change in what the server exposes refuses.

Temperature 0, `max_tokens` 8192, 900 s timeout, no retries. Calls are grouped by model, two swaps
a stage. An unknown outcome stops the run for good. A sender that fails cleanly leaves its
receiver uncalled and recorded as such. The server's local model path is replaced by the alias
before anything is written. State is in `docs/results/round2-pilot/` with a mirror in
`~/.communications-live-pilot-r2/`.

## Decision rules, set before any run
- A format beats prose if it gets at least 10 percentage points more assertions right.
- Compact beats JSON if it is within 5 points and its message plus grammar is at least 20% fewer
  bytes (`message_bytes` + `legend_bytes`). Receiver input tokens are reported beside it.

With 12 cases these are screening signals, not statistical proof. Sender output tokens include
hidden reasoning, so they are not a measure of message size.

## Commands
```sh
python3 scripts/round2-pilot.py plan                       # no network
python3 scripts/round2-pilot.py run --live --stage calibration --reviewed-head SHA
python3 scripts/round2-pilot.py calibration-score          # offline
python3 scripts/round2-pilot.py run --live --stage main --reviewed-head SHA
python3 scripts/round2-pilot.py export --out replay.jsonl  # offline
cargo run --release --locked --manifest-path round2/Cargo.toml -- replay replay.jsonl scored.jsonl scored.csv
```
