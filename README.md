# agent-quiescence-receipts

Structural completion certificates for one agent run.

This is an adapter, never an authority. A run cannot claim completion while owned tasks, leases, retries, subprocesses, or effects remain unresolved. Heartbeat liveness is not completion. Validation derives unresolved work from the task tree and effect ledger, rejects inconsistent claims, and always keeps `authorization_granted` false.

The project is maintained in a public GitHub repository. It is not published on PyPI.

## Trust boundary

`witness_sha256` is a deterministic, unauthenticated content checksum. It can detect accidental mutation, but anyone who changes a receipt can recompute it. It does not prove issuer identity, authorization, or trust. Systems that need issuer authenticity must provide it through a separate authenticated channel.

## Why this exists

Timestamped "done" and liveness pings are insufficient. This binds a completion claim to a drained task tree and effect ledger.

Structured concurrency and region ownership are prior art. No novelty is claimed for those ingredients. The contract is the join: owned work × effect states × counterexample witness.

## Install

```bash
python3 -m pip install -e ".[dev]"
```

## API

```python
from agent_quiescence import Run, issue_receipt

run = Run("run-37", "root")
run.add_task(task_id="child-a", owner="agent-a", parent_id="root", state="running")
run.add_effect(effect_id="lease-1", task_id="root", kind="lease")
print(issue_receipt(run)["healthy"])  # False until effects finalize and tasks terminate
```

Task states are monotonic: `spawned` may move to `running`, `done`, or `cancelled`; `running` may move to `done` or `cancelled`; terminal tasks cannot reactivate. Effect states move only forward, one step at a time: `reserve` → `commit` → `drain` → `finalize`.

`validate_receipt()` strictly validates nested field types, identifiers, states, graph references, canonical ordering, derived unresolved work, flags, and checksum. It returns a new normalized object that does not share mutable nested data with the caller.

## Verification

```bash
python3 -m pytest --cov=agent_quiescence --cov-report=term-missing --cov-fail-under=90 tests/ -q
python3 -m build
python3 -m bandit -q -r agent_quiescence
```

CI also installs the built wheel into a clean virtual environment and imports its public API from outside the source tree.

## License

MIT
