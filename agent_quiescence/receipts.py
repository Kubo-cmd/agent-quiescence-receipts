"""Structural quiescence receipts for agent runs.

Adapter only. A completion claim is valid only when the task tree and
effect ledger are drained. Heartbeat liveness is not completion.
Does not vote, dispatch, or grant authority.

The SHA-256 witness is an unauthenticated content checksum. It detects
accidental mutation but does not prove who issued a receipt.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

SCHEMA = "agent_quiescence/v1"
TASK_STATES = frozenset({"spawned", "running", "cancelled", "done"})
TERMINAL_TASKS = frozenset({"cancelled", "done"})
TASK_TRANSITIONS = {
    "spawned": frozenset({"spawned", "running", "cancelled", "done"}),
    "running": frozenset({"running", "cancelled", "done"}),
    "cancelled": frozenset({"cancelled"}),
    "done": frozenset({"done"}),
}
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
TASK_FIELDS = frozenset({"task_id", "owner", "state", "parent_id"})
EFFECT_FIELDS = frozenset({"effect_id", "task_id", "kind", "state"})
UNRESOLVED_FIELDS = frozenset({"id", "kind", "reason"})
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,127}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class QuiescenceError(ValueError):
    """Raised when a run graph or receipt violates the contract."""


def _token(value: object, field: str) -> str:
    if type(value) is not str:
        raise QuiescenceError(f"invalid {field}")
    text = value.strip().lower()
    if value != text or not _ID_RE.fullmatch(text):
        raise QuiescenceError(f"invalid {field}")
    return text


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def witness_bytes(payload: Mapping[str, Any]) -> bytes:
    """Return canonical bytes covered by the unauthenticated checksum."""
    body = {key: value for key, value in payload.items() if key != "witness_sha256"}
    return _canonical(body).encode("utf-8")


def witness_digest(payload: Mapping[str, Any]) -> str:
    """Return an integrity checksum; this is not issuer authentication."""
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
        state_n = _token(state, "task state")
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
        task = {"task_id": tid, "owner": _token(owner, "owner"), "state": state_n, "parent_id": parent}
        self._tasks[tid] = task
        return deepcopy(task)

    def set_task_state(self, task_id: str, state: str) -> None:
        task = self._require_task(task_id)
        state_n = _token(state, "task state")
        if state_n not in TASK_STATES:
            raise QuiescenceError("invalid task state")
        if state_n not in TASK_TRANSITIONS[task["state"]]:
            raise QuiescenceError("task cannot move backward or reactivate")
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
        task = self._require_task(task_id)
        kind_n = _token(kind, "effect kind")
        if kind_n not in EFFECT_KINDS:
            raise QuiescenceError("invalid effect kind")
        state_n = _token(state, "effect state")
        if state_n not in EFFECT_STATES:
            raise QuiescenceError("invalid effect state")
        effect = {"effect_id": eid, "task_id": task["task_id"], "kind": kind_n, "state": state_n}
        self._effects[eid] = effect
        return deepcopy(effect)

    def advance_effect(self, effect_id: str, state: str) -> None:
        effect = self._require_effect(effect_id)
        state_n = _token(state, "effect state")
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


def _derive_unresolved(tasks: list[dict[str, Any]], effects: list[dict[str, Any]]) -> list[dict[str, str]]:
    missing: list[dict[str, str]] = []
    for task in tasks:
        if task["state"] not in TERMINAL_TASKS:
            missing.append({"id": task["task_id"], "kind": "task", "reason": "task_not_terminal"})
    for effect in effects:
        if effect["state"] != "finalize":
            missing.append({
                "id": effect["effect_id"],
                "kind": effect["kind"],
                "reason": f"effect_not_final:{effect['state']}",
            })
    return sorted(missing, key=lambda item: (item["kind"], item["id"], item["reason"]))


def _exact_fields(value: object, fields: frozenset[str], label: str) -> dict[str, Any]:
    if type(value) is not dict or set(value) != fields:
        raise QuiescenceError(f"invalid {label} fields")
    return value


def _normalize_tasks(value: object, root_task_id: str) -> list[dict[str, Any]]:
    if type(value) is not list:
        raise QuiescenceError("tasks must be a list")
    tasks: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in value:
        task = _exact_fields(raw, TASK_FIELDS, "task")
        tid = _token(task["task_id"], "task_id")
        if tid in seen:
            raise QuiescenceError("duplicate task_id")
        seen.add(tid)
        owner = _token(task["owner"], "owner")
        state = _token(task["state"], "task state")
        if state not in TASK_STATES:
            raise QuiescenceError("invalid task state")
        parent = task["parent_id"]
        if parent is not None:
            parent = _token(parent, "parent_id")
        tasks.append({"task_id": tid, "owner": owner, "state": state, "parent_id": parent})
    canonical = sorted(tasks, key=lambda task: task["task_id"])
    if tasks != canonical:
        raise QuiescenceError("tasks must use canonical order")
    by_id = {task["task_id"]: task for task in tasks}
    if root_task_id not in by_id or by_id[root_task_id]["parent_id"] is not None:
        raise QuiescenceError("invalid root task")
    for task in tasks:
        tid, parent = task["task_id"], task["parent_id"]
        if tid != root_task_id and parent is None:
            raise QuiescenceError("non-root task requires parent")
        if parent is not None and (parent not in by_id or parent == tid):
            raise QuiescenceError("invalid parent reference")

    finished: set[str] = set()
    for task in tasks:
        tid = task["task_id"]
        if tid in finished:
            continue
        path: list[str] = []
        in_path: set[str] = set()
        cursor = tid
        while cursor not in finished:
            if cursor in in_path:
                raise QuiescenceError("task parent cycle")
            in_path.add(cursor)
            path.append(cursor)
            parent = by_id[cursor]["parent_id"]
            if parent is None:
                if cursor != root_task_id:
                    raise QuiescenceError("task is not rooted")
                break
            cursor = parent
        finished.update(path)
    return tasks


def _normalize_effects(value: object, task_ids: set[str]) -> list[dict[str, Any]]:
    if type(value) is not list:
        raise QuiescenceError("effects must be a list")
    effects: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in value:
        effect = _exact_fields(raw, EFFECT_FIELDS, "effect")
        eid = _token(effect["effect_id"], "effect_id")
        if eid in seen:
            raise QuiescenceError("duplicate effect_id")
        seen.add(eid)
        task_id = _token(effect["task_id"], "task_id")
        if task_id not in task_ids:
            raise QuiescenceError("unknown effect task")
        kind = _token(effect["kind"], "effect kind")
        state = _token(effect["state"], "effect state")
        if kind not in EFFECT_KINDS:
            raise QuiescenceError("invalid effect kind")
        if state not in EFFECT_STATES:
            raise QuiescenceError("invalid effect state")
        effects.append({"effect_id": eid, "task_id": task_id, "kind": kind, "state": state})
    canonical = sorted(effects, key=lambda effect: effect["effect_id"])
    if effects != canonical:
        raise QuiescenceError("effects must use canonical order")
    return effects


def _normalize_unresolved(value: object) -> list[dict[str, str]]:
    if type(value) is not list:
        raise QuiescenceError("unresolved must be a list")
    result: list[dict[str, str]] = []
    for raw in value:
        item = _exact_fields(raw, UNRESOLVED_FIELDS, "unresolved")
        result.append({
            "id": _token(item["id"], "unresolved id"),
            "kind": _token(item["kind"], "unresolved kind"),
            "reason": _token(item["reason"], "unresolved reason"),
        })
    canonical = sorted(result, key=lambda item: (item["kind"], item["id"], item["reason"]))
    if result != canonical:
        raise QuiescenceError("unresolved must use canonical order")
    return result


def issue_receipt(run: Run) -> dict[str, Any]:
    """Issue a structurally validated completion witness."""
    snap = run.snapshot()
    unresolved = _derive_unresolved(snap["tasks"], snap["effects"])
    receipt = {
        "schema_version": SCHEMA,
        "run_id": run.run_id,
        "root_task_id": run.root_task_id,
        "tasks": snap["tasks"],
        "effects": snap["effects"],
        "unresolved": unresolved,
        "heartbeat_claimed_live": snap["heartbeat_claimed_live"],
        "healthy": not unresolved,
        "advisory_only": True,
        "authorization_granted": False,
    }
    receipt["witness_sha256"] = witness_digest(receipt)
    return validate_receipt(receipt)


def validate_receipt(value: object) -> dict[str, Any]:
    """Validate and return an independent, normalized receipt.

    The checksum is intentionally unauthenticated. Trust decisions must use a
    separate authenticated channel if issuer identity matters.
    """
    if type(value) is not dict:
        raise QuiescenceError("receipt must be an object")
    extra = set(value) - set(RECEIPT_FIELDS)
    if extra:
        raise QuiescenceError("extra receipt field")
    missing = [field for field in RECEIPT_FIELDS if field not in value]
    if missing:
        raise QuiescenceError("missing receipt field")
    if type(value["schema_version"]) is not str or value["schema_version"] != SCHEMA:
        raise QuiescenceError("schema mismatch")

    run_id = _token(value["run_id"], "run_id")
    root_task_id = _token(value["root_task_id"], "root_task_id")
    tasks = _normalize_tasks(value["tasks"], root_task_id)
    effects = _normalize_effects(value["effects"], {task["task_id"] for task in tasks})
    supplied_unresolved = _normalize_unresolved(value["unresolved"])
    derived_unresolved = _derive_unresolved(tasks, effects)
    if supplied_unresolved != derived_unresolved:
        raise QuiescenceError("unresolved state mismatch")

    for field in ("heartbeat_claimed_live", "healthy", "advisory_only", "authorization_granted"):
        if type(value[field]) is not bool:
            raise QuiescenceError(f"{field} must be a boolean")
    if value["authorization_granted"] is not False:
        raise QuiescenceError("cannot grant authorization")
    if value["advisory_only"] is not True:
        raise QuiescenceError("receipt must stay advisory")
    if value["healthy"] is not (not derived_unresolved):
        raise QuiescenceError("healthy flag mismatch")

    supplied_digest = value["witness_sha256"]
    if type(supplied_digest) is not str or not _SHA256_RE.fullmatch(supplied_digest):
        raise QuiescenceError("invalid witness digest")
    normalized = {
        "schema_version": SCHEMA,
        "run_id": run_id,
        "root_task_id": root_task_id,
        "tasks": tasks,
        "effects": effects,
        "unresolved": derived_unresolved,
        "heartbeat_claimed_live": value["heartbeat_claimed_live"],
        "healthy": value["healthy"],
        "advisory_only": True,
        "authorization_granted": False,
        "witness_sha256": supplied_digest,
    }
    if not secrets.compare_digest(supplied_digest, witness_digest(normalized)):
        raise QuiescenceError("digest mismatch")
    return normalized
