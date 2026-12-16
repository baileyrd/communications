//! Seeded scripted workload. Same params give the same operations on every platform.
use crate::{Op, ReplicaId, Stamp, StampedOp, TaskId};
use std::collections::{BTreeMap, HashSet};

#[derive(Clone, Debug)]
pub struct Params {
    pub seed: u64,
    pub replicas: ReplicaId,
    pub ops: u32,
    /// Percent chance an op targets the most recently touched task (any replica).
    pub conflict_pct: u8,
    /// Percent chance a replica has not yet observed a given remote op on a task it writes to;
    /// 0 means every write is causally after everything before it.
    pub stale_pct: u8,
}

/// splitmix64: tiny, dependency-free, fixed algorithm.
pub struct Rng(u64);

impl Rng {
    pub fn new(seed: u64) -> Self {
        Rng(seed)
    }
    pub fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }
    /// Uniform-enough value in `0..n`; `n` must be non-zero.
    pub fn below(&mut self, n: u64) -> u64 {
        self.next_u64() % n
    }
}

pub fn generate(p: &Params) -> Vec<StampedOp> {
    assert!(p.replicas > 0, "replicas must be non-zero");
    let mut rng = Rng::new(p.seed);
    let mut seqs = vec![0u32; p.replicas as usize];
    // Op indices each replica has observed; an op's stamp time is its index.
    let mut seen: Vec<HashSet<usize>> = vec![HashSet::new(); p.replicas as usize];
    let mut by_task: BTreeMap<TaskId, Vec<usize>> = BTreeMap::new();
    let (mut live, mut next_id, mut last): (Vec<TaskId>, TaskId, Option<TaskId>) =
        (vec![], 0, None);
    let mut out: Vec<StampedOp> = Vec::with_capacity(p.ops as usize);
    for i in 0..p.ops {
        let replica = rng.below(p.replicas as u64) as ReplicaId;
        let seq = seqs[replica as usize];
        seqs[replica as usize] += 1;
        let stamp = Stamp {
            time: i as u64,
            replica,
            seq,
        };
        let title = format!("t{i}");
        let op = if live.is_empty() || rng.below(100) < 30 {
            let id = next_id;
            next_id += 1;
            live.push(id);
            last = Some(id);
            Op::Add { id, title }
        } else {
            let hot = last.filter(|id| live.contains(id) && rng.below(100) < p.conflict_pct as u64);
            let id = hot.unwrap_or_else(|| live[rng.below(live.len() as u64) as usize]);
            last = Some(id);
            match rng.below(100) {
                0..=49 => Op::Edit { id, title },
                50..=79 => Op::SetCompleted {
                    id,
                    done: rng.below(100) < 70,
                },
                _ => {
                    live.retain(|x| *x != id);
                    Op::Remove { id }
                }
            }
        };
        let deps = match &op {
            Op::Add { .. } => vec![],
            other => observe(
                &mut seen[replica as usize],
                &by_task[&other.id()],
                &out,
                replica,
                p.stale_pct,
                &mut rng,
            ),
        };
        seen[replica as usize].insert(i as usize);
        by_task.entry(op.id()).or_default().push(i as usize);
        out.push(StampedOp { stamp, op, deps });
    }
    out
}

/// Decides which earlier ops on a task the writing replica has observed: its own ops and the
/// task's `Add` always, each other op unless stale (decided once, then remembered). Closed under
/// dependencies, as causal delivery would be.
fn observe(
    seen: &mut HashSet<usize>,
    task_ops: &[usize],
    out: &[StampedOp],
    replica: ReplicaId,
    stale_pct: u8,
    rng: &mut Rng,
) -> Vec<Stamp> {
    for (n, &j) in task_ops.iter().enumerate() {
        let sure = n == 0 || out[j].stamp.replica == replica || seen.contains(&j);
        if sure || rng.below(100) >= stale_pct as u64 {
            seen.insert(j);
        }
    }
    for &j in task_ops.iter().rev() {
        if seen.contains(&j) {
            seen.extend(out[j].deps.iter().map(|d| d.time as usize));
        }
    }
    task_ops
        .iter()
        .filter(|j| seen.contains(j))
        .map(|&j| out[j].stamp)
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashSet;

    fn p(seed: u64) -> Params {
        Params {
            seed,
            replicas: 3,
            ops: 200,
            conflict_pct: 50,
            stale_pct: 40,
        }
    }

    #[test]
    fn same_seed_same_ops_different_seed_differs() {
        assert_eq!(generate(&p(7)), generate(&p(7)));
        assert_ne!(generate(&p(7)), generate(&p(8)));
    }

    #[test]
    fn stamps_are_unique_and_ops_reference_known_tasks() {
        let ops = generate(&p(1));
        crate::oracle::validate(&ops).unwrap();
        assert_eq!(
            ops.iter().map(|o| o.stamp).collect::<HashSet<_>>().len(),
            ops.len()
        );
        let mut added = HashSet::new();
        for o in &ops {
            match &o.op {
                Op::Add { id, .. } => assert!(added.insert(*id)),
                other => assert!(added.contains(&other.id())),
            }
        }
    }

    #[test]
    fn conflict_knob_raises_same_task_touches() {
        let touches = |pct| {
            let ops = generate(&Params {
                conflict_pct: pct,
                ..p(5)
            });
            ops.windows(2)
                .filter(|w| w[0].op.id() == w[1].op.id())
                .count()
        };
        assert!(touches(100) > touches(0));
    }

    #[test]
    fn stale_knob_creates_concurrent_losers_only_when_nonzero() {
        use crate::{oracle::ledger, Outcome};
        let losers = |stale_pct| {
            let ops = generate(&Params { stale_pct, ..p(3) });
            ledger(&ops)
                .values()
                .filter(|o| **o == Outcome::ConcurrentLoser)
                .count()
        };
        assert_eq!(losers(0), 0);
        assert!(losers(60) > 0);
    }

    #[test]
    fn every_op_has_a_classified_outcome() {
        let ops = generate(&p(11));
        assert_eq!(crate::oracle::ledger(&ops).len(), ops.len());
    }
}
