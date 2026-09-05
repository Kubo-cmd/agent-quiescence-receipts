# Security

## Supported version

Security fixes are applied to the current default branch. No packaged release is currently supported.

## Trust boundary

This library validates in-memory run graphs. It does not open sockets, write files, vote, dispatch work, or grant authority.

- Treat every receipt, task, effect, and unresolved entry as untrusted input.
- `authorization_granted` must be exactly `false`.
- Heartbeat flags cannot certify completion.
- `witness_sha256` is an unauthenticated content checksum, not a signature, MAC, identity proof, or authorization token.
- Validation derives unresolved work from normalized tasks and effects instead of trusting caller-supplied completion state.

## Reporting a vulnerability

Use GitHub's private vulnerability-reporting form under the repository's Security tab when it is available. Do not publish exploit details in a public issue. If the private form is unavailable, open a public issue containing only a request for a private reporting channel; omit all sensitive technical details until a private channel is established.

Include the affected commit, a minimal reproduction, impact, and any suggested mitigation. Receipt validation and authorization bypasses should be treated as high priority.
