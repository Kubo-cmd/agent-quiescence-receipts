"""Structural quiescence receipts for agent runs.

Adapter only. A completion claim is valid only when the task tree and
effect ledger are drained. Heartbeat liveness is not completion.
Does not vote, dispatch, or grant authority.

Structured concurrency and region ownership are prior art. The contract
here is a cross-runtime completion certificate: owned work, leases,
retries, subprocesses, and effects must reach a terminal state.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

SCHEMA = "agent_quiescence/v1"
TASK_STATES = frozenset({"spawned", "running", "cancelled", "done"})
TERMINAL_TASKS = frozenset({"cancelled", "done"})
EFFECT_STATES = ("reserve", "commit", "drain", "finalize")
EFFECT_KINDS = frozenset({"file", "process", "lease", "retry", "subprocess", "network"})
RECEIPT_FIELDS = (
    "schema_version",
    "run_id",
    "root_task_id",
    "tasks",
    "effects",
    "unresolved",
    "heartbeat_claimed_live",
    "healthy",
    "advisory_only",
    "authorization_granted",
    "witness_sha256",
)
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,127}$")


class QuiescenceError(ValueError):
    """Raised when a run graph or receipt violates the contract."""


def _token(value: object, field: str) -> str:
    text = str(value or "").strip().lower()
    if not _ID_RE.fullmatch(text):
        raise QuiescenceError(f"invalid {field}")
    return text


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def witness_bytes(payload: Mapping[str, Any]) -> bytes:
    body = {key: value for key, value in payload.items() if key != "witness_sha256"}
    return _canonical(body).encode("utf-8")


def witness_digest(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(witness_bytes(payload)).hexdigest()


class Run:
    """In-memory task tree and effect ledger. No files, no network."""

    def __init__(self, run_id: str, root_task_id: str) -> None:
        self.run_id = _token(run_id, "run_id")
        self.root_task_id = _token(root_task_id, "root_task_id")
        self._tasks: dict[str, dict[str, Any]] = {}
        self._effects: dict[str, dict[str, Any]] = {}
        self.heartbeat_claimed_live = False
        self.add_task(task_id=self.root_task_id, owner="root", state="spawned")

    def add_task(
        self,
        *,
        task_id: str,
        owner: str,
        state: str = "spawned",
        parent_id: str | None = None,
    ) -> dict[str, Any]:
        tid = _token(task_id, "task_id")
        if tid in self._tasks:
            raise QuiescenceError("duplicate task_id")
        state_n = str(state or "").strip().lower()
        if state_n not in TASK_STATES:
            raise QuiescenceError("invalid task state")
        parent = None if parent_id is None else _token(parent_id, "parent_id")
        if parent is not None:
            if parent not in self._tasks:
                raise QuiescenceError("unknown parent")
            if parent == tid:
                raise QuiescenceError("task cannot parent itself")
        elif tid != self.root_task_id:
            raise QuiescenceError("non-root task requires parent")
        task = {
            "task_id": tid,
            "owner": _token(owner, "owner"),
            "state": state_n,
            "parent_id": parent,
        }
        self._tasks[tid] = task
        return task

    def set_task_state(self, task_id: str, state: str) -> None:
        task = self._require_task(task_id)
        state_n = str(state or "").strip().lower()
        if state_n not in TASK_STATES:
            raise QuiescenceError("invalid task state")
        task["state"] = state_n

    def add_effect(
        self,
        *,
        effect_id: str,
        task_id: str,
        kind: str,
        state: str = "reserve",
    ) -> dict[str, Any]:
        eid = _token(effect_id, "effect_id")
        if eid in self._effects:
            raise QuiescenceError("duplicate effect_id")
        self._require_task(task_id)
        kind_n = str(kind or "").strip().lower()
        if kind_n not in EFFECT_KINDS:
            raise QuiescenceError("invalid effect kind")
        state_n = str(state or "").strip().lower()
        if state_n not in EFFECT_STATES:
            raise QuiescenceError("invalid effect state")
        effect = {
            "effect_id": eid,
            "task_id": _token(task_id, "task_id"),
            "kind": kind_n,
            "state": state_n,
        }
        self._effects[eid] = effect
        return effect

    def advance_effect(self, effect_id: str, state: str) -> None:
        effect = self._require_effect(effect_id)
        state_n = str(state or "").strip().lower()
        if state_n not in EFFECT_STATES:
            raise QuiescenceError("invalid effect state")
        current = EFFECT_STATES.index(effect["state"])
        target = EFFECT_STATES.index(state_n)
        if target < current:
            raise QuiescenceError("effect cannot move backward")
        if target - current > 1:
            raise QuiescenceError("effect cannot skip a phase")
        effect["state"] = state_n

    def _require_task(self, task_id: str) -> dict[str, Any]:
        tid = _token(task_id, "task_id")
        try:
            return self._tasks[tid]
        except KeyError as exc:
            raise QuiescenceError(f"unknown task {tid}") from exc

    def _require_effect(self, effect_id: str) -> dict[str, Any]:
        eid = _token(effect_id, "effect_id")
        try:
            return self._effects[eid]
        except KeyError as exc:
            raise QuiescenceError(f"unknown effect {eid}") from exc

    def snapshot(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "root_task_id": self.root_task_id,
            "tasks": [dict(self._tasks[key]) for key in sorted(self._tasks)],
            "effects": [dict(self._effects[key]) for key in sorted(self._effects)],
            "heartbeat_claimed_live": bool(self.heartbeat_claimed_live),
        }


def _unresolved(run: Run) -> list[dict[str, str]]:
    snap = run.snapshot()
    missing: list[dict[str, str]] = []
    for task in snap["tasks"]:
        if task["state"] not in TERMINAL_TASKS:
            missing.append({"id": task["task_id"], "kind": "task", "reason": "task_not_terminal"})
    for effect in snap["effects"]:
        if effect["state"] != "finalize":
            missing.append({
                "id": effect["effect_id"],
                "kind": effect["kind"],
                "reason": f"effect_not_final:{effect['state']}",
            })
    missing.sort(key=lambda item: (item["kind"], item["id"], item["reason"]))
    return missing


def issue_receipt(run: Run) -> dict[str, Any]:
    """Issue a completion witness. Heartbeat cannot make it healthy."""
    unresolved = _unresolved(run)
    receipt = {
        "schema_version": SCHEMA,
        "run_id": run.run_id,
        "root_task_id": run.root_task_id,
        "tasks": run.snapshot()["tasks"],
        "effects": run.snapshot()["effects"],
        "unresolved": unresolved,
        "heartbeat_claimed_live": bool(run.heartbeat_claimed_live),
        "healthy": not unresolved,
        "advisory_only": True,
        "authorization_granted": False,
    }
    receipt["witness_sha256"] = witness_digest(receipt)
    return validate_receipt(receipt)


def validate_receipt(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise QuiescenceError("receipt must be an object")
    extra = set(value) - set(RECEIPT_FIELDS)
    if extra:
        raise QuiescenceError("extra receipt field")
    missing = [field for field in RECEIPT_FIELDS if field not in value]
    if missing:
        raise QuiescenceError("missing receipt field")
    if value.get("schema_version") != SCHEMA:
        raise QuiescenceError("schema mismatch")
    if value.get("authorization_granted") is not False:
        raise QuiescenceError("cannot grant authorization")
    if value.get("advisory_only") is not True:
        raise QuiescenceError("receipt must stay advisory")
    if value.get("healthy") is not (not value.get("unresolved")):
        raise QuiescenceError("healthy flag mismatch")
    if value.get("healthy") is True and value.get("heartbeat_claimed_live") and value.get("unresolved"):
        raise QuiescenceError("heartbeat cannot certify completion")
    if str(value.get("witness_sha256")) != witness_digest(value):
        raise QuiescenceError("digest mismatch")
    return value
