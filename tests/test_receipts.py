from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from agent_quiescence import (
    QuiescenceError,
    Run,
    issue_receipt,
    validate_receipt,
    witness_bytes,
    witness_digest,
)


def _open_run() -> Run:
    run = Run("run-37", "root")
    run.add_task(task_id="child-a", owner="agent-a", parent_id="root", state="running")
    run.add_effect(effect_id="file-1", task_id="child-a", kind="file", state="commit")
    run.add_effect(effect_id="lease-1", task_id="root", kind="lease", state="reserve")
    run.heartbeat_claimed_live = True
    return run


def _drain(run: Run) -> None:
    run.advance_effect("file-1", "drain")
    run.advance_effect("file-1", "finalize")
    run.advance_effect("lease-1", "commit")
    run.advance_effect("lease-1", "drain")
    run.advance_effect("lease-1", "finalize")
    run.set_task_state("child-a", "done")
    run.set_task_state("root", "done")


def _resign(receipt: dict[str, Any]) -> dict[str, Any]:
    receipt["witness_sha256"] = witness_digest(receipt)
    return receipt


def _healthy_receipt() -> dict[str, Any]:
    run = _open_run()
    _drain(run)
    return issue_receipt(run)


def test_open_lease_and_heartbeat_are_not_completion() -> None:
    receipt = issue_receipt(_open_run())
    reasons = {(item["id"], item["reason"]) for item in receipt["unresolved"]}
    assert reasons == {
        ("lease-1", "effect_not_final:reserve"),
        ("file-1", "effect_not_final:commit"),
        ("child-a", "task_not_terminal"),
        ("root", "task_not_terminal"),
    }
    assert receipt["heartbeat_claimed_live"] is True
    assert receipt["healthy"] is False
    assert receipt["authorization_granted"] is False


def test_drain_to_healthy_ignores_heartbeat() -> None:
    receipt = _healthy_receipt()
    assert receipt["unresolved"] == []
    assert receipt["healthy"] is True
    assert receipt["heartbeat_claimed_live"] is True


def test_witness_bytes_are_stable_but_not_authentication() -> None:
    first = issue_receipt(_open_run())
    second = issue_receipt(_open_run())
    assert witness_bytes(first) == witness_bytes(second)
    assert witness_digest(first) == first["witness_sha256"]


def test_effect_cannot_skip_or_rewind() -> None:
    run = Run("run-skip", "root")
    run.add_effect(effect_id="proc-1", task_id="root", kind="process")
    with pytest.raises(QuiescenceError, match="skip"):
        run.advance_effect("proc-1", "drain")
    run.advance_effect("proc-1", "commit")
    with pytest.raises(QuiescenceError, match="backward"):
        run.advance_effect("proc-1", "reserve")


def test_retry_and_subprocess_block_completion() -> None:
    run = Run("run-retry", "root")
    run.set_task_state("root", "done")
    run.add_effect(effect_id="retry-1", task_id="root", kind="retry", state="reserve")
    run.add_effect(effect_id="sub-1", task_id="root", kind="subprocess", state="drain")
    receipt = issue_receipt(run)
    assert {item["kind"] for item in receipt["unresolved"]} == {"retry", "subprocess"}
    assert receipt["healthy"] is False


def test_validate_receipt_rejects_grant_extra_and_tamper() -> None:
    receipt = _healthy_receipt()
    assert validate_receipt(receipt) == receipt

    granted = deepcopy(receipt)
    granted["authorization_granted"] = True
    with pytest.raises(QuiescenceError, match="cannot grant"):
        validate_receipt(_resign(granted))

    extra = deepcopy(receipt)
    extra["note"] = "side-channel"
    with pytest.raises(QuiescenceError, match="extra"):
        validate_receipt(_resign(extra))

    tampered = deepcopy(receipt)
    tampered["unresolved"] = [{"id": "ghost", "kind": "task", "reason": "task_not_terminal"}]
    with pytest.raises(QuiescenceError, match="unresolved state mismatch"):
        validate_receipt(_resign(tampered))


def test_duplicate_and_unknown_parent_fail_closed() -> None:
    run = Run("run-dup", "root")
    with pytest.raises(QuiescenceError, match="duplicate"):
        run.add_task(task_id="root", owner="root")
    with pytest.raises(QuiescenceError, match="unknown parent"):
        run.add_task(task_id="orphan", owner="agent-a", parent_id="missing")


def test_recomputed_checksum_cannot_hide_running_tasks_or_open_effects() -> None:
    forged = issue_receipt(_open_run())
    forged["unresolved"] = []
    forged["healthy"] = True
    with pytest.raises(QuiescenceError, match="unresolved state mismatch"):
        validate_receipt(_resign(forged))


def test_validation_result_is_deeply_independent() -> None:
    supplied = _healthy_receipt()
    validated = validate_receipt(supplied)
    supplied["tasks"][0]["state"] = "running"
    assert validated["tasks"][0]["state"] == "done"
    validated["tasks"][0]["state"] = "running"
    assert supplied["tasks"][0]["state"] == "running"


def test_run_mutation_results_are_independent() -> None:
    run = Run("run-independent", "root")
    task = run.add_task(task_id="child", owner="agent-a", parent_id="root")
    effect = run.add_effect(effect_id="lease", task_id="child", kind="lease")
    task["state"] = "done"
    effect["state"] = "finalize"
    receipt = issue_receipt(run)
    assert {item["id"] for item in receipt["unresolved"]} == {"child", "lease", "root"}


def test_terminal_tasks_cannot_reactivate() -> None:
    for terminal in ("done", "cancelled"):
        run = Run(f"run-{terminal}", "root")
        run.set_task_state("root", terminal)
        with pytest.raises(QuiescenceError, match="backward"):
            run.set_task_state("root", "running")


@pytest.mark.parametrize(
    ("section", "mutation", "message"),
    [
        ("tasks", lambda items: items.append(deepcopy(items[0])), "duplicate task_id"),
        ("effects", lambda items: items.append(deepcopy(items[0])), "duplicate effect_id"),
        ("tasks", lambda items: items[1].update(parent_id="missing"), "invalid root task"),
        ("tasks", lambda items: items[0].update(parent_id="missing"), "invalid parent reference"),
        ("effects", lambda items: items[0].update(task_id="missing"), "unknown effect task"),
        ("tasks", lambda items: items[0].update(state="paused"), "invalid task state"),
        ("effects", lambda items: items[0].update(state="sent"), "invalid effect state"),
        ("effects", lambda items: items[0].update(kind="database"), "invalid effect kind"),
    ],
)
def test_invalid_nested_graphs_are_rejected(section, mutation, message) -> None:
    receipt = issue_receipt(_open_run())
    mutation(receipt[section])
    with pytest.raises(QuiescenceError, match=message):
        validate_receipt(_resign(receipt))


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("run_id", 7),
        ("root_task_id", True),
        ("tasks", {}),
        ("effects", {}),
        ("unresolved", {}),
        ("heartbeat_claimed_live", 1),
        ("healthy", 1),
        ("advisory_only", 1),
        ("authorization_granted", 0),
        ("witness_sha256", 1),
    ],
)
def test_receipt_field_types_are_exact(field: str, bad: object) -> None:
    receipt = _healthy_receipt()
    receipt[field] = bad
    with pytest.raises(QuiescenceError):
        validate_receipt(receipt)


def test_nested_fields_and_identifiers_are_exact() -> None:
    receipt = _healthy_receipt()
    receipt["tasks"][0]["extra"] = False
    with pytest.raises(QuiescenceError, match="invalid task fields"):
        validate_receipt(_resign(receipt))

    receipt = _healthy_receipt()
    receipt["tasks"][0]["owner"] = 3
    with pytest.raises(QuiescenceError, match="invalid owner"):
        validate_receipt(_resign(receipt))


def test_all_collections_require_canonical_order() -> None:
    receipt = issue_receipt(_open_run())
    receipt["tasks"].reverse()
    with pytest.raises(QuiescenceError, match="tasks must use canonical order"):
        validate_receipt(_resign(receipt))

    receipt = issue_receipt(_open_run())
    receipt["effects"].reverse()
    with pytest.raises(QuiescenceError, match="effects must use canonical order"):
        validate_receipt(_resign(receipt))

    receipt = issue_receipt(_open_run())
    receipt["unresolved"].reverse()
    with pytest.raises(QuiescenceError, match="unresolved must use canonical order"):
        validate_receipt(_resign(receipt))


def test_parent_cycles_are_rejected() -> None:
    run = _open_run()
    run.add_task(task_id="child-b", owner="agent-b", parent_id="root")
    receipt = issue_receipt(run)
    receipt["tasks"][0]["parent_id"] = "child-b"
    receipt["tasks"][1]["parent_id"] = "child-a"
    with pytest.raises(QuiescenceError, match="cycle"):
        validate_receipt(_resign(receipt))


def test_transitive_dangling_parent_fails_closed() -> None:
    run = _open_run()
    run.add_task(task_id="child-b", owner="agent-b", parent_id="child-a")
    receipt = issue_receipt(run)
    receipt["tasks"][0]["parent_id"] = "child-b"
    receipt["tasks"][1]["parent_id"] = "missing"
    with pytest.raises(QuiescenceError, match="invalid parent reference"):
        validate_receipt(_resign(receipt))


def test_long_parent_chain_validates_without_recursive_or_quadratic_walks() -> None:
    run = Run("long-chain", "root")
    parent = "root"
    for index in range(5_000):
        task_id = f"task-{index:04d}"
        run.add_task(task_id=task_id, owner="agent", parent_id=parent)
        parent = task_id
    validated = validate_receipt(issue_receipt(run))
    assert len(validated["tasks"]) == 5_001


def test_missing_receipt_field_schema_and_digest_fail_closed() -> None:
    receipt = _healthy_receipt()
    del receipt["run_id"]
    with pytest.raises(QuiescenceError, match="missing"):
        validate_receipt(receipt)

    receipt = _healthy_receipt()
    receipt["schema_version"] = "agent_quiescence/v2"
    with pytest.raises(QuiescenceError, match="schema"):
        validate_receipt(_resign(receipt))

    receipt = _healthy_receipt()
    receipt["witness_sha256"] = "0" * 64
    with pytest.raises(QuiescenceError, match="digest mismatch"):
        validate_receipt(receipt)
