# Coordination patterns benchmark: findings and design

Research spike for Mill Board card #1557. **Design and literature only: no code, no model
calls, no measurements.** Every number here is a literature claim or a stated expectation,
never a result of this repo. Scope of the build is not yet confirmed by Nano; nothing below
starts it. Distinct from M01–M05 (what a message means); this asks whether a message is
needed at all. Overlaps #795 on harness and metrics, so it reuses rather than duplicates it.

## 1. Question and hypotheses

Are coordination patterns that do not mirror human conversation (sender → message →
receiver) measurably cheaper than reliable pub-sub, for models and for applications?

| Layer | Mechanism | Claim to test |
| --- | --- | --- |
| L0 baseline | Reliable pub-sub, op messages and full-state messages | Reference cost and correctness |
| L1 shared state | Delta-state CRDT, anti-entropy over a lossy channel | Fewer bytes per converged op than L0 under loss/duplication; no ack/retry logic in the participant |
| L2 predictive | Send only divergence from a shared deterministic prediction | Fewer bytes than L1 only when the workload is predictable; worse when it is not |

These are **layers, not rivals**. L2 can ride on L1. Compare one mechanism at a time against
L0, then the composition. Expected honest outcome: L1 wins on loss and partition tolerance,
L2 wins only at low surprise, and both lose to L0 at some conflict rate (open question 3 of
the v0.1 doc).

## 2. What the literature says (verified abstracts only)

- **Delta-state CRDTs** ([Almeida, Shoker, Baquero, arXiv 1603.01529](https://arxiv.org/abs/1603.01529))
  combine small op-like messages with state-based tolerance of unreliable channels; deltas are
  "typically much smaller" than full state. The abstract gives **no measured figures**, so the
  size of the gain on our workload is open. The benchmark must measure it, not assume it.
- **Agent message compaction** ([PACT, arXiv 2606.05304](https://arxiv.org/abs/2606.05304))
  treats inter-agent communication as a shared state-update problem. Reported: about 10% fewer
  tokens per resolved task on OpenHands, roughly halved input tokens on SWE-agent, with
  unchanged or better resolve rate. Closest prior art to track B below. It also finds no single
  communication strategy best across topologies, so expect topology-dependent results.
- **Evaluation hygiene** ([arXiv 2609.05933](https://arxiv.org/abs/2609.05933)) argues reported
  multi-agent efficiency gains are often setup-dependent, and many tasks do not need multiple
  agents at all. Design consequence: include a single-agent control and a randomly degraded
  arm, so a gain cannot come from a task that never needed coordination.
- Not verified here and therefore not cited as evidence: any predictive-coding result for
  application messaging. Treat L2 as having **no direct prior art found** in this spike. Related
  ideas (state-sync protocols, rsync-style deltas) are analogies, not support.

## 3. Two tracks

The v0.3.0 design defers token cost and agent decision quality; the 2026-11-07 Communications
decision (mem_c8707d31e75e4e4b9e806879901e9879) makes tokens and semantic accuracy first-class.
Both are served by splitting along the cost model.

**Track A: systems benchmark (no model).** Deterministic, offline, free.
Scenario: three replicas converge on a shared task list under injected latency, loss,
duplication, reordering and partitions. Task model limited to add, edit, complete, remove;
single winner per field; deletes permanent; no reordering (the v0.1 "reorder" op is dropped).
Measures wire bytes, rounds and virtual time to convergence, state/metadata growth, and
behaviour under loss (degrade vs break).

**Track B: model-in-the-loop spike (gated, not run).** Same scenario with LLM participants.
Arms: full replication, relevance projection, message history, and the L1 delta view rendered
as text. Measures actual input/output tokens, task accuracy against the oracle, and correct
facts per 1,000 tokens. Needs a model endpoint, spend approval and data-sharing permission, none
of which exist (docs/PROJECT-STATUS.md). Until granted, track B stays a protocol on paper.

## 4. Track A design

**Domain contract.** `core`: task-list state, operations, scripted workload from a seed. Pure,
no I/O, shared by every strategy. Strategies implement one trait (`on_local_op`,
`on_receive`, `on_tick`) and see only a transport port.

**Independent oracle.** Computes the expected final list from the workload alone, never from a
strategy's output. A strategy is correct iff all replicas equal the oracle after quiescence.
Verifier tests must include **deliberately broken strategies** (drops ops, last-write-wins on
the wrong clock, ignores tombstones) and prove the oracle rejects each.

**Deterministic simulator.** Virtual clock, seeded RNG, explicit event queue; no wall time, no
threads. Same seed gives byte-identical trace. Faults: latency distribution, drop, duplicate,
reorder, partition windows with heal. Immutable trace of every send/deliver/drop.

**Fault matrix.** drop ∈ {0, 5, 20, 50%}, partition ∈ {none, 30% of run}, conflict rate ∈
{0, 10, 50%}, op rate low/high. Fixed seeds, N seeds per cell, report distributions not means.

**Full cost accounting** (per strategy and cell): payload bytes and envelope bytes separately;
bytes per *converged* op (includes retries and anti-entropy, not just first sends); messages;
time to quiescence; peak per-replica metadata (tombstones, version vectors); local compute
(encode/decode/merge, measured separately from wall time); lines of coordination logic per
participant, counted by a fixed rule. Null means unmeasured, never zero (MEASUREMENT.md).

**Strategies.**
1. `pubsub-op`: broker, ops as messages, ack/retry. `pubsub-state`: full state per change.
2. `crdt-delta`: OR-Set for tasks plus LWW registers per field, delta anti-entropy. Hand-roll
   first; add a crate only if justified (preference: minimal dependencies).
3. `predict`: shared deterministic rule (e.g. "task stays as last seen"), send on divergence,
   periodic checkpoint so a missed surprise self-heals. A prediction miss under loss is the
   failure mode to test explicitly.

**Predictive caveat.** Zero bytes on agreement is only sound if both sides provably share the
predictor state; a lost surprise silently diverges. L2 therefore needs a repair path
(checkpoints or digest exchange), and that cost belongs in its byte count.

## 5. Track B design (for later)

Same oracle, with the question set fixed per case, and the fact ledger independent of the
rendering (reuse the #795 ledger and scoring). Hold model, temperature, output cap and schema
constant per comparison; counterbalance arm order; report cached tokens separately; provider
usage only, never local tokenizer estimates as results. Controls: single agent with full
context; a randomised-compaction arm (per arXiv 2609.05933). Pre-register thresholds before
any run: what token saving at what accuracy loss counts as a win. Stop rule: if the full
replication arm is already within the accuracy noise of the oracle at a given scale, report
that coordination is not the bottleneck there.

## 6. Reuse from #795 and boundary

Reuse: record schema and JSONL/CSV export conventions, input/output/case manifest style,
seeded serial fresh-process trial runner, per-cell variability reporting, `Metrics` null
semantics. Do **not** edit #795's files (`docs/EXPANDED-BENCHMARK.md`, `docs/RESULTS.md`,
`src/harness*`, `fixtures/golden/expanded/**`); a new crate or module should depend on them
read-only, after #795 lands. Proposed layout once confirmed: new workspace members
`coord-core`, `coord-sim`, `coord-strategies`, `coord-bench`; the existing semantic contract
crate stays independent of them.

## 7. First slice (go given; step 1 built in `coord-core/`)

1. `coord-core` + oracle + broken-strategy verifier tests.
2. `coord-sim` with trace, fault injection, seed reproducibility tests.
3. `pubsub-op` end to end, so the harness runs with a known-good baseline.
4. `crdt-delta`, then `predict`.
Each is a separate PR; none merges without review. One change in flight per system.

## 8. Decisions

Nano answered "Go with recommendations" on 2026-12-13 (project thread message `cmsg_01632CBKCXsWe6RyFWvE9dovTjsYfvjQeVQtfiW3is1wnb`), so 1 to 3 below are settled as recommended: track A first, `coord-core` starts now, reorder stays out of slice 1. Item 4 (supply v0.3.0) is still open and is Nano's to do. Not yet logged in remind-me's decision log.

1. **Confirm track A as the first slice**, and track B stays paper-only until spend and an
   endpoint are approved. Recommended: yes.
2. **Sequencing against #795.** Wait for #795 to merge before the first code PR, or start
   `coord-core` now since it shares no files. Recommended: start `coord-core` now.
3. **Is the reorder op out for good?** Dropping it removes a hard CRDT case (sequence ordering)
   and weakens the "task list" realism. Recommended: out of slice 1, revisit after L1 results.
4. **v0.3.0 design.** Supplied by Nano 2026-12-16 and now in the repo as
   `docs/COORDINATION-DESIGN-v0.3.0.md`. Reconciled in section 10; where the two disagree, v0.3.0
   wins.

## 9. Limits of this spike

No benchmark was written or run. This spike was written from v0.1 only; v0.3.0 arrived later (section 10). Literature
coverage is three abstracts, not a survey; no systematic search of predictive-coding or
state-synchronisation work was done. Treat section 2 as a starting reading list.

## 10. Reconciliation with v0.3.0

v0.3.0 (`COORDINATION-DESIGN-v0.3.0.md`) is a reviewed design with recommended defaults that Nano
has not yet confirmed one by one. Its recommended next action is Stage 0 and 1: contract, traces,
oracle, simulator, broken-strategy tests. `coord-core` slice 1 covers part of that. Differences,
for the next slice to decide (card #1557). Nano said "Close the gaps first" on 2026-12-16; the rows marked Done are closed in this PR:

| v0.3.0 | `coord-core` slice 1 | Action |
| --- | --- | --- |
| Remove permanent, no resurrection (5.1) | Same | None |
| Single-valued title, greatest write stamp wins (5.1) | Same, `Stamp` total order | None |
| `completed` is a register under the same stamp rule (5.1 `SetCompleted`) | Done: `Op::SetCompleted { id, done }`, stamped register | None |
| Edit on unknown or retired ID is buffered or explicitly rejected, never silently dropped (5.1, G05) | Done: `Outcome::Rejected` (never added) or `Retired` (removed) | None |
| Every accepted op gets a classified outcome: visible, superseded, retired, rejected (6.3) | Done: `oracle::ledger` classifies every op by stamp | None |
| Causal supersession from origin-observed dependencies (G01, 6.4) | Done: `StampedOp::deps`, `oracle::validate`, `Outcome::Superseded` vs `ConcurrentLoser`; workload knob `stale_pct` | None |
| `ReplicaId = (AgentId, IncarnationId)`, unique `OpId` (5.1) | `ReplicaId = u8`, `Stamp` | Defer until restart tests |
| Independent seeded streams for workload and faults (G07, 8) | One splitmix64 stream, workload only | Fix when the simulator lands |
| Reorder op deferred, key grammar first (5.2, G06) | Reorder out of slice 1 | Consistent |
| Broken-strategy controls: erase all, omit final update, wrong winner, resurrect, unconfirmed prediction (6) | Flaws: ignore remove, arrival-order title, resurrect, drop set-completed, monotonic done, erase all, omit final update. Missing: unconfirmed prediction | Add with `predict` |
| Track split: controlled vs systems (4) | Track A (offline) vs B (model, gated) | Orthogonal; keep both |

The `coord-core` change is the only code here: `Op::Complete` became `Op::SetCompleted`, `StampedOp`
gained `deps`, `Params` gained `stale_pct`, and the oracle gained `ledger` and `validate`.

Gaps G08 to G12 (tail-loss recovery, byte accounting, CPU and freshness metrics, baseline lifecycle,
scale) bind the simulator and strategy slices, not slice 1.
