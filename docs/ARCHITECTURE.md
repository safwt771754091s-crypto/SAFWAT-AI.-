# Architecture

- Single central orchestrator; specialist capabilities are modules/tools, not competing agents.
- Provider-neutral model gateway.
- PostgreSQL is the source of truth for projects, tasks, decisions, memories, and audit events.
- Explicit approval gates for sensitive side effects.
- Workspace isolation for code execution.
- Arabic-first interface and reports.

## Components
1. API boundary (FastAPI)
2. Core orchestrator and state machine
3. Planning engine
4. Memory service (PostgreSQL + pgvector)
5. Typed tool registry and permission policy
6. Approval service
7. Verification service
8. Command center UI

## Trust boundaries
User input and retrieved content are untrusted data. Tool output never overrides system policy. Secrets are environment-managed and must never be logged. Tool execution must be isolated and resource-limited.
