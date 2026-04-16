"""
Daemon -- the always-running core.

Two-phase architecture:
  1. BRAIN: analyze project state, decide what to do, generate task prompt
  2. HANDS: execute the task via hermes chat, check tests, keep or revert
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .shared import (
    DATA_DIR, PID_FILE, HEARTBEAT_FILE, STATUS_FILE, INBOX_DIR, LOG_FILE,
    write_heartbeat, write_status, write_pid, remove_pid, read_pid,
    is_running, is_paused, do_pause, do_resume, DaemonLogger,
)
from .brain import Brain, BrainDecision
from .context import assemble_project_context, assemble_outcome_history
from .memory import Memory
from .explorer import Explorer
from .reflector import Reflector
from .notifier import Notifier


# ── Stats ──────────────────────────────────────────────────────────────

class DaemonStats:
    def __init__(self) -> None:
        self.started_at = time.time()
        self.total_cycles = 0
        self.total_successes = 0
        self.total_failures = 0
        self.total_crashes = 0
        self.total_brain_calls = 0
        self.total_paused_time = 0.0
        self.last_project = ""
        self.last_task = ""
        self.last_success_at = 0.0
        self.last_failure_at = 0.0
        self._pause_started_at = 0.0

    def record_cycle(self, success: bool, project: str = "", task: str = "") -> None:
        self.total_cycles += 1
        if success:
            self.total_successes += 1
            self.last_success_at = time.time()
        else:
            self.total_failures += 1
            self.last_failure_at = time.time()
        if project: self.last_project = project
        if task: self.last_task = task

    def record_crash(self) -> None: self.total_crashes += 1
    def record_brain_call(self) -> None: self.total_brain_calls += 1

    def pause_started(self) -> None: self._pause_started_at = time.time()
    def pause_ended(self) -> None:
        if self._pause_started_at:
            self.total_paused_time += time.time() - self._pause_started_at
            self._pause_started_at = 0

    @property
    def uptime_h(self) -> float: return self.uptime_s / 3600.0

    @property
    def uptime_s(self) -> float: return time.time() - self.started_at
    @property
    def active_time_s(self) -> float: return self.uptime_s - self.total_paused_time

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "started_at_iso": datetime.fromtimestamp(self.started_at, tz=timezone.utc).isoformat(),
            "uptime_s": round(self.uptime_s),
            "uptime_h": round(self.uptime_s / 3600, 1),
            "active_time_s": round(self.active_time_s),
            "total_cycles": self.total_cycles,
            "total_successes": self.total_successes,
            "total_failures": self.total_failures,
            "total_crashes": self.total_crashes,
            "total_brain_calls": self.total_brain_calls,
            "success_rate": f"{self.total_successes / max(self.total_cycles, 1):.0%}",
            "last_project": self.last_project,
            "last_task": self.last_task,
        }


# ── Inbox ──────────────────────────────────────────────────────────────

class Inbox:
    """Watch a directory for incoming task/project files."""

    def __init__(self, inbox_dir: Path, logger: DaemonLogger) -> None:
        self.dir = inbox_dir
        self.processed_dir = inbox_dir / "processed"
        self.logger = logger

    def setup(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.processed_dir.mkdir(parents=True, exist_ok=True)

    def process(self) -> int:
        count = 0
        for f in sorted(self.dir.iterdir()):
            if f.name == "processed" or f.is_dir(): continue
            if f.name == "pause":
                do_pause(); self.logger.log("INBOX: pause signal")
                self._archive(f); count += 1; continue
            if f.name == "resume":
                do_resume(); self.logger.log("INBOX: resume signal")
                self._archive(f); count += 1; continue
            if f.suffix == ".json":
                self._handle_json(f); count += 1; continue
            self._archive(f); count += 1
        return count

    def _handle_json(self, f: Path) -> None:
        try: data = json.loads(f.read_text())
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            self.logger.log(f"INBOX: invalid JSON: {e}")
            self._archive(f); return
        kind = data.get("type", "unknown")
        if kind == "project": self._add_project(data)
        else: self.logger.log(f"INBOX: unknown type '{kind}'")
        self._archive(f)

    def _add_project(self, data: dict) -> None:
        try:
            sys.path.insert(0, str(Path.home() / "zion/projects/autodev"))
            from autodev.models import ProjectEntry, ProjectStatus
            from autodev.registry import Registry
            reg = Registry()

            # Check for duplicate name
            name = data.get("name", "unnamed")
            existing = [p for p in reg.list_backlog() if p.name == name]
            if existing:
                self.logger.log(f"INBOX: project '{name}' already exists (status={existing[0].status.value}), skipping add")
                return

            project = ProjectEntry(
                name=name,
                path=data.get("path", ""),
                description=data.get("description", ""),
                status=ProjectStatus.APPROVED if data.get("approve", True) else ProjectStatus.PROPOSED,
                priority=data.get("priority", 5),
                language=data.get("language", ""),
                test_command=data.get("test_command", ""),
                skills=data.get("skills", []),
            )
            reg.add_project(project)
            # Auto-activate if this is the highest priority approved project
            if project.status == ProjectStatus.APPROVED:
                backlog = reg.list_backlog()
                approved = [p for p in backlog if p.status == ProjectStatus.APPROVED]
                if approved:
                    approved.sort(key=lambda p: p.priority)
                    if approved[0].name == name:
                        reg.set_active(name)
                        self.logger.log(f"INBOX: activated project '{name}' (highest priority)")
            self.logger.log(f"INBOX: added project '{project.name}'")
        except Exception as e:
            self.logger.log(f"INBOX: failed: {e}")

    def _archive(self, f: Path) -> None:
        try:
            dest = self.processed_dir / f"{int(time.time())}_{f.name}"
            f.rename(dest)
        except Exception: pass

    def status(self) -> dict:
        pending = [f.name for f in self.dir.iterdir() if f.name != "processed" and not f.is_dir()]
        processed_count = len(list(self.processed_dir.iterdir())) if self.processed_dir.exists() else 0
        return {"pending": pending, "pending_count": len(pending), "processed_count": processed_count}


# ── The Daemon ─────────────────────────────────────────────────────────

class Daemon:
    """The immortal two-phase autonomous builder."""

    def __init__(
        self,
        cycle_delay: float = 10.0,
        crash_cooldown: float = 60.0,
        max_crashes_per_hour: int = 10,
        autodev_db_path: str | None = None,
        autodev_registry_path: str | None = None,
        brain_model: str = "",
        brain_provider: str = "",
        rfl_iterations: int = 3,
    ) -> None:
        self.cycle_delay = cycle_delay
        self.crash_cooldown = crash_cooldown
        self.max_crashes_per_hour = max_crashes_per_hour
        self.autodev_db_path = autodev_db_path
        self.autodev_registry_path = autodev_registry_path
        self.brain_model = brain_model
        self.brain_provider = brain_provider
        self.rfl_iterations = rfl_iterations

        self.logger = DaemonLogger(LOG_FILE)
        self.stats = DaemonStats()
        self._running = False
        self._inbox: Inbox | None = None
        self._brain: Brain | None = None
        self._memory: Memory | None = None
        self._explorer: Explorer | None = None
        self._reflector: Reflector | None = None
        self._notifier: Notifier | None = None
        self._orch_cls = None
        self._db_cls = None
        self._reg_cls = None
        self._last_project = ""
        self._last_task = ""

    def run(self) -> None:
        self._running = True
        write_pid()
        signal.signal(signal.SIGTERM, self._handle_signal)
        signal.signal(signal.SIGINT, self._handle_signal)

        self.logger.log("=" * 60)
        self.logger.log("AI DAEMON starting (brain+hands)")
        self.logger.log(f"  PID: {os.getpid()}")
        self.logger.log(f"  Brain: {self.brain_model or 'default hermes'}")
        self.logger.log(f"  RFL iterations: {self.rfl_iterations}")
        self.logger.log(f"  Cycle delay: {self.cycle_delay}s")

        self._inbox = Inbox(INBOX_DIR, self.logger)
        self._inbox.setup()

        self._brain = Brain(
            logger=self.logger,
            model=self.brain_model,
            provider=self.brain_provider,
            rfl_iterations=self.rfl_iterations,
        )

        self._memory = Memory(self.logger)
        self._memory.load()
        self.logger.log(f"  Memory: {len(self._memory.projects)} projects, {len(self._memory.patterns)} patterns")

        self._explorer = Explorer(
            logger=self.logger,
            model=self.brain_model or "ollama/qwen2.5-coder:14b",
        )
        self.logger.log(f"  Explorer: {'available' if self._explorer._possibilities_available else 'not installed'}")

        self._reflector = Reflector(self.logger)
        self._reflector.load()
        self.logger.log(f"  Reflector: {len(self._reflector.reflections)} past reflections")

        self._notifier = Notifier(self.logger, enabled=True)

        try:
            sys.path.insert(0, str(Path.home() / "zion/projects/autodev"))
            from autodev.orchestrator import Orchestrator
            from autodev.db import DB
            from autodev.registry import Registry
            self._orch_cls = Orchestrator
            self._db_cls = DB
            self._reg_cls = Registry
            self.logger.log("  autodev: loaded")
        except ImportError as e:
            self.logger.log(f"  autodev: FAILED: {e}")
            write_heartbeat("error", message=f"Cannot import autodev: {e}")
            remove_pid(); return

        write_heartbeat("started", message="AI Daemon starting (brain+hands)")

        if self._notifier:
            self._notifier.notify_startup(os.getpid(), self.brain_model)

        crash_times: list[float] = []

        while self._running:
            if is_paused():
                if self.stats._pause_started_at == 0: self.stats.pause_started()
                write_heartbeat("paused", message="Paused")
                time.sleep(5); continue
            elif self.stats._pause_started_at > 0:
                self.stats.pause_ended()
                self.logger.log("RESUMED")

            if self._inbox: self._inbox.process()

            write_heartbeat("cycle_start")
            try:
                success = self._run_cycle()
                self.stats.record_cycle(success, self._last_project, self._last_task)
                write_status({**self.stats.to_dict(), "inbox": self._inbox.status() if self._inbox else {}})
            except Exception as e:
                self.stats.record_crash()
                crash_times.append(time.time())
                crash_times = [t for t in crash_times if t > time.time() - 3600]
                self.logger.log(f"CRASH #{self.stats.total_crashes}: {e}")
                self.logger.log(traceback.format_exc()[:2000])
                write_heartbeat("crash", error=str(e), total_crashes=self.stats.total_crashes)
                if self._notifier:
                    self._notifier.notify_crash(self.stats.total_crashes, str(e))
                if len(crash_times) >= self.max_crashes_per_hour:
                    self.logger.log(f"CRASH LIMIT: sleeping 10min")
                    time.sleep(600); crash_times.clear(); continue
                time.sleep(self.crash_cooldown)

            if self._running and self.cycle_delay > 0:
                write_heartbeat("idle", next_cycle_in=self.cycle_delay)
                time.sleep(self.cycle_delay)

        write_heartbeat("stopped", message="Graceful shutdown")
        if self._notifier:
            self._notifier.notify_shutdown(
                self.stats.total_cycles, self.stats.total_successes, self.stats.uptime_h
            )
        self.logger.log("AI DAEMON stopped")
        remove_pid()

    def _run_cycle(self) -> bool:
        """One brain+hands cycle."""
        self._last_project = ""
        self._last_task = ""
        self.logger.log(f"--- Cycle #{self.stats.total_cycles + 1} ---")

        # ── Check stuck state ────────────────────────────────────────
        if self._memory:
            rec = self._memory.get_strategy_recommendation()
            if rec.get("should_pause"):
                reason = rec.get("reason", "deeply stuck")
                self.logger.log(f"STUCK: {reason}")
                write_heartbeat("needs_human", reason=reason)
                if self._notifier:
                    self._notifier.notify_needs_human(self._last_project or "unknown", reason)
                do_pause()
                return False

        # Pick project
        reg = self._reg_cls(self.autodev_registry_path)
        project = reg.next_due()
        if not project:
            self.logger.log("No project")
            write_heartbeat("idle", message="No projects")
            return False

        self._last_project = project.name
        project_path = Path(project.path) if project.path else Path.home() / "zion/projects" / project.name
        self.logger.log(f"Project: {project.name} ({project.progress_pct:.0f}%)")

        # Auto-detect language
        if not project.language and project_path.exists():
            from autodev.planner import detect_language, detect_test_command
            project.language = detect_language(project_path)
        if not project.test_command and project_path.exists():
            from autodev.planner import detect_test_command
            project.test_command = detect_test_command(project_path, project.language)

        # If no tasks, ask brain to plan
        if not project.tasks:
            self.logger.log("No tasks -- exploring + planning")
            write_heartbeat("exploring", project=project.name)

            # ── DIVERGE: Run possibility exploration first ──
            exploration_ctx = ""
            if self._explorer and self._explorer._possibilities_available:
                result = self._explorer.explore_project(
                    project_path=project_path,
                    project_name=project.name,
                    max_depth=2,
                    max_nodes=30,
                )
                if result:
                    exploration_ctx = self._explorer.build_exploration_context(project.name)
                    # Also inject contrarian/wildcard into memory
                    if result.contrarian_ideas:
                        for idea in result.contrarian_ideas[:3]:
                            self._memory.add_note(
                                project.name,
                                f"Contrarian idea from exploration: {idea['title']} -- {idea['description'][:80]}"
                            )
                    if result.wildcard_ideas:
                        for idea in result.wildcard_ideas[:3]:
                            self._memory.add_note(
                                project.name,
                                f"Wildcard idea from exploration: {idea['title']} -- {idea['description'][:80]}"
                            )

            # ── CONVERGE: Brain plans based on exploration + context ──
            write_heartbeat("brain_planning", project=project.name)
            ctx = assemble_project_context(
                project_path=project_path, project_name=project.name,
                language=project.language,
            )
            if exploration_ctx:
                ctx = f"{exploration_ctx}\n\n{ctx}"
            if self._memory:
                memory_ctx = self._memory.build_brain_context(project.name, str(project_path))
                ctx = f"{memory_ctx}\n\n{ctx}"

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

                # Notify planning
                if self._notifier:
                    self._notifier.notify_planning(project.name, len(tasks))

                # Record planning success to memory
                if self._memory:
                    self._memory.record_outcome(project.name, True, task_title="planning")
                    self._memory.save()

                return True
            self.logger.log("Brain produced no tasks")
            return False

        # Get next task
        task = project.next_task
        if not task:
            if project.is_complete:
                self.logger.log(f"Project {project.name} complete")
                if self._notifier:
                    self._notifier.notify_project_complete(project.name, len(project.tasks))
                reg.mark_complete(project.name); return True
            return self._brain_recovery(project, reg)

        self._last_task = task.title
        self.logger.log(f"Task: {task.title} (attempt {task.attempt_count + 1})")

        # Check if exhausted
        if task.attempt_count >= task.max_attempts:
            from autodev.models import TaskStatus
            task.status = TaskStatus.SKIPPED
            task.outcome = f"Skipped after {task.attempt_count} attempts"
            reg.update_project(project)
            self.logger.log(f"Task exhausted, skipping")
            return False

        # ── PHASE 1: BRAIN ──
        write_heartbeat("brain_thinking", project=project.name, task=task.title)
        self.logger.log("PHASE 1: Brain...")

        db = self._db_cls(self.autodev_db_path)
        ctx = assemble_project_context(
            project_path=project_path, project_name=project.name,
            tasks=[t.to_dict() for t in project.tasks],
            progress_pct=project.progress_pct, language=project.language,
        )

        # Inject memory into context
        if self._memory:
            memory_ctx = self._memory.build_brain_context(project.name, str(project_path))
            ctx = f"{memory_ctx}\n\n{ctx}"

        # Inject exploration results if available
        if self._explorer:
            expl_ctx = self._explorer.build_exploration_context(project.name)
            if expl_ctx:
                ctx = f"{expl_ctx}\n\n{ctx}"

        # Inject reflection context if available
        if self._reflector:
            refl_ctx = self._reflector.build_reflection_context(project.name)
            if refl_ctx:
                ctx = f"{refl_ctx}\n\n{ctx}"

        previous = db.get_outcomes(project.name, task.id)
        outcome_history = assemble_outcome_history(previous)

        decision = self._brain.think(ctx, outcome_history)
        self.stats.record_brain_call()

        if not decision.is_actionable:
            self.logger.log(f"Brain: {decision.action} -- {decision.reasoning[:80]}")
            if decision.action == "needs_human":
                write_heartbeat("needs_human", project=project.name, reason=decision.reasoning)
                do_pause()
                if self._notifier:
                    self._notifier.notify_needs_human(project.name, decision.reasoning)
            else:
                # Brain couldn't decide -- try using task directly as prompt
                # before giving up
                if task.attempt_count == 0:
                    self.logger.log("BRAIN: falling back to direct task execution")
                    decision = BrainDecision(
                        action="execute_task",
                        task_title=task.title,
                        task_description=task.description,
                        task_prompt=f"Complete this task for the project at {project_path}:\n\n"
                                   f"Title: {task.title}\n\n"
                                   f"Description: {task.description}\n\n"
                                   f"Run tests after changes. Language: {project.language or 'auto-detect'}.",
                        reasoning="Fallback: brain could not generate executor prompt",
                        confidence=0.5,
                    )
                    # Fall through to PHASE 2 below
                else:
                    # Count brain-skip as an attempt to prevent infinite loops
                    task.attempt_count += 1
                    if task.attempt_count >= task.max_attempts:
                        from autodev.models import TaskStatus
                        task.status = TaskStatus.SKIPPED
                        task.outcome = f"Skipped: brain returned '{decision.action}' {task.max_attempts} times"
                        self.logger.log(f"Task skipped after {task.attempt_count} brain skips")
                        reg.update_project(project)
                    return False

        self.logger.log(f"Brain: {decision.task_title} (confidence={decision.confidence:.1f})")

        # ── PHASE 2: HANDS ──
        write_heartbeat("hands_executing", project=project.name, task=task.title)
        self.logger.log("PHASE 2: Hands...")

        exec_prompt = decision.task_prompt or f"Complete: {task.title}\n{task.description}"
        model = decision.model_suggestion or ""
        timeout = 600 if project.language == "rust" else 300
        skills = list(set((project.skills or []) + (decision.skills or [])))

        import asyncio
        from autodev.executor import execute_safe

        result = asyncio.run(execute_safe(
            project_path=project_path,
            prompt=exec_prompt,
            test_command=project.test_command,
            model=model,
            skills=skills or None,
            timeout_s=timeout,
            language=project.language,
        ))

        # Handle result
        from autodev.models import TaskStatus, OutcomeStatus
        if result.success:
            task.status = TaskStatus.DONE
            task.outcome = result.outcome.summary
            self.logger.log(f"DONE: {result.outcome.summary}")
            if self._notifier:
                self._notifier.notify_success(
                    project.name, task.title, result.outcome.summary, self.stats.total_cycles + 1
                )
        else:
            task.attempt_count += 1
            task.outcome = result.outcome.summary
            if task.attempt_count >= task.max_attempts:
                task.status = TaskStatus.FAILED
                self.logger.log(f"FAILED (final): {result.outcome.summary}")
            else:
                self.logger.log(f"FAILED (retry): {result.outcome.summary}")
            if self._notifier:
                self._notifier.notify_failure(
                    project.name, task.title, result.outcome.summary,
                    task.attempt_count, task.max_attempts,
                )

        reg.update_project(project)

        # Record to memory
        if self._memory:
            self._memory.record_outcome(
                project_name=project.name,
                success=result.success,
                task_title=task.title,
                outcome_summary=result.outcome.summary,
                model_used=model,
            )
            self._memory.save()

            # Periodic re-exploration on success
            if result.success:
                self._check_reexploration(project.name, project_path)

            # Periodic self-reflection
            if self._reflector and self._reflector.should_reflect(project.name, self.stats.total_cycles):
                try:
                    pm = self._memory.projects.get(project.name)
                    reflection = self._reflector.reflect(
                        project_name=project.name,
                        outcomes=pm.last_n_outcomes if pm else [],
                        memory_context=self._memory.build_brain_context(project.name, str(project_path)),
                        project_state=ctx[:1000],
                        cycle_number=self.stats.total_cycles,
                    )
                    if reflection and reflection.should_pause:
                        self.logger.log(f"REFLECTOR: recommends pause -- {reflection.recommendation_detail}")
                        write_heartbeat("needs_human", reason=reflection.recommendation_detail)
                        do_pause()
                except Exception as e:
                    self.logger.log(f"REFLECTOR: error: {e}")

        db.log_outcome(
            project=project.name, task_id=task.id,
            status=OutcomeStatus(result.outcome.status.value),
            exit_code=result.outcome.exit_code,
            files_changed=[fc.path for fc in result.outcome.file_changes],
            tests_before=(result.outcome.tests_before.passing, result.outcome.tests_before.total),
            tests_after=(result.outcome.tests_after.passing, result.outcome.tests_after.total),
            errors=result.outcome.errors,
            strategy=result.outcome.strategy,
            attempt_number=task.attempt_count,
            duration_s=result.outcome.duration_s,
        )

        return result.success

    def _check_reexploration(self, project_name: str, project_path: Path) -> None:
        """Periodic re-exploration after successful cycles.

        Called after every successful execution to check if we should
        re-explore the project's possibility space. Runs at most once
        per 10 successful cycles per project.
        """
        if not self._explorer or not self._explorer._possibilities_available:
            return
        if not self._memory or project_name not in self._memory.projects:
            return

        pm = self._memory.projects[project_name]
        # Re-explore every 10 successful cycles
        if pm.total_successes > 0 and pm.total_successes % 10 == 0:
            self.logger.log(f"RE-EXPLORATION: {project_name} ({pm.total_successes} successes)")
            try:
                self._explorer.explore_milestone(
                    project_path=project_path,
                    project_name=project_name,
                    completed_task=self._last_task,
                )
            except Exception as e:
                self.logger.log(f"RE-EXPLORATION failed: {e}")

    def _brain_recovery(self, project, reg) -> bool:
        self.logger.log(f"Brain recovery for {project.name}")
        write_heartbeat("brain_recovery", project=project.name)

        project_path = Path(project.path) if project.path else Path.home() / "zion/projects" / project.name

        # ── If stuck, run possibility exploration for contrarian ideas ──
        if self._memory and self._explorer and self._explorer._possibilities_available:
            pm = self._memory.projects.get(project.name)
            if pm and pm.is_struggling:
                self.logger.log("STUCK: running possibility exploration for recovery")
                write_heartbeat("exploring_stuck", project=project.name)

                # Get failed approaches from memory
                failed = [
                    o.get("task_title", "")
                    for o in pm.last_n_outcomes[-5:]
                    if not o.get("success", True)
                ]

                result = self._explorer.explore_stuck(
                    project_path=project_path,
                    project_name=project.name,
                    stuck_reason=f"{pm.consecutive_failures} consecutive failures. Last outcome: {pm.last_n_outcomes[-1].get('outcome', 'unknown') if pm.last_n_outcomes else 'unknown'}",
                    failed_approaches=failed,
                )

                if result and (result.contrarian_ideas or result.wildcard_ideas):
                    # Feed contrarian ideas to brain as new options
                    self.logger.log(
                        f"EXPLORER: found {len(result.contrarian_ideas)} contrarian, "
                        f"{len(result.wildcard_ideas)} wildcard ideas"
                    )

        # ── Brain decides what to do ──
        ctx = assemble_project_context(
            project_path=project_path, project_name=project.name,
            tasks=[t.to_dict() for t in project.tasks],
            progress_pct=project.progress_pct, language=project.language,
        )

        # Inject exploration + memory context
        if self._explorer:
            expl_ctx = self._explorer.build_exploration_context(project.name)
            if expl_ctx:
                ctx = f"{expl_ctx}\n\n{ctx}"
        if self._memory:
            memory_ctx = self._memory.build_brain_context(project.name, str(project_path))
            ctx = f"{memory_ctx}\n\n{ctx}"

        decision = self._brain.think(ctx, "Project stuck: failed tasks, no pending.")
        self.stats.record_brain_call()

        if decision.action == "execute_task" and decision.task_prompt:
            from autodev.models import Task, TaskStatus
            new_task = Task(title=decision.task_title, description=decision.task_description,
                           status=TaskStatus.PENDING)
            project.tasks.append(new_task)
            reg.update_project(project)
            self._last_task = decision.task_title
            return True

        if decision.action == "needs_human":
            write_heartbeat("needs_human", project=project.name, reason=decision.reasoning)
            if self._notifier:
                self._notifier.notify_needs_human(project.name, decision.reasoning)
            do_pause()
        return False

    def stop(self) -> bool:
        pid = read_pid()
        if pid is None:
            print("Daemon is not running"); return False
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"Sent SIGTERM to PID {pid}")
            for _ in range(30):
                time.sleep(0.5)
                if not is_running(): print("Daemon stopped"); return True
            os.kill(pid, signal.SIGKILL); remove_pid(); return True
        except ProcessLookupError:
            print("Already stopped"); remove_pid(); return True

    def _handle_signal(self, signum: int, frame: Any) -> None:
        self.logger.log(f"Signal {signum} -- shutting down")
        self._running = False
