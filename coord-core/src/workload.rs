//! Seeded scripted workload. Same params give the same operations on every platform.
use crate::{Op, ReplicaId, Stamp, StampedOp, TaskId};

#[derive(Clone, Debug)]
pub struct Params {
    pub seed: u64,
    pub replicas: ReplicaId,
    pub ops: u32,
    /// Percent chance an op targets the most recently touched task (any replica).
    pub conflict_pct: u8,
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
    let (mut live, mut next_id, mut last): (Vec<TaskId>, TaskId, Option<TaskId>) =
        (vec![], 0, None);
    let mut out = Vec::with_capacity(p.ops as usize);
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
                50..=79 => Op::Complete { id },
                _ => {
                    live.retain(|x| *x != id);
                    Op::Remove { id }
                }
            }
        };
        out.push(StampedOp { stamp, op });
    }
    out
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
}
