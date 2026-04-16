# AI Daemon v2 -- Architecture Document

Synthesized from:
- ECOSYSTEM.md (prior RFL deep-think on phase dispatch)
- Possibilities convergence (4 genuine cross-branch agreements)
- Full source code review (4,059 LOC across 12 modules)
- Postgres research (SKIP LOCKED, JSONB, BRIN, ACID)
- SCHEMA_DRAFT.md (8 tables, 3 utility functions)

## The Rebuild in One Sentence

Replace scattered YAML/JSON file storage with Postgres, and replace the 880-line monolithic daemon.py with a thin orchestrator + phase dispatch, while keeping brain.py, watchdog.py, shared.py, notifier.py, and context.py unchanged.

## What Changes

### New modules
| Module | Lines (est) | Purpose |
|--------|-------------|---------|
| `db.py` | ~300 | All Postgres interactions. No other module writes SQL. |
| `phases.py` | ~80 | `next_phase()` pure function. No side effects. |

### Rewritten modules
| Module | Current | New | What changes |
|--------|---------|-----|-------------|
| `daemon.py` | 880 | ~600 | Split into dispatcher + 4 phase methods |
| `memory.py` | 574 | ~200 | Thin wrapper around db.py methods |

### Modified modules
| Module | Change |
|--------|--------|
| `reflector.py` | Store/load reflections from db.py instead of files |
| `explorer.py` | Store/load explorations from db.py instead of files |
| `cli.py` | Add `--db` flag, `migrate` command, `phase` command |
| `context.py` | Include phase info in context output (~5 lines) |

### Unchanged modules
| Module | Why unchanged |
|--------|--------------|
| `brain.py` | Pure LLM interaction, no storage |
| `watchdog.py` | Process supervision, no storage |
| `shared.py` | Logger, paths, heartbeat |
| `notifier.py` | WhatsApp bridge |
| `__init__.py`, `__main__.py` | Boilerplate |

## Architecture: The Daemon Loop (v2)

```
DAEMON LOOP
│
├── 1. Startup recovery
│   └── db.recover_orphaned_tasks()  -- reset in_progress → pending
│
├── 2. Check inbox (unchanged, file-based)
│
├── 3. Pick project
│   └── db.next_project_with_work()  -- replaces reg.next_due()
│
├── 4. Phase dispatch
│   ├── phase = project.phase
│   ├── if ONBOARD:  _phase_onboard(project)
│   ├── if PLAN:     _phase_plan(project)
│   ├── if EXECUTE:  _phase_execute(project)
│   └── if REVIEW:   _phase_review(project)
│
├── 5. Phase transition
│   └── new_phase = next_phase(project, memory, reflection)
│   └── db.update_project_phase(project.id, new_phase)
│
└── 6. Post-cycle
    ├── db.record_outcome(...)
    ├── notifier.notify_*(...)
    └── write_heartbeat(...)  -- still file-based
```

## Phase Dispatch (phases.py)

Pure function. No classes. No side effects. No I/O.

```python
from enum import Enum

class Phase(str, Enum):
    ONBOARD = "onboard"
    PLAN = "plan"
    EXECUTE = "execute"
    REVIEW = "review"
    COMPLETE = "complete"

def next_phase(
    phase: Phase,
    has_tasks: bool,
    has_learnings: bool,
    progress_pct: float,
    phase_cycles: int,
    consecutive_failures: int = 0,
    reflection_recommendation: str = "",
) -> Phase | None:
    """Returns new phase or None (stay in current phase).
    
    Transition rules (from ECOSYSTEM.md):
    
    ONBOARD → PLAN
      - .ai_daemon/learnings.md exists with 10+ lines
      - OR: phase_cycles >= 2
      - OR: project has prior memory
    
    PLAN → EXECUTE
      - project has pending tasks
    
    PLAN → COMPLETE
      - phase_cycles >= 3 and no tasks (nothing to do)
    
    EXECUTE → REVIEW
      - progress_pct >= 80%
      - OR: consecutive_failures >= 3
      - OR: phase_cycles >= 20
    
    REVIEW → EXECUTE
      - reflection says continue/adjust/reorder
    
    REVIEW → PLAN
      - reflection says replan
    
    REVIEW → COMPLETE
      - progress >= 95% and no failing tasks
    """
    ...
```

## The DB Layer (db.py)

Single connection with reconnection. All SQL lives here.

### Connection lifecycle

```python
import psycopg

class DB:
    def __init__(self, dsn: str):
        self._dsn = dsn
        self._conn: psycopg.Connection | None = None
    
    def _ensure(self):
        """Reconnect if connection dropped."""
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(self._dsn)
            self._conn.autocommit = False
    
    def _tx(self):
        """Context manager: commit on success, rollback on error."""
        self._ensure()
        try:
            yield self._conn
            self._conn.commit()
        except:
            self._conn.rollback()
            raise
```

### Transaction strategy

| Operation | Transaction scope | Why |
|-----------|------------------|-----|
| Claim task | Single statement (SKIP LOCKED) | Atomic, no explicit tx needed |
| Record outcome | `record_outcome()` SQL function | Atomic: inserts outcome + updates memory + updates project |
| Save brain decision | Single INSERT | Low risk, standalone |
| Phase transition | UPDATE + INSERT outcome | Needs atomicity |
| Brain cycle (10+ min) | NO transaction | Long-running, use claim+release pattern |

For brain cycles: claim the task (fast, atomic), run brain+hands outside any transaction, then record outcome in a separate transaction. If daemon crashes mid-brain, the task stays "in_progress" and startup recovery resets it.

### Key methods

```python
class DB:
    # Projects
    def add_project(self, name, path, **kwargs) -> int: ...
    def get_project(self, name: str) -> Project | None: ...
    def next_project_with_work(self) -> Project | None: ...    # SQL function
    def update_project(self, project: Project) -> None: ...
    def update_project_phase(self, project_id: int, phase: str) -> None: ...
    def list_projects(self, status: str = None) -> list[Project]: ...
    
    # Tasks (queue with SKIP LOCKED)
    def claim_next_task(self, project_id: int) -> Task | None: ...
    def add_tasks(self, project_id: int, tasks: list[TaskSpec]) -> int: ...
    def complete_task(self, task_id: int, outcome: str) -> None: ...
    def fail_task(self, task_id: int, outcome: str) -> None: ...
    def skip_task(self, task_id: int, reason: str) -> None: ...
    def get_pending_count(self, project_id: int) -> int: ...
    def recover_orphaned_tasks(self) -> int: ...              # startup recovery
    
    # Outcomes (time-series, append-only)
    def record_outcome(self, ...) -> None: ...                # SQL function
    def get_outcomes(self, project_id: int, limit=50) -> list[Outcome]: ...
    def get_success_rate(self, project_id: int, hours: int = 168) -> float: ...
    
    # Memory (per-project accumulated state)
    def get_project_memory(self, project_id: int) -> ProjectMemory: ...
    def update_stuck_level(self, project_id: int, level: int) -> None: ...
    def get_strategy_recommendation(self, project_id: int) -> dict: ...
    def add_note(self, project_id: int, note: str) -> None: ...
    
    # Brain decisions
    def save_brain_decision(self, project_id: int, task_id: int, decision) -> int: ...
    def get_recent_decisions(self, project_id: int, limit=10) -> list: ...
    
    # Explorations
    def save_exploration(self, project_id: int, trigger: str, tree_data, highlights) -> int: ...
    def get_latest_exploration(self, project_id: int) -> dict | None: ...
    def get_exploration_cooldown(self, project_name: str) -> float | None: ...
    def set_exploration_cooldown(self, project_name: str) -> None: ...
    
    # Reflections
    def save_reflection(self, project_id: int, reflection) -> int: ...
    def get_latest_reflection(self, project_id: int) -> dict | None: ...
    
    # Patterns
    def classify_error(self, error_text: str) -> dict | None: ...  # moves from memory.py
    def record_pattern_hit(self, pattern_type: str) -> None: ...
    
    # Schema management
    def ping(self) -> bool: ...
    def migrate(self) -> None: ...                              # CREATE TABLE IF NOT EXISTS
    def close(self) -> None: ...
```

### Startup recovery

```python
def recover_orphaned_tasks(self) -> int:
    """Reset in_progress tasks back to pending (daemon crashed mid-cycle)."""
    with self._tx() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE tasks
                SET status = 'pending',
                    claimed_at = NULL,
                    claimed_by = '',
                    updated_at = now()
                WHERE status = 'in_progress'
                  AND claimed_at < now() - interval '10 minutes'
            """)
            return cur.rowcount
```

## Stuck Escalation + Phase Integration

From ECOSYSTEM.md. The phase system reads stuck detection output:

| Stuck Level | Phase Effect |
|-------------|-------------|
| 0 (normal) | EXECUTE runs normally |
| 1 (cautious) | Brain context gets task_size="small" hint |
| 2 (decompose) | Triggers early REVIEW via consecutive_failures >= 3 |
| 3 (ask_human) | REVIEW triggers pause + notification |

Two systems, one reads the other. Phases don't replace stuck detection -- they consume it.

## What Stays File-Based

| What | Where | Why |
|------|-------|-----|
| Per-project learnings | `<project>/.ai_daemon/learnings.md` | Human-editable, git-trackable |
| Heartbeat | `data/heartbeat.json` | Ephemeral, written every cycle |
| Status | `data/status.json` | Ephemeral |
| PID file | `data/ai_daemon.pid` | Process management |
| Logs | `data/daemon.log` | Standard log rotation |
| Inbox | `data/inbox/*.json` | Drop-file pattern, simple |
| Pause flag | `data/pause` | File-exists check |

## Migration Path (Incremental, Not Clean Break)

1. **Install Postgres** (`sudo apt install postgresql`, create database)
2. **Write db.py** with full schema (auto-migrate on first run)
3. **Write migration script** (`ai_daemon migrate`): read YAML/JSON → INSERT into Postgres
4. **Write phases.py** (pure function, no storage dependencies)
5. **Rewrite daemon.py** as thin orchestrator calling db.py + phases.py
6. **Rewrite memory.py** as thin wrapper around db.py
7. **Modify reflector.py + explorer.py** to use db.py
8. **Test with one project** (dual-write: both files and Postgres for first week)
9. **Remove file-based storage** once validated

Step 5-7 can be done incrementally: each module migrates independently. No big-bang rewrite.

## Possibilities Convergence (Validation)

Two independent explorations with different seed questions merged and converged. 4 genuine cross-branch agreements:

1. **AI Task Queue Management** -- SKIP LOCKED queue confirmed. Maps to `claim_next_task()`.
2. **Project-Specific Isolation** -- Per-project memory, stuck state, phase. Maps to `project_memory` table.
3. **Enhanced Learning Mechanisms** -- Contextual learning + feedback. Maps to `brain_decisions` + `reflections` tables.
4. **Scalable Architecture** -- Modular, db.py owns all SQL. Confirmed by convergence.

All 4 points validated the architecture decisions independently.

## Net Estimate

| What | Lines |
|------|-------|
| db.py (new) | ~300 |
| phases.py (new) | ~80 |
| daemon.py (rewrite) | ~600 (down from 880) |
| memory.py (rewrite) | ~200 (down from 574) |
| reflector.py (modify) | ~20 lines changed |
| explorer.py (modify) | ~20 lines changed |
| cli.py (modify) | ~40 lines changed |
| context.py (modify) | ~5 lines changed |
| migration script | ~100 |
| **Total new/changed** | **~1,365 lines** |
| **Total removed** | **~750 lines** |
| **Net change** | **+615 lines, but -750 of complexity** |
