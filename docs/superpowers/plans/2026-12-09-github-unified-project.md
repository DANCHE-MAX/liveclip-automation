# Unified Liveclip GitHub Project Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Publish the four existing modules as one private repository with a unified command entry and deployment guide.

**Architecture:** Isolated, source-only publication snapshot. Preserve existing module contracts and operational guards; a thin CLI delegates explicit commands and reads status without starting work.

**Tech Stack:** Python 3.12, Temporal, FFmpeg, existing Feishu CLI and Qianchuan credential bridge, GitHub.

**Spec:** docs/superpowers/specs/2026-12-09-github-unified-project-design.md

## Global Constraints

- Private repository; no operational data, credentials, logs, receipts or media.
- No production restart, paid requests, download, message send, platform write or cleanup during validation.
- Keep automation-3 PAUSED and retain all existing queue/receipt identities.

## Review Focus

- Fresh checkout: missing config or queue must be reported unconfigured, never auto-enabled.
- CLI dispatch: reject unknown commands and preserve the existing module's arguments.
- Status: malformed JSON/SQLite must report unknown rather than zero or success.
- Packaging: runtime directories, credentials and virtual environments must be excluded.
- Deployment: macOS/GUI and external credential dependencies must be explicit.

### Task 1: Isolated source snapshot and publication boundary

**Files:** source-only copy of liveclip/, scripts/, tests/, dependency declarations; new .gitignore and config/*.example.json.

- [ ] Inventory dependencies and create an isolated, new Git repository (source repo has no commits, so no worktree base exists).
- [ ] Copy a reviewed allowlist; preserve module code and keep real configs excluded.
- [ ] Verify the snapshot has no runtime databases, media, secrets or browser profiles.

### Task 2: Unified CLI and packaging

**Files:** liveclip/project_cli.py, liveclip/__main__.py, pyproject.toml, tests/test_project_cli.py.

**Interfaces:** main(argv=None) -> int; status reads local queue/config only; explicit dispatch invokes original module/script through the active Python interpreter.

- [ ] Write failing tests for all four module command mappings, read-only missing/corrupt status, rejected commands and argument forwarding.
- [ ] Run those tests and observe failure before implementation.
- [ ] Implement help/status/explicit delegation with no automatic operational actions.
- [ ] Run CLI tests, package-build validation and representative four-module regression tests.

### Task 3: Documentation and offline CI

**Files:** README.md, docs/deployment.md, docs/architecture.md, docs/configuration.md, .github/workflows/tests.yml.

- [ ] Describe four capabilities and real limitations in a short business-facing README.
- [ ] Document install, external adapters, safe initial configuration, independent services and existing SOP links.
- [ ] Add offline CI that cannot start paid or platform actions.
- [ ] Run broad offline regression tests from the isolated snapshot and record exact results.

### Task 4: Private GitHub publication and verification

**Files:** local publication report outside the release tree.

- [ ] Scan exact staged tree for credentials and prohibited runtime content.
- [ ] Commit reviewed files, create the private repository using available official tooling, and push.
- [ ] Independently read back repository privacy, default branch and exact commit SHA.
- [ ] Verify production pause/config/queues remain unchanged and report repository URL plus test limitations.
