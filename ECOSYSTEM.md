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
└── model_choice/               MODEL ROUTING
    └── Tiered LLM selection: ollama → zai → gemini → claude
    └── Used in: ALL phases (cheapest sufficient model)
    └── Templates: cheap (daemon default), agent, ai_daemon
```

## Integration Status

| Tool | Integrated? | Where | What's Missing |
|------|-------------|-------|----------------|
| RFL | YES | brain.py | daemon-review, daemon-onboard templates |
| possibilities | YES | explorer.py | REVIEW-phase re-exploration |
| autodev | YES | daemon.py (core) | Phase-aware task routing |
| model_choice | YES | brain.py, reflector.py, explorer.py | Per-phase model tiers |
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
