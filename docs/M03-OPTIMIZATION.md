# M03 optimization review (#796)

Rule from the card: no optimization without a measured bottleneck. This reviews each candidate against the
round 1 and round 2 evidence and the [cost profile](M03-PROFILE.md). Nothing here changes the contract, the
codecs or any pinned evidence. No model call was made.

## What the evidence says
- **Output tokens are about 80% of all tokens** (hidden reasoning plus answers). The message format only
  affects receiver input, which is about 19%, and the message itself is about half of that. Perfect message
  compaction would save under 10% of tokens, before counting its accuracy loss.
- **The bottleneck is accuracy, not size.** Compact was 62% smaller and 65 points less accurate. Round 1
  binary forms scored 0/60. The measured defects are `uncertainty` errors (gpt-oss, every arm except JSON),
  `provenance` errors (compact), 11/24 JSON senders failing strict parse, and 6 malformed receiver answers.
- Latency, cost and cached tokens were never measured, so no time or money bottleneck is established.

## Candidates
| Candidate | Bottleneck measured? | Verdict | What would change it |
|---|---|---|---|
| Compression (zlib and similar) | No. Messages are 3 to 4 KB; zlib gets them to 14 to 29%. Models read text, so tokens do not fall. | Transport only. Do not build. | A measured wire or storage cost. |
| Typed encodings (CBOR, CSR/1) as model input | Worse than the baseline: 0/60 in round 1. | Keep for storage and exchange between tools; not a model interface. | A model with a decoder tool, or a text form the models read. |
| Compact text | Saves about 560 input tokens a call (1785 to 1222) but loses 65 points. | Rejected by the round 2 rule. | A grammar fix that closes the provenance gap, tested at equal accuracy. |
| Prompt caching | The fixed prompt is about 52% of receiver input (about 10% of all tokens). Cached tokens are reported as null. | Possible small win, unmeasured. | One live check that cached-token usage is reported by llama-swap. Needs approval. |
| Incremental semantic updates | No case has a changed report; every case is one shot. | Design only. Assertion ids are stable, so a delta is the changed assertions. | A delta case set and a measured resend cost. |
| Structured model interface (`response_format` schema or grammar) | Yes, indirectly: JSON strict-parse failures and malformed answers are measured defects. | Run in [round 4](ROUND4.md); no improvement reported, unverified. Parked, not built. | Scored numbers, if they show a case for a different grammar. |
| Lower reasoning effort (gpt-oss) | Yes: output tokens dominate. | Run in [round 4](ROUND4.md); no improvement reported, unverified. Parked, not built. | Scored numbers, if they show a case for another effort level. |

## Next
Round 4 reportedly ran both live candidates and Nano reports no improvement; the results are not verified
(numbers pending export). On that report M03 has nothing left to build, and it is parked.
1. Caching and incremental updates stay design-only until a run reports cached-token usage and latency.
2. Keep `scripts/m03-profile.py` as the check that this review is reproducible from the evidence.
3. No further live calls without a new cap (D134).
