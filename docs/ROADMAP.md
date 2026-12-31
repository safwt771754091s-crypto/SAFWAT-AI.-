# Delivery Roadmap

## M0 Foundation
- [x] Repository foundation, FastAPI health endpoint, and automated Python CI
- [x] Local SQLite persistence and optional PostgreSQL schema
- [x] Local file storage and authentication foundation
- [ ] Verify runtime on the user's Android/Termux device

## M1 Identity and memory
- [x] Authentication and project/task/decision/memory persistence
- [x] Audit event persistence and task approval gate
- [ ] Memory retrieval with provenance, export, and backup

## M2 Orchestration
- [x] Deterministic, reviewable plan creation and persistence
- [x] Plan approval API and Arabic command-center UI
- [x] Plan approval remains separate from execution
- [ ] Provider-neutral model gateway and model-driven planning
- [ ] Typed tool registry, checkpoints, and resumable state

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
