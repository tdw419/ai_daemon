# AI Daemon v2 -- Postgres Schema Draft

> Status: DRAFT -- awaiting possibilities exploration results before finalizing

## Design Principles

1. **db.py owns all SQL** -- no raw queries outside that module
2. **Transaction-friendly** -- crash recovery means incomplete cycles roll back
3. **SKIP LOCKED for task queue** -- enables future multi-worker without rearchitecting
4. **JSONB for flexible data** -- brain decisions, exploration results, reflection output
5. **BRIN for time-series** -- outcomes are append-only, naturally ordered by time
6. **Keep file-based what should be files** -- learnings.md, heartbeat, logs, inbox

## Schema

```sql
-- ── Projects ──────────────────────────────────────────────────────────

CREATE TABLE projects (
    id          SERIAL PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    path        TEXT NOT NULL,
    language    TEXT DEFAULT '',
    test_command TEXT DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'approved'
                CHECK (status IN ('proposed','approved','active','fixing','complete','archived')),
    priority    INT NOT NULL DEFAULT 5,
    phase       TEXT NOT NULL DEFAULT 'onboard'
                CHECK (phase IN ('onboard','plan','execute','review','handoff')),
    skills      TEXT[] DEFAULT '{}',
    description TEXT DEFAULT '',
    
    -- Stats (denormalized for fast reads)
    total_tasks     INT DEFAULT 0,
    done_tasks      INT DEFAULT 0,
    failed_tasks    INT DEFAULT 0,
    last_cycle_at   TIMESTAMPTZ,
    
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_projects_status ON projects(status);
CREATE INDEX idx_projects_phase  ON projects(phase);

-- ── Tasks (the queue) ─────────────────────────────────────────────────

CREATE TABLE tasks (
    id          SERIAL PRIMARY KEY,
    project_id  INT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    description TEXT DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','in_progress','done','failed','skipped')),
    
    -- Queue mechanics
    priority    INT NOT NULL DEFAULT 5,
    attempt_count INT NOT NULL DEFAULT 0,
    max_attempts  INT NOT NULL DEFAULT 3,
    
    -- Execution results
    outcome     TEXT DEFAULT '',
    claimed_at  TIMESTAMPTZ,          -- when a worker grabbed this
    claimed_by  TEXT DEFAULT '',       -- worker identifier (future: multi-worker)
    completed_at TIMESTAMPTZ,
    
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The task queue: workers grab the next pending task atomically
CREATE INDEX idx_tasks_queue ON tasks(project_id, status, priority)
    WHERE status IN ('pending', 'in_progress');

CREATE INDEX idx_tasks_project ON tasks(project_id);


-- ── Outcomes (append-only time-series) ────────────────────────────────

CREATE TABLE outcomes (
    id          SERIAL PRIMARY KEY,
    project_id  INT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_id     INT REFERENCES tasks(id) ON DELETE SET NULL,
    
    success     BOOLEAN NOT NULL,
    exit_code   INT DEFAULT 0,
    
    -- Test results
    tests_before_pass INT DEFAULT 0,
    tests_before_total INT DEFAULT 0,
    tests_after_pass  INT DEFAULT 0,
    tests_after_total INT DEFAULT 0,
    
    -- What happened
    files_changed TEXT[] DEFAULT '{}',
    errors      TEXT DEFAULT '',
    strategy    TEXT DEFAULT '',
    model_used  TEXT DEFAULT '',
    duration_s  REAL DEFAULT 0,
    attempt_number INT DEFAULT 1,
    
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- BRIN index: outcomes are naturally time-ordered, append-only
CREATE INDEX idx_outcomes_time ON outcomes USING BRIN(created_at);
CREATE INDEX idx_outcomes_project ON outcomes(project_id);
CREATE INDEX idx_outcomes_task ON outcomes(task_id);


-- ── Brain Decisions ───────────────────────────────────────────────────

CREATE TABLE brain_decisions (
    id          SERIAL PRIMARY KEY,
    project_id  INT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_id     INT REFERENCES tasks(id) ON DELETE SET NULL,
    
    action      TEXT NOT NULL,         -- execute_task, skip, needs_human
    analysis    TEXT DEFAULT '',       -- what the brain found
    approach    TEXT DEFAULT '',       -- plan of attack
    task_prompt TEXT DEFAULT '',       -- full executor prompt
    reasoning   TEXT DEFAULT '',
    confidence  REAL DEFAULT 0.0,
    
    -- Model info
    model_used  TEXT DEFAULT '',
    brain_type  TEXT DEFAULT '',       -- rfl-plan, rfl-decide, direct
    
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_brain_decisions_project ON brain_decisions(project_id);


-- ── Project Memory (per-project accumulated wisdom) ───────────────────

CREATE TABLE project_memory (
    id          SERIAL PRIMARY KEY,
    project_id  INT NOT NULL UNIQUE REFERENCES projects(id) ON DELETE CASCADE,
    
    total_cycles    INT DEFAULT 0,
    total_successes INT DEFAULT 0,
    total_failures  INT DEFAULT 0,
    consecutive_failures INT DEFAULT 0,
    
    -- Stuck state
    stuck_level INT DEFAULT 0,         -- 0=normal, 1=cautious, 2=decompose, 3=ask_human
    stuck_since TIMESTAMPTZ,
    
    -- Free-form notes
    notes       TEXT DEFAULT '',
    
    -- Last N outcomes summary (JSONB for flexibility)
    recent_outcomes JSONB DEFAULT '[]',
    
    -- Strategies tried
    strategies_tried JSONB DEFAULT '{}',
    
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ── Patterns (cross-project error classification) ─────────────────────

CREATE TABLE patterns (
    id          SERIAL PRIMARY KEY,
    pattern_type TEXT NOT NULL,        -- borrow_checker, timeout, etc.
    match_triggers TEXT[] NOT NULL,    -- strings that match this pattern
    advice      TEXT NOT NULL,
    hit_count   INT DEFAULT 0,
    last_seen_at TIMESTAMPTZ,
    
    UNIQUE(pattern_type)
);


-- ── Explorations (possibility tree results) ───────────────────────────

CREATE TABLE explorations (
    id          SERIAL PRIMARY KEY,
    project_id  INT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    
    trigger_type TEXT NOT NULL,        -- new_project, stuck_recovery, milestone
    seed_question TEXT DEFAULT '',
    
    -- Full tree stored as JSONB
    tree_data   JSONB DEFAULT '{}',
    
    -- Extracted highlights
    top_ideas   JSONB DEFAULT '[]',    -- [{title, description, fertility}]
    contrarian  JSONB DEFAULT '[]',
    wildcards   JSONB DEFAULT '[]',
    
    node_count  INT DEFAULT 0,
    depth       INT DEFAULT 0,
    
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_explorations_project ON explorations(project_id);


-- ── Reflections (metacognition) ───────────────────────────────────────

CREATE TABLE reflections (
    id          SERIAL PRIMARY KEY,
    project_id  INT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    
    progress    TEXT NOT NULL,         -- forward, thrashing, stalled, regressing
    approach_quality TEXT NOT NULL,    -- effective, marginal, ineffective
    failure_pattern TEXT DEFAULT '',
    recommendation TEXT NOT NULL,      -- continue, adjust, reorder, ask_human, switch_project
    should_pause BOOLEAN DEFAULT FALSE,
    
    detail      TEXT DEFAULT '',
    cycle_number INT DEFAULT 0,
    
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_reflections_project ON reflections(project_id);


-- ── Daemon State (single-row config/state table) ──────────────────────

CREATE TABLE daemon_state (
    id          INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),  -- enforce single row
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    total_cycles INT DEFAULT 0,
    total_crashes INT DEFAULT 0,
    current_project TEXT DEFAULT '',
    current_task TEXT DEFAULT '',
    current_phase TEXT DEFAULT 'idle',
    paused      BOOLEAN DEFAULT FALSE
);


-- ── Utility Functions ─────────────────────────────────────────────────

-- Claim the next pending task (SKIP LOCKED for concurrent workers)
CREATE OR REPLACE FUNCTION claim_next_task(
    p_project_id INT,
    p_worker_id TEXT DEFAULT 'daemon-1'
) RETURNS tasks AS $$
DECLARE
    t tasks%ROWTYPE;
BEGIN
    -- Find and lock the highest-priority pending task for this project
    SELECT * INTO t
    FROM tasks
    WHERE project_id = p_project_id
      AND status = 'pending'
    ORDER BY priority, created_at
    LIMIT 1
    FOR UPDATE SKIP LOCKED;
    
    IF t.id IS NULL THEN
        RETURN NULL;
    END IF;
    
    -- Claim it
    UPDATE tasks SET
        status = 'in_progress',
        claimed_at = now(),
        claimed_by = p_worker_id,
        updated_at = now()
    WHERE id = t.id
    RETURNING * INTO t;
    
    RETURN t;
END;
$$ LANGUAGE plpgsql;


-- Get the next project that has pending work
CREATE OR REPLACE FUNCTION next_project_with_work() RETURNS projects AS $$
DECLARE
    p projects%ROWTYPE;
BEGIN
    SELECT p.* INTO p
    FROM projects p
    WHERE p.status IN ('active', 'fixing')
      AND EXISTS (
          SELECT 1 FROM tasks t
          WHERE t.project_id = p.id
            AND t.status = 'pending'
      )
    ORDER BY p.priority, p.last_cycle_at ASC NULLS FIRST
    LIMIT 1;
    
    RETURN p;
END;
$$ LANGUAGE plpgsql;


-- Record outcome and update project memory atomically
CREATE OR REPLACE FUNCTION record_outcome(
    p_project_id INT,
    p_task_id INT,
    p_success BOOLEAN,
    p_exit_code INT DEFAULT 0,
    p_tests_before_pass INT DEFAULT 0,
    p_tests_before_total INT DEFAULT 0,
    p_tests_after_pass INT DEFAULT 0,
    p_tests_after_total INT DEFAULT 0,
    p_files_changed TEXT[] DEFAULT '{}',
    p_errors TEXT DEFAULT '',
    p_strategy TEXT DEFAULT '',
    p_model_used TEXT DEFAULT '',
    p_duration_s REAL DEFAULT 0,
    p_attempt_number INT DEFAULT 1
) RETURNS outcomes AS $$
DECLARE
    o outcomes%ROWTYPE;
BEGIN
    -- Insert outcome
    INSERT INTO outcomes (
        project_id, task_id, success, exit_code,
        tests_before_pass, tests_before_total,
        tests_after_pass, tests_after_total,
        files_changed, errors, strategy, model_used,
        duration_s, attempt_number
    ) VALUES (
        p_project_id, p_task_id, p_success, p_exit_code,
        p_tests_before_pass, p_tests_before_total,
        p_tests_after_pass, p_tests_after_total,
        p_files_changed, p_errors, p_strategy, p_model_used,
        p_duration_s, p_attempt_number
    ) RETURNING * INTO o;
    
    -- Update project memory counters
    INSERT INTO project_memory (project_id, total_cycles, total_successes, total_failures,
        consecutive_failures, recent_outcomes)
    VALUES (
        p_project_id, 1,
        CASE WHEN p_success THEN 1 ELSE 0 END,
        CASE WHEN NOT p_success THEN 1 ELSE 0 END,
        CASE WHEN NOT p_success THEN 1 ELSE 0 END,
        jsonb_build_array(
            jsonb_build_object(
                'success', p_success,
                'task_title', '',
                'ts', now()
            )
        )
    )
    ON CONFLICT (project_id) DO UPDATE SET
        total_cycles = project_memory.total_cycles + 1,
        total_successes = project_memory.total_successes + CASE WHEN p_success THEN 1 ELSE 0 END,
        total_failures = project_memory.total_failures + CASE WHEN NOT p_success THEN 1 ELSE 0 END,
        consecutive_failures = CASE
            WHEN p_success THEN 0
            ELSE project_memory.consecutive_failures + 1
        END,
        recent_outcomes = (
            -- Keep last 50 outcomes as JSONB array
            SELECT jsonb_agg(elem ORDER BY idx)
            FROM (
                SELECT elem, idx - 1 AS idx
                FROM jsonb_array_elements(
                    project_memory.recent_outcomes || jsonb_build_array(
                        jsonb_build_object('success', p_success, 'ts', now())
                    )
                ) WITH ORDINALITY AS t(elem, idx)
                ORDER BY idx DESC
                LIMIT 50
            ) sub
        ),
        updated_at = now();
    
    -- Update project's last_cycle_at
    UPDATE projects SET last_cycle_at = now(), updated_at = now()
    WHERE id = p_project_id;
    
    RETURN o;
END;
$$ LANGUAGE plpgsql;
```

## What Stays As Files

| What | Where | Why |
|------|-------|-----|
| Per-project learnings | `<project>/.ai_daemon/learnings.md` | Human-editable, git-trackable |
| Heartbeat | `data/heartbeat.json` | Ephemeral, written every cycle |
| Status | `data/status.json` | Ephemeral |
| PID file | `data/ai_daemon.pid` | Process management |
| Logs | `data/daemon.log` | Standard log rotation |
| Inbox | `data/inbox/*.json` | Drop-file pattern, simple |
| Pause flag | `data/pause` | File-exists check, simplest possible |

## db.py Interface (draft)

```python
class DB:
    """All Postgres interactions. No other module writes SQL."""
    
    def __init__(self, dsn: str): ...
    
    # Projects
    def add_project(self, name, path, language, priority, ...) -> int: ...
    def get_project(self, name) -> Project | None: ...
    def get_active_project(self) -> Project | None: ...
    def next_project_with_work(self) -> Project | None: ...
    def update_project(self, project: Project) -> None: ...
    def list_projects(self, status=None) -> list[Project]: ...
    
    # Tasks (queue)
    def claim_next_task(self, project_id) -> Task | None: ...      # SKIP LOCKED
    def add_tasks(self, project_id, tasks: list[TaskSpec]) -> None: ...
    def complete_task(self, task_id, outcome: str) -> None: ...
    def fail_task(self, task_id, outcome: str) -> None: ...
    def skip_task(self, task_id, reason: str) -> None: ...
    def get_pending_count(self, project_id) -> int: ...
    
    # Outcomes
    def record_outcome(self, ...) -> None: ...                      # calls SQL function
    def get_outcomes(self, project_id, limit=50) -> list[Outcome]: ...
    def get_success_rate(self, project_id, since=None) -> float: ...
    
    # Memory
    def get_project_memory(self, project_id) -> ProjectMemory: ...
    def update_stuck_level(self, project_id, level) -> None: ...
    def get_strategy_recommendation(self, project_id) -> dict: ...
    
    # Brain
    def save_brain_decision(self, project_id, task_id, decision) -> None: ...
    def get_recent_decisions(self, project_id, limit=10) -> list: ...
    
    # Explorations
    def save_exploration(self, project_id, trigger, tree_data, highlights) -> None: ...
    def get_latest_exploration(self, project_id) -> dict | None: ...
    
    # Reflections
    def save_reflection(self, project_id, reflection) -> None: ...
    def get_latest_reflection(self, project_id) -> dict | None: ...
    
    # Daemon state
    def get_daemon_state(self) -> dict: ...
    def update_daemon_state(self, **kwargs) -> None: ...
    
    # Lifecycle
    def ping(self) -> bool: ...                                      # connection check
    def migrate(self) -> None: ...                                    # create tables if missing
    def close(self) -> None: ...
```

## Migration Path

1. Install Postgres (apt + create database)
2. Write db.py with full schema
3. Write migration script: read existing YAML/JSON → INSERT into Postgres
4. Rebuild daemon.py as thin orchestrator calling db.py
5. Rebuild memory.py as wrapper around db.py methods
6. Test with existing projects
7. Keep file-based fallback for first week (dual-write)

## Connection Strategy

Single connection with reconnection logic. No pool needed for single-worker daemon.

```python
import psycopg
from contextlib import contextmanager

class DB:
    def __init__(self, dsn):
        self._dsn = dsn
        self._conn = None
    
    def _ensure_conn(self):
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(self._dsn)
    
    @contextmanager
    def _tx(self):
        """Auto-commit transaction. Rolls back on exception."""
        self._ensure_conn()
        try:
            yield self._conn
            self._conn.commit()
        except:
            self._conn.rollback()
            raise
```

For brain cycles (long-running, may take 10+ min): open transaction, claim task, do work, commit outcome. If daemon crashes mid-cycle, the task stays "in_progress" but the transaction rolls back -- a recovery pass on startup resets orphaned in_progress tasks back to pending.
