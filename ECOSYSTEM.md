# AI Daemon -- Ecosystem Workflow

How the daemon works as a system, not just a loop. Each project in ~/zion/projects/ plays a role.

## The Daemon Loop

```
┌──────────────────────────────────────────────────────┐
│                    DAEMON CYCLE                       │
│                                                      │
│  ONBOARD ──→ PLAN ──→ EXECUTE ──→ REVIEW ──→ HANDOFF │
│     │           │          │          │          │    │
│     ▼           ▼          ▼          ▼          ▼    │
│  [restart]   [iterate]  [iterate]  [decide]   [next] │
│                           until                      │
│                        tasks done                    │
└──────────────────────────────────────────────────────┘
```

Every project goes through five phases. The daemon tracks which phase a project is in and uses different tools at each phase. Phase transitions happen automatically based on conditions, not just sequence order.

## Phase Details

### ONBOARD -- First Contact

The daemon just picked up a project it hasn't worked on before. Before writing any code, it reads the codebase and builds a mental model.

**What happens:**
1. Scan project structure (file tree, language, test framework)
2. Run overengineered to profile codebase health (bloat, abstraction levels, duplication)
3. Read AI_GUIDE.md if it exists -- this is the project's instructions to AI agents
4. Read .ai_daemon/learnings.md if it exists -- human-written notes about how to work on this project
5. Write .ai_daemon/learnings.md with architecture notes if it doesn't exist

**Tools used:**
| Tool | Role | What it gives the daemon |
|------|------|--------------------------|
| overengineered | Health scan | Bloat profile, areas to avoid expanding, waste estimates |
| carry_forward | State snapshot | Git-aware project status, uncommitted changes, recent sessions |
| prompt_compiler | Context assembly | Pull AI_GUIDE, learnings, git log into structured context |

**Output:** A project profile with architecture notes, known issues, and a bloat baseline. Stored in .ai_daemon/learnings.md.

**Transitions to PLAN when:** Project profile is written and no tasks exist in the registry.

### PLAN -- Generate Roadmap

The daemon figures out what to do with this project. Not "what's the next task" -- the whole roadmap.

**What happens:**
1. Run possibilities exploration (diverge) -- generate branching ideas for improvements
2. Feed exploration results + project profile to the brain
3. Brain runs daemon-plan RFL template (3 iterations): scan state → verify against files → produce ordered task list
4. Optionally: run roadmap_builder to structure the plan with dependencies and acceptance criteria
5. Tasks get synced into autodev's registry

**Tools used:**
| Tool | Role | What it gives the daemon |
|------|------|--------------------------|
| possibilities | Diverge before converge | Branching option space, ranked by fertility |
| RFL (daemon-plan) | Deep thinking | 3-iteration progressive task generation |
| roadmap_builder | Structure | Dependency ordering, acceptance criteria per task |
| prompt_compiler | Brain prompt | Assembled context from all sources |

**Output:** Ordered task list in autodev's registry. Each task has a title, description, and (if roadmap_builder was used) acceptance criteria with validation commands.

**Transitions to EXECUTE when:** At least one task exists in PENDING state.

### EXECUTE -- Do The Work

The daemon picks the next task and does it. This is the core brain+hands cycle that runs repeatedly.

**What happens (each cycle):**
1. Brain picks the most impactful pending task (daemon-decide RFL, 2 iterations)
2. Brain generates a precise, self-contained executor prompt
3. Hands execute: snapshot git → run hermes chat with prompt → test before/after → keep or revert
4. Record outcome to memory (success/failure, what changed, time spent)
5. Check if task is done or needs retry

**Tools used:**
| Tool | Role | What it gives the daemon |
|------|------|--------------------------|
| RFL (daemon-decide) | Pick + prompt | 2-iteration task selection + executor prompt |
| prompt_compiler | Task prompt | Recipe-based prompt assembly for the executor |
| autodev | Hands | Git snapshot, hermes chat, test gate, keep/revert |
| model_choice | Model routing | Cheapest available model per phase (ollama → zai) |

**Output:** Code changes. Tests pass = keep, tests fail = revert + retry.

**Sub-states within a task:**
Tasks don't have explicit sub-states in code, but the brain's executor prompt follows this sequence:
1. READ -- understand the code you're about to change
2. PLAN -- figure out the minimal change needed
3. WRITE -- make the change
4. TEST -- verify it works
5. CHECK -- look for regressions, edge cases

**Transitions to REVIEW when:** 20 cycles completed on this project, or all tasks done, or 3+ consecutive failures.

### REVIEW -- Reflect and Adjust

The daemon steps back and asks: is this approach working?

**What happens:**
1. Run reflector (metacognition) -- analyze success rate, failure patterns, trajectory
2. Run overengineered on changed files -- did the daemon introduce bloat?
3. Check carry_forward blockers -- any systemic issues?
4. Decide: continue, reorder priorities, decompose stuck tasks, or ask for human help

**Tools used:**
| Tool | Role | What it gives the daemon |
|------|------|--------------------------|
| reflector | Self-assessment | Progress assessment, strategic recommendation |
| overengineered | Quality check | New bloat introduced by recent changes |
| carry_forward | Blocker detection | Systemic issues, repeated failures |
| RFL (daemon-review) | Deep reflection | Template for structured self-review |

**Output:** Strategic recommendation. Could be "keep going", "reorder these tasks", "decompose this stuck task", or "ask human for help".

**Auto-pause triggers:**
- Self-assessment says "regressing" with should_pause=true
- Stuck state escalates to level 3 (8+ cycles without progress)
- Overengineered finds SEVERE bloat introduced by daemon's own changes

**Transitions to EXECUTE when:** Review says continue or adjust.
**Transitions to HANDOFF when:** Review says the project is complete or needs human input.
**Transitions to PLAN when:** Review says re-plan (new exploration needed).

### HANDOFF -- Wrap Up or Pass Along

The daemon is done with this project (for now). Package context so the next session or agent can pick up.

**What happens:**
1. Mark project COMPLETE in registry (or leave as FIXING if issues remain)
2. Write carry_forward context -- what was done, what's next, decisions made
3. Notify via WhatsApp (completion or needs_human)
4. Move to next project in backlog, or go idle

**Tools used:**
| Tool | Role | What it gives the daemon |
|------|------|--------------------------|
| carry_forward | Context packaging | Structured handoff for next session |
| session_relay | Chain continuation | If big work remains, spawn a chained session |
| notifier | Human update | WhatsApp message with summary |

**Output:** Project marked complete or paused. Context preserved for future work.

**Transitions to ONBOARD when:** A new project enters the backlog (via inbox or proactive scan).
**Transitions to EXECUTE when:** Another project in the backlog has pending tasks.

## Ecosystem Map

```
~/zion/projects/
│
├── ai_daemon/              THE DAEMON
│   ├── daemon.py           Main loop, phase management, inbox
│   ├── brain.py            RFL-powered thinking (daemon-plan, daemon-decide)
│   ├── memory.py           Persistent learnings, stuck detection, patterns
│   ├── explorer.py         Wraps possibilities for divergent exploration
│   ├── reflector.py        Periodic metacognition
│   ├── context.py          Assembles project state for brain
│   └── notifier.py         WhatsApp notifications
│
├── recursive_feedback_loop/    DEEP THINKING
│   └── Templates: daemon-plan (3 iter), daemon-decide (2 iter)
│   └── Future: daemon-review, daemon-onboard
│   └── Used in: PLAN, EXECUTE, REVIEW phases
│
├── ai_possibilities/           DIVERGENT EXPLORATION
│   └── Branching idea trees ranked by fertility
│   └── Used in: PLAN phase (explore before converge)
│   └── Also: stuck recovery (contrarian/wildcard ideas)
│
├── autodev/                    EXECUTION ENGINE
│   ├── executor.py            Git snapshot, hermes chat, test gate
│   ├── registry.py            Project/task state (projects.yaml)
│   ├── models.py              TaskStatus, ProjectStatus, etc
│   └── Used in: EXECUTE phase (hands)
│
├── roadmap_builder/            STRUCTURED PLANNING
│   ├── models.py              Phase, Deliverable, Task, AcceptanceCriterion
│   ├── parser.py              YAML spec → roadmap
│   ├── cli.py                 build, validate, init, next-task
│   └── Used in: PLAN phase (dependency ordering, acceptance criteria)
│   └── AcceptanceCriterion.validation = "cargo test passes" ← gold for daemon
│
├── overengineered/             QUALITY GATE
│   └── overengineered.py      Analyzes bloat: abstraction overload, duplication
│   └── Used in: ONBOARD (baseline), REVIEW (quality check)
│   └── Prevents daemon from adding bloat to projects it works on
│
├── prompt_generator/           BRAIN PROMPT ASSEMBLY
│   └── prompt_compiler/       Sources + transforms + caching
│       ├── sources.py         Extract from files, RAG, skills, sessions, git
│       ├── transforms.py      Assemble, estimate tokens, apply transforms
│       ├── compiler.py        Recipe-driven compilation
│       └── Used in: ALL phases (structured brain prompts)
│       └── Fix: brain gets clean assembled prompt, not raw context dumps
│
├── carry_forward/              SESSION CONTINUITY
│   ├── carry_forward.py       Context, status, summary, blockers
│   ├── roadmap_integration.py Links to roadmap_builder
│   └── Used in: ONBOARD (state), REVIEW (blockers), HANDOFF (context)
│   └── Replaces ad-hoc context assembly with structured session packaging
│
├── session_relay/              MULTI-SESSION CHAINS
│   ├── session_chain.py       Self-chaining Hermes via handoff.md + cron
│   └── hermes_chain.py        Agent-facing helpers
│   └── Used in: HANDOFF (spawn deep work chains)
│   └── Crash recovery backbone: write handoff.md, chain continues
│
├── model_choice/               MODEL ROUTING
│   └── Tiered LLM selection: ollama → zai → gemini → claude
│   └── Used in: ALL phases (cheapest sufficient model)
│   └── Templates: cheap (daemon default), agent, ai_daemon
│
├── ctrm/                       TRUTH MANAGEMENT + SELF-IMPROVEMENT
│   └── Confidence-Weighted Truth Management System (~494K LOC, Python+TypeScript)
│   └── Core: evaluate claims with confidence scores, self-improve via improvement loop
│   └── Used in: EXECUTE (decision confidence), REVIEW (self-assessment quality)
│   └── Key modules the daemon can consume:
│       ├── ctrm_evaluator.py  Four-axis confidence: simple, transparent, improve, safe
│       ├── truth_manager.py   SQLite-backed truth claim storage + retrieval
│       ├── reasoning_engine.py Analysis with transparent self-analysis display
│       ├── loop_breaker.py    Detect + redirect runaway repetition (no-op cycles)
│       ├── improvement_generator.py Generate code/config/module improvements
│       ├── strategic_explorer.py Systematic parameter exploration + exploit/explore balance
│       └── implementor.py     Actually apply improvements with safety checks
│   └── Has its own daemon (ctrm_daemon.py) -- different from ai_daemon
│   └── RFL analysis already done: data/rfl_ctrm/ and data/rfl_ctrm_v2/
```

## CTRM Integration Points

CTRM (Confidence-weighted Truth Management) is a different kind of project than the others in the ecosystem. It's not a tool the daemon calls -- it's a framework for how the daemon should *think about confidence*. Three concrete integration points:

### 1. CTRM Evaluator as Decision Quality Gate (EXECUTE phase)

The daemon's brain currently outputs a `confidence: 0.0-1.0` field in its BrainDecision, but that number is made up by the LLM -- there's no calibration. CTRM's evaluator applies a four-axis confidence block:

```python
# CTRM's evaluate() returns:
{
  "is_simple": 0.95,        # Is the change simple and focused?
  "is_transparent": 0.90,   # Is the reasoning visible?
  "will_improve": 0.85,     # Will it actually make things better?
  "is_safe": 0.95,          # Is it safe to apply?
  "overall_confidence": 0.91,
  "decision": "approved"
}
```

Integration: after the brain generates a BrainDecision but before the hands execute, run CTRM evaluation on the proposed task. If `overall_confidence < 0.70` (CTRM's threshold), the daemon decomposes the task instead of executing blindly. This catches tasks that are vague, risky, or unlikely to improve things.

### 2. Truth Manager as Project Knowledge Store (ALL phases)

CTRM stores "truth claims" -- verified facts about a system -- in SQLite. The daemon currently writes `.ai_daemon/learnings.md` for project context. Truth Manager is the structured version:

- ONBOARD phase: discovered architecture facts go into truth claims (not just prose)
- EXECUTE phase: after each task, record what was learned ("cargo test requires --release flag for this project") as truths
- REVIEW phase: query truths for contradictions or stale knowledge

Integration path: `TruthManager` wraps SQLite at `<project>/data/truths.db`. The daemon's context assembly queries it alongside `.ai_daemon/learnings.md`. Truths have confidence scores, so the daemon can weight high-confidence facts over uncertain ones.

### 3. Loop Breaker as Anti-Repetition (EXECUTE phase)

The daemon has stuck detection (memory.py escalation levels), but it's cycle-level -- "3 consecutive failures." CTRM's `LoopBreaker` is finer-grained: it tracks per-parameter repetition and blacklists parameters that keep producing no-op changes.

Integration: when the daemon's executor reports a no-op cycle (tests pass but nothing changed), feed the task parameters to LoopBreaker. If the same type of task keeps producing no-ops, LoopBreaker blacklists it and suggests alternative approaches. This prevents the pattern where the daemon "fixes" the same thing repeatedly.

### What CTRM is NOT in this ecosystem

CTRM is not another autonomous agent competing with the daemon. It's a library the daemon consumes. CTRM has its own daemon (`ctrm_daemon.py`) for its own self-improvement loop, but in this ecosystem, CTRM's modules are imported as libraries:

```
ai_daemon/daemon.py
    ├── imports ctrm_evaluator.evaluate()    -- decision quality gate
    ├── imports ctrm.loop_breaker.LoopBreaker -- anti-repetition
    └── imports ctrm.truth_manager.TruthManager -- knowledge store
```

The CTRM daemon itself doesn't run alongside ai_daemon. ai_daemon is the orchestrator; CTRM provides the reasoning primitives.

### CTRM Integration Status

| Module | Status | Integration Point | What's Missing |
|--------|--------|-------------------|----------------|
| ctrm_evaluator | NOT YET | EXECUTE (pre-execution gate) | Import + evaluate BrainDecision |
| truth_manager | NOT YET | ALL (knowledge store) | Query in context assembly |
| loop_breaker | NOT YET | EXECUTE (anti-repetition) | Feed no-op cycles to it |
| reasoning_engine | NOT YET | REVIEW (transparent analysis) | Use for reflection quality |
| improvement_generator | NOT YET | PLAN (task generation) | Alternative task suggestions |

## Integration Status

| Tool | Integrated? | Where | What's Missing |
|------|-------------|-------|----------------|
| RFL | YES | brain.py | daemon-review, daemon-onboard templates |
| possibilities | YES | explorer.py | REVIEW-phase re-exploration |
| autodev | YES | daemon.py (core) | Phase-aware task routing |
| model_choice | YES | brain.py, reflector.py, explorer.py | Per-phase model tiers |
| ctrm_evaluator | NO | -- | EXECUTE pre-execution confidence gate |
| ctrm truth_manager | NO | -- | Structured knowledge store (replaces prose learnings) |
| ctrm loop_breaker | NO | -- | Per-task anti-repetition (finer than cycle-level stuck) |
| roadmap_builder | NO | -- | PLAN phase integration |
| overengineered | NO | -- | ONBOARD + REVIEW quality gate |
| prompt_compiler | NO | -- | Brain prompt assembly (replaces raw dumps) |
| carry_forward | NO | -- | ONBOARD state, HANDOFF context |
| session_relay | NO | -- | HANDOFF chain spawning |

## Data Flow Per Cycle

```
                    ┌──────────────┐
                    │  registry    │
                    │  (next_due)  │
                    └──────┬───────┘
                           │ project
                           ▼
        ┌──────────────────────────────────┐
        │          CONTEXT ASSEMBLY         │
        │                                  │
        │  .ai_daemon/learnings.md ──────┐ │
        │  memory.build_brain_context() ─┤ │
        │  explorer.build_exploration() ─┤ │
        │  reflector.build_reflection() ─┤ │
        │  assemble_project_context()  ──┘ │
        │                    │             │
        │                    ▼             │
        │         [prompt_compiler?]       │
        │         (structured prompt)      │
        └──────────────┬───────────────────┘
                       │ context
                       ▼
              ┌────────────────┐
              │     BRAIN      │
              │                │
              │  RFL template  │
              │  (plan/decide) │
              └───────┬────────┘
                      │ BrainDecision JSON
                      ▼
              ┌────────────────┐
              │     HANDS      │
              │                │
              │  git snapshot  │
              │  hermes chat   │
              │  test before   │
              │  test after    │
              │  keep/revert   │
              └───────┬────────┘
                      │ outcome
                      ▼
        ┌──────────────────────────┐
        │      POST-CYCLE          │
        │                          │
        │  memory.record_outcome() │
        │  db.log_outcome()        │
        │  reflector.should_??()   │──→ REVIEW if triggered
        │  notifier.notify_*()     │
        │  registry.update()       │
        └──────────────────────────┘
```

## Phase Transitions (State Machine)

```
                    ┌─────────┐
                    │  IDLE   │ ← no projects, proactive scan
                    └────┬────┘
                         │ inbox / scan found project
                         ▼
                    ┌─────────┐
              ┌────→│ ONBOARD │
              │     └────┬────┘
              │          │ profile written, no tasks
              │          ▼
              │     ┌─────────┐     review says re-plan
              │     │  PLAN   │←─────────────────────┐
              │     └────┬────┘                       │
              │          │ tasks generated             │
              │          ▼                             │
              │     ┌─────────┐    20 cycles or       │
              │     │ EXECUTE │──→ all tasks done ──┐  │
              │     └────┬────┘                     │  │
              │          │                          ▼  │
              │          │ review triggered   ┌────────┴┴┐
              │          └──────────────────→│  REVIEW   │
              │                             └─────┬──────┘
              │                                   │
              │         ┌─── continue/reorder ────┘
              │         │
              │         │  re-plan
              │         └────────────────────────→ PLAN
              │
              │    complete / needs_human
              └───→ HANDOFF ──→ IDLE
```

## What "Done" Means

The daemon doesn't just run tests and call it finished. A task is DONE when:

1. Tests pass (automated gate)
2. No regressions (test count didn't drop)
3. Code changed (not a no-op cycle)
4. Overengineered scan doesn't flag SEVERE bloat in changed files (quality gate)

If #4 fails, the daemon adds a "reduce bloat in [files]" task instead of marking the original task done. This prevents the daemon from being the problem it's solving.

## Memory Architecture

The daemon has three memory layers, all persisted to disk:

```
data/memory/
├── projects/<name>.json      Per-project: cycles, outcomes, strategies, notes
├── learnings.md              Auto-generated human-readable notes (compacts at 200 lines)
├── patterns.json             Cross-project error patterns (borrow checker → split helpers, etc)
├── stuck_state.json          Escalation: 0=normal, 1=cautious, 2=decompose, 3=ask_human
├── exploration_cooldowns.json When we last explored each project
└── reflections.md            Self-assessments from the reflector

<project>/.ai_daemon/
└── learnings.md              Human-visible, git-trackable, editable by Jericho
```

The brain reads ALL memory at the start of each cycle via `memory.build_brain_context()`. This is injected into the brain prompt so it doesn't repeat mistakes.

## Proactive Scanning (Self-Direction)

When the backlog is empty, the daemon doesn't just spin idle forever:

1. After 10 idle cycles: slows from 10s to 60s cycle interval
2. After 30 idle cycles (~5min): scans ~/zion/projects/ for git repos
3. Ranks by freshness (last commit time), asks brain to pick one
4. Brain suggests 3-5 concrete improvement tasks
5. Auto-seeds as inbox entry (goes through normal ONBOARD → PLAN → EXECUTE pipeline)
6. Only scans once per 10 minutes to avoid burning LLM budget

This means the daemon can be left alone and it will find its own work, plan it, and do it.

## Implementation Architecture

Designed via 4-iteration RFL deep-think (data/rfl_workflow/, ~22 min, 21K tokens). The RFL read every source file and corrected its own assumptions across iterations.

### Where Phase Lives

Phase is stored in `autodev/models.py` as part of `ProjectEntry`, persisted via `projects.yaml`:

```python
# In autodev/models.py -- add to ProjectEntry
class ProjectPhase(str, Enum):
    ONBOARD = "onboard"
    PLAN = "plan"
    EXECUTE = "execute"
    REVIEW = "review"
    COMPLETE = "complete"

@dataclass
class ProjectEntry:
    ...existing fields...
    phase: str = "onboard"              # ProjectPhase value
    phase_entered_at: float = 0.0       # timestamp when entered
    phase_cycles: int = 0               # cycles spent in current phase
```

Phase lives in the registry (not daemon memory) because:
- The registry already handles persistence (projects.yaml)
- CLI tools (`ai_daemon status`) can show phase
- No new storage layer needed
- `from_dict()` already filters unknown fields, so old YAML entries get safe defaults

### Phase Dispatch in _run_cycle

The current 300-line monolith in `_run_cycle()` becomes a dispatcher + four phase methods:

```python
def _run_cycle(self) -> bool:
    # ... stuck check, project pickup, language detect (unchanged) ...

    # Phase dispatch (replaces flat if/else tree)
    phase = ProjectPhase(project.phase)
    if phase == ProjectPhase.ONBOARD:
        result = self._phase_onboard(project, reg, project_path)
    elif phase == ProjectPhase.PLAN:
        result = self._phase_plan(project, reg, project_path)
    elif phase == ProjectPhase.EXECUTE:
        result = self._phase_execute(project, reg, project_path)
    elif phase == ProjectPhase.REVIEW:
        result = self._phase_review(project, reg, project_path)

    # Post-cycle phase check
    project.phase_cycles += 1
    self._check_phase_transition(project, reg)
    reg.update_project(project)
    return result
```

Each phase method owns its context assembly, brain call, and outcome handling.

### Phase Transition Logic (phases.py)

Pure function. No side effects. No I/O. The daemon calls `next_phase()` after each cycle:

```python
def next_phase(project, memory=None, reflection=None) -> ProjectPhase:
    # ONBOARD → PLAN
    #   - .ai_daemon/learnings.md exists with 10+ lines
    #   - OR: phase_cycles >= 2 (don't over-onboard)
    #   - OR: project has prior memory (already known)

    # PLAN → EXECUTE
    #   - project.tasks has pending items

    # PLAN → COMPLETE
    #   - phase_cycles >= 3 and still no tasks (nothing to do here)

    # EXECUTE → REVIEW
    #   - progress_pct >= 80%
    #   - OR: consecutive_failures >= 3
    #   - OR: phase_cycles >= 20

    # REVIEW → EXECUTE
    #   - reflection says continue/adjust_decomposition/reorder

    # REVIEW → PLAN
    #   - reflection says replan (wipe pending, regenerate)

    # REVIEW → COMPLETE
    #   - progress >= 95% and no failing tasks
```

### No Multi-Step Sub-States Per Task

The RFL explicitly argued against ANALYZING → DESIGNING → IMPLEMENTING → TESTING as separate daemon cycles:

1. **5x LLM cost** per task for marginal benefit
2. The executor (hermes chat) already iterates internally
3. More complexity in the main loop for no measurable gain

Instead, the brain's `BrainDecision` gets two new fields:
- `analysis`: what the brain found in the code
- `approach`: how it plans to tackle the task

These are captured in the executor prompt as a single consolidated pass. Lightweight version of sub-states without the cost.

### BrainDecision Changes

```python
@dataclass
class BrainDecision:
    action: str
    task_title: str = ""
    task_description: str = ""
    task_prompt: str = ""
    analysis: str = ""     # NEW: what the brain found
    approach: str = ""     # NEW: how it plans to tackle
    reasoning: str = ""
    confidence: float = 0.0
    model_suggestion: str = ""
    skills: list[str] = field(default_factory=list)
```

### Execution Playbook (WORKFLOW.md)

A document at `~/.config/ai_daemon/WORKFLOW.md` the brain reads at startup. Injected two ways:
1. Into `memory.build_brain_context()` -- always in context string (fallback path)
2. As `{{workflow}}` template variable in daemon-decide and daemon-plan RFL templates

Content covers:
- **Before touching code**: read learnings.md, read target files, check recent git log
- **Test strategy**: run before + after, write tests first for untested areas
- **When to explore vs converge**: explore in ONBOARD/PLAN, converge in EXECUTE
- **Failure handling**: 1 fail = retry, 2 = decompose, 3 = change approach, 5 = escalate
- **Quality gates**: tests pass, no regressions, compiles clean, edge cases handled
- **Per-language notes**: Rust (cargo check before test), Python (pytest -x), etc

### Migration Strategy (Zero Downtime)

1. Add new fields with safe defaults (`phase="onboard"`)
2. `ProjectEntry.from_dict()` already filters unknown fields -- old YAML entries load fine
3. ONBOARD phase checks for existing `.ai_daemon/learnings.md` and existing memory -- skips ahead if found
4. Existing projects with history automatically: ONBOARD → PLAN → EXECUTE on their first cycle
5. No migration script needed

### Stuck Escalation + Phase Integration

The existing stuck detection in memory.py stays unchanged. The phase system reads its output:

| Stuck Level | Phase Effect |
|-------------|-------------|
| 0 (normal) | EXECUTE runs normally |
| 1 (cautious) | Brain context gets task_size="small" hint |
| 2 (decompose) | Triggers early REVIEW via consecutive_failures >= 3 |
| 3 (ask_human) | REVIEW phase triggers pause + notification |

Two systems, one reads the other. The phase system doesn't replace stuck detection -- it consumes it.

### Inbox Phase Interactions

New projects via inbox start in ONBOARD automatically (the default). But:
- Projects with `auto_tasks` (from proactive scan) skip to PLAN (still read the codebase, but don't blind-execute)
- New inbox type `set_phase` allows human override: drop a JSON file to force a project's phase

### Files to Change

| File | Action | Lines |
|------|--------|-------|
| `autodev/models.py` | Add ProjectPhase + 3 fields to ProjectEntry | +15 |
| `ai_daemon/phases.py` | NEW: next_phase() pure function | +80 |
| `ai_daemon/workflow.py` | NEW: TaskExecution dataclass, load_playbook() | +50 |
| `ai_daemon/daemon.py` | Rewrite _run_cycle into dispatcher + 4 phase methods | ~-300 +400 |
| `ai_daemon/brain.py` | Add analysis/approach, playbook loading, template params | +25 |
| `ai_daemon/memory.py` | Add playbook injection to build_brain_context | +8 |
| `ai_daemon/context.py` | Add phase info to context output | +5 |
| RFL templates | Add {{workflow}}, analysis/approach fields | +15 |
| `~/.config/ai_daemon/WORKFLOW.md` | NEW: playbook document | +80 |

Net new code: ~200 lines. daemon.py stays roughly same total but organized into 6 clear methods instead of 1 monolith.

### What This Design Explicitly Does NOT Do

1. **No multi-step sub-phases per task** -- the executor already iterates
2. **No new persistence layer** -- phase lives in projects.yaml
3. **No changes to TaskStatus** -- that enum is shared with all autodev users
4. **No breaking changes** -- from_dict handles migration, old entries get safe defaults
5. **No notifier.notify()** -- it doesn't exist yet, need to add a 3-line generic method to notifier.py
