"""
Memory -- persistent learnings for the daemon.

v2: Thin wrapper over db.py. The Memory class provides backward compatibility
for daemon.py (v1) while exposing a DB-first API for v2 components.

Dataclasses (ProjectMemory, StuckState, Pattern) and classify_error() remain
here since they're pure logic with no I/O.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .shared import DaemonLogger, DATA_DIR

MEMORY_DIR = DATA_DIR / "memory"
LEARNINGS_FILE = MEMORY_DIR / "learnings.md"
PROJECTS_DIR = MEMORY_DIR / "projects"
PATTERNS_FILE = MEMORY_DIR / "patterns.json"
STUCK_FILE = MEMORY_DIR / "stuck_state.json"

# ── Error classification patterns ──────────────────────────────────────

ERROR_PATTERNS = {
    "borrow_checker": {
        "match": ["cannot borrow", "borrow checker", "mutable borrow",
                   "multiple mutable borrows", "cannot borrow `self"],
        "type": "Borrow checker explosion",
        "advice": "Collect data first, mutate separately. Split into helper functions.",
    },
    "test_hallucination": {
        "match": ["test not found", "no such test", "unresolved import in test"],
        "type": "Test hallucination",
        "advice": "Verify test names actually exist before running. Check test file paths.",
    },
    "cascading_compile": {
        "match": ["mismatched types", "expected", "found type",
                   "no method named", "field does not exist"],
        "type": "Cascading compile errors",
        "advice": "Struct changed but call sites not updated. Run cargo build first.",
    },
    "timeout": {
        "match": ["timed out", "deadline exceeded", "TIMEOUT"],
        "type": "Timeout / infinite loop",
        "advice": "Likely an infinite loop or exponential blowup. Add limits.",
    },
    "permission": {
        "match": ["permission denied", "EACCES", "read-only"],
        "type": "Permission error",
        "advice": "Check file permissions. Don't write to /usr or node_modules.",
    },
}


def classify_error(error_text: str) -> dict | None:
    """Classify an error string into a known pattern."""
    error_lower = error_text.lower()
    for _key, pattern in ERROR_PATTERNS.items():
        for trigger in pattern["match"]:
            if trigger.lower() in error_lower:
                return {
                    "type": pattern["type"],
                    "advice": pattern["advice"],
                }
    return None


# ── Dataclasses (pure logic, no I/O) ───────────────────────────────────

MAX_PROJECT_OUTCOMES = 50


@dataclass
class ProjectMemory:
    """Per-project accumulated history."""
    name: str
    total_cycles: int = 0
    total_successes: int = 0
    total_failures: int = 0
    last_n_outcomes: list[dict] = field(default_factory=list)
    strategies_tried: dict[str, int] = field(default_factory=dict)
    last_success_ts: float = 0.0
    last_failure_ts: float = 0.0
    consecutive_failures: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def success_rate(self) -> float:
        return self.total_successes / max(self.total_cycles, 1)

    @property
    def is_stuck(self) -> bool:
        return self.consecutive_failures >= 5

    @property
    def is_struggling(self) -> bool:
        return self.consecutive_failures >= 3


@dataclass
class StuckState:
    """Tracks whether the daemon is stuck globally."""
    cycles_without_progress: int = 0
    last_progress_ts: float = 0.0
    strategy_escalation_level: int = 0
    stuck_detected_at: float = 0.0
    actions_taken: list[str] = field(default_factory=list)

    @property
    def is_stuck(self) -> bool:
        return self.cycles_without_progress >= 8

    @property
    def is_struggling(self) -> bool:
        return self.cycles_without_progress >= 4


@dataclass
class Pattern:
    """A cross-project pattern the daemon has learned."""
    trigger: str
    observation: str
    strategy: str
    source_projects: list[str]
    confidence: float
    learned_at: float
    times_applied: int = 0
    times_succeeded: int = 0


# ── Memory class (v1 file-based + v2 DB bridge) ────────────────────────

MAX_LEARNINGS_LINES = 200


class Memory:
    """The daemon's persistent memory system.

    v1 (file-based): load()/save() reads/writes JSON files on disk.
    v2 (DB-backed): build_brain_context() reads from db.py when available.
    """

    def __init__(self, logger: DaemonLogger) -> None:
        self.logger = logger
        self.projects: dict[str, ProjectMemory] = {}
        self.patterns: list[Pattern] = []
        self.stuck = StuckState()
        self.learnings_lines: list[str] = []
        self._db = None

    def _get_db(self):
        """Lazy-load db singleton. Returns None if DB unavailable."""
        if self._db is None:
            try:
                from .db import db
                # Test connection by accessing pool (lazy, so this is safe)
                self._db = db
            except Exception:
                self._db = None
        return self._db

    # ── v1 file-based persistence (backward compat) ────────────────────

    def load(self) -> None:
        """Load all memory from disk (v1 path)."""
        MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        PROJECTS_DIR.mkdir(parents=True, exist_ok=True)

        if LEARNINGS_FILE.exists():
            self.learnings_lines = LEARNINGS_FILE.read_text().strip().split("\n")

        for pf in PROJECTS_DIR.glob("*.json"):
            try:
                data = json.loads(pf.read_text())
                name = data.get("name", pf.stem)
                pm = ProjectMemory(name=name)
                pm.total_cycles = data.get("total_cycles", 0)
                pm.total_successes = data.get("total_successes", 0)
                pm.total_failures = data.get("total_failures", 0)
                pm.last_n_outcomes = data.get("last_n_outcomes", [])[-MAX_PROJECT_OUTCOMES:]
                pm.strategies_tried = data.get("strategies_tried", {})
                pm.last_success_ts = data.get("last_success_ts", 0.0)
                pm.last_failure_ts = data.get("last_failure_ts", 0.0)
                pm.consecutive_failures = data.get("consecutive_failures", 0)
                pm.notes = data.get("notes", [])
                self.projects[name] = pm
            except (json.JSONDecodeError, Exception) as e:
                self.logger.log(f"MEMORY: failed to load {pf.name}: {e}")

        if PATTERNS_FILE.exists():
            try:
                pdata = json.loads(PATTERNS_FILE.read_text())
                self.patterns = []
                for p in pdata:
                    self.patterns.append(Pattern(
                        trigger=p.get("trigger", ""),
                        observation=p.get("observation", ""),
                        strategy=p.get("strategy", ""),
                        source_projects=p.get("source_projects", []),
                        confidence=p.get("confidence", 0.5),
                        learned_at=p.get("learned_at", 0),
                        times_applied=p.get("times_applied", 0),
                        times_succeeded=p.get("times_succeeded", 0),
                    ))
            except (json.JSONDecodeError, Exception) as e:
                self.logger.log(f"MEMORY: failed to load patterns: {e}")

        if STUCK_FILE.exists():
            try:
                sdata = json.loads(STUCK_FILE.read_text())
                self.stuck = StuckState(
                    cycles_without_progress=sdata.get("cycles_without_progress", 0),
                    last_progress_ts=sdata.get("last_progress_ts", 0.0),
                    strategy_escalation_level=sdata.get("strategy_escalation_level", 0),
                    stuck_detected_at=sdata.get("stuck_detected_at", 0.0),
                    actions_taken=sdata.get("actions_taken", []),
                )
            except (json.JSONDecodeError, Exception):
                self.stuck = StuckState()

        self.logger.log(
            f"MEMORY: loaded {len(self.projects)} projects, "
            f"{len(self.patterns)} patterns, "
            f"{len(self.learnings_lines)} learnings lines"
        )

    def save(self) -> None:
        """Write all memory to disk (v1 path)."""
        MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        PROJECTS_DIR.mkdir(parents=True, exist_ok=True)

        if self.learnings_lines:
            LEARNINGS_FILE.write_text("\n".join(self.learnings_lines) + "\n")

        for name, pm in self.projects.items():
            safe_name = name.replace("/", "_").replace(" ", "_")
            pf = PROJECTS_DIR / f"{safe_name}.json"
            pf.write_text(json.dumps({
                "name": pm.name,
                "total_cycles": pm.total_cycles,
                "total_successes": pm.total_successes,
                "total_failures": pm.total_failures,
                "last_n_outcomes": pm.last_n_outcomes[-MAX_PROJECT_OUTCOMES:],
                "strategies_tried": pm.strategies_tried,
                "last_success_ts": pm.last_success_ts,
                "last_failure_ts": pm.last_failure_ts,
                "consecutive_failures": pm.consecutive_failures,
                "notes": pm.notes[-20:],
            }, indent=2, default=str))

        PATTERNS_FILE.write_text(json.dumps([
            {
                "trigger": p.trigger,
                "observation": p.observation,
                "strategy": p.strategy,
                "source_projects": p.source_projects,
                "confidence": p.confidence,
                "learned_at": p.learned_at,
                "times_applied": p.times_applied,
                "times_succeeded": p.times_succeeded,
            }
            for p in self.patterns
        ], indent=2))

        STUCK_FILE.write_text(json.dumps({
            "cycles_without_progress": self.stuck.cycles_without_progress,
            "last_progress_ts": self.stuck.last_progress_ts,
            "strategy_escalation_level": self.stuck.strategy_escalation_level,
            "stuck_detected_at": self.stuck.stuck_detected_at,
            "actions_taken": self.stuck.actions_taken[-20:],
        }, indent=2))

    # ── Outcome recording (writes to both v1 files + v2 DB) ────────────

    def record_outcome(
        self,
        project_name: str,
        success: bool,
        task_title: str = "",
        task_prompt: str = "",
        outcome_summary: str = "",
        duration_s: float = 0,
        model_used: str = "",
    ) -> None:
        """Record the outcome of a cycle. Writes to both file and DB."""
        if project_name not in self.projects:
            self.projects[project_name] = ProjectMemory(name=project_name)

        pm = self.projects[project_name]
        pm.total_cycles += 1
        pm.last_n_outcomes.append({
            "ts": time.time(),
            "success": success,
            "task_title": task_title,
            "outcome": outcome_summary[:200],
            "duration_s": round(duration_s),
            "model": model_used,
        })
        pm.last_n_outcomes = pm.last_n_outcomes[-MAX_PROJECT_OUTCOMES:]

        if success:
            pm.total_successes += 1
            pm.last_success_ts = time.time()
            pm.consecutive_failures = 0
            self.stuck.cycles_without_progress = 0
            self.stuck.last_progress_ts = time.time()
        else:
            pm.total_failures += 1
            pm.last_failure_ts = time.time()
            pm.consecutive_failures += 1
            self.stuck.cycles_without_progress += 1

        strategy_key = model_used or "default"
        pm.strategies_tried[strategy_key] = pm.strategies_tried.get(strategy_key, 0) + 1

        if not success and pm.consecutive_failures >= 3:
            self._auto_learn_failure(pm, task_title, outcome_summary)

        self._update_stuck_escalation(project_name)

    def _auto_learn_failure(self, pm: ProjectMemory, task: str, outcome: str) -> None:
        """Auto-generate a learning when a project keeps failing."""
        ts = time.strftime("%Y-%m-%d %H:%M")
        classified = classify_error(outcome)
        if classified:
            learning = (
                f"- [{ts}] {pm.name}: {pm.consecutive_failures}x FAIL. "
                f"Pattern: {classified['type']}. "
                f"Advice: {classified['advice']}"
            )
        else:
            learning = (
                f"- [{ts}] {pm.name}: {pm.consecutive_failures}x FAIL. "
                f"Last: '{task[:50]}' -- {outcome[:80]}"
            )
        self.learnings_lines.append(learning)
        if len(self.learnings_lines) > MAX_LEARNINGS_LINES:
            self._compact_learnings()

    def _compact_learnings(self) -> None:
        """Compact learnings.md -- keep recent, summarize old."""
        header = []
        body = self.learnings_lines
        if body and not body[0].startswith("-"):
            header = [body[0]]
            body = body[1:]
        kept = body[-100:]
        if len(body) > 100:
            ts = time.strftime("%Y-%m-%d %H:%M")
            old_count = len(body) - 100
            kept.insert(0, f"- [{ts}] (compacted {old_count} older learnings)")
        self.learnings_lines = header + kept

    def _update_stuck_escalation(self, project_name: str) -> None:
        """Escalate strategy based on stuck state."""
        if self.stuck.is_stuck and self.stuck.strategy_escalation_level < 3:
            old_level = self.stuck.strategy_escalation_level
            self.stuck.strategy_escalation_level = min(old_level + 1, 3)
            self.stuck.stuck_detected_at = time.time()
            level_names = {0: "normal", 1: "cautious", 2: "decompose", 3: "ask_human"}
            self.stuck.actions_taken.append(
                f"Escalated to {level_names[self.stuck.strategy_escalation_level]} "
                f"after {self.stuck.cycles_without_progress} cycles without progress"
            )
            self.logger.log(
                f"STUCK: escalating to {level_names[self.stuck.strategy_escalation_level]} "
                f"(no progress for {self.stuck.cycles_without_progress} cycles)"
            )
        if self.stuck.cycles_without_progress == 0 and self.stuck.strategy_escalation_level > 0:
            self.stuck.strategy_escalation_level = max(0, self.stuck.strategy_escalation_level - 1)

    def add_pattern(
        self,
        trigger: str,
        observation: str,
        strategy: str,
        source_project: str = "",
        confidence: float = 0.5,
    ) -> None:
        """Record a cross-project pattern."""
        self.patterns.append(Pattern(
            trigger=trigger,
            observation=observation,
            strategy=strategy,
            source_projects=[source_project] if source_project else [],
            confidence=confidence,
            learned_at=time.time(),
        ))
        ts = time.strftime("%Y-%m-%d %H:%M")
        self.learnings_lines.append(
            f"- [{ts}] PATTERN: {trigger} -> {strategy} "
            f"(from {source_project}, confidence={confidence:.0%})"
        )

    def add_note(self, project_name: str, note: str) -> None:
        """Add a free-form note about a project."""
        if project_name not in self.projects:
            self.projects[project_name] = ProjectMemory(name=project_name)
        self.projects[project_name].notes.append(
            f"[{time.strftime('%Y-%m-%d %H:%M')}] {note}"
        )

    # ── Brain context builder (reads from DB when available) ────────────

    def build_brain_context(self, project_name: str = "", project_path: str = "") -> str:
        """Build the memory context string for the brain.

        v2: Reads project_memory from DB if available, falls back to in-memory.
        Always reads per-project learnings.md from the project directory.
        """
        parts: list[str] = []

        # Per-project learnings file (always from disk -- project-local)
        if project_path:
            proj_learnings = Path(project_path) / ".ai_daemon" / "learnings.md"
            if proj_learnings.exists():
                try:
                    content = proj_learnings.read_text().strip()
                    if content:
                        if len(content) > 3000:
                            content = content[-3000:]
                        parts.append("## Project Learnings (from .ai_daemon/learnings.md)")
                        parts.append(content)
                        parts.append("")
                except Exception:
                    pass

        # Stuck state (from in-memory, v2 would read from daemon_state)
        if self.stuck.is_struggling:
            level_names = {0: "normal", 1: "cautious", 2: "decompose", 3: "ask_human"}
            level = level_names.get(self.stuck.strategy_escalation_level, "normal")
            parts.append(f"WARNING: Daemon is struggling ({self.stuck.cycles_without_progress} cycles without progress)")
            parts.append(f"Strategy level: {level}")
            if self.stuck.actions_taken:
                parts.append("Recent actions: " + "; ".join(self.stuck.actions_taken[-3:]))
            parts.append("")

        # Project-specific memory (DB-first, file fallback)
        pm = self._load_project_memory(project_name)
        if pm:
            parts.append(f"Project memory ({project_name}):")
            parts.append(f"  Total cycles: {pm.total_cycles}")
            parts.append(f"  Success rate: {pm.success_rate:.0%}")
            parts.append(f"  Consecutive failures: {pm.consecutive_failures}")
            if pm.is_stuck:
                parts.append("  STATUS: STUCK -- consider different approach or decomposing tasks")
            elif pm.is_struggling:
                parts.append("  STATUS: STRUGGLING -- try smaller tasks or different model")
            if pm.last_n_outcomes:
                recent = pm.last_n_outcomes[-5:]
                outcomes_str = ", ".join(
                    "OK" if o["success"] else "FAIL" for o in recent
                )
                parts.append(f"  Recent: [{outcomes_str}]")
            if pm.strategies_tried:
                best = max(pm.strategies_tried.items(), key=lambda x: x[1])
                parts.append(f"  Most-used strategy: {best[0]} ({best[1]} times)")
            if pm.notes:
                parts.append("  Notes:")
                for note in pm.notes[-3:]:
                    parts.append(f"    {note}")
            parts.append("")

        # Cross-project patterns
        relevant_patterns = self._relevant_patterns(project_name)
        if relevant_patterns:
            parts.append("Known patterns:")
            for p in relevant_patterns[:5]:
                parts.append(f"  - {p.trigger}: {p.strategy} (confidence={p.confidence:.0%})")
            parts.append("")

        # Recent learnings
        recent_learnings = [l for l in self.learnings_lines if l.startswith("-")][-5:]
        if recent_learnings:
            parts.append("Recent learnings:")
            for l in recent_learnings:
                parts.append(f"  {l}")
            parts.append("")

        return "\n".join(parts) if parts else "(no prior memory)"

    def _load_project_memory(self, project_name: str) -> ProjectMemory | None:
        """Load project memory -- DB first, file fallback."""
        # Try DB
        db = self._get_db()
        if db:
            try:
                # Find project by name
                rows = db.execute(
                    "SELECT id FROM projects WHERE name = %s", (project_name,), fetch=True
                )
                if rows:
                    mem_row = db.get_project_memory(rows[0]["id"])
                    if mem_row:
                        pm = ProjectMemory(name=project_name)
                        pm.total_cycles = mem_row.get("total_cycles", 0) or 0
                        pm.total_successes = mem_row.get("total_successes", 0) or 0
                        pm.total_failures = mem_row.get("total_failures", 0) or 0
                        pm.consecutive_failures = mem_row.get("consecutive_failures", 0) or 0
                        # recent_outcomes is JSONB
                        pm.last_n_outcomes = mem_row.get("recent_outcomes", []) or []
                        pm.strategies_tried = mem_row.get("strategies_tried", {}) or {}
                        notes_text = mem_row.get("notes", "") or ""
                        if notes_text:
                            pm.notes = notes_text.strip().split("\n")
                        return pm
            except Exception:
                pass  # DB unavailable, fall through to file

        # File fallback
        return self.projects.get(project_name)

    def _relevant_patterns(self, project_name: str = "") -> list[Pattern]:
        """Get patterns relevant to the current project."""
        pm = self.projects.get(project_name)
        if not pm:
            return self.patterns[:5]

        relevant = []
        for p in self.patterns:
            if project_name in p.source_projects:
                relevant.append(p)
                continue
            for outcome in pm.last_n_outcomes[-10:]:
                if p.trigger.lower() in outcome.get("outcome", "").lower():
                    relevant.append(p)
                    break

        if len(relevant) < 3:
            general = [p for p in self.patterns if p not in relevant]
            relevant.extend(general[:3 - len(relevant)])

        return sorted(relevant, key=lambda p: p.confidence, reverse=True)

    def get_strategy_recommendation(self, project_name: str = "") -> dict[str, Any]:
        """Get strategy recommendations based on memory."""
        rec: dict[str, Any] = {
            "escalation_level": self.stuck.strategy_escalation_level,
            "task_size": "normal",
            "model_suggestion": "",
            "should_pause": False,
            "reason": "",
        }

        pm = self.projects.get(project_name)

        if self.stuck.strategy_escalation_level >= 3:
            rec["should_pause"] = True
            rec["reason"] = "Daemon is deeply stuck. Needs human intervention."
            return rec

        if self.stuck.strategy_escalation_level >= 2:
            rec["task_size"] = "tiny"
            rec["reason"] = "Struggling -- decompose into very small tasks."
            return rec

        if pm and pm.is_struggling:
            rec["task_size"] = "small"
            rec["reason"] = f"Project struggling ({pm.consecutive_failures} consecutive failures). Use smaller tasks."
            return rec

        return rec
