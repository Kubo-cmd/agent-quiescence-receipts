# Changelog

## Unreleased

- Derive completion state from strictly validated tasks and effects instead of trusting supplied unresolved entries.
- Reject malformed nested fields, duplicate identifiers, broken graph references, invalid states, non-canonical ordering, and inconsistent completion flags.
- Return an independent normalized receipt from validation.
- Prevent terminal tasks from returning to active states.
- Validate parent graphs in linear time and fail closed on transitive dangling references.
- Clarify that SHA-256 witnesses provide unauthenticated integrity only.
- Add adversarial validation, coverage, package build, clean wheel-install, and static security gates.
- Remove identity-bearing package author metadata and correct repository documentation.

The stricter validator may reject receipts previously accepted despite malformed, reordered, or internally inconsistent data.

## 0.1.0

- Task tree and effect ledger with reserve/commit/drain/finalize.
- Heartbeat liveness is not completion.
- Deterministic witness. Extra keys fail.
