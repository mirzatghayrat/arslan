"""Transactional Task/Run state, not a replay engine.

Every live mutation is fenced by its attempt ID and a row version. A checkpoint
contains references and counters, never tool arguments, prompts or credentials.
Unknown external effects are reconciled before another attempt may start.
"""
from __future__ import annotations

import hashlib
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import Field, model_serializer
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError

from arslan.companion.content_policy import contains_credential_data, contains_secret_data
from arslan.companion.action_policy import ACCOUNT_ACTION_EFFECTS
from arslan.companion.contracts import (
    CheckResult, Contract, Identifier, ResourceRef, TaskSpec, TaskState,
)
from arslan.execution_budget import Budget
from server.db import session as db_session
from server.services.goal_mode import GoalProgress, GoalSpec
from server.db.models import (
    CompanionTask, Project, Run, TaskAction, TaskAttempt, TaskCheckpoint, TaskEvent, TaskRevision,
)


class TaskError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class Progress(Contract):
    completed_steps: tuple[Identifier, ...] = Field(default=(), max_length=1000)
    evidence: tuple[ResourceRef, ...] = Field(default=(), max_length=1000)
    artifacts: tuple[ResourceRef, ...] = Field(default=(), max_length=1000)
    pending_actions: tuple[Identifier, ...] = Field(default=(), max_length=1000)
    continuation_ref: ResourceRef | None = None
    loop_fingerprints: tuple[Identifier, ...] = Field(default=(), max_length=256)
    validation_repairs: tuple[Identifier, ...] = Field(default=(), max_length=2)
    # L7 goal mode: the rounds' record, written with each verdict (turn_answer.finish, L7-2).
    goal: GoalProgress | None = None

    @model_serializer(mode="wrap")
    def _no_goal_no_key(self, handler):
        # With no goal a checkpoint, and the resumed turn's recovery text, stay byte for byte as before L7.
        data = handler(self)
        if self.goal is None:
            data.pop("goal", None)
        return data


def encoded_action(tool_key: str, arguments: dict) -> str:
    if not isinstance(arguments, dict):
        raise TaskError("task_action_arguments_not_journalable")
    try:
        encoded = json.dumps({"tool": tool_key, "arguments": arguments}, sort_keys=True,
                             ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise TaskError("task_action_arguments_not_journalable") from exc
    # D6: secrets are screened on the raw values, never on `encoded`, where a newline is a literal `\\n`; the size is the
    # encoded length. beta.4: the tool loop's own screen (contains_secret_data), so a call it runs is journaled.
    if len(encoded) > 262144 or contains_secret_data(arguments):
        raise TaskError("task_action_arguments_not_journalable")
    return encoded


def action_digest(tool_key: str, arguments: dict, effect: str, action_id: str) -> str:
    digest = hashlib.sha256(encoded_action(tool_key, arguments).encode()).hexdigest()
    return hashlib.sha256((digest + action_id).encode()).hexdigest() if effect == "read" else digest


def _recorded_check(row, tool_key: str, arguments: dict) -> bool:
    """L7-5: these arguments are exactly the host's run of a `check:` line recorded at Start on this goal row."""
    import shlex
    privacy = row.privacy or {}
    if tool_key != "run_command" or privacy.get("driver") != {"kind": "background", "goal": True}:
        return False
    try:
        checks = GoalSpec.model_validate(privacy["goal_spec"]).checks
    except (KeyError, ValueError):
        return False
    return any(check.kind == "check" and arguments == {"command": shlex.join(check.argv)} for check in checks)


def identity() -> str:
    return str(uuid4())


@asynccontextmanager
async def repository():
    async with db_session.AsyncSessionLocal() as db:
        try:
            yield TaskRepository(db)
            await db.commit()
        except (OperationalError, IntegrityError) as exc:
            await db.rollback()
            if isinstance(exc, IntegrityError) or any(word in str(exc.orig).lower() for word in ("locked", "busy")):
                raise TaskError("task_version_conflict") from exc
            raise
        except BaseException:
            await db.rollback()
            raise


class TaskRepository:
    def __init__(self, db):
        self.db = db

    async def get(self, task_id: str, *, owner_id="local") -> CompanionTask:
        row = await self.db.get(CompanionTask, task_id)
        if row is None or row.owner_id != owner_id:
            raise TaskError("task_not_found")
        return row

    async def spec(self, row: CompanionTask) -> TaskSpec:
        revision = await self.db.get(TaskRevision, (row.id, row.spec_revision))
        if revision is None:
            raise TaskError("task_revision_missing")
        return TaskSpec.model_validate(revision.spec)

    async def present(self, row: CompanionTask) -> dict:
        spec = await self.spec(row)
        state = TaskState(
            task_id=row.id, spec_revision=row.spec_revision, run_id=row.attempt_id,
            sequence=row.sequence, phase=row.phase, checkpoint_ref=row.checkpoint_id,
            results=tuple(CheckResult.model_validate(item) for item in row.results),
            updated_at=row.updated_at.replace(tzinfo=timezone.utc),
        ).validated_for(spec)
        return {"version": row.version, "conversation_id": row.conversation_id,
                "spec": spec.model_dump(mode="json"), "state": state.model_dump(mode="json"),
                "budget": row.budget, "pause_reason": row.pause_reason,
                "cancel_requested": row.cancel_requested,
                "driver": ((row.privacy or {}).get("driver") or {"kind": "host"}).get("kind", "host")}

    async def create(self, spec: TaskSpec, conversation_id: str, *, owner_id="local",
                     budget_snapshot: dict | None = None, privacy: dict | None = None) -> dict:
        if spec.scope.owner_id != owner_id:
            raise TaskError("task_scope_denied")
        if spec.memory_mode == "temporary":
            raise TaskError("temporary_task_not_persisted")
        if not conversation_id.strip() or len(conversation_id) > 100:
            raise TaskError("invalid_conversation_id")
        if contains_credential_data(spec.model_dump(mode="json")):          # raw values (D6)
            raise TaskError("credentials_not_task_data")
        if spec.scope.project_id:
            project = await self.db.get(Project, spec.scope.project_id)
            if project is None or project.owner_id != owner_id or project.status != "active":
                raise TaskError("project_not_available")
        if await self.db.get(CompanionTask, spec.id):
            raise TaskError("task_already_exists")
        budget = (Budget.from_snapshot(budget_snapshot, limits=spec.budget.to_native())
                  if budget_snapshot is not None else Budget(spec.budget.to_native()))
        row = CompanionTask(
            id=spec.id, owner_id=owner_id, conversation_id=conversation_id,
            project_id=spec.scope.project_id, spec_revision=spec.revision,
            project_version=project.version if spec.scope.project_id else None,
            attempt_id=identity(), budget=budget.snapshot(),
            privacy=privacy or {"no_learning": True, "cloud_memory_allowed": False, "allow_sensitive": False},
            results=[], phase="queued", sequence=0, version=1,
        )
        self.db.add(row)
        await self.db.flush()
        self.db.add(TaskRevision(task_id=spec.id, revision=spec.revision, spec=spec.model_dump(mode="json")))
        await self.db.flush()
        return await self.present(row)

    async def _advance(self, row: CompanionTask, kind: str, *, changes=None, payload=None):
        old_version, sequence = row.version, row.sequence + 1
        values = {**(changes or {}), "version": old_version + 1, "sequence": sequence,
                  "updated_at": datetime.utcnow()}
        result = await self.db.execute(update(CompanionTask).where(
            CompanionTask.id == row.id, CompanionTask.version == old_version,
        ).values(**values).execution_options(synchronize_session=False))
        if result.rowcount != 1:
            raise TaskError("task_version_conflict")
        await self.db.refresh(row)
        self.db.add(TaskEvent(task_id=row.id, sequence=sequence, attempt_id=row.attempt_id,
                              kind=kind, payload={"phase": row.phase, "spec_revision": row.spec_revision,
                                                 **(payload or {})}))
        await self.db.flush()
        return row

    async def _active(self, task_id: str, attempt_id: str, *, owner_id="local", check_scope=True):
        row = await self.get(task_id, owner_id=owner_id)
        if row.cancel_requested or row.phase == "cancelled":
            raise TaskError("task_cancelled")
        if row.attempt_id != attempt_id or row.phase not in {"running", "verifying"}:
            raise TaskError("task_attempt_stale")
        if check_scope and row.project_id:
            project = await self.db.get(Project, row.project_id)
            if (project is None or project.owner_id != owner_id or project.status != "active"
                    or project.version != row.project_version):
                raise TaskError("task_project_changed")
        return row

    async def start(self, task_id: str, expected_version: int, *, explicit_resume=False, owner_id="local") -> dict:
        row = await self.get(task_id, owner_id=owner_id)
        if row.version != expected_version:
            raise TaskError("task_version_conflict")
        if row.phase in {"running", "verifying", "succeeded"}:
            raise TaskError("task_cannot_start")
        if (row.phase != "queued" or row.cancel_requested) and not explicit_resume:
            raise TaskError("task_explicit_resume_required")
        if row.project_id:
            project = await self.db.get(Project, row.project_id)
            if project is None or project.owner_id != owner_id or project.status != "active":
                raise TaskError("project_not_available")
            if project.version != row.project_version:
                raise TaskError("task_project_changed")
        uncertain = await self.db.scalar(select(TaskAction.id).where(
            TaskAction.task_id == row.id, TaskAction.effect != "read",
            TaskAction.status.in_(("prepared", "in_flight", "uncertain"))).limit(1))
        if uncertain:
            raise TaskError("task_reconciliation_required")
        spec = await self.spec(row)
        budget = Budget.from_snapshot(row.budget, limits=spec.budget.to_native())
        budget.check()
        if (budget.model_requests >= budget.limits.model_requests or budget.tokens >= budget.limits.tokens
                or budget.tool_calls >= budget.limits.tool_calls):
            raise TaskError("task_budget_exhausted")
        number = (await self.db.scalar(select(func.max(TaskAttempt.number)).where(
            TaskAttempt.task_id == row.id)) or 0) + 1
        attempt_id = identity()
        await self._advance(row, "attempt_started", changes={
            "attempt_id": attempt_id, "phase": "running", "cancel_requested": False,
            "pause_reason": None, "budget": budget.snapshot(),
        }, payload={"attempt_number": number})
        self.db.add(TaskAttempt(id=attempt_id, task_id=row.id, number=number, spec_revision=row.spec_revision))
        await self.db.flush()
        return await self.present(row)

    async def revise(self, task_id: str, expected_version: int, spec: TaskSpec, *, owner_id="local") -> dict:
        """Explicit user revision; never called by an executor or background job."""
        row = await self.get(task_id, owner_id=owner_id)
        if row.version != expected_version:
            raise TaskError("task_version_conflict")
        if row.phase in {"running", "verifying"}:
            raise TaskError("task_still_running")
        if spec.id != row.id or spec.revision != row.spec_revision + 1 or spec.scope.owner_id != owner_id:
            raise TaskError("task_revision_mismatch")
        if spec.memory_mode == "temporary" or contains_credential_data(spec.model_dump(mode="json")):
            raise TaskError("task_revision_not_persistable")
        project = await self.db.get(Project, spec.scope.project_id) if spec.scope.project_id else None
        if spec.scope.project_id and (project is None or project.owner_id != owner_id or project.status != "active"):
            raise TaskError("project_not_available")
        budget = Budget.from_snapshot(row.budget)
        budget.limits = spec.budget.to_native()  # Explicit user-supplied ceiling; usage and identity stay intact.
        if budget.stop_reason:
            used = budget.snapshot()["used"][budget.stop_reason]
            if used < getattr(budget.limits, budget.stop_reason):
                budget.stop_reason = None
        self.db.add(TaskRevision(task_id=row.id, revision=spec.revision, spec=spec.model_dump(mode="json")))
        await self._advance(row, "goal_revised", changes={
            "spec_revision": spec.revision, "project_id": spec.scope.project_id,
            "project_version": project.version if project else None, "results": [],
            "budget": budget.snapshot(), "phase": "waiting_user", "pause_reason": "goal_changed",
        })
        return await self.present(row)

    async def park_goal(self, task_id: str, goal_spec: dict, *, owner_id="local") -> dict:
        """L7-3: a goal row waits for Start ("not started"): just created, or its checks revised before Start. Its
        spec rides beside its driver; nothing runs until `start`."""
        row = await self.get(task_id, owner_id=owner_id)
        if (row.privacy or {}).get("driver") != {"kind": "background", "goal": True} or not (
                row.phase == "queued" or (row.phase == "waiting_user"
                                          and row.pause_reason in {"goal_not_started", "goal_changed"})):
            raise TaskError("task_cannot_start")
        await self._advance(row, "goal_not_started", changes={
            "phase": "waiting_user", "pause_reason": "goal_not_started",
            "privacy": {**row.privacy, "goal_spec": goal_spec}})
        return await self.present(row)

    async def resume_goal(self, task_id: str, expected_version: int, *, owner_id="local") -> int:
        """L7-4: the goal's own Resume, before its `start`. Only a goal row its rounds or a restart left waiting (or a
        failed one), never one that isn't started (Q0: that waits for Start). It gets a fresh budget of its own tier,
        never a raised one (Q3, Q4). Returns the row's new version."""
        from arslan.execution_budget import run_budget
        row = await self.get(task_id, owner_id=owner_id)
        if row.version != expected_version:
            raise TaskError("task_version_conflict")
        if (row.privacy or {}).get("driver") != {"kind": "background", "goal": True} or "goal_spec" not in row.privacy \
                or row.phase not in {"waiting_user", "failed"} or row.pause_reason in {"goal_not_started", "goal_changed"}:
            raise TaskError("task_cannot_start")
        goal = GoalSpec.model_validate(row.privacy["goal_spec"])
        await self._advance(row, "goal_resumed", changes={
            "budget": run_budget(goal.tier).snapshot()})
        return row.version

    async def pause_goal(self, task_id: str, *, owner_id="local") -> None:
        """L7-6: `/goal pause`: the goal's job was stopped (its row cancelled); the row waits as paused instead, which
        the goal's Resume re-queues. Only a goal row, and only one that stop left cancelled."""
        row = await self.get(task_id, owner_id=owner_id)
        if (row.privacy or {}).get("driver") != {"kind": "background", "goal": True} or row.phase != "cancelled":
            raise TaskError("task_cannot_pause")
        await self._advance(row, "goal_paused", changes={
            "phase": "waiting_user", "pause_reason": "goal_paused", "cancel_requested": False})

    async def leave_goal(self, row: CompanionTask, new_task_id: str) -> None:
        """L7-5h: a new goal took over from this one, which wasn't running. Only a mark and an event: its phase, stop
        reason, spec and checkpoints stay as they were, so it can still be resumed, started or accepted by its id.
        `row` is the row as the command read it: one that changed since (a Start, a stop) raises
        task_version_conflict, and the new goal is not written either."""
        current = await self.get(row.id, owner_id=row.owner_id)       # the caller read a goal row waiting, not running
        if current.version != row.version:
            raise TaskError("task_version_conflict")
        await self._advance(current, "goal_left", changes={"privacy": {**current.privacy, "goal_left_for": new_task_id}},
                            payload={"left_for": new_task_id})

    async def mark_goal_posted(self, task_id: str, *, owner_id="local") -> None:
        """L7-4: the goal's result for this attempt is posted; the boot pass posts a succeeded one that isn't."""
        row = await self.get(task_id, owner_id=owner_id)
        if (row.privacy or {}).get("driver") == {"kind": "background", "goal": True}:
            await self._advance(row, "goal_posted", changes={
                "privacy": {**row.privacy, "goal_posted": row.attempt_id}})

    async def link_run(self, task_id: str, attempt_id: str, run_id: int):
        row = await self._active(task_id, attempt_id)
        run = await self.db.get(Run, run_id)
        if run is None or run.conversation_id != row.conversation_id:
            raise TaskError("task_run_scope_denied")
        attempt = await self.db.get(TaskAttempt, attempt_id)
        if run_id not in attempt.run_ids:
            attempt.run_ids = [*attempt.run_ids, run_id]
            await self._advance(row, "run_linked", payload={"run_id": run_id})

    async def checkpoint(self, task_id: str, attempt_id: str, budget: dict, progress: Progress,
                         *, reason="checkpoint", retain_stopped=False) -> dict:
        if retain_stopped:
            row = await self.get(task_id)
            if row.attempt_id != attempt_id:
                raise TaskError("task_attempt_stale")
        else:
            row = await self._active(task_id, attempt_id)
        attempt = await self.db.get(TaskAttempt, attempt_id)
        if attempt is None or attempt.spec_revision != row.spec_revision:
            raise TaskError("task_attempt_stale")
        prior = Budget.from_snapshot(row.budget)
        current = Budget.from_snapshot(budget, limits=(await self.spec(row)).budget.to_native())
        if current.id != prior.id:
            raise TaskError("task_budget_identity_mismatch")
        for name in ("model_requests", "tool_calls", "tokens", "artifact_bytes"):
            if getattr(current, name) < getattr(prior, name):
                raise TaskError("task_budget_cannot_reset")
        # Wall snapshots are rounded to milliseconds. Preserve the larger known
        # elapsed value instead of rejecting a harmless rounding difference.
        snapshot = current.snapshot()
        snapshot["used"]["wall_seconds"] = max(row.budget["used"]["wall_seconds"], snapshot["used"]["wall_seconds"])
        checkpoint_id = identity()
        await self._advance(row, reason, changes={"checkpoint_id": checkpoint_id, "budget": snapshot},
                            payload={"checkpoint_id": checkpoint_id})
        self.db.add(TaskCheckpoint(id=checkpoint_id, task_id=row.id, attempt_id=attempt_id,
                                  spec_revision=row.spec_revision, sequence=row.sequence,
                                  data={"progress": progress.model_dump(mode="json"), "budget": snapshot}))
        await self.db.flush()
        return await self.present(row)

    async def latest_checkpoint(self, task_id: str, *, owner_id="local") -> dict | None:
        row = await self.get(task_id, owner_id=owner_id)
        checkpoint = await self.db.get(TaskCheckpoint, row.checkpoint_id) if row.checkpoint_id else None
        return {**checkpoint.data, "spec_revision": checkpoint.spec_revision} if checkpoint else None

    async def finish(self, task_id: str, attempt_id: str, *, phase: str,
                     results: tuple[CheckResult, ...] = (), reason: str | None = None) -> dict:
        if phase not in {"waiting_user", "verifying", "succeeded", "failed"}:
            raise TaskError("task_invalid_transition")
        row = await self._active(task_id, attempt_id, check_scope=phase not in {"waiting_user", "failed"})
        spec = await self.spec(row)
        if phase == "succeeded" and await self.db.scalar(select(TaskAction.id).where(
                TaskAction.task_id == row.id, TaskAction.effect != "read",
                TaskAction.status.in_(("prepared", "in_flight", "uncertain"))).limit(1)):
            raise TaskError("task_reconciliation_required")
        TaskState(task_id=row.id, spec_revision=row.spec_revision, run_id=attempt_id,
                  sequence=row.sequence + 1, phase=phase, results=results,
                  updated_at=datetime.now(timezone.utc)).validated_for(spec)
        await self._advance(row, "state_changed", changes={
            "phase": phase, "results": [result.model_dump(mode="json") for result in results],
            "pause_reason": reason,
        }, payload={"reason": reason})         # the row's is overwritten by what the user does next
        if phase != "verifying":
            attempt = await self.db.get(TaskAttempt, attempt_id)
            attempt.status, attempt.ended_at = phase, datetime.utcnow()
        return await self.present(row)

    async def cancel(self, task_id: str, *, expected_version: int | None = None, owner_id="local",
                     reason: str = "user_cancelled") -> dict:
        """`reason` is why it stopped, written now: the user's own cancel, or a restart that cut it short (INB7)."""
        row = await self.get(task_id, owner_id=owner_id)
        if row.phase == "cancelled":
            return await self.present(row)  # Repeated cancel must remain harmless.
        if expected_version is not None and row.version != expected_version:
            raise TaskError("task_version_conflict")
        if row.phase == "succeeded":
            raise TaskError("task_already_finished")
        await self._advance(row, "cancel_requested", changes={
            "phase": "cancelled", "cancel_requested": True, "pause_reason": reason})
        attempt = await self.db.get(TaskAttempt, row.attempt_id)
        if attempt:
            attempt.status, attempt.ended_at = "cancelled", datetime.utcnow()
        await self._mark_uncertain(row.id)
        return await self.present(row)

    async def accept_review(self, task_id: str, expected_version: int, *, owner_id="local") -> dict:
        row = await self.get(task_id, owner_id=owner_id)
        if row.version != expected_version:
            raise TaskError("task_version_conflict")
        if row.phase != "waiting_user" or row.pause_reason != "acceptance_review_required":
            raise TaskError("task_not_awaiting_acceptance")
        spec = await self.spec(row)
        previous = {result.check_id: result for result in map(CheckResult.model_validate, row.results)}
        # L7-5e: a goal's checks the judge gave no verdict on are the user's to accept, as its human ones are.
        goal = ((await self.latest_checkpoint(row.id, owner_id=owner_id)) or {}).get("progress", {}).get("goal") or {}
        unjudged = {check.id for check in spec.acceptance if check.evaluator == "model"
                    and check.id in set(goal.get("unjudged") or ())}
        yours = {check.id for check in spec.acceptance if check.evaluator == "human"} | unjudged
        if not yours or any(
            check.id not in yours and (check.id not in previous or not (
                previous[check.id].status == "passed" or (previous[check.id].status == "not_applicable"
                    and not check.critical and check.rule is not None and check.rule.when == "artifacts_present")))
            for check in spec.acceptance):
            raise TaskError("task_deterministic_checks_required")
        from server.services import artifact_store, task_validation
        report = await task_validation.latest_report(self, row)
        for artifact in (report or {}).get("artifacts", []):
            if artifact["status"] == "not_applicable" and artifact.get("superseded_by"):
                continue
            if artifact["status"] == "failed":
                raise TaskError("task_validation_failed")
            try:
                metadata, _ = artifact_store.read_owned(artifact["run_id"], artifact["filename"])
                if metadata["sha256"] != artifact.get("sha256"):
                    raise ValueError("changed")
            except (KeyError, OSError, ValueError, TypeError) as exc:
                raise TaskError("task_artifact_changed") from exc
        if await self.db.scalar(select(TaskAction.id).where(
                TaskAction.task_id == row.id, TaskAction.effect != "read",
                TaskAction.status.in_(("prepared", "in_flight", "uncertain"))).limit(1)):
            raise TaskError("task_reconciliation_required")
        review_id = f"human-review:{identity()}"
        proof = ResourceRef(id=review_id, kind="document", revision=1,
                            locator=f"/api/v1/tasks/{row.id}/events?after={row.sequence}")
        results = tuple(CheckResult(check_id=check.id, evaluator=check.evaluator, status="passed", evidence=(proof,))
                        if check.id in yours else previous[check.id] for check in spec.acceptance)
        TaskState(task_id=row.id, spec_revision=row.spec_revision, run_id=row.attempt_id,
                  sequence=row.sequence + 1, phase="succeeded", results=results,
                  updated_at=datetime.now(timezone.utc)).validated_for(spec)
        await self._advance(row, "human_acceptance", changes={
            "phase": "succeeded", "pause_reason": None,
            "results": [result.model_dump(mode="json") for result in results],
        }, payload={"review_id": review_id, "reviewer": owner_id})
        attempt = await self.db.get(TaskAttempt, row.attempt_id)
        if attempt:
            attempt.status = "succeeded"
        return await self.present(row)

    async def events(self, task_id: str, after: int = 0, limit: int = 100, *, owner_id="local") -> dict:
        row = await self.get(task_id, owner_id=owner_id)
        if after < 0 or after > row.sequence or not 1 <= limit <= 500:
            raise TaskError("invalid_event_cursor")
        rows = (await self.db.execute(select(TaskEvent).where(
            TaskEvent.task_id == row.id, TaskEvent.sequence > after,
        ).order_by(TaskEvent.sequence).limit(limit))).scalars().all()
        cursor = rows[-1].sequence if rows else after
        return {"events": [{"sequence": item.sequence, "attempt_id": item.attempt_id, "kind": item.kind,
                            "payload": item.payload, "created_at": item.created_at.isoformat() + "Z"} for item in rows],
                "cursor": cursor, "has_more": cursor < row.sequence}

    async def prepare_action(self, task_id: str, attempt_id: str, *, tool_key: str,
                             arguments: dict, effect: str, host_check: bool = False) -> dict:
        row = await self._active(task_id, attempt_id)
        if effect not in {"read", "local_write", "external_write", "destructive"}:
            raise TaskError("task_invalid_effect")
        if not tool_key or len(tool_key) > 200:
            raise TaskError("task_invalid_tool")
        if tool_key in ACCOUNT_ACTION_EFFECTS and effect != ACCOUNT_ACTION_EFFECTS[tool_key]:
            raise TaskError("task_action_effect_mismatch")
        # No argument is written to the journal. The hash only identifies an
        # exact intent, never authorizes it. Reads may safely repeat.
        action_id = identity()
        digest = action_digest(tool_key, arguments, effect, action_id)
        previous = await self.db.scalar(select(TaskAction).where(
            TaskAction.task_id == row.id, TaskAction.spec_revision == row.spec_revision,
            TaskAction.intent_hash == digest))
        # A known failure (0.1.59: a local command that exited with a code, a refused local write) may
        # be tried again — the user or the model fixed something. Only an unknown outcome is refused.
        # An action that succeeded may run again in the same attempt, whatever its tool (a key pressed again, a test after
        # an edit); it passed the same gates and card as the first. Not in a later attempt: a resumed task's model works
        # from saved progress, and this fence is what keeps it from doing a finished action (a push, a message) twice.
        # Accepted by the owner, 2026-12-20 (#1412, P3): within an attempt this holds for every tool, outward sends
        # included, and after a trim only a list the model reads (`finished_actions`) reminds it. A send may then go out
        # again with no card, where the conversation's yes covers its server. At the first real duplicate send, add a
        # refusal in code for that class of tool.
        # So nothing in the host may start the model over within an attempt once a step ran (`tool_loop._picture_refused`).
        # L7-5 (reviewer decision): the host's own run of a goal's `check:` line may run again after it succeeded, in a
        # resumed goal too, so each verdict reads a fresh run. Only with `host_check` (set by `goal_checks` alone), and only when the
        # arguments are exactly `{"command": shlex.join(argv)}` for an argv the row's goal spec recorded at Start: no
        # prefix, no other argument, no normalising. An unknown outcome is still refused.
        again = previous is not None and previous.status == "succeeded" and (
            previous.attempt_id == attempt_id
            or (host_check and _recorded_check(row, tool_key, arguments)))
        if previous and previous.status not in {"not_applied", "failed"} and not again:
            code = "task_action_already_completed" if previous.status == "succeeded" else "task_reconciliation_required"
            raise TaskError(code)
        repeats_success = previous is not None and previous.status == "succeeded"
        if previous:
            action = previous
            action.attempt_id, action.status = attempt_id, "prepared"
            action.version += 1
            action.updated_at = datetime.utcnow()
        else:
            action = TaskAction(id=action_id, task_id=row.id, attempt_id=attempt_id,
                                spec_revision=row.spec_revision, tool_key=tool_key,
                                intent_hash=digest, effect=effect, status="prepared")
            self.db.add(action)
        await self._advance(row, "action_prepared", payload={
            "action_id": action.id, "effect": effect, **({"repeats_success": True} if repeats_success else {})})
        return {"id": action.id, "version": action.version, "status": action.status}

    async def steps_started(self, task_id: str, attempt_id: str) -> int:
        """How many tool calls this attempt started, reads and repeats included (a repeat reuses its action's row)."""
        return await self.db.scalar(select(func.count()).select_from(TaskEvent).where(
            TaskEvent.task_id == task_id, TaskEvent.attempt_id == attempt_id, TaskEvent.kind == "action_started"))

    async def action_started(self, task_id: str, attempt_id: str, action_id: str, *,
                             grant_id: str | None = None, arguments: dict | None = None):
        row = await self._active(task_id, attempt_id)
        action = await self.db.get(TaskAction, action_id)
        if action is None or action.task_id != row.id or action.attempt_id != attempt_id or action.status != "prepared":
            raise TaskError("task_action_stale")
        if arguments is None and (action.tool_key.startswith("asc.") or grant_id is not None):
            raise TaskError("task_action_arguments_required")
        if arguments is not None and action_digest(action.tool_key, arguments, action.effect, action.id) != action.intent_hash:
            raise TaskError("task_action_intent_mismatch")
        if action.tool_key.startswith("asc.") or grant_id is not None:
            from server.services.action_permissions import ActionPermissions
            if grant_id is None:
                raise TaskError("action_grant_required")
            await ActionPermissions(self.db).consume(grant_id, owner_id=row.owner_id, task_id=task_id,
                                                      attempt_id=attempt_id, action_id=action_id)
        action.status, action.version, action.updated_at = "in_flight", action.version + 1, datetime.utcnow()
        await self._advance(row, "action_started", payload={"action_id": action.id})

    async def action_finished(self, task_id: str, attempt_id: str, action_id: str, *,
                              status: str, evidence: tuple[ResourceRef, ...] = (), error_code: str | None = None):
        row = await self._active(task_id, attempt_id)
        action = await self.db.get(TaskAction, action_id)
        if action is None or action.task_id != row.id or action.attempt_id != attempt_id or action.status != "in_flight":
            raise TaskError("task_action_stale")
        if status not in {"succeeded", "failed", "denied", "uncertain"}:
            raise TaskError("task_action_invalid_status")
        # A tool's error return cannot prove that an external write did not
        # happen. Failed writes remain uncertain until a separate read-back.
        # 0.1.44: one exception — our own local tools report a clean refusal
        # (validation, path outside the workspace…) as ok:false before touching
        # anything; only an exception midway can leave a local write half-done.
        # 0.1.59: and a failure task_service.known_local_failure recognised (a local command that ran
        # and exited with a code, outside every outbound rule) is known, not uncertain.
        if status == "failed" and action.effect != "read" and not (
                action.effect == "local_write" and error_code == "tool_failed") and error_code not in {"known_local_failure", "not_run"}:
            status = "uncertain"
        # A command that ran and exited with an error is the one repeat whose failure counts: a resumed task may run it
        # again (a test). The event below still says how this run ended, and `error_code` why.
        stands = status == "failed" and not (
            action.tool_key == "run_command" and error_code == "known_local_failure") and await self._repeats_success(action)
        action.status, action.version, action.updated_at = (
            "succeeded" if stands else status, action.version + 1, datetime.utcnow())
        if not stands:
            action.evidence = [item.model_dump(mode="json") for item in evidence]
        action.error_code = error_code
        await self._advance(row, "action_finished", payload={"action_id": action.id, "status": status})

    async def reconcile_action(self, task_id: str, action_id: str, *, expected_version: int,
                               applied: bool, evidence: tuple[ResourceRef, ...], owner_id="local"):
        """Trusted verified read-back/manual-review path, not a model tool."""
        row = await self.get(task_id, owner_id=owner_id)
        if row.phase in {"running", "verifying"}:
            raise TaskError("task_still_running")
        action = await self.db.get(TaskAction, action_id)
        if action is None or action.task_id != row.id or action.status != "uncertain" or action.version != expected_version:
            raise TaskError("task_action_stale")
        if not evidence:
            raise TaskError("task_reconciliation_evidence_required")
        action.status = "succeeded" if applied or await self._repeats_success(action) else "not_applied"
        action.evidence = [item.model_dump(mode="json") for item in evidence]
        action.version, action.updated_at = action.version + 1, datetime.utcnow()
        await self._advance(row, "action_reconciled", payload={
            "action_id": action.id, "status": "succeeded" if applied else "not_applied"})

    async def _repeats_success(self, action: TaskAction) -> bool:
        """Whether the action's latest run repeated one that had succeeded. Such a success stands when the repeat did
        nothing: one row holds every run of an action, and a later attempt may run a `failed` or `not_applied` one, so
        losing it would send a message twice after a resume."""
        latest = await self.db.scalar(select(TaskEvent.payload).where(
            TaskEvent.task_id == action.task_id, TaskEvent.kind == "action_prepared",
            TaskEvent.payload["action_id"].as_string() == action.id).order_by(TaskEvent.sequence.desc()).limit(1))
        return bool((latest or {}).get("repeats_success"))

    async def _mark_uncertain(self, task_id: str):
        await self.db.execute(update(TaskAction).where(
            TaskAction.task_id == task_id, TaskAction.status.in_(("prepared", "in_flight")),
        ).values(status="uncertain", version=TaskAction.version + 1, updated_at=datetime.utcnow()))

    async def recover_interrupted(self) -> int:
        """Exclusive boot pass. Never launches, retries or grants anything."""
        rows = (await self.db.execute(select(CompanionTask).where(
            CompanionTask.phase.in_(("running", "verifying"))))).scalars().all()
        for row in rows:
            await self._mark_uncertain(row.id)
            await self._advance(row, "process_interrupted", changes={
                "phase": "waiting_user", "pause_reason": "process_interrupted"})
            attempt = await self.db.get(TaskAttempt, row.attempt_id)
            if attempt:
                attempt.status, attempt.ended_at = "interrupted", datetime.utcnow()
        return len(rows)
