# Round 4: does a structured-output interface or lower reasoning effort help? (#796)

**Built offline. Reported as run; unverified (see Outcome).** Nano approved both tests at a ceiling of
100 calls on BaileyAi, no paid APIs (2026-12-16). The plan is 60 calls with a cap of 72. A live run needed a reviewed commit and a machine with a route to BaileyAi.

## Why
The [M03 review](M03-OPTIMIZATION.md) found no size bottleneck: output tokens (hidden reasoning plus
answers) are about 80% of all tokens, and the measured defects are malformed answers. Two interface
options act on that and nothing else did.

## Design
Receiver calls only, on round 3's `report+neutral` request. The prompt text is byte for byte unchanged;
only the request body differs. The baseline is round 3's own `report+neutral` rows, so nothing is called twice.

| Variant | Body change | Receivers |
|---|---|---|
| structured | `response_format` JSON Schema for response schema v1, with the case's question ids | both |
| low | `chat_template_kwargs.reasoning_effort = "low"` | gpt-oss |
| high | `reasoning_effort = "high"`, to see if effort moves accuracy at all | gpt-oss |
| structured_low | both of the above | gpt-oss |

12 cases: 48 gpt-oss calls and 12 qwen calls. The `calibration` stage is 4 cases (20 calls). `main`
is refused unless 14 of those 20 answers are well-formed and gpt-oss `low` used fewer output tokens than
`high`, so a server that ignores the setting costs 20 calls, not 60. Failures count, nothing is retried,
settings are round 2's (temperature 0, 8192 tokens, 900 s). qwen has no effort variant here: its
thinking switch is a different setting and is not tested.

## Decision rules, set before any run
Well-formed answers only; malformed counts are reported beside them.

1. **Structured output is worthwhile** for a receiver if its well-formed rate rises by at least 10
   points over round 3's default and assertions right fall by no more than 2 points.
2. **Low effort is worthwhile** for gpt-oss if mean output tokens fall by at least 30% and
   assertions right fall by no more than 2 points. `high` and `structured_low` are reported only.

12 cases are a screening signal. Provider token counts are unverified. Latency and cost are still not
measured, so "fewer tokens" is the only saving this can show.

## Commands
```sh
python3 scripts/round4-pilot.py plan                       # no network
python3 scripts/round4-pilot.py run --live --stage calibration --reviewed-head SHA
python3 scripts/round4-pilot.py run --live --stage main --reviewed-head SHA
python3 scripts/round4-pilot.py score                      # offline
```
State is in `docs/results/round4-pilot/` (private, gitignored) with its checkpoint in
`~/.communications-live-pilot-r4/`. The runner builds the round 3 probe (`round3/`), so no new crate.

## Outcome
Nano reported on 2026-12-16 that the results came back and showed **no improvement**. That is his
summary only: the ledger and scored rows are not in this repository, so no per-variant figure,
call count or decision-rule result is recorded here, and none should be quoted until they are
exported (`score`, then `export`) and added under `docs/results/round4-public/`. Until then the exact call
count, whether the cap was kept and whether either decision rule was met are **not established**. His report
explains parking round 4; it does not verify the run. Nothing more is called without a new cap.
