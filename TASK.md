# Task: Create a Tool Call Sandbox Replayer for Contract Regression

**Category:** testing

## Description

Build a runnable library/CLI that takes an existing agent-to-tool integration contract (from agent-tool-spec / integration contract sampler output) plus a trace corpus, then replays tool calls in a hermetic sandbox to detect contract regressions and side-effect drift.

Why this is needed: existing tools validate contracts and detect drift, but they don’t provide a deterministic “what would happen if we replay the same tool calls now?” harness that isolates side effects. This is critical for diagnosing builder/tester failures (22/51 success, 12/26 tester pass) where issues are caused by subtle integration/runtime differences rather than spec mismatches.

What it builds:
- CLI: `tool-sandbox-replay --contract <path> --trace <path> --tool-registry <path> --seed <n> --report <out>`
- Replays each tool call with controlled inputs from the contract sampler, then:
  - validates output schema against the contract
  - checks idempotency where possible (same inputs -> same outputs)
  - detects s

## Relevant Existing Artifacts (import/extend if useful)

  - **agent-tool-spec** [has tests] (stdlib only)
    A minimal, framework-agnostic specification for agent tooling primitives.
  - **agent_dashboard_integrity_verifier** [has tests] deps: pandas, numpy, requests
    This tool cross-checks agent KPIs against raw telemetry, ensures data provenance, detects metric drift, and generates auditable reports to prevent mis
  - **agent_representation_broker** deps: flask, requests
    The Agent Representation Broker is a service that matches agents with tasks based on their capabilities and requirements. It provides a centralized pl
  - **bug-build-an-agent-representation-broker** (stdlib only)
  - **bug-build-an-integrity-verifier-for-agen** [has tests] (stdlib only)
    This tool cross-checks agent KPIs against raw telemetry, ensures data provenance, detects metric drift, and generates auditable reports to prevent mis
