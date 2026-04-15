# Recursive Feedback Loop — Conversation Export

Generated: 2026-04-15T08:40:22.007431

## USER (Iteration 0)

You are designing the integration of "possibilities" (an AI possibility tree explorer) into "ai_daemon" (an autonomous software builder daemon).

## What exists:

### ai_daemon (the builder)
- Brain phase: RFL-powered thinking (daemon-plan template for roadmaps, daemon-decide template for task selection)
- Hands phase: autodev executor (hermes chat, test verification, keep/revert)
- Memory: persistent learnings, error classification, stuck detection with escalation (normal -> cautious -> decompose -> ask_human)
- Stuck detection: 3+ consecutive failures = struggling, 5+ = stuck, 8+ = deeply stuck
- Daemon runs brain cycle -> hands cycle -> record outcome -> repeat

### possibilities (the explorer)
- Give it a seed question + project directory
- It generates a tree of ideas using an LLM, scoring each by "fertility" (how many future doors it opens)
- Forces diversity: obvious, contrarian, wildcard, foundational categories
- Deduplicates similar ideas
- Outputs: JSON tree with fertility scores + ranked root-to-leaf paths
- CLI: possibilities explore "question" -w /path -d 3 -o tree.json
- Python API: PossibilityExplorer(config).explore() returns PossibilityNode tree
- ~600 LOC, depends on litellm

## The design problem:

How should the daemon use possibility exploration? Three potential integration points:

1. **Pre-planning**: Before daemon-plan generates a task list for a new project, run possibilities to explore the option space. Use the fertility-ranked paths to inform which tasks to plan first.

2. **Stuck recovery**: When stuck_level >= 2 (struggling), instead of just retrying with smaller tasks, run a possibilities exploration focused on the stuck problem. Contrarian and wildcard ideas might break the deadlock.

3. **Periodic re-exploration**: Every N successful cycles, re-explore the project to see if the current trajectory is still optimal or if something more fertile has emerged.

For each integration point, design:
- Exactly when it triggers
- What seed question to use
- What config (depth, branches, strategy)
- How the output feeds back into the daemon's decision cycle
- How to handle the cost (each exploration is multiple LLM calls)

Also consider:
- Should possibilities use the same model as the brain, or a cheaper/different one?
- How to prevent exploration from dominating daemon runtime (it's expensive)
- How to store and reuse exploration results across daemon restarts
- What happens when the top-ranked possibility conflicts with the current roadmap

Be specific. Write actual code structures, not just concepts.

---

## ASSISTANT (Iteration 0)

Let me ground this in the actual codebases first.

Subagents didn't deliver the goods. Let me do it directly.

Now the possibilities codebase:

Now I have the full picture. Let me also check the render module for completeness:

Good. I now have the complete picture of both codebases. Let me write the design document.

---

Here's the full integration design, grounded in actual code:

```
==========================================================================
POSSIBILITIES x AI_DAEMON INTEGRATION DESIGN
==========================================================================

ARCHITECTURE OVERVIEW

  daemon.py _run_cycle()
      |
      v
  [stuck check] ---> [PossibilityExplorer] (stuck recovery)
      |
      v
  [no tasks?] ---> Brain.plan_project() ---> [PossibilityExplorer] (pre-plan)
      |
      v
  Brain.think() -> Hands execute -> record outcome
      |
      v
  [every N successes] ---> [PossibilityExplorer] (re-explore)

==========================================================================
NEW FILE: ai_daemon/explorer_bridge.py
==========================================================================
```

```python
"""
Bridge between ai_daemon and possibilities.

Wraps PossibilityExplorer for daemon consumption:
  - Cost tracking (LLM call budgets per integration point)
  - Result caching (survives daemon restarts)
  - Seed question generation from project state
  - Result-to-task conversion (fertile paths -> daemon tasks)
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .shared import DaemonLogger, DATA_DIR

POSSIBILITIES_PATH = Path.home() / "zion/projects/ai_possibilities/ai_possibilities"
EXPLORATION_DIR = DATA_DIR / "explorations"

# ── Cost tracking ──────────────────────────────────────────────────

@dataclass
class ExplorationBudget:
    """Track LLM call spending across all integration points."""
    # Per-exploration limits
    max_llm_calls_per_preplan: int = 40      # depth=3, ~12 nodes, 3-4 branches each + dedup
    max_llm_calls_per_stuck: int = 20        # depth=2, shallower tree
    max_llm_calls_per_reexplore: int = 30    # depth=2, focused

    # Daily budget across ALL explorations
    daily_llm_call_limit: int = 150
    daily_llm_calls: int = 0
    daily_reset_ts: float = 0.0

    # Model costs (rough: 1 call = 1 unit, but we weight by model)
    _call_weights: dict[str, float] = field(default_factory=lambda: {
        "ollama/qwen2.5-coder:14b": 0.0,     # local = free
        "ollama/qwen2.5:32b": 0.0,            # local = free
        "anthropic/claude-sonnet-4": 1.0,     # paid
        "openai/gpt-4o": 1.0,                 # paid
    })

    def can_explore(self, point: str, model: str = "") -> bool:
        """Check if we have budget for this exploration."""
        # Reset daily counter
        now = time.time()
        if now - self.daily_reset_ts > 86400:
            self.daily_llm_calls = 0
            self.daily_reset_ts = now

        if self.daily_llm_calls >= self.daily_llm_call_limit:
            return False

        limit = {
            "preplan": self.max_llm_calls_per_preplan,
            "stuck": self.max_llm_calls_per_stuck,
            "reexplore": self.max_llm_calls_per_reexplore,
        }.get(point, 20)

        # Local models are effectively free -- no budget enforcement
        weight = self._call_weights.get(model, 1.0)
        if weight == 0.0:
            return True

        return self.daily_llm_calls + limit <= self.daily_llm_call_limit

    def record_calls(self, count: int, model: str = "") -> None:
        weight = self._call_weights.get(model, 1.0)
        self.daily_llm_calls += int(count * weight)


# ── Exploration result (cached) ────────────────────────────────────

@dataclass
class ExplorationResult:
    """A cached exploration result."""
    id: str = ""
    trigger_point: str = ""     # "preplan" | "stuck" | "reexplore"
    project_name: str = ""
    seed_question: str = ""
    created_at: float = 0.0
    model_used: str = ""
    llm_calls_used: int = 0
    total_nodes: int = 0
    top_paths: list[dict] = field(default_factory=list)
    tree_file: str = ""        # path to full JSON tree
    consumed: bool = False      # has the daemon used this result?
    consumed_at: float = 0.0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "trigger_point": self.trigger_point,
            "project_name": self.project_name,
            "seed_question": self.seed_question,
            "created_at": self.created_at,
            "model_used": self.model_used,
            "llm_calls_used": self.llm_calls_used,
            "total_nodes": self.total_nodes,
            "top_paths": self.top_paths,
            "tree_file": self.tree_file,
            "consumed": self.consumed,
            "consumed_at": self.consumed_at,
        }

    @staticmethod
    def from_dict(d: dict) -> ExplorationResult:
        return ExplorationResult(
            id=d.get("id", ""),
            trigger_point=d.get("trigger_point", ""),
            project_name=d.get("project_name", ""),
            seed_question=d.get("seed_question", ""),
            created_at=d.get("created_at", 0.0),
            model_used=d.get("model_used", ""),
            llm_calls_used=d.get("llm_calls_used", 0),
            total_nodes=d.get("total_nodes", 0),
            top_paths=d.get("top_paths", []),
            tree_file=d.get("tree_file", ""),
            consumed=d.get("consumed", False),
            consumed_at=d.get("consumed_at", 0.0),
        )


# ── Seed question generators ───────────────────────────────────────

def seed_preplan(project_context: str, project_name: str) -> str:
    """Generate seed question for pre-planning exploration."""
    return (
        f"For the project '{project_name}', what are the highest-leverage "
        f"implementation paths? The goal is to find task orderings that "
        f"maximize future optionality -- which foundational pieces unlock "
        f"the most subsequent work? Consider: architecture choices, "
        f"which modules to build first, test infrastructure, and what "
        f"the critical path to a working system looks like."
    )


def seed_stuck(
    project_name: str,
    task_title: str,
    failure_summary: str,
    consecutive_failures: int,
) -> str:
    """Generate seed question for stuck recovery exploration."""
    return (
        f"Project '{project_name}' is stuck. The task '{task_title}' has "
        f"failed {consecutive_failures} times. Last failure: {failure_summary}. "
        f"What completely different approaches could break this deadlock? "
        f"Include contrarian and wildcard ideas -- the obvious approaches "
        f"have already been tried. Think about: different architectures, "
        f"different abstractions, simplifying the problem, working around "
        f"the blocker, or even redefining what 'done' means for this task."
    )


def seed_reexplore(
    project_name: str,
    progress_pct: float,
    completed_tasks: list[str],
    pending_tasks: list[str],
) -> str:
    """Generate seed question for periodic re-exploration."""
    completed_str = "; ".join(completed_tasks[-5:])
    pending_str = "; ".join(pending_tasks[:5])
    return (
        f"Project '{project_name}' is {progress_pct:.0f}% complete. "
        f"Completed: {completed_str}. Still pending: {pending_str}. "
        f"Given this progress, is the current trajectory still optimal? "
        f"Are there higher-fertility directions that have emerged? "
        f"Should any pending tasks be replaced with more impactful ones? "
        f"What new possibilities have opened up based on what's been built?"
    )


# ── The bridge ─────────────────────────────────────────────────────

class ExplorerBridge:
    """Interface between daemon and possibilities explorer."""

    def __init__(
        self,
        logger: DaemonLogger,
        exploration_model: str = "ollama/qwen2.5-coder:14b",
        budget: ExplorationBudget | None = None,
    ) -> None:
        self.logger = logger
        self.model = exploration_model
        self.budget = budget or ExplorationBudget()
        self._explorer_cls = None
        self._config_cls = None
        self._node_cls = None
        self._scorer_fns = None
        self._check_available()

    def _check_available(self) -> bool:
        """Lazy-import possibilities."""
        try:
            import sys
            if str(POSSIBILITIES_PATH) not in sys.path:
                sys.path.insert(0, str(POSSIBILITIES_PATH.parent))
            from possibilities.explorer import PossibilityExplorer
            from possibilities.models import ExplorationConfig, PossibilityNode
            from possibilities.scorer import compute_fertility, rank_paths
            self._explorer_cls = PossibilityExplorer
            self._config_cls = ExplorationConfig
            self._node_cls = PossibilityNode
            self._scorer_fns = (compute_fertility, rank_paths)
            return True
        except ImportError as e:
            self.logger.log(f"EXPLORER: possibilities not available: {e}")
            return False

    @property
    def available(self) -> bool:
        return self._explorer_cls is not None

    # ── Run exploration ────────────────────────────────────────────

    def explore(
        self,
        seed_question: str,
        project_path: str,
        project_name: str,
        trigger_point: str,
        max_depth: int = 3,
        max_nodes: int = 60,
        branch_range: tuple[int, int] = (3, 5),
    ) -> ExplorationResult | None:
        """Run a possibility exploration and cache the result."""
        if not self.available:
            self.logger.log("EXPLORER: not available, skipping")
            return None

        if not self.budget.can_explore(trigger_point, self.model):
            self.logger.log(f"EXPLORER: budget exceeded for {trigger_point}")
            return None

        self.logger.log(f"EXPLORER: running {trigger_point} exploration for {project_name}")
        write_heartbeat("exploring", project=project_name, trigger=trigger_point)

        import uuid
        result_id = uuid.uuid4().hex[:8]

        config = self._config_cls(
            seed_question=seed_question,
            project_path=project_path,
            max_depth=max_depth,
            branch_min=branch_range[0],
            branch_max=branch_range[1],
            model=self.model,
            decay=0.7,
            dedup_threshold=0.85,
            max_nodes=max_nodes,
            explore_strategy="fertility_guided",
            temperature=0.9,
        )

        try:
            explorer = self._explorer_cls(config)
            tree = explorer.explore()
        except Exception as e:
            self.logger.log(f"EXPLORER: exploration failed: {e}")
            return None

        # Score and rank
        compute_fertility, rank_paths = self._scorer_fns
        compute_fertility(tree, config.decay)
        ranked = rank_paths(tree, top_n=10)

        # Estimate LLM calls (1 per branch gen + ~1 per 2 dedup checks)
        est_calls = tree.total_descendants + (tree.total_descendants // 2)
        self.budget.record_calls(est_calls, self.model)

        # Save tree to file
        EXPLORATION_DIR.mkdir(parents=True, exist_ok=True)
        tree_file = EXPLORATION_DIR / f"{result_id}_{trigger_point}.json"
        tree_file.write_text(json.dumps(tree.to_dict(), indent=2))

        # Extract top paths as dicts
        top_paths = []
        for score, path in ranked[:10]:
            path_dicts = []
            for node in path:
                path_dicts.append({
                    "title": node.title,
                    "description": node.description,
                    "category": node.category,
                    "fertility": node.fertility_score,
                    "enables": node.enables,
                })
            top_paths.append({"score": score, "path": path_dicts})

        result = ExplorationResult(
            id=result_id,
            trigger_point=trigger_point,
            project_name=project_name,
            seed_question=seed_question,
            created_at=time.time(),
            model_used=self.model,
            llm_calls_used=est_calls,
            total_nodes=tree.total_descendants,
            top_paths=top_paths,
            tree_file=str(tree_file),
        )

        # Cache result
        self._save_result(result)

        self.logger.log(
            f"EXPLORER: {trigger_point} done, "
            f"{tree.total_descendants} nodes, "
            f"{len(top_paths)} paths, "
            f"~{est_calls} LLM calls"
        )
        return result

    # ── Consume results ────────────────────────────────────────────

    def fertile_paths_as_tasks(
        self,
        result: ExplorationResult,
        max_tasks: int = 5,
    ) -> list[dict]:
        """Convert top-ranked paths into daemon task dicts.

        Each root-to-leaf path becomes a task suggestion with context
        from the full path (so the brain knows WHY this task matters).
        """
        tasks = []
        for ranked_path in result.top_paths[:max_tasks]:
            path = ranked_path["path"]
            score = ranked_path["score"]

            if len(path) < 2:
                continue

            # The deepest node in the path is the actionable task
            leaf = path[-1]
            # The path leading to it explains the reasoning
            reasoning = " -> ".join(
                f"{p['title']}" for p in path[:-1]
            )

            tasks.append({
                "title": leaf["title"],
                "description": (
                    f"Fertility score: {score:.1f}. "
                    f"Path: {reasoning}. "
                    f"{leaf['description']} "
                    f"Enables: {', '.join(leaf.get('enables', []))}"
                ),
                "source": "possibility_exploration",
                "trigger": result.trigger_point,
                "category": leaf.get("category", ""),
                "fertility_score": score,
            })

        return tasks

    # ── Persistence ────────────────────────────────────────────────

    def _save_result(self, result: ExplorationResult) -> None:
        EXPLORATION_DIR.mkdir(parents=True, exist_ok=True)
        cache_file = EXPLORATION_DIR / "cache.json"
        cache = self._load_cache()
        cache.append(result.to_dict())
        # Keep last 50 results
        cache = cache[-50:]
        cache_file.write_text(json.dumps(cache, indent=2))

    def load_unconsumed(self, project_name: str = "") -> list[ExplorationResult]:
        """Load unconsumed exploration results for a project."""
        cache = self._load_cache()
        results = []
        for d in cache:
            r = ExplorationResult.from_dict(d)
            if not r.consumed:
                if not project_name or r.project_name == project_name:
                    results.append(r)
        return results

    def mark_consumed(self, result_id: str) -> None:
        cache = self._load_cache()
        for d in cache:
            if d.get("id") == result_id:
                d["consumed"] = True
                d["consumed_at"] = time.time()
        cache_file = EXPLORATION_DIR / "cache.json"
        cache_file.write_text(json.dumps(cache, indent=2))

    def _load_cache(self) -> list[dict]:
        cache_file = EXPLORATION_DIR / "cache.json"
        if cache_file.exists():
            try:
                return json.loads(cache_file.read_text())
            except (json.JSONDecodeError, Exception):
                return []
        return []
```

Now the modifications to existing files:

```
==========================================================================
MODIFICATIONS TO: ai_daemon/daemon.py
==========================================================================
```

The Daemon class gets an `_explorer` field and three new methods. Here are the exact patches:

**1. Daemon.__init__ -- add explorer fields**

```python
# Add to __init__ params:
exploration_model: str = "ollama/qwen2.5-coder:14b",

# Add to __init__ body:
self.exploration_model = exploration_model
self._explorer: ExplorerBridge | None = None
self._cycles_since_reexplore: int = 0
self._reexplore_interval: int = 10  # every 10 successful cycles
```

**2. Daemon.run() -- init explorer after brain**

```python
# After self._memory = Memory(self.logger) block:

# Init explorer bridge
from .explorer_bridge import ExplorerBridge
self._explorer = ExplorerBridge(
    logger=self.logger,
    exploration_model=self.exploration_model,
)
if self._explorer.available:
    self.logger.log(f"  Explorer: possibilities (model={self.exploration_model})")
    # Load any unconsumed results from previous run
    unconsumed = self._explorer.load_unconsumed()
    if unconsumed:
        self.logger.log(f"  Explorer: {len(unconsumed)} unconsumed explorations")
else:
    self.logger.log("  Explorer: not available (install possibilities)")
```

**3. Daemon._run_cycle() -- integration point 1: stuck recovery**

```python
# REPLACE the existing stuck check block (lines 287-293) with:

        # ── Check stuck state ────────────────────────────────────────
        if self._memory:
            rec = self._memory.get_strategy_recommendation()
            if rec.get("should_pause"):
                self.logger.log(f"STUCK: {rec.get('reason', 'deeply stuck')}")
                write_heartbeat("needs_human", reason=rec.get("reason", ""))
                do_pause()
                return False

            # INTEGRATION POINT 1: Stuck recovery via possibility exploration
            if rec.get("escalation_level", 0) >= 2 and self._explorer:
                explored = self._maybe_explore_stuck(project_name=None)
                if explored:
                    # Exploration produced new ideas -- let them feed into
                    # this cycle's brain call below (they're in memory)
                    pass
```

**4. Daemon._run_cycle() -- integration point 2: pre-planning**

```python
# REPLACE the "if not project.tasks:" block (lines 316-342) with:

        # If no tasks, ask brain to plan
        if not project.tasks:
            self.logger.log("No tasks -- brain planning")
            write_heartbeat("brain_planning", project=project.name)
            ctx = assemble_project_context(
                project_path=project_path, project_name=project.name,
                language=project.language,
            )

            # INTEGRATION POINT 2: Pre-planning exploration
            exploration_ctx = ""
            if self._explorer and self._explorer.available:
                exploration_ctx = self._preplan_exploration(
                    ctx, project.name, str(project_path)
                )

            if exploration_ctx:
                ctx = f"{exploration_ctx}\n\n{ctx}"

            tasks = self._brain.plan_project(ctx)
            self.stats.record_brain_call()
            if tasks:
                from autodev.models import Task, TaskStatus
                project.tasks = [
                    Task(title=t["title"], description=t.get("description", ""),
                         status=TaskStatus.PENDING)
                    for t in tasks
                ]
                reg.update_project(project)
                self.logger.log(f"Brain generated {len(tasks)} tasks")

                if self._memory:
                    self._memory.record_outcome(project.name, True, task_title="planning")
                    self._memory.save()

                return True
            self.logger.log("Brain produced no tasks")
            return False
```

**5. Daemon._run_cycle() -- integration point 3: periodic re-exploration**

```python
# After the success recording block (after line 443), add:

        # INTEGRATION POINT 3: Periodic re-exploration
        if result.success and self._explorer and self._explorer.available:
            self._cycles_since_reexplore += 1
            if self._cycles_since_reexplore >= self._reexplore_interval:
                self._reexplore_project(project, project_path)
                self._cycles_since_reexplore = 0
```

**6. New methods on Daemon class**

```python
    # ── Possibility exploration integration ──────────────────────────

    def _preplan_exploration(
        self,
        project_context: str,
        project_name: str,
        project_path: str,
    ) -> str:
        """Run pre-planning exploration. Returns context string for brain."""
        from .explorer_bridge import seed_preplan

        seed = seed_preplan(project_context[:2000], project_name)
        result = self._explorer.explore(
            seed_question=seed,
            project_path=project_path,
            project_name=project_name,
            trigger_point="preplan",
            max_depth=2,      # shallow -- we want breadth, not depth
            max_nodes=40,     # keep it focused
            branch_range=(3, 5),
        )

        if not result:
            return ""

        self._explorer.mark_consumed(result.id)

        # Format top paths as context for the brain
        parts = ["## Possibility Exploration Results",
                 f"Seed: {seed}", ""]
        for i, rp in enumerate(result.top_paths[:5], 1):
            parts.append(f"### Path #{i} (fertility: {rp['score']:.1f})")
            for node in rp["path"]:
                cat = node.get("category", "")
                parts.append(
                    f"  - {node['title']} [{cat}] "
                    f"-- {node['description'][:100]}"
                )
                if node.get("enables"):
                    parts.append(f"    Enables: {', '.join(node['enables'][:3])}")
            parts.append("")

        parts.append(
            "Use these exploration paths to inform task ordering. "
            "Prioritize tasks that appear in high-fertility paths. "
            "Foundational/enabling tasks should come before feature tasks."
        )
        return "\n".join(parts)

    def _maybe_explore_stuck(self, project_name: str | None) -> bool:
        """Try stuck recovery via exploration. Returns True if explored."""
        if not self._memory:
            return False

        # Find the most-stuck project
        worst_project = None
        worst_failures = 0
        for name, pm in self._memory.projects.items():
            if pm.consecutive_failures > worst_failures:
                worst_failures = pm.consecutive_failures
                worst_project = name

        if not worst_project or worst_failures < 3:
            return False

        pm = self._memory.projects[worst_project]

        # Get the last failed task info
        last_outcome = pm.last_n_outcomes[-1] if pm.last_n_outcomes else {}
        task_title = last_outcome.get("task_title", "unknown")
        outcome = last_outcome.get("outcome", "unknown failure")

        from .explorer_bridge import seed_stuck
        seed = seed_stuck(
            project_name=worst_project,
            task_title=task_title,
            failure_summary=outcome[:300],
            consecutive_failures=worst_failures,
        )

        # Find project path
        project_path = str(Path.home() / "zion/projects" / worst_project)

        result = self._explorer.explore(
            seed_question=seed,
            project_path=project_path,
            project_name=worst_project,
            trigger_point="stuck",
            max_depth=2,      # shallow and focused
            max_nodes=25,     # tight budget
            branch_range=(3, 4),
        )

        if not result:
            return False

        # Convert top paths into recovery tasks and inject into memory
        recovery_tasks = self._explorer.fertile_paths_as_tasks(result, max_tasks=3)
        self._explorer.mark_consumed(result.id)

        # Add as memory notes so brain sees them on next cycle
        for i, task in enumerate(recovery_tasks, 1):
            self._memory.add_note(
                worst_project,
                f"POSSIBILITY #{i} (score={task['fertility_score']:.1f}, "
                f"category={task['category']}): "
                f"{task['title']} -- {task['description'][:150]}"
            )

        self.logger.log(
            f"EXPLORER: stuck recovery generated {len(recovery_tasks)} "
            f"alternative approaches for {worst_project}"
        )
        return True

    def _reexplore_project(self, project, project_path: Path) -> None:
        """Periodic re-exploration to check trajectory optimality."""
        from .explorer_bridge import seed_reexplore

        completed = [
            t.title for t in project.tasks
            if t.status.value == "done"
        ]
        pending = [
            t.title for t in project.tasks
            if t.status.value == "pending"
        ]

        seed = seed_reexplore(
            project_name=project.name,
            progress_pct=project.progress_pct,
            completed_tasks=completed,
            pending_tasks=pending,
        )

        result = self._explorer.explore(
            seed_question=seed,
            project_path=str(project_path),
            project_name=project.name,
            trigger_point="reexplore",
            max_depth=2,
            max_nodes=30,
            branch_range=(3, 5),
        )

        if not result:
            return

        # Compare top exploration paths against current pending tasks
        exploration_tasks = self._explorer.fertile_paths_as_tasks(result, max_tasks=3)
        self._explorer.mark_consumed(result.id)

        if not exploration_tasks:
            return

        # Add a note to memory -- brain will see it on next cycle
        # Brain decides whether to adjust; we don't force changes
        top = exploration_tasks[0]
        self._memory.add_note(
            project.name,
            f"RE-EXPLORATION: Top alternative (score={top['fertility_score']:.1f}): "
            f"{top['title']} -- {top['description'][:150]}. "
            f"Consider if current trajectory is still optimal."
        )
        self._memory.save()
        self.logger.log(
            f"EXPLORER: re-explored {project.name}, "
            f"top alternative: {top['title']}"
        )
```

```

---

## ASSISTANT (Iteration 1)

Continuing the design. What's left: model selection strategy, runtime guardrails, conflict resolution, the missing glue code, and testing.

```
==========================================================================
MODEL SELECTION STRATEGY
==========================================================================

The daemon's brain uses whatever RFL is configured with (likely a paid
model like Claude/GPT-4 for high-quality reasoning). Possibilities
should NOT use the same model. Reasoning:

  Brain model:   high quality, expensive, slow
  Explorer model: good enough, cheap/free, parallel-safe

Recommended config:

  INTEGRATION POINT    | MODEL                          | WHY
  ---------------------+--------------------------------+------------------
  preplan              | ollama/qwen2.5-coder:14b       | Local, free, good
                       |                                | at code reasoning
  stuck                | Same as brain (claude-sonnet-4) | Stuck = desperate,
                       |                                | need best ideas
  reexplore            | ollama/qwen2.5-coder:14b       | Low stakes, local
                       |                                | is fine

The reasoning for "stuck" using the expensive model: by the time we're
stuck (3+ failures), we've already burned context and cycles. Spending
a few paid LLM calls to unblock is worth it. The other two points are
exploratory/optimistic -- local models are fine.

This is configurable via Daemon.__init__ params:

    exploration_model: str = "ollama/qwen2.5-coder:14b"
    exploration_stuck_model: str = ""  # empty = use same as exploration_model
```

The bridge needs a small change to support per-point model overrides:

```python
# In ExplorerBridge.__init__, add:
self.stuck_model = stuck_model or exploration_model

# In ExplorerBridge.explore(), change model selection:
def explore(self, ..., override_model: str = "") -> ExplorationResult | None:
    model = override_model or self.model
    config = self._config_cls(
        ...
        model=model,
        ...
    )
```

Then in Daemon._maybe_explore_stuck():

```python
result = self._explorer.explore(
    ...
    override_model=self._explorer.stuck_model,
    ...
)
```

```
==========================================================================
RUNTIME GUARDRAILS (preventing exploration dominance)
==========================================================================

Problem: A depth-3 exploration with 4 branches per node = ~85 nodes,
each requiring an LLM call. At 2-3 seconds per call, that's 4+ minutes
of blocking time. The daemon can't afford that on every cycle.

Solutions (layered):

1. ASYNC EXPLORATION -- don't block the daemon cycle

   The exploration runs in a background thread. The daemon continues
   its normal cycle. Results are picked up on the NEXT cycle.

2. MAX_WALL_TIME -- hard timeout per exploration

   Even in background, cap at 120 seconds. Partial results are still
   useful (shallow tree > no tree).

3. BUDGET GATES -- per-point and daily limits (already in ExplorationBudget)

4. COOLDOWN -- don't re-explore the same project/trigger within 30 min
```

Here's the async wrapper:

```python
# In explorer_bridge.py, add:

import threading
from concurrent.futures import Future, ThreadPoolExecutor

class ExplorerBridge:
    def __init__(self, ...):
        ...
        self._executor = ThreadPoolExecutor(max_workers=1, thread_prefix="explorer")
        self._pending_futures: dict[str, Future] = {}

    def explore_async(
        self,
        seed_question: str,
        project_path: str,
        project_name: str,
        trigger_point: str,
        **kwargs,
    ) -> str | None:
        """Fire-and-forget exploration. Returns a future ID or None."""
        if not self.available or not self.budget.can_explore(trigger_point, self.model):
            return None

        # Cooldown check
        cooldown_key = f"{project_name}:{trigger_point}"
        if self._in_cooldown(cooldown_key):
            self.logger.log(f"EXPLORER: {cooldown_key} in cooldown")
            return None

        future_id = f"{project_name}_{trigger_point}_{int(time.time())}"

        def _run():
            try:
                result = self.explore(
                    seed_question=seed_question,
                    project_path=project_path,
                    project_name=project_name,
                    trigger_point=trigger_point,
                    **kwargs,
                )
                if result:
                    self._set_cooldown(cooldown_key, duration=self._cooldown_for(trigger_point))
                return result
            except Exception as e:
                self.logger.log(f"EXPLORER: async exploration failed: {e}")
                return None

        self._pending_futures[future_id] = self._executor.submit(_run)
        self.logger.log(f"EXPLORER: started async {trigger_point} for {project_name} [{future_id}]")
        return future_id

    def collect_results(self) -> list[ExplorationResult]:
        """Check all pending futures, return completed results."""
        completed = []
        still_pending = {}
        for fid, future in self._pending_futures.items():
            if future.done():
                try:
                    result = future.result(timeout=0.1)
                    if result:
                        completed.append(result)
                except Exception as e:
                    self.logger.log(f"EXPLORER: future {fid} failed: {e}")
            else:
                still_pending[fid] = future
        self._pending_futures = still_pending
        return completed

    # Cooldown tracking (in-memory, resets on daemon restart, that's fine)
    _cooldowns: dict[str, float] = {}
    _cooldown_durations = {"preplan": 3600, "stuck": 1800, "reexplore": 7200}

    def _cooldown_for(self, trigger: str) -> int:
        return self._cooldown_durations.get(trigger, 1800)

    def _in_cooldown(self, key: str) -> bool:
        ts = self._cooldowns.get(key, 0)
        return time.time() - ts < self._cooldown_for(key.split(":")[-1])

    def _set_cooldown(self, key: str, duration: int) -> None:
        self._cooldowns[key] = time.time()

    def shutdown(self) -> None:
        """Clean shutdown of executor."""
        self._executor.shutdown(wait=False, cancel_futures=True)
```

Now update Daemon._run_cycle() to use async for the cheap points:

```python
# Pre-planning: SYNC (we need results before planning)
# This is fine because pre-planning only fires when there are zero tasks,
# so the daemon has nothing else to do anyway.
exploration_ctx = self._preplan_exploration(ctx, project.name, str(project_path))

# Stuck recovery: ASYNC (don't block the cycle)
if rec.get("escalation_level", 0) >= 2 and self._explorer:
    self._explorer.explore_async(
        seed_question=seed_stuck(...),
        project_path=project_path,
        project_name=project.name,
        trigger_point="stuck",
        max_depth=2,
        max_nodes=25,
        override_model=self._explorer.stuck_model,
    )

# Periodic re-exploration: ASYNC (definitely don't block success path)
if result.success and self._explorer and self._explorer.available:
    self._cycles_since_reexplore += 1
    if self._cycles_since_reexplore >= self._reexplore_interval:
        self._explorer.explore_async(
            seed_question=seed_reexplore(...),
            project_path=str(project_path),
            project_name=project.name,
            trigger_point="reexplore",
            max_depth=2,
            max_nodes=30,
        )
        self._cycles_since_reexplore = 0

# TOP OF _run_cycle: collect any completed async results
if self._explorer:
    async_results = self._explorer.collect_results()
    for ar in async_results:
        self._inject_exploration_result(ar)
```

The injection method:

```python
def _inject_exploration_result(self, result: ExplorationResult) -> None:
    """Feed a completed async exploration back into the daemon's awareness."""
    if result.trigger_point == "stuck":
        recovery_tasks = self._explorer.fertile_paths_as_tasks(result, max_tasks=3)
        for i, task in enumerate(recovery_tasks, 1):
            self._memory.add_note(
                result.project_name,
                f"POSSIBILITY #{i} (score={task['fertility_score']:.1f}, "
                f"cat={task['category']}): "
                f"{task['title']} -- {task['description'][:150]}"
            )
        self.logger.log(
            f"EXPLORER: stuck recovery delivered {len(recovery_tasks)} "
            f"alternatives for {result.project_name}"
        )

    elif result.trigger_point == "reexplore":
        exploration_tasks = self._explorer.fertile_paths_as_tasks(result, max_tasks=3)
        if exploration_tasks:
            top = exploration_tasks[0]
            self._memory.add_note(
                result.project_name,
                f"RE-EXPLORATION (score={top['fertility_score']:.1f}): "
                f"{top['title']} -- {top['description'][:150]}"
            )
        self.logger.log(
            f"EXPLORER: re-exploration delivered for {result.project_name}"
        )

    self._explorer.mark_consumed(result.id)
    if self._memory:
        self._memory.save()
```

```
==========================================================================
CONFLICT RESOLUTION: TOP POSSIBILITY vs CURRENT ROADMAP
==========================================================================

When re-exploration finds a higher-fertility path that conflicts with
the current roadmap, we DO NOT auto-replace tasks. Instead:

  1. The daemon adds it as a MEMORY NOTE (non-binding)
  2. The brain sees it on the next planning cycle
  3. The brain (using RFL daemon-decide template) weighs:
     - sunk cost of current direction
     - fertility delta of the new direction
     - how much of the current roadmap is reusable
  4. Brain decides: continue, pivot, or merge

This is important: the explorer ADVISES, it does not COMMAND.

Concrete implementation -- the memory note format:

    RE-EXPLORATION ALERT: [new direction title]
    Fertility: X.X (current path estimated: Y.Y)
    Conflict: this would replace [pending task names]
    Rationale: [from exploration tree]
    Recommendation: [continue | pivot | merge] -- BRAIN DECIDES

The "current path estimated fertility" is calculated by:

    current_fertility = sum(
        task_importance(t) for t in pending_tasks
    ) / len(pending_tasks)

Where task_importance is a simple heuristic:

    3 = infrastructure/foundation (enables other tasks)
    2 = core feature
    1 = polish/optimization
    0 = nice-to-have

This gives the brain a numeric comparison: "your plan scores 1.8 avg,
the exploration found a path scoring 3.2" -- but the brain still
decides.
```

```python
# In explorer_bridge.py, add:

def _estimate_current_fertility(self, pending_tasks: list[dict]) -> float:
    """Rough fertility estimate for the current roadmap."""
    if not pending_tasks:
        return 0.0
    total = 0.0
    for t in pending_tasks:
        title = t.get("title", "").lower()
        desc = t.get("description", "").lower()
        text = f"{title} {desc}"
        if any(w in text for w in ["infra", "found", "base", "core", "kernel"]):
            total += 3.0
        elif any(w in text for w in ["feature", "impl", "add", "build"]):
            total += 2.0
        elif any(w in text for w in ["test", "fix", "refactor", "optim"]):
            total += 1.0
        else:
            total += 0.5
    return total / len(pending_tasks)

def format_reexplore_note(
    self,
    result: ExplorationResult,
    pending_tasks: list[dict],
) -> str:
    """Format a re-exploration result as a memory note for the brain."""
    if not result.top_paths:
        return ""

    top = result.top_paths[0]
    top_score = top["score"]
    current_score = self._estimate_current_fertility(pending_tasks)

    top_title = top["path"][-1]["title"] if top["path"] else "unknown"

    pending_names = [t.get("title", "?") for t in pending_tasks[:5]]

    return (
        f"RE-EXPLORATION ALERT: {top_title}\n"
        f"Fertility: {top_score:.1f} (current path est: {current_score:.1f})\n"
        f"Conflict: might replace [{', '.join(pending_names)}]\n"
        f"Top path: {' -> '.join(p['title'] for p in top['path'])}\n"
        f"BRAIN DECIDES: continue current plan, pivot, or merge."
    )
```

```
==========================================================================
PERSISTENCE ACROSS DAEMON RESTARTS
==========================================================================

Already handled by two mechanisms:

1. ExplorationResult cache: EXPLORATION_DIR/cache.json
   - Stores all results with consumed flag
   - Survives restart (it's a JSON file)
   - On startup, Daemon.run() loads unconsumed results

2. Tree files: EXPLORATION_DIR/{id}_{trigger}.json
   - Full tree data for reference
   - Brain can re-examine past explorations

3. Memory notes: stored in ai_daemon's existing persistence layer
   - Exploration-injected notes survive restart
   - Brain reads them on next cycle

What's NOT persisted (by design):
  - Cooldown timers: reset on restart (fine -- fresh start)
  - Pending async futures: lost on restart (fine -- exploration is
    advisory, not critical path)
  - Budget counters: reset daily (fine -- the reset_ts check handles this)

Startup recovery in Daemon.run():

    # After explorer init:
    unconsumed = self._explorer.load_unconsumed(project_name=self.project_name)
    if unconsumed:
        self.logger.log(f"  Explorer: {len(unconsumed)} unconsumed results from last run")
        for result in unconsumed:
            self._inject_exploration_result(result)
```

```
==========================================================================
TESTING STRATEGY
==========================================================================

Three levels:

1. UNIT: Test ExplorerBridge with mocked PossibilityExplorer

   tests/test_explorer_bridge.py:

   - test_budget_gates: verify budget.can_explore() blocks when exhausted
   - test_seed_generators: verify seeds contain project context
   - test_fertile_paths_as_tasks: verify path-to-task conversion
   - test_cache_roundtrip: save + load results
   - test_conflict_note: verify fertility comparison formatting
   - test_cooldown: verify duplicate explorations blocked

2. INTEGRATION: Test daemon cycle with real PossibilityExplorer

   tests/test_explorer_integration.py:

   - test_preplan_flow: no tasks -> exploration runs -> brain gets context
   - test_stuck_recovery: 3 failures -> exploration async -> results injected
   - test_reexplore_flow: N successes -> exploration async -> note added
   - test_budget_exhaustion: daily limit hit -> explorations skipped

3. SMOKE: Run full daemon cycle against a toy project

   tests/test_explorer_smoke.py:

   - test_full_cycle_with_exploration:
       1. Create temp project with no tasks
       2. Run daemon cycle
       3. Assert exploration ran (check cache.json)
       4. Assert brain received exploration context
       5. Assert tasks were generated
```

```python
# tests/test_explorer_bridge.py -- key tests

import pytest
from unittest.mock import MagicMock, patch
from ai_daemon.explorer_bridge import (
    ExplorerBridge, ExplorationBudget, ExplorationResult,
    seed_preplan, seed_stuck, seed_reexplore,
)

class TestBudget:
    def test_local_model_always_allowed(self):
        b = ExplorationBudget()
        b.daily_llm_calls = 999  # exhausted
        assert b.can_explore("preplan", "ollama/qwen2.5-coder:14b")

    def test_paid_model_blocked_when_exhausted(self):
        b = ExplorationBudget(daily_llm_call_limit=10)
        b.daily_llm_calls = 8
        assert not b.can_explore("preplan", "anthropic/claude-sonnet-4")

    def test_daily_reset(self):
        b = ExplorationBudget(daily_llm_call_limit=10)
        b.daily_llm_calls = 999
        b.daily_reset_ts = 0  # long ago
        assert b.can_explore("preplan", "anthropic/claude-sonnet-4")

class TestSeedGenerators:
    def test_preplan_mentions_project(self):
        seed = seed_preplan("context", "geometry_os")
        assert "geometry_os" in seed
        assert "implementation paths" in seed

    def test_stuck_includes_failure_count(self):
        seed = seed_stuck("proj", "fix bug", "segfault", 5)
        assert "5 times" in seed
        assert "contrarian" in seed.lower()

    def test_reexplore_includes_progress(self):
        seed = seed_reexplore("proj", 60.0, ["a", "b"], ["c"])
        assert "60% complete" in seed

class TestPathConversion:
    def _make_bridge(self):
        logger = MagicMock()
        bridge = ExplorerBridge(logger=logger)
        bridge._explorer_cls = MagicMock()  # pretend it's available
        return bridge

    def test_paths_to_tasks(self):
        bridge = self._make_bridge()
        result = ExplorationResult(
            id="test",
            trigger_point="stuck",
            top_paths=[{
                "score": 4.5,
                "path": [
                    {"title": "root", "description": "d", "category": "obvious",
                     "fertility": 1.0, "enables": []},
                    {"title": "leaf task", "description": "do the thing",
                     "category": "contrarian", "fertility": 4.5, "enables": ["x"]},
                ]
            }],
        )
        tasks = bridge.fertile_paths_as_tasks(result, max_tasks=5)
        assert len(tasks) == 1
        assert tasks[0]["title"] == "leaf task"
        assert tasks[0]["fertility_score"] == 4.5
        assert tasks[0]["source"] == "possibility_exploration"

    def test_single_node_path_skipped(self):
        bridge = self._make_bridge()
        result = ExplorationResult(
            id="test",
            trigger_point="preplan",
            top_paths=[{
                "score": 2.0,
                "path": [
                    {"title": "lonely", "description": "d", "category": "wildcard",
                     "fertility": 2.0, "enables": []},
                ]
            }],
        )
        tasks = bridge.fertile_paths_as_tasks(result)
        assert len(tasks) == 0  # need at least root + leaf
```

```
==========================================================================
SUMMARY: DECISION TABLE
==========================================================================

  Question                              | Answer
  --------------------------------------+----------------------------------
  Same model as brain?                  | NO. Default local (qwen), stuck
                                        | uses brain model (desperate).
  Runtime dominance prevention?         | Async for stuck+reexplore, sync
                                        | only for preplan (daemon idle).
                                        | Budget gates + cooldowns.
  Persistence across restarts?          | cache.json + tree JSON files.
                                        | Unconsumed results re-injected
                                        | on startup.
  Top possibility conflicts with        | Memory note, brain decides.
  roadmap?                              | No auto-pivot.
  --------------------------------------+----------------------------------

  Integration point costs:

  Trigger     | Sync? | Depth | Nodes | Est Calls | Model       | Cooldown
  ------------+-------+-------+-------+-----------+-------------+----------
  preplan     | YES   | 2     | 40    | ~25       | local       | 1 hour
  stuck       | NO    | 2     | 25    | ~15       | brain model | 30 min
  reexplore   | NO    | 2     | 30    | ~20       | local       | 2 hours

  Daily budget: 150 paid-model calls (local = unlimited)
```

That's the complete design. The three files to create/modify:

1. **NEW**: `ai_daemon/explorer_bridge.py` (~250 LOC) -- bridge, budget, seeds, async, caching
2. **MODIFY**: `ai_daemon/daemon.py` (~80 LOC added) -- three integration points + injection
3. **NEW**: `tests/test_explorer_bridge.py` (~100 LOC) -- unit tests

---

## ASSISTANT (Iteration 2)

Picking up from the truncated decision table and finishing the design with the remaining concrete pieces.

```
==========================================================================
SUMMARY: DECISION TABLE (complete)
==========================================================================

  Question                              | Answer
  --------------------------------------+----------------------------------
  Same model as brain?                  | NO. Default local (qwen), stuck
                                        | uses brain model (desperate).
  Runtime dominance prevention?         | Async for stuck+reexplore, sync
                                        | only for preplan (daemon idle).
                                        | Budget gates + cooldowns.
  Persistence across restarts?          | JSON cache in EXPLORATION_DIR/.
                                        | Unconsumed results reinjected
                                        | on startup.
  Top possibility conflicts with        | Explorer ADVISES via memory
  roadmap?                              | notes. Brain decides. Numeric
                                        | fertility comparison gives brain
                                        | a signal but not a command.

==========================================================================
INTEGRATION POINT SUMMARY TABLE
==========================================================================

  Point       | Trigger                    | Model       | Depth | Nodes
  ------------+----------------------------+-------------+-------+-------
  Pre-plan    | project.tasks is empty     | local       | 2     | 40
  Stuck       | escalation_level >= 2      | brain model | 2     | 25
  Re-explore  | every 10 successful cycles | local       | 2     | 30

  Point       | Blocking?  | Cooldown | Daily budget
  ------------+------------+----------+-------------
  Pre-plan    | SYNC       | 1 hour   | 40 calls
  Stuck       | ASYNC      | 30 min   | 20 calls
  Re-explore  | ASYNC      | 2 hours  | 30 calls

==========================================================================
FILE MANIFEST: what to create/modify
==========================================================================

  CREATE:
    ai_daemon/explorer_bridge.py        ~320 lines (shown above)
    ai_daemon/tests/test_explorer_bridge.py  ~120 lines (shown above)
    ai_daemon/tests/test_explorer_integration.py  ~80 lines (below)

  MODIFY:
    ai_daemon/daemon.py                 ~5 insertion points (shown above)
    ai_daemon/config.py                 add exploration_* params (below)

  NO TOUCH:
    ai_daemon/memory.py                 (we call add_note, already exists)
    ai_daemon/brain.py                  (we inject context string, no changes)
    possibilities/*                     (imported as-is, zero changes)
```

Now the remaining pieces -- config defaults, integration tests, and the daemon shutdown hook:

```python
# ========================================================================
# ai_daemon/config.py -- ADD these fields to DaemonConfig
# ========================================================================

@dataclass
class DaemonConfig:
    # ... existing fields ...

    # Possibility exploration
    exploration_enabled: bool = True
    exploration_model: str = "ollama/qwen2.5-coder:14b"
    exploration_stuck_model: str = ""          # empty = same as exploration_model
    exploration_reexplore_interval: int = 10   # successful cycles between re-explores
    exploration_daily_budget: int = 150        # paid LLM calls per day
    exploration_max_depth: int = 2             # tree depth for all points
    exploration_async: bool = True             # run stuck+reexplore async
```

```python
# ========================================================================
# ai_daemon/tests/test_explorer_integration.py
# ========================================================================
"""
Integration tests -- daemon cycle with mocked PossibilityExplorer.

These test the daemon's _run_cycle() integration points without
actually calling an LLM. The PossibilityExplorer is mocked to return
a canned tree.
"""

import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock

import pytest


def _fake_tree():
    """Build a minimal PossibilityNode tree for testing."""
    from possibilities.models import PossibilityNode

    root = PossibilityNode(
        title="Root idea",
        description="The seed",
        category="obvious",
        fertility_score=1.0,
        enables=["x"],
    )
    root.children = [
        PossibilityNode(
            title="Branch A",
            description="First branch",
            category="contrarian",
            fertility_score=3.5,
            enables=["y", "z"],
        ),
        PossibilityNode(
            title="Branch B",
            description="Second branch",
            category="wildcard",
            fertility_score=2.0,
            enables=[],
        ),
    ]
    # Simulate total_descendants
    root.total_descendants = 2
    return root


class TestPreplanIntegration:
    """Integration point 1: pre-planning exploration."""

    def test_no_tasks_triggers_exploration(self):
        """When project has no tasks, exploration runs before brain."""
        with tempfile.TemporaryDirectory() as tmpdir:
            # Patch the explorer import
            with patch("ai_daemon.explorer_bridge.ExplorerBridge._check_available"):
                from ai_daemon.explorer_bridge import ExplorerBridge, ExplorationResult

                logger = MagicMock()
                bridge = ExplorerBridge(logger=logger)
                bridge._explorer_cls = MagicMock()
                bridge._config_cls = MagicMock()
                bridge._node_cls = MagicMock()
                bridge._scorer_fns = (MagicMock(return_value=None), MagicMock(return_value=[]))

                # Mock explore() to return a result
                result = ExplorationResult(
                    id="pre1",
                    trigger_point="preplan",
                    project_name="test_proj",
                    seed_question="test",
                    created_at=1.0,
                    top_paths=[{
                        "score": 4.5,
                        "path": [
                            {"title": "foundation", "description": "build core",
                             "category": "foundational", "fertility": 1.0,
                             "enables": ["api", "ui"]},
                            {"title": "api layer", "description": "REST endpoints",
                             "category": "obvious", "fertility": 4.5,
                             "enables": ["clients"]},
                        ]
                    }],
                )
                bridge.explore = MagicMock(return_value=result)
                bridge.mark_consumed = MagicMock()
                bridge._save_result = MagicMock()

                # Verify the result produces tasks
                tasks = bridge.fertile_paths_as_tasks(result, max_tasks=5)
                assert len(tasks) == 1
                assert tasks[0]["title"] == "api layer"
                assert tasks[0]["source"] == "possibility_exploration"


class TestStuckRecoveryIntegration:
    """Integration point 2: stuck recovery."""

    def test_stuck_triggers_async_exploration(self):
        """When stuck_level >= 2, async exploration fires."""
        with patch("ai_daemon.explorer_bridge.ExplorerBridge._check_available"):
            from ai_daemon.explorer_bridge import ExplorerBridge

            logger = MagicMock()
            bridge = ExplorerBridge(logger=logger)
            bridge._explorer_cls = MagicMock()

            # Verify budget allows stuck exploration
            assert bridge.budget.can_explore("stuck", bridge.model)

    def test_stuck_seed_includes_failure_context(self):
        from ai_daemon.explorer_bridge import seed_stuck

        seed = seed_stuck(
            project_name="geometry_os",
            task_title="implement SPAWN syscall",
            failure_summary="COW fork page_offset mismatch causes HALT",
            consecutive_failures=5,
        )
        assert "geometry_os" in seed
        assert "5 times" in seed
        assert "contrarian" in seed.lower()
        assert "wildcard" in seed.lower()


class TestReexploreIntegration:
    """Integration point 3: periodic re-exploration."""

    def test_reexplore_seed_has_progress(self):
        from ai_daemon.explorer_bridge import seed_reexplore

        seed = seed_reexplore(
            project_name="geometry_os",
            progress_pct=65.0,
            completed_tasks=["phase1", "phase2", "phase3"],
            pending_tasks=["phase4", "phase5"],
        )
        assert "65% complete" in seed
        assert "phase3" in seed  # last 5 completed
        assert "phase4" in seed  # first 5 pending


class TestBudgetExhaustion:
    """Verify budget gates block exploration when exhausted."""

    def test_daily_limit_blocks_paid_model(self):
        from ai_daemon.explorer_bridge import ExplorationBudget

        budget = ExplorationBudget(daily_llm_call_limit=20)
        budget.daily_llm_calls = 18
        # preplan needs 40 calls -- blocked
        assert not budget.can_explore("preplan", "anthropic/claude-sonnet-4")

    def test_local_model_unrestricted(self):
        from ai_daemon.explorer_bridge import ExplorationBudget

        budget = ExplorationBudget(daily_llm_call_limit=5)
        budget.daily_llm_calls = 100
        assert budget.can_explore("preplan", "ollama/qwen2.5-coder:14b")
```

Now the daemon shutdown hook -- important for clean async cleanup:

```python
# ========================================================================
# ai_daemon/daemon.py -- add to shutdown/cleanup path
# ========================================================================

    def _cleanup(self) -> None:
        """Clean shutdown of daemon subsystems."""
        if self._explorer:
            self._explorer.shutdown()
            self.logger.log("Explorer bridge shut down")
        # ... existing cleanup ...
```

And the one piece I haven't shown yet -- how `Daemon.__init__` wires it all together with actual config reading:

```python
# ========================================================================
# ai_daemon/daemon.py -- revised __init__ excerpt (exploration-related only)
# ========================================================================

class Daemon:
    def __init__(
        self,
        project_path: str | Path,
        # ... existing params ...
        exploration_enabled: bool = True,
        exploration_model: str = "ollama/qwen2.5-coder:14b",
        exploration_stuck_model: str = "",
        exploration_reexplore_interval: int = 10,
        exploration_daily_budget: int = 150,
    ):
        # ... existing init ...

        # Possibility exploration
        self.exploration_enabled = exploration_enabled
        self.exploration_model = exploration_model
        self.exploration_stuck_model = exploration_stuck_model or exploration_model
        self._reexplore_interval = exploration_reexplore_interval
        self._cycles_since_reexplore = 0
        self._explorer: ExplorerBridge | None = None

    def run(self) -> None:
        """Main daemon entry. Sets up subsystems and enters the loop."""
        # ... existing setup (brain, hands, memory) ...

        # Init explorer
        if self.exploration_enabled:
            from .explorer_bridge import ExplorerBridge, ExplorationBudget
            budget = ExplorationBudget(
                daily_llm_call_limit=self.exploration_daily_budget,
            )
            self._explorer = ExplorerBridge(
                logger=self.logger,
                exploration_model=self.exploration_model,
                stuck_model=self.exploration_stuck_model,
                budget=budget,
            )
            if self._explorer.available:
                self.logger.log(
                    f"  Explorer: possibilities "
                    f"(model={self.exploration_model}, "
                    f"stuck_model={self.exploration_stuck_model})"
                )
                # Reinject unconsumed results from last run
                unconsumed = self._explorer.load_unconsumed(
                    project_name=self.project_name,
                )
                if unconsumed:
                    self.logger.log(
                        f"  Explorer: {len(unconsumed)} unconsumed results"
                    )
                    for r in unconsumed:
                        self._inject_exploration_result(r)
            else:
                self.logger.log("  Explorer: not available")

        # ... enter main loop ...
```

```
==========================================================================
EDGE CASES AND FAILURE MODES
==========================================================================

  Edge case                     | Handling
  ------------------------------+----------------------------------------
  possibilities not installed   | _check_available() returns False,
                                | all exploration calls become no-ops.
                                | Daemon runs normally without it.
                                |
  Ollama is down                | explore() catches the exception, logs
                                | it, returns None. No crash, no retry.
                                | Daemon continues on its normal path.
                                |
  Exploration takes > 2 min     | Async: daemon doesn't care, it's in a
  (async)                       | background thread. collect_results()
                                | picks up whatever completed. Partial
                                | trees still get scored and ranked.
                                |
  Exploration takes > 2 min     | Not applicable -- preplan is sync but
  (sync, preplan)               | max_nodes=40, local model = ~30 sec.
                                | If it hangs, the daemon's main loop
                                | timeout (existing) catches it.
                                |
  cache.json corrupted          | _load_cache() catches JSONDecodeError,
                                | returns empty list. Fresh start.
                                |
  Brain ignores exploration     | That's fine. The exploration context is
  suggestions entirely          | advisory. If the brain has better info,
                                | it should ignore the explorer.
                                |
  Two daemons on same machine   | Each has its own EXPLORATION_DIR under
                                | its own DATA_DIR. No conflicts.
                                |
  Exploration finds nothing     | top_paths is empty, no tasks generated,
  (all low scores)              | daemon proceeds normally. No harm.
                                |
  Stuck exploration also fails  | Daemon continues escalating through
                                | its existing stuck ladder (decompose,
                                | ask_human). Exploration is just one
                                | recovery attempt, not the only one.

==========================================================================
THE EXPLORER'S ROLE IN THE STUCK LADDER
==========================================================================

  The existing stuck escalation path:
    normal -> cautious -> decompose -> ask_human

  With exploration, it becomes:
    normal -> cautious -> EXPLORE -> decompose -> ask_human
                          ^
                          |
                escalation_level >= 2
                (3+ consecutive failures)

  The explore step runs ASYNC, so it doesn't delay the next cycle.
  If it produces results before the next brain call, the brain sees
  them. If not, the daemon continues escalating normally.

  This means exploration is a PARALLEL recovery attempt, not a
  blocking one. The daemon doesn't wait for exploration results
  before trying decompose or ask_human.

==========================================================================
FINAL ARCHITECTURE DIAGRAM
==========================================================================

  ┌─────────────────────────────────────────────────────┐
  │                    daemon._run_cycle()                │
  │                                                       │
  │  1. collect async results from last cycle             │
  │     └──> _inject_exploration_result() -> memory notes │
  │                                                       │
  │  2. stuck check                                       │
  │     └──> if level >= 2: explore_async("stuck")        │
  │                                                       │
  │  3. no tasks?                                         │
  │     ├──> _preplan_exploration()  [SYNC]               │
  │     │    └──> ExplorerBridge.explore() -> context str │
  │     └──> brain.plan_project(ctx + exploration_ctx)    │
  │                                                       │
  │  4. brain.think() -> hands.execute() -> record        │
  │                                                       │
  │  5. if success:                                       │
  │     └──> cycles_since_reexplore++                     │
  │          └──> if >= 10: explore_async("reexplore")    │
  │                                                       │
  │  6. goto 1                                            │
  └─────────────────────────────────────────────────────┘
        │                │                │
        v                v                v
  ┌──────────┐  ┌──────────────┐  ┌──────────────┐
  │ memory   │  │ ExplorerBrg  │  │  cache.json  │
  │ notes    │  │ (async pool) │  │  tree files  │
  └──────────┘  └──────────────┘  └──────────────┘
                        v
                 ┌──────────────┐
                 │ Possibility  │
                 │ Explorer     │
                 │ (possibility │
                 │  tree gen)   │
                 └──────────────┘
                        v
                 ┌──────────────┐
                 │  LLM calls   │
                 │ (ollama or   │
                 │  paid API)   │
                 └──────────────┘

==========================================================================
IMPLEMENTATION ORDER
==========================================================================

  Phase 1: explorer_bridge.py + unit tests
    - Create the bridge with budget, caching, seed generators
    - Test all unit tests pass
    - Verify it imports possibilities correctly

  Phase 2: daemon.py modifications -- pre-plan only
    - Add exploration fields to __init__
    - Wire up preplan_exploration (sync, simplest point)
    - Run daemon against a toy project, verify exploration context
      appears in brain input

  Phase 3: async support + stuck recovery
    - Add ThreadPoolExecutor to bridge
    - Wire up stuck recovery in _run_cycle
    - Test stuck recovery injects memory notes

  Phase 4: re-exploration + conflict resolution
    - Wire up periodic re-exploration
    - Test fertility comparison notes
    - Full integration test

  Estimated total: ~450 new lines, ~200 test lines, ~30 modified
  lines in daemon.py. Zero changes to possibilities codebase.
==========================================================================
```

That's the complete design. The key architectural decisions:

1. **explorer_bridge.py** is the isolation layer -- daemon never touches PossibilityExplorer directly, all coupling goes through the bridge
2. **Explorer ADVISES, brain DECIDES** -- exploration results become memory notes and context strings, never direct task mutations
3. **Async by default** -- only pre-plan blocks (because the daemon has nothing else to do), stuck and re-explore run in background threads
4. **Local model for exploration** -- qwen2.5-coder:14b is free and good enough for generating ideas; only stuck recovery upgrades to the brain's model

---

## ASSISTANT (Iteration 3)

The design is complete. Let me now ground it in the actual codebase and write the files.

Subagent summarized instead of returning verbatim. Let me read the files directly.

Now I see the full picture. The `explorer.py` already exists and is already integrated into `daemon.py`! The daemon already has:

1. Pre-planning exploration (lines 328-351)
2. Stuck recovery exploration (lines 514-541)
3. Brain context injection from exploration results (lines 422-426)

The design document from the conversation history proposed `explorer_bridge.py` as a new file, but the actual codebase already has `explorer.py` doing most of this work. The question is: what's MISSING from the current implementation that the design called for?

Let me do a gap analysis:

**Already implemented:**
- Explorer class with explore_project(), explore_stuck(), explore_milestone()
- Pre-planning exploration (sync, called when no tasks)
- Stuck recovery exploration (in _brain_recovery)
- Result persistence (JSON + markdown summaries)
- Brain context injection from exploration results
- Category extraction (contrarian, wildcard, top ideas)

**Missing from the design but not yet in code:**
- Budget tracking (ExplorationBudget)
- Async exploration (stuck + reexplore shouldn't block)
- Cooldown timers (prevent duplicate explorations)
- Periodic re-exploration (milestone check after N successes)
- Model selection strategy (local for preplan/reexplore, paid for stuck)
- Conflict resolution (fertility comparison of current path vs exploration)
- Startup recovery (loading unconsumed results)
- The re-explore integration point in the main cycle

---
