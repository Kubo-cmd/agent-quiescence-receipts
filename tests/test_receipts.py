from __future__ import annotations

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


def test_open_lease_and_heartbeat_are_not_completion() -> None:
    receipt = issue_receipt(_open_run())
    reasons = {(item["id"], item["reason"]) for item in receipt["unresolved"]}
    assert ("lease-1", "effect_not_final:reserve") in reasons
    assert ("file-1", "effect_not_final:commit") in reasons
    assert ("child-a", "task_not_terminal") in reasons
    assert ("root", "task_not_terminal") in reasons
    assert receipt["heartbeat_claimed_live"] is True
    assert receipt["healthy"] is False
    assert receipt["authorization_granted"] is False


def test_drain_to_healthy_ignores_heartbeat() -> None:
    run = _open_run()
    _drain(run)
    receipt = issue_receipt(run)
    assert receipt["unresolved"] == []
    assert receipt["healthy"] is True
    assert receipt["heartbeat_claimed_live"] is True


def test_witness_bytes_are_stable() -> None:
    first = issue_receipt(_open_run())
    second = issue_receipt(_open_run())
    assert witness_bytes(first) == witness_bytes(second)
    assert witness_digest(first) == first["witness_sha256"]


def test_effect_cannot_skip_or_rewind() -> None:
    run = Run("run-skip", "root")
    run.add_effect(effect_id="proc-1", task_id="root", kind="process")
    try:
        run.advance_effect("proc-1", "drain")
    except QuiescenceError as exc:
        assert "skip" in str(exc)
    else:
        raise AssertionError("expected skip rejection")
    run.advance_effect("proc-1", "commit")
    try:
        run.advance_effect("proc-1", "reserve")
    except QuiescenceError as exc:
        assert "backward" in str(exc)
    else:
        raise AssertionError("expected rewind rejection")


def test_retry_and_subprocess_block_completion() -> None:
    run = Run("run-retry", "root")
    run.set_task_state("root", "done")
    run.add_effect(effect_id="retry-1", task_id="root", kind="retry", state="reserve")
    run.add_effect(effect_id="sub-1", task_id="root", kind="subprocess", state="drain")
    receipt = issue_receipt(run)
    kinds = {item["kind"] for item in receipt["unresolved"]}
    assert "retry" in kinds
    assert "subprocess" in kinds
    assert receipt["healthy"] is False


def test_validate_receipt_rejects_grant_extra_and_tamper() -> None:
    run = _open_run()
    _drain(run)
    receipt = issue_receipt(run)
    assert validate_receipt(receipt) == receipt

    granted = dict(receipt)
    granted["authorization_granted"] = True
    try:
        validate_receipt(granted)
    except QuiescenceError as exc:
        assert "cannot grant" in str(exc)
    else:
        raise AssertionError("expected grant rejection")

    extra = dict(receipt)
    extra["note"] = "side channel"
    try:
        validate_receipt(extra)
    except QuiescenceError as exc:
        assert "extra" in str(exc)
    else:
        raise AssertionError("expected extra-field rejection")

    tampered = dict(receipt)
    tampered["unresolved"] = [{"id": "ghost", "kind": "task", "reason": "task_not_terminal"}]
    try:
        validate_receipt(tampered)
    except QuiescenceError as exc:
        assert "healthy" in str(exc) or "digest" in str(exc)
    else:
        raise AssertionError("expected tamper rejection")


def test_duplicate_and_unknown_parent_fail_closed() -> None:
    run = Run("run-dup", "root")
    try:
        run.add_task(task_id="root", owner="root")
    except QuiescenceError as exc:
        assert "duplicate" in str(exc)
    else:
        raise AssertionError("expected duplicate rejection")
    try:
        run.add_task(task_id="orphan", owner="agent-a", parent_id="missing")
    except QuiescenceError as exc:
        assert "unknown parent" in str(exc)
    else:
        raise AssertionError("expected unknown-parent rejection")
