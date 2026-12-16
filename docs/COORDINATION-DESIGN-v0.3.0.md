---
title: "Comms Prototype: Beyond Human-Shaped Messaging"
version: 0.3.0
supersedes: 0.2.0
status: "Reviewed research design; recommended defaults pending confirmation"
date: 2026-11-17
review_scope: "Attached v0.2.0 design and cited primary literature; no implementation or benchmark audit"
changelog:
  - Added a prioritized assessment with concrete failure cases and remediation.
  - Separated application semantics, dissemination, prediction, and topology.
  - Defined proposed conflict, deletion, identity, and oracle contracts.
  - Separated exact predictive coding from speculative and approximate state.
  - Added deterministic simulation rules, fair controls, full cost accounting, and experiment gates.
  - Qualified CALM, snapshot compression, and information-theoretic claims.
  - Added agent-oriented extensions, decision questions, and primary references.
---

# Comms Prototype: Beyond Human-Shaped Messaging

## 1. Purpose and review conclusion

Find out when shared-state coordination and predictive encoding reduce the total cost of maintaining useful shared information among models and applications. Compare them against a competent reliable pub-sub baseline under the same application contract.

**Assessment:** v0.2.0 is a promising research outline. Its strongest elements are deterministic fault simulation, a small domain with concurrent mutations, explicit recovery costs, and the decision to test both shared state and prediction. It is ready for a bounded specification-and-harness phase. It needs firmer semantics and experimental controls before comparative results would be persuasive.

The principal risk is attribution: the three candidates currently combine different semantics, reliability mechanisms, encodings, and possibly topologies. A byte reduction could come from batching, accepting stale state, dropping losing updates, or using a cheaper network arrangement. The revised experiment makes those differences visible.

This revision proposes defaults so work can proceed without resolving every research question first. They are reviewer recommendations, not recorded user approvals. No implementation, measured improvement, or convergence proof is claimed here.

## 2. Detailed assessment and gap register

| ID | Priority | Gap in v0.2.0 | Why it matters | Recommendation |
| --- | --- | --- | --- | --- |
| G01 | Critical | “Every causally latest field update must survive” is ambiguous with LWW. | Two concurrent title edits can both be causally maximal; a single-valued title cannot display both. | Define causal supersession, a deterministic concurrent winner, and separate operation accountability from visible values. |
| G02 | Critical | Prediction has no commitment contract. | A likely completion transition is not evidence that another agent actually completed a task. | Exact mode decodes authoritative input; speculation remains separate until confirmed. |
| G03 | Critical | No independent semantic oracle. | Three replicas can converge on the same wrong result, including an empty list or resurrected tasks. | Build a history-based reference interpreter with deliberate broken-strategy controls. |
| G04 | High | Shared state, prediction, and pub-sub are treated as competing categories. | A CRDT can use pub-sub and predictive encoding simultaneously. | Separate layers and add controls that change one mechanism at a time. |
| G05 | High | Remove/edit, re-add, and map composition are unspecified. | A late field delta can recreate deleted data if membership and fields are merged independently. | Specify one task lifecycle and a causal map construction; test delayed and concurrent cases. |
| G06 | High | Fractional ordering specifies a sort order but not an insertion algorithm. | Equal position prefixes can leave no numeric midpoint; arbitrary byte strings also have non-dense prefix cases. | Specify valid key grammar, allocation, collision handling, and key-growth limits before implementing moves. |
| G07 | High | One shared RNG stream is offered as sufficient determinism. | Extra retransmissions consume draws and alter later workload or fault outcomes. | Freeze workload traces; derive independent deterministic streams and define event tie ordering. |
| G08 | High | Tail-loss recovery and “settles” lack measurable conditions. | NACKs miss a lost final operation without a later sequence announcement; periodic traffic never fully stops. | Add high-watermark exchange, recovery deadlines, and a fixed observation horizon. |
| G09 | High | Payload length is called wire cost. | It omits headers, ACKs, retransmits, broker fan-out, and sometimes lost transmissions. | Measure serialized protocol bytes and modeled link bytes separately. |
| G10 | High | No compute cost or freshness metric. | Smaller payloads may require expensive models or longer batching delays. | Measure host CPU separately and report visibility lag, staleness, and queue growth. |
| G11 | High | No baseline/model lifecycle. | Lost ACKs, eviction, restart, and drift can invalidate a predictive reference. | Use explicit retained baselines, model versions, resync fallback, and bounded caches. |
| G12 | High | Three replicas and short bursts hide growth. | Per-peer models, causal metadata, and tombstones may dominate over long runs. | Start with three replicas, then add scale and churn stress profiles. |
| G13 | Medium | Theory is stated too broadly. | CALM does not eliminate network traffic; lossy coding does not beat a lossless bound for the same task. | State assumptions and distinguish application correctness from theoretical analogies. |
| G14 | Medium | No direct evidence of AI benefit. | A task-list transport benchmark cannot establish reduced model tokens or better agent decisions. | Add a later agent integration experiment with equal task quality and full inference costs. |

Critical gaps affect what a correct result means. High-priority gaps affect recovery, fairness, or whether a result can be reproduced. Medium-priority gaps constrain interpretation and later generalization.

## 3. Research claims and boundaries

The architectural direction remains useful: applications can coordinate through a shared materialized state rather than explicit conversational choreography. However, physical replication still has senders, receivers, frames, causal relationships, and recovery traffic. The claim is reduced application-level choreography, not the disappearance of communication.

Three falsifiable hypotheses guide the prototype:

1. Delta-state replication can reduce total communication or recovery cost for some conflict, loss, and batching regimes while satisfying the same task semantics.
2. Prediction can improve encoding beyond ordinary delta compression when receivers possess useful, synchronized side information, after model and recovery costs are included.
3. Some agent decisions need only a subset or projection of shared state; relaxing full replication may offer a larger benefit than improving its encoding. Test this later as a different application contract.

Do not assume any strategy wins universally. A useful negative result identifies regimes where reliable pub-sub is cheaper or simpler.

The initial scope is non-Byzantine replicas, fixed membership, finite workloads, finite partitions, and recoverable packet faults. Consensus, arbitrary malicious peers, real network deployment, membership churn, and model-generated semantic judgments are later profiles.

## 4. Separate the design layers

| Layer | Common contract | Variable under test |
| --- | --- | --- |
| Application | Task lifecycle, field conflicts, ordering, accepted operations | Later: exclusive claims or relevance projections |
| Replication | Same eventual materialized result | Reliable operation dissemination versus delta-state joins |
| Encoding | Recover equivalent authoritative information | Plain encoding, ordinary baseline deltas, predictive encoding |
| Transport | Same link model and accounting policy | Later: peer mesh versus brokered fan-out |
| Consumer | Committed view and declared freshness | Later: speculative views and approximate utility |

Run two tracks. The **controlled track** holds topology, domain rules, batching opportunities, and basic codec policy constant. The **systems track** compares complete practical arrangements, such as brokered pub-sub against peer replication; describe the changed assumptions in every result.

This retains independent strategy implementations while sharing only the domain contract, frame-accounting boundary, workload, and verifier. Avoid a shared replication engine that implements all candidates and hides their actual costs.

## 5. Proposed task semantics

### 5.1 Identity, causality, and field resolution

Use `ReplicaId = (AgentId, IncarnationId)` and an increasing local mutation counter to form a unique `OpId`. A new incarnation prevents identifier reuse after restart. Keep logical timestamps distinct from virtual time: `Tick` schedules events; Lamport counters order writes. Increment Lamport time on local events and advance it when receiving larger remote timestamps.

For the first profile, fields are single-valued registers ordered by a total write stamp containing Lamport time and unique writer identity. This order must respect happens-before; its ordering of concurrent writes is a deterministic policy, not evidence that one occurred later in physical time.

Proposed rules:

- `Add` creates one globally unique `TaskId` with title, completion, and position initialized atomically.
- `EditTitle`, `SetCompleted`, and `Move` update distinct registers. Concurrent writes to different fields survive independently.
- A causally later write to the same field supersedes the earlier value. For concurrent writes, the greatest write stamp wins visibly.
- `Remove` permanently retires that `TaskId`. Concurrent or delayed edits cannot resurrect it. Recreating a task requires a new ID.
- Mutations targeting retired or unknown IDs have explicit rejection or dependency-buffering outcomes. An edit received before its valid creation is not silently discarded.
- Repeated delivery of an operation has no additional domain effect.

This permanent-ID retirement rule is a simplifying recommendation. It is not automatically the behavior of an ordinary add-wins OR-Set. If same-ID re-add is required, select and specify add-wins or remove-wins semantics and revise the oracle. Fields and causal membership must be composed so a field join cannot recreate removed membership.

Field winners may be enough for coordination but inadequate for preserving competing agent proposals. An optional multi-value register or proposal log can retain concurrent alternatives for later adjudication. Measure its storage and workflow costs separately.

### 5.2 Ordering and moves

Retain fractional indexing as a candidate for independently reorderable tasks, with explicit limitations. Fractional indexing can interleave concurrent runs and can grow long keys; it does not promise adjacency preservation [R4].

Specify `allocate_between(left, right, op_id)` with a valid key grammar and sentinel rules. Sorting `(position, tie_breaker)` gives a total order but does not prove that another key can be allocated between every adjacent pair. For example, two equal fractional positions distinguished only by writer IDs do not have a fractional midpoint. General `Vec<u8>` ordering also has prefix boundaries such as `[1]` and `[1, 0]` with no intervening finite byte string.

Before choosing an implementation, require a documented collision-resolution or structured-identifier scheme that handles those cases. Reject invalid keys, cap resource use, and report key length. Do not quietly renumber every task: safe distributed compaction is a separate protocol with its own traffic and correctness obligations.

Resolve `after` and `before` anchors once at the mutation's origin and transmit the resulting placement value. Receivers must not reinterpret the anchors against their own arrival-dependent lists. Define head/tail insertion, a moved task used as its own anchor, missing anchors, and inconsistent anchor pairs. Concurrent moves of the same task use the position-register winner; concurrent moves of different tasks can violate human adjacency intent while still satisfying this contract.

## 6. Correctness and independent verification

Use an immutable accepted-operation trace and an independent, simple reference interpreter. It may retain complete history because it is test machinery, not a measured participant. Give strategies only local mutations and actually delivered frames; never expose the oracle, remote truth, or future operations to them.

Record origin-observed dependencies for causal cases. The oracle computes expected task membership and per-field winners from the contract, not from network delivery order or whichever strategy happens to finish first.

Required properties:

1. **Valid committed state:** every visible task and field is justified by an accepted creation or write and the declared conflict rules. Guesses cannot create authoritative records.
2. **Convergence:** after required information is eventually disseminated, all committed views equal the oracle's canonical ordered view.
3. **Semantic completeness:** every accepted operation has a classified outcome: visible, superseded, retired by deletion, or explicitly rejected under the contract. A concurrent loser need not remain visible, but it cannot disappear without an explanation in the verification ledger.
4. **Causal preservation:** a causally newer same-field write cannot lose to its predecessor. Concurrent writes to independent fields must not erase one another.
5. **Deletion safety:** delayed data cannot resurrect a retired ID.
6. **Idempotence and recovery:** duplication, retransmission, and baseline repair preserve the same result.

Keep operation accountability in the oracle ledger initially. This does not impose indefinite per-operation audit retention on every strategy. If production auditability is later required, add it to the application contract and charge all participants accordingly.

Test the checker with strategies that erase all data, omit the final update, choose an incorrect concurrent winner, resurrect a removed task, or expose an unconfirmed prediction. Each must fail. Test CRDT joins for associativity, commutativity, and idempotence, and test the chosen composition rather than only its component registers.

Canonical equality means identical ordered task values under an explicit serialization, not equal Rust memory layouts. Encode lengths, integer widths, string bytes, and ordering deterministically. Hashes are efficient diagnostic summaries; final correctness uses direct canonical equality, so hash collision assumptions are not the sole oracle.

## 7. Protocol requirements

### 7.1 Reliable pub-sub baseline

Use per-origin sequence numbers, duplicate suppression, dependency handling, retransmission, and periodic high-watermark or digest exchange. NACKs alone cannot detect a dropped final update with no following frame. Specify retry intervals, loss of the NACK itself, retransmission batching, and repair when requested history has been pruned.

A broker's acceptance ACK is not proof that subscribers have received or applied an operation. State which ACKs mean receipt, successful application, or durable persistence; only measure the durability level implemented. Provide checkpoint fallback when replay is unavailable, with all bytes and state retention charged.

### 7.2 Delta-state shared coordination

Use delta mutators and a documented join/causal-context construction. The delta-CRDT literature distinguishes eventual convergence from causal consistency and gives anti-entropy mechanisms for each [R1]. Select the required guarantee explicitly.

For the first profile, preserve the semantic dependencies required by the map and deletion contract. Document whether this uses causal delta intervals, a self-contained causal context, or buffered repair. A plain maximum counter per peer cannot describe arbitrary gaps unless sequencing or additional gap metadata makes it sufficient.

Specify duplicate joins, missing predecessors, delta-buffer retention, per-peer progress, tombstone retention, and fallback to a full state. With fixed membership and no restart, retain deletion metadata initially and report growth. Do not garbage-collect it using elapsed time alone. A later compaction design must establish causal stability or explicitly retire old replicas and define their rejoin protocol.

### 7.3 Exact predictive encoding

Maintain two views: authoritative committed state and an optional speculative projection. A stochastic transition estimate can improve symbol coding or predict a candidate update, but it does not authorize that update. Exact mode reconstructs every accepted authoritative change or its equivalent resolved state without relying on a guess being correct.

Retain ordinary acknowledged-baseline delta encoding as a control. Snapshot-compression practice anchors encoding to a receiver-confirmed baseline [R5]. That establishes safe reference selection, not safe promotion of arbitrary predicted events.

Each baseline reference identifies the directed peer session, incarnation, snapshot sequence, canonical state digest, and model/codec version where relevant. A Lamport timestamp alone is not a globally complete state epoch in a multi-writer system. ACKs identify the exact validated snapshot they acknowledge, rather than merely the largest number seen.

Required recovery behavior:

- Decode against the retained immutable baseline, validate the result, then merge under the domain rules; never overwrite the receiver's concurrent local writes with a remote snapshot.
- ACK only after successful reconstruction and validation. If receipt and application ACKs differ, encode that distinction.
- Handle lost or stale ACKs idempotently; stale ACKs cannot move a session to an incompatible reference.
- If a referenced baseline is absent, request repair or a self-contained snapshot. Bound buffered deltas, baselines, retries, and repair storms.
- Negotiate model identity and deterministic parameters. Charge model initialization, updates, distribution, and resets.
- Reset or reestablish session state after restart, incarnation change, model mismatch, or eviction. Test loss in both directions.

Static prediction (“state remains unchanged”) is primarily an ordinary delta-compression control. Stage 2 may use transition tables or a small state-space estimator, but must show additional value over that control. Prefer simple bounded models before adding model inference.

**Silence rule:** no-change periods can avoid application payload, but silence on a lossy asynchronous channel is not proof of agreement. Headers, digests, ACKs, timing conventions, and eventual repair still have costs. For a scheduled deterministic evolution known to both peers, zero-residual encoding may be possible; specify its shared inputs and synchronization assumptions. Do not apply that reasoning to unobserved stochastic decisions.

### 7.4 Approximate and speculative profiles

Keep these outside the primary exact-results table. An approximate profile may tolerate bounded staleness or title similarity, while membership, deletion, and authorization remain exact. Define field-specific distortion, task utility, correction deadlines, and error consequences before running it.

Lossy schemes can save more bytes by solving a different problem; they do not violate a lossless lower bound. Speculative reads should expose confidence and provenance and must not trigger irreversible external work without a separate commitment rule.

## 8. Deterministic simulator contract

Use a discrete-event queue ordered by `(Tick, event_class, insertion_sequence)`, with event-class precedence specified in a versioned run manifest. Define local mutation, delivery, timer, partition-change, and observation ordering. Avoid zero-time timer loops and unspecified iteration order.

Derive independent deterministic streams from a root seed for workload generation, directed-link fault processes, duplication, protocol-local jitter, and model initialization. Freeze and hash workload traces before comparisons. An extra retry must never change future task operations.

Prefer scripted time-varying link availability and latency processes for matched scenarios. Strategies send different numbers of frames, so they cannot literally receive the same packet losses. Report matching at the scenario/process level, and repeat over independent seeds. If per-frame randomness is used, key draws deterministically by directed link and transmission ordinal; do not claim that ordinal matching equates packets across strategies.

Primary traces contain resolved domain writes generated from a deterministic reference scenario. This isolates dissemination from workload feedback. A later closed-loop profile generates agent intents from each replica's actual view; compare task outcomes there because different visibility can legitimately change the operation trace.

Add bandwidth, frame-size/fragmentation, and queue-capacity settings alongside latency, loss, reordering, duplication, and asymmetric finite partitions. Without queues or a compute-delay model, reduced bytes do not automatically improve simulated latency. Initially label CPU-free simulated convergence as such. If modeled CPU delays are added, disclose their calibration separately from host measurements.

No finite convergence deadline is guaranteed under permanent partitions, unbounded delay, or adversarial loss. The liveness claim assumes eventual opportunities for successful dissemination and continuing repair. A finite test horizon gives an empirical outcome, not an unconditional liveness proof.

## 9. Convergence, freshness, and cost metrics

Define workload end `T_end`, observation horizon `H`, and a fixed post-burst measurement window before running a case. Periodic repair continues through that window; do not stop accounting as soon as a strategy first looks correct.

Record first exact equality, any later regression, and final equality. Compute stable observed convergence retrospectively as the earliest tick after which every observation through `H` matches the oracle and no pending domain-bearing delivery in that run can invalidate it. This is a finite-run measurement, not proof about all future schedules. Report repair completion separately from application-view equality.

| Metric | Required accounting |
| --- | --- |
| Serialized protocol bytes | Every data, ACK, NACK, digest, checkpoint, model, repair, and handshake frame |
| Modeled link bytes | Protocol bytes plus the declared framing/header/fragmentation model on every hop; include sent frames subsequently lost |
| Network duplication | Count additional copies at the point the model creates them; disclose whether they represent extra link transmissions |
| Phase totals | Bootstrap, active burst, fixed recovery window, and steady idle rate; recovery during a burst still counts as recovery by frame type |
| Normalized bytes | Total per accepted workload operation, per successful operation outcome where applicable, and total run bytes |
| Convergence | Across independent runs: median, tail, sample count, horizon, and non-convergence fraction |
| Freshness | Origin-to-peer visibility lag for selected writes, stale-read rate, stale exposure duration, and conflict resolution latency |
| Runtime | Separate host CPU/elapsed measurements for encode, decode, join, model update, and materialization; disclose machine/build |
| Memory | Live state, capacity-aware heap allocations, histories, causal metadata, models, queues, baselines, and buffers; peak and final |
| Central resources | Broker CPU, bytes, queues, and storage as well as all-replica totals |
| Ordering | Position-key median/max length and allocation or compaction failures |
| Maintainability | LOC as a secondary descriptive measure, plus dependencies, protocol states, recovery paths, and test burden |

`payload.len()` alone is serialized payload size, not complete wire bytes. `size_of` alone misses heap allocations, capacity, shared ownership, and allocator overhead. Label estimated memory separately from process RSS and exclude oracle/simulator memory from replica estimates while reporting harness overhead independently.

Broker hops do not imply a universal twofold total cost or latency: fan-out, batching, path delays, and retransmission interact. Count actual modeled transmissions rather than multiplying by a constant.

Runs not converged by `H` are right-censored. Show their fraction and censoring horizon; do not silently drop them from percentiles. A tail above the observation limit is unresolved. Do not advertise p99 from a small successful subset. Preserve raw results and confidence intervals for paired comparisons.

## 10. Experiment matrix and fair controls

Recommended starting profile, explicitly provisional: three fixed replicas; 1,000 accepted operations over 10,000 ticks; median healthy one-way latency 5 ticks; digest intervals of 10, 50, and 200 ticks; recovery observation of 10,000 ticks after the last mutation or partition healing, whichever is later. Keep byte accounting windows matched within each comparison.

Begin with correctness microcases before large sweeps. Then use a staged matrix rather than one unmanageably large Cartesian product:

- Loss: 0%, 1%, 5%, 10%, 20%, 30%; include a correlated burst-loss profile.
- Conflict targeting: low, moderate, and hot-task contention; report realized causal concurrency rather than only the generator's target probability.
- Predictability: unpredictable operations, predictable transition structure with independent noise, and an abrupt regime shift.
- Data shape: small and large title payloads, skewed task popularity, repeated writes to one field, repeated insertion into one gap, and delete-heavy churn.
- Faults: final-frame loss, ACK-only loss, asymmetric partition/heal, checkpoint loss, and delayed pre-deletion data.
- Scale extensions: 3, 10, and 30 replicas; longer runs to expose retained-history and model growth.

Use at least 30 matched seeds for exploratory comparisons; increase sampling for tail estimates until uncertainty is acceptable and show the interval. Freeze tuning seeds and evaluate on held-out traces. Models may learn only from observations available at that peer, including whatever explicit model updates the protocol pays to transmit. Do not share the workload RNG seed or latent ground truth with predictors.

Required controls:

| Control | What it isolates |
| --- | --- |
| Reliable sequenced pub-sub | Competent operation-dissemination baseline |
| Delta-state replication | State-join dissemination under the common contract |
| Ordinary acknowledged-baseline delta encoding | Benefits of delta encoding without learned prediction |
| Predictive encoding over the same repair/session mechanism | Incremental benefit of the predictor |
| Equivalent batching and ordinary compression options | Savings from amortization and generic coding |
| Later: predictive encoding over CRDT dissemination | Whether the two proposed directions complement each other |

Report bytes versus visibility lag across batching/digest settings. Give each candidate comparable tuning opportunities; an artificially chatty baseline is not evidence for a new paradigm.

## 11. Rust boundary recommendations

Keep the existing ports-and-adapters direction. The v0.2.0 trait sketches describe useful boundaries but are not yet a compilable or complete protocol specification.

Retain `AgentId`, `Tick`, `Task`, `LocalMutation`, `Envelope`, `Target`, `TransportOutbox`, and `CoordinationReplica` as concepts, with these changes:

| Boundary | Recommended change |
| --- | --- |
| Identity | Add incarnation-aware `ReplicaId`, unique `OpId`, explicit write stamps, and origin-observed context |
| Local input | Distinguish a user intent with anchors from an accepted resolved domain mutation |
| `apply_local` | Return an explicit outcome/error; distinguish rejection from successful no-op |
| `on_receive` | Return decode/protocol errors; bounded parsing and allocation; no partial state changes on invalid frames |
| `on_tick` | Keep initially, or expose deterministic next deadlines; charge timer/model work in runtime measurements |
| `view` | Expose committed state; speculative state uses a separate interface |
| Memory | Return a labeled breakdown of estimated allocations rather than one unexplained byte count |
| Outbox | Retain typed targets; expand broadcast into directed transmissions under one documented policy |
| Instrumentation | Independent simulator accounting observes emitted bytes and deliveries; strategies cannot self-report away costs |

Choose and version a binary schema before reporting bytes. Include protocol version, message kind, sender session, sequencing/baseline information, and integrity metadata where required. Use fixed-point or specified deterministic arithmetic for predictors if cross-platform replay is a goal. Explicitly handle counter overflow and configured resource limits.

Repository layout:

- `core/`: identities, domain contract, accepted mutations, canonical view, and ordering algorithm.
- `oracle/`: independent history interpreter, invariants, negative controls, and trace validation.
- `transport/`: deterministic event engine, links, queues, faults, and accounting.
- `strategy_pubsub/`: sequenced operations, repair, and checkpoint fallback.
- `strategy_shared/`: causal delta-state composition and anti-entropy.
- `strategy_predict/`: baseline sessions, ordinary delta control, predictive codec, and repair.
- `bench/`: trace generation, matrix execution, raw artifacts, statistics, and reports.

Reuse existing suitable primitives where possible, but record dependency versions and included costs. A blanket ban on protocol crates can bias the experiment toward implementation experience. LOC is not a correctness or efficiency gate.

## 12. Build order and acceptance gates

| Stage | Deliverable | Gate before advancing |
| --- | --- | --- |
| 0 | Executable domain contract and trace format | Hand-checked conflict/deletion/order examples; recommended defaults recorded |
| 1 | Oracle and deterministic simulator | Replay equivalence; verifier rejects deliberately incorrect strategies; accounting microcases pass |
| 2 | Reliable pub-sub baseline | Final-update loss, duplicate delivery, partition healing, and bounded replay/checkpoint recovery pass |
| 3 | Delta-state strategy | Join properties, causal composition, deletion safety, and differential oracle checks pass |
| 4 | Ordinary baseline-delta control | Lost ACK, missing baseline, eviction, and concurrent local-write tests pass |
| 5 | Predictive encoder | Exact reconstruction on noisy/drifting workloads; no ground-truth leakage; model costs included |
| 6 | Controlled comparative report | Held-out runs, failures included, full cost ledger, uncertainty, and reproducible raw artifacts |
| 7 | Optional extensions | Separate approval of changed semantics or deployment scope where needed |

Use bounded exhaustive exploration for very small histories and schedules, then randomized/property testing with minimized failing traces. Deterministic simulation supports reproducibility; it does not replace algebraic reasoning or justify correctness across all schedules.

Before performance runs, define what improvement would justify added complexity. A proposed screening rule is a material reduction in total bytes at comparable freshness and correctness, without unacceptable CPU or memory growth; choose numeric budgets based on the intended deployment. Publish Pareto tradeoffs if no single configuration dominates.

Each result bundle should contain source revision, dependency lockfile, build settings, trace hash, simulator/protocol versions, root and derived seeds, configuration, raw per-run records, failure traces, and report-generation instructions. Host timings need machine details, warm-up policy, repetitions, and separate profiling runs.

## 13. Additional concepts for consideration

### CALM and invariant confluence

CALM connects coordination-free consistent computation with monotonic logic in its formal setting [R2]. It does not say that shared state requires no messages, or that arbitrary non-monotonic business rules can be ignored. Analyze the actual operations and invariants; invariant confluence provides a framework for doing so [R3].

An eventual winning `claimed_by` field does not guarantee that only one agent executed a task during a partition. A later exclusive-claim profile should distinguish tentative claims, admitted ownership, and external effects. Compare explicit coordination, a single authority, or preallocated ownership rights, with each option's availability restrictions. Do not count a corrected ownership display as undoing duplicate real-world work.

### Information-theoretic accounting

Slepian–Wolf concerns lossless coding of correlated sources under stated source and coding assumptions [R6]. Conditional entropy is a useful conceptual target for how much receiver side information can help; it is not a ready-made bound on this interactive, finite, fault-tolerant protocol. Any estimated comparison must define the source, available side information, delay, error allowance, and symbol unit.

A lossless codec cannot simply suppress an uncertain event because it was likely. Account for the event identity, timing, confirmation, model synchronization, and repair. Treat approximate semantic communication as a rate-distortion/utility tradeoff under a different contract.

### Relevance-based replication

Agents may need only unresolved dependencies or tasks within a capability scope. Compare full replication with declared subscriptions or query projections. Track missed dependencies and decision quality. Savings here come from reducing required information, not merely compressing the same task list.

### Provenance, confidence, and conflicting proposals

For an agent-facing extension, attach origin, evidence reference, confidence, and status such as proposed/accepted/retracted. Confidence is metadata, not authorization. Compare the coordination cost of retaining alternatives against LWW's simpler single winner.

### Hybrid adaptation

A hybrid could switch between predictive deltas and self-contained updates when observed residual size or repair cost crosses a threshold. Add hysteresis and model-version synchronization to prevent oscillation. Include switching traffic and test regime shifts. This is an experiment after fixed candidates establish trustworthy controls.

### Actual model/application cost

The initial benchmark measures replicated-state coordination, not model reasoning efficiency. A later agent study should compare structured shared views against message histories on the same task, recording prompt tokens, inference calls, tool invocations, latency, accepted outcomes, and duplicate work. Include a structured-message baseline so a benefit from removing verbose natural language is not mistaken for a new transport advantage.

### Security and deployment boundaries

Trusted peers simplify the prototype. Even so, bound frame sizes, dependency buffers, decompression work, and model caches. A deployment study must add authentication, authorization, replay protection across sessions, and trust boundaries. A digest detects an expected-state mismatch; it does not authenticate its sender. Treat malicious-peer tolerance as a separate design problem.

## 14. Questions and recommended defaults

These questions affect later scope; they need not block the contract-and-harness phase.

| Question | Recommended initial default | Consequence of choosing otherwise |
| --- | --- | --- |
| Is the main objective network cost, total machine cost, or model inference cost? | Report bytes, freshness, CPU, and memory separately; prioritize no single winner yet. | An inference-first goal needs a model integration workload earlier. |
| Are concurrent title edits allowed to resolve to one winner? | Single-valued causal LWW with oracle accountability. | Preserving alternatives requires multi-value state and a resolution workflow. |
| Can a deleted task be restored under the same ID? | No; recreate using a new ID. | Same-ID restoration needs explicit membership/re-add semantics. |
| Does task adjacency carry meaning beyond final order? | No; independent tasks may interleave. | Grouped steps or textual sequences require a stronger ordering contract. |
| Are predictions allowed to affect committed state before confirmation? | No; exact authoritative decoding first. | Speculative action needs rollback/commit rules and different safety metrics. |
| Should approximate semantics be tested now? | Defer until the exact track passes. | Define distortion and utility budgets before mixing them into results. |
| Should the baseline use a broker? | Common peer topology in the controlled track; broker in a separate systems track. | A mixed-topology comparison measures an architectural bundle. |
| How much idle traffic is acceptable? | Sweep digest intervals and report idle bytes/tick against repair latency. | A fixed budget should come from a deployment freshness requirement. |
| Are restart, membership churn, or durable storage required in the first result? | No; fixed live membership first, with identity designed for later restart tests. | Include persistence and rejoin costs and revise liveness assumptions. |
| Should this prototype immediately alter the Communications roadmap? | Keep it as a bounded research design until scope and repository integration are explicitly selected. | Roadmap integration requires checking current repository authorities and avoiding duplicate implementations. |

**Recommended next action:** implement Stage 0 and Stage 1 as one bounded slice: the semantic contract, immutable traces, independent oracle, deterministic event engine, and broken-strategy verifier tests. Those artifacts make later protocol results meaningful.

## 15. References and evidence status

Primary sources checked on 2026-11-17. They support the named concepts; the proposed defaults, architecture choices, tests, and acceptance gates are review recommendations rather than results established by these papers.

- **[R1]** Almeida, Shoker, and Baquero, *Delta State Replicated Data Types*, journal version 2018. [Paper and version history](https://arxiv.org/abs/1603.01529). Supports delta-state construction and distinct eventual/causal anti-entropy guarantees.
- **[R2]** Hellerstein and Alvaro, *Keeping CALM: When Distributed Consistency is Easy*, 2019. [Paper](https://arxiv.org/abs/1901.01930). Supports the monotonicity/coordination relationship within its stated setting.
- **[R3]** Bailis et al., *Coordination Avoidance in Database Systems*, extended version 2014. [Paper](https://arxiv.org/abs/1402.2237). Supports analyzing coordination requirements through application invariants and operations.
- **[R4]** Evan Wallace, *CRDT: Fractional Indexing*, 2022. [Author's explanation](https://madebyevan.com/algos/crdt-fractional-indexing/). Documents precision, equal-position, key-growth, and interleaving limitations.
- **[R5]** Glenn Fiedler, *Snapshot Compression*, 2015. [Author's implementation discussion](https://www.gafferongames.com/post/snapshot_compression/). Describes acknowledged baselines, initialization, and remaining packet overhead. Used instead of relying on an unspecified “Quake-style” protocol.
- **[R6]** Slepian and Wolf, *Noiseless Coding of Correlated Information Sources*, IEEE Transactions on Information Theory 19(4), 1973. [Original paper](https://web.mit.edu/6.454/www/www_fall_2001/kusuma/slepwolf.pdf), [DOI](https://doi.org/10.1109/TIT.1973.1055037). Supports correlated-source coding under formal assumptions.

No repository, protocol implementation, benchmark artifact, or external agent was reviewed as part of this document assessment. All performance advantages remain hypotheses until the proposed experiments run.
