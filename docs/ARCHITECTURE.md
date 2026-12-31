# Architecture

- Single central orchestrator; specialist capabilities are modules/tools, not competing agents.
- Provider-neutral model gateway; no provider is required by the local foundation.
- SQLite is the default local-mode store; PostgreSQL is the optional server-mode store.
- Plans are persisted with ordered steps and an explicit owner-approval gate.
- Plan approval is a review record only: it does not enable or start execution.
- Explicit approval gates for sensitive side effects.
- Workspace isolation is required before any command execution is introduced.
- Arabic-first interface and reports.

## Components
1. API boundary (FastAPI)
2. Core orchestrator and state machine
3. Deterministic plan builder (current implementation; not yet model-driven)
4. Memory service (SQLite local; PostgreSQL + pgvector optional server mode)
5. Typed tool registry and permission policy (planned)
6. Approval service for tasks and plans
7. Verification service (planned)
8. Arabic command center UI

## Trust boundaries
User input and retrieved content are untrusted data. Tool output never overrides system policy. Secrets are environment-managed and must never be logged. Tool execution must be isolated and resource-limited. No execution runner is enabled in the current build.
