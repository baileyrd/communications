//! Pure task-list domain for the coordination benchmark: no I/O, no clocks, no strategy code.
//!
//! Semantics (docs/COORDINATION-BENCHMARK.md section 4): a task exists iff it has an `Add` and no
//! `Remove` (deletes are permanent); `title` is single-winner by highest [`Stamp`] among `Add` and
//! `Edit`; `done` is monotonic (any `Complete` sets it). No reordering.
pub mod oracle;
pub mod verify;
pub mod workload;

use std::collections::BTreeMap;

pub type TaskId = u32;
pub type ReplicaId = u8;

/// Total order that decides single-winner fields. Unique per operation.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Stamp {
    pub time: u64,
    pub replica: ReplicaId,
    pub seq: u32,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Op {
    Add { id: TaskId, title: String },
    Edit { id: TaskId, title: String },
    Complete { id: TaskId },
    Remove { id: TaskId },
}

impl Op {
    pub fn id(&self) -> TaskId {
        match self {
            Op::Add { id, .. } | Op::Edit { id, .. } | Op::Complete { id } | Op::Remove { id } => {
                *id
            }
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StampedOp {
    pub stamp: Stamp,
    pub op: Op,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Task {
    pub title: String,
    pub done: bool,
}

/// Observable list state, the only thing a strategy is judged on.
pub type State = BTreeMap<TaskId, Task>;
