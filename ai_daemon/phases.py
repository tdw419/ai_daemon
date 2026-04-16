"""
phases.py -- Pure function phase dispatch for ai_daemon v2.

No classes, no I/O, no storage, no side effects.
Only import: enum.

Transition rules:
  ONBOARD -> PLAN: learnings exist (10+ lines) OR phase_cycles >= 2 OR prior memory
  PLAN -> EXECUTE: project has pending tasks
  PLAN -> COMPLETE: phase_cycles >= 3 and no tasks (nothing to do)
  EXECUTE -> REVIEW: progress >= 80% OR consecutive_failures >= 3 OR phase_cycles >= 20
  REVIEW -> EXECUTE: reflection says continue/adjust/reorder
  REVIEW -> PLAN: reflection says replan
  REVIEW -> COMPLETE: progress >= 95% AND consecutive_failures == 0
  COMPLETE -> COMPLETE: terminal, stays
"""

from __future__ import annotations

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

    All inputs are pure values -- no I/O performed here.
    The caller is responsible for reading files, querying DB, etc.
    """
    if phase == Phase.ONBOARD:
        if has_learnings or phase_cycles >= 2:
            return Phase.PLAN
        return None

    if phase == Phase.PLAN:
        if has_tasks:
            return Phase.EXECUTE
        if phase_cycles >= 3:
            return Phase.COMPLETE
        return None

    if phase == Phase.EXECUTE:
        if progress_pct >= 80 or consecutive_failures >= 3 or phase_cycles >= 20:
            return Phase.REVIEW
        return None

    if phase == Phase.REVIEW:
        # COMPLETE overrides everything if conditions met
        if progress_pct >= 95 and consecutive_failures == 0:
            return Phase.COMPLETE
        
        if reflection_recommendation in ("continue", "adjust", "reorder"):
            return Phase.EXECUTE
        if reflection_recommendation == "replan":
            return Phase.PLAN
        
        if reflection_recommendation in ("pause", "ask_human", "stop"):
            if reflection_recommendation == "stop":
                return Phase.COMPLETE
            # For ask_human/pause, stay in REVIEW unless safety valve hits
        
        # Safety valve: if we've been in REVIEW for too long without a clear rec, 
        # default to EXECUTE to avoid infinite loop
        if phase_cycles >= 5:
            return Phase.EXECUTE
            
        return None

    if phase == Phase.COMPLETE:
        return Phase.COMPLETE

    return None


# ── Inline unit tests ──────────────────────────────────────────────────

if __name__ == "__main__":
    passed = 0
    failed = 0

    def check(test_name: str, got, expected) -> None:
        global passed, failed
        if got == expected:
            passed += 1
            print(f"  PASS: {test_name}")
        else:
            failed += 1
            print(f"  FAIL: {test_name} -- expected {expected}, got {got}")

    print("=== phases.py unit tests ===\n")

    # 1. ONBOARD with 0 cycles stays
    check("ONBOARD 0 cycles stays",
          next_phase(Phase.ONBOARD, False, False, 0.0, 0), None)

    # 2. ONBOARD with 2 cycles -> PLAN
    check("ONBOARD 2 cycles -> PLAN",
          next_phase(Phase.ONBOARD, False, False, 0.0, 2), Phase.PLAN)

    # 3. ONBOARD with learnings -> PLAN
    check("ONBOARD learnings -> PLAN",
          next_phase(Phase.ONBOARD, False, True, 0.0, 0), Phase.PLAN)

    # 4. ONBOARD with 1 cycle + learnings -> PLAN
    check("ONBOARD 1 cycle + learnings -> PLAN",
          next_phase(Phase.ONBOARD, False, True, 0.0, 1), Phase.PLAN)

    # 5. PLAN with tasks -> EXECUTE
    check("PLAN with tasks -> EXECUTE",
          next_phase(Phase.PLAN, True, False, 0.0, 0), Phase.EXECUTE)

    # 6. PLAN without tasks, 3 cycles -> COMPLETE
    check("PLAN no tasks 3 cycles -> COMPLETE",
          next_phase(Phase.PLAN, False, False, 0.0, 3), Phase.COMPLETE)

    # 7. PLAN without tasks, 0 cycles stays
    check("PLAN no tasks 0 cycles stays",
          next_phase(Phase.PLAN, False, False, 0.0, 0), None)

    # 8. EXECUTE 80% progress -> REVIEW
    check("EXECUTE 80% -> REVIEW",
          next_phase(Phase.EXECUTE, False, False, 80.0, 1), Phase.REVIEW)

    # 9. EXECUTE 3 consecutive failures -> REVIEW
    check("EXECUTE 3 failures -> REVIEW",
          next_phase(Phase.EXECUTE, False, False, 0.0, 1, consecutive_failures=3),
          Phase.REVIEW)

    # 10. EXECUTE 20 cycles -> REVIEW
    check("EXECUTE 20 cycles -> REVIEW",
          next_phase(Phase.EXECUTE, False, False, 0.0, 20), Phase.REVIEW)

    # 11. EXECUTE low progress stays
    check("EXECUTE low progress stays",
          next_phase(Phase.EXECUTE, False, False, 50.0, 5), None)

    # 12. REVIEW "continue" -> EXECUTE
    check("REVIEW continue -> EXECUTE",
          next_phase(Phase.REVIEW, False, False, 0.0, 1,
                     reflection_recommendation="continue"),
          Phase.EXECUTE)

    # 13. REVIEW "adjust" -> EXECUTE
    check("REVIEW adjust -> EXECUTE",
          next_phase(Phase.REVIEW, False, False, 0.0, 1,
                     reflection_recommendation="adjust"),
          Phase.EXECUTE)

    # 14. REVIEW "reorder" -> EXECUTE
    check("REVIEW reorder -> EXECUTE",
          next_phase(Phase.REVIEW, False, False, 0.0, 1,
                     reflection_recommendation="reorder"),
          Phase.EXECUTE)

    # 15. REVIEW "replan" -> PLAN
    check("REVIEW replan -> PLAN",
          next_phase(Phase.REVIEW, False, False, 0.0, 1,
                     reflection_recommendation="replan"),
          Phase.PLAN)

    # 16. REVIEW 95%+ 0 failures -> COMPLETE
    check("REVIEW 95% no failures -> COMPLETE",
          next_phase(Phase.REVIEW, False, False, 96.0, 1, consecutive_failures=0),
          Phase.COMPLETE)

    # 17. REVIEW "continue" but 95%+ 0 failures -> COMPLETE (overrides)
    check("REVIEW continue but 95% -> COMPLETE",
          next_phase(Phase.REVIEW, False, False, 96.0, 1,
                     consecutive_failures=0, reflection_recommendation="continue"),
          Phase.COMPLETE)

    # 18. REVIEW unknown recommendation stays
    check("REVIEW unknown rec stays",
          next_phase(Phase.REVIEW, False, False, 50.0, 1,
                     reflection_recommendation="ask_human"),
          None)

    # 19. REVIEW safety valve after 5 cycles
    check("REVIEW safety valve 5 cycles -> EXECUTE",
          next_phase(Phase.REVIEW, False, False, 50.0, 5,
                     reflection_recommendation="ask_human"),
          Phase.EXECUTE)

    # 20. COMPLETE stays COMPLETE
    check("COMPLETE stays",
          next_phase(Phase.COMPLETE, False, False, 0.0, 0), Phase.COMPLETE)

    # 21. EXECUTE 79% stays
    check("EXECUTE 79% stays",
          next_phase(Phase.EXECUTE, False, False, 79.0, 1), None)

    # 22. REVIEW "stop" -> COMPLETE
    check("REVIEW stop -> COMPLETE",
          next_phase(Phase.REVIEW, False, False, 50.0, 1,
                     reflection_recommendation="stop"),
          Phase.COMPLETE)

    print(f"\n{passed} passed, {failed} failed out of {passed + failed} tests")
    if failed:
        exit(1)
