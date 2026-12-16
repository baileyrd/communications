//! Pure task-list domain for the coordination benchmark: no I/O, no clocks, no strategy code.
//!
//! Semantics (docs/COORDINATION-DESIGN-v0.3.0.md section 5.1): a task exists iff it has an `Add` and
//! no `Remove` (deletes are permanent). `title` and `done` are single-valued registers: the highest
//! [`Stamp`] among `Add` and the field's writes wins, and stamps respect happens-before (every op
//! records the ops its origin had observed in `deps`). Every accepted op gets an [`Outcome`]. No
//! reordering.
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
    SetCompleted { id: TaskId, done: bool },
    Remove { id: TaskId },
}

impl Op {
    pub fn id(&self) -> TaskId {
        match self {
            Op::Add { id, .. }
            | Op::Edit { id, .. }
            | Op::SetCompleted { id, .. }
            | Op::Remove { id } => *id,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StampedOp {
    pub stamp: Stamp,
    pub op: Op,
    /// Stamps of the ops on the same task that the origin had observed when it wrote this one
    /// (transitively closed, always including the task's `Add`, empty for `Add`).
    pub deps: Vec<Stamp>,
}

/// What became of an accepted op (v0.3.0 section 6, property 3).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    /// Its effect is in the final state.
    Visible,
    /// Overwritten by a write that causally follows it.
    Superseded,
    /// Lost to a concurrent write with a higher stamp.
    ConcurrentLoser,
    /// Targets a task that was removed.
    Retired,
    /// Targets a task that was never added.
    Rejected,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Task {
    pub title: String,
    pub done: bool,
}

/// Observable list state, the only thing a strategy is judged on.
pub type State = BTreeMap<TaskId, Task>;
