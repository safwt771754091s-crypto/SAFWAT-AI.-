# Delivery Roadmap

## M0 Foundation
- [x] Repository foundation, FastAPI health endpoint, and automated Python CI
- [x] Local SQLite persistence and optional PostgreSQL schema
- [x] Local file storage and authentication foundation
- [x] Verify runtime on the user's Android/Termux device (health, readiness, owner login, local SQLite)

## M1 Identity and memory
- [x] Authentication and project/task/decision/memory persistence
- [x] Audit event persistence and task approval gate
- [ ] Memory retrieval with provenance, export, and backup

## M2 Orchestration
- [x] Deterministic, reviewable plan creation and persistence
- [x] Plan approval API and Arabic command-center UI
- [x] Plan approval remains separate from execution
- [x] Provider-neutral llama.cpp gateway, authenticated local chat/status/start/stop API
- [x] One-tool-per-turn local agent runtime with an allow-listed tool registry
- [x] Typed allow-listed tool registry for isolated workspace files, Git status, tests, and system diagnostics
- [ ] Checkpoints, resumable state, and richer multi-step execution

## M2.1 Workspace inspection and safe repair proposals
- [x] Read-only Python, JSON, and JavaScript syntax audits with path and resource limits
- [x] Workspace edit proposals with source hashes, bounded diffs, owner approval, backups, and post-apply validation
- [x] Local-model repair proposal path with JSON mode and approval gate
- [ ] Reliable model-generated repairs demonstrated across representative real files

## M3 Safe execution
- [ ] Isolated workspace runner
- [ ] Git and test tools with evidence capture
- [ ] Security tests and resource limits before enabling execution

## M4 Command center
- [x] Arabic responsive UI for projects, files, tasks, decisions, memories, plans, approvals, and audit
- [ ] Agent activity and evidence browser

## M5 Hardening
- [ ] Security review and backup/restore drill
- [ ] Failure/recovery tests
- [ ] Production deployment only after explicit approval
