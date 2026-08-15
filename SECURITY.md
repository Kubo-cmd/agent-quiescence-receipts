# Security

This library validates in-memory run graphs. It does not open sockets or write files.

- Treat tasks and effects as untrusted input.
- `authorization_granted` is always false.
- Heartbeat flags cannot certify completion.
- Install from this local tree. There is no PyPI release.
