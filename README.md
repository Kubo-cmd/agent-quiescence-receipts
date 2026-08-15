# agent-quiescence-receipts

Structural completion certificates for one agent run.

An adapter, never an authority. A run cannot claim completion while owned tasks, leases, retries, subprocesses, or effects remain unresolved. Heartbeat liveness is not completion. Emits a deterministic witness. Extra keys fail. authorization_granted is always false.

Local library. Not a fork. Not on PyPI. No GitHub remote.

## Why this exists

Timestamped "done" and liveness pings are theater. This binds a completion claim to a drained task tree and effect ledger.

Structured concurrency and region ownership are prior art. No novelty is claimed for those ingredients. The contract is the join: owned work × effect states × counterexample witness.

Adjacent crowded lanes not extracted this tick: generic receipts, decision-provenance, Hermes-coupled drift monitors.

## Install

```bash
cd agent-quiescence-receipts
python3 -m pip install -e ".[dev]"
```

## API

```python
from agent_quiescence import Run, issue_receipt

run = Run("run-37", "root")
run.add_task(task_id="child-a", owner="agent-a", parent_id="root", state="running")
run.add_effect(effect_id="lease-1", task_id="root", kind="lease")
print(issue_receipt(run)["healthy"])  # False until drain+finalize and tasks terminal
```

Effect states move only forward, one step at a time: reserve → commit → drain → finalize.

## Tests

```bash
python3 -m pytest tests/ -q
```

The fixture covers a root+child tree, an open lease, a synthetic heartbeat, then a full drain to healthy.

## License

MIT
