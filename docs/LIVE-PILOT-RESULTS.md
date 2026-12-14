# Live BaileyAi pilot results, Mill Board #795 (2026-12-14)

**150 of 150 calls completed: no transport errors, timeouts or retries.** Receiver arms
in plain text and JSON scored every assertion; CBOR and records scored none.

This is descriptive evidence from three cases. It does not complete #795 or close Issue #1.

## Run
- Head `489f4d2f912c38b8b739ea1509d86a4e738e5e1e`, 15:07:58 to 17:29:17 UTC, on BaileyAi
  (llama-swap v265, llama-server 0.7.0-dev `f74e2fa`, Vulkan).
- Models `gpt-oss-120b` (MXFP4) and `qwen3.6-35b-a3b` (UD-Q4_K_M), temperature 0,
  `max_tokens` 4096, 600 s timeout. Cases: conflict, unknown, ordering; 5 repetitions.
- 179575 input and 308387 output tokens, as reported by the server (unverified).

## Receiver arms
15 calls per model and arm. "Assertions" is the harness's correct/expected assertion count.

| Model | Arm | Valid replies | Assertions | Comprehension | Application |
|---|---|---|---|---|---|
| gpt-oss-120b | conventional | 15/15 | 30/30 | 15/15 | 15/15 |
| gpt-oss-120b | JSON | 15/15 | 30/30 | 15/15 | 15/15 |
| gpt-oss-120b | CBOR | 13/15 | 0/30 | 5/15 | 5/15 |
| gpt-oss-120b | records | 8/15 | 0/30 | 2/15 | 5/15 |
| qwen3.6-35b-a3b | conventional | 15/15 | 30/30 | 15/15 | 15/15 |
| qwen3.6-35b-a3b | JSON | 15/15 | 30/30 | 15/15 | 15/15 |
| qwen3.6-35b-a3b | CBOR | 15/15 | 0/30 | 5/15 | 15/15 |
| qwen3.6-35b-a3b | records | 15/15 | 0/30 | 10/15 | 10/15 |

Median input tokens of the 30 receiver calls per arm, both models pooled: conventional 784.5,
JSON 1371.5, records 1485, CBOR 1572.5.
The 30 sender-baseline calls (conventional request) were all scored perfect.

## Reading the numbers
- CBOR and records payloads are base64-encoded binary, and the request gives no decoder.
  Sampled replies show invented identifiers and values. The zero scores show these models
  did not decode that text form; they say little about the underlying record structure.
  Non-zero comprehension and application scores there are not evidence of decoding.
- JSON matched plain text on these cases at about 1.75 times the input tokens. Both are at
  the ceiling, so the cases cannot separate them on accuracy.
- All 9 invalid replies are gpt-oss on CBOR or records that reached 4096 output tokens
  (8 empty, 1 cut off).
- Qwen's median reply used 2432 output tokens, above the server's 2048 reasoning budget.
- Only 15 of the 30 model/case/arm/role cells returned identical bytes across repetitions.
  Repetitions of three cases are not independent samples.

## Limits
- No sender-to-receiver handoff: a sender call is the sending model's own run of the
  conventional request. Chaining needs a probe change.
- Model identity: the server exposes no digest, so the export says `alias-only`. Before the
  run, the two model files' SHA-256 matched the publishers' Hugging Face values
  (`582bd40f6886200101f4c4ed9f25f3fe80cc14c86e9e2b37746cd8904a0c622d` from
  `ggml-org/gpt-oss-120b-GGUF`, `ac0e2c1189e055faa36eff361580e79c5bd6f8e76bffb4ce547f167d53e31a61`
  from `unsloth/Qwen3.6-35B-A3B-GGUF`). This is an operator check, not part of the evidence files.
- Latency, cost, CPU and memory are not measured; ledger `wall_ms` includes model swaps.

## Evidence
- `results/live-pilot/`: the runner's ledger, manifest, model list and checkpoint, unmodified.
- `results/live-pilot-scored/`: exported replay input and scored JSONL/CSV.

Scores can be recomputed offline, with no model:

```sh
cargo run --release --locked -- golden replay docs/results/live-pilot-scored/replay.jsonl /tmp/scored.jsonl /tmp/scored.csv
```
