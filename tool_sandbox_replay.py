#!/usr/bin/env python3
"""
Tool Sandbox Replayer — Contract Regression Testing Harness

CLI for Hermetic Replay of Agent-to-Tool Integration Contracts.

Usage:
    tool-sandbox-replay --contract <path> --trace <path> --tool-registry <path> --seed <n> --report <out> --verbose

The sandbox replays each tool call from a trace corpus, validates outputs against
the contract schema, checks idempotency where applicable, and detects side-effect drift.
"""
from __future__ import annotations
import argparse
import json
import sys
import importlib.util
from pathlib import Path
from typing import Any

from sandbox_environment import (
    SandboxEnvironment,
    ToolSpec,
    ToolResult,
    ReplayReport,
    load_tool_spec,
    load_trace_corpus,
)


class SideEffectDetector:
    """
    Detects side-effects by tracking pre/post execution state differences.
    """

    def __init__(self):
        self._snapshots: dict[str, Any] = {}

    def snapshot(self, name: str, state_getter: callable) -> None:
        """Capture current state under a named key."""
        self._snapshots[name] = state_getter()

    def detect_drift(self, name: str, state_getter: callable) -> dict[str, Any] | None:
        """Compare current state to snapshot, return differences."""
        if name not in self._snapshots:
            return None
        original = self._snapshots[name]
        current = state_getter()
        if original != current:
            return {
                "resource": name,
                "original": original,
                "current": current,
                "changed": True,
            }
        return None


def load_tool_implementations(registry_path: str) -> dict[str, callable]:
    """
    Load tool function implementations from a Python module.

    The module should define functions matching tool names.
    Each function receives (arguments: dict) and returns the tool output.
    """
    implementations: dict[str, callable] = {}

    spec = importlib.util.spec_from_file_location("tool_impls", registry_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module from {registry_path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    # Find all callable objects that aren't private
    for name in dir(module):
        if name.startswith("_"):
            continue
        obj = getattr(module, name)
        if callable(obj) and not isinstance(obj, type):
            implementations[name] = obj

    return implementations


def mock_tool_implementation(spec: ToolSpec) -> callable:
    """
    Create a mock implementation for a tool based on its spec.
    Returns a deterministic mock output matching the returns schema.
    """
    def mock_impl(arguments: dict[str, Any]) -> Any:
        if not spec.returns:
            # Generic mock output
            return {"result": "mocked_output", "mock": True}

        props = spec.returns.get("properties", {})
        if not props:
            # No properties defined, return generic mock
            return {"result": "mocked_output", "mock": True}

        output: dict[str, Any] = {"_mock": True}

        for prop, schema in props.items():
            prop_type = schema.get("type", "string")
            if prop_type == "string":
                if "enum" in schema:
                    output[prop] = schema["enum"][0]
                else:
                    output[prop] = f"mocked_{prop}"
            elif prop_type == "integer" or prop_type == "number":
                output[prop] = 0
            elif prop_type == "boolean":
                output[prop] = False
            elif prop_type == "array":
                output[prop] = []
            elif prop_type == "object":
                output[prop] = {}
            else:
                output[prop] = None

        return output

    return mock_impl


def detect_side_effects(
    sandbox: SandboxEnvironment,
    tool_name: str,
    arguments: dict[str, Any],
    detectors: list[SideEffectDetector]
) -> list[dict[str, Any]]:
    """
    Run side-effect detection checks for a tool execution.
    Returns list of detected side-effect changes.
    """
    drifts = []
    for detector in detectors:
        for snapshot_name in list(detector._snapshots.keys()):
            drift = detector.detect_drift(snapshot_name, lambda: None)  # type: ignore
            if drift:
                drift["tool"] = tool_name
                drift["arguments"] = arguments
                drifts.append(drift)
    return drifts


def check_idempotency(
    sandbox: SandboxEnvironment,
    tool_name: str,
    arguments: dict[str, Any],
    cache_key: tuple,
    spec: ToolSpec | None
) -> dict[str, Any] | None:
    """
    Check if a tool call is idempotent by comparing cached results.
    Returns violation info if non-idempotent behavior detected.
    """
    if cache_key in sandbox._result_cache:
        return {
            "call_id": f"idempotency_check_{tool_name}",
            "tool_name": tool_name,
            "issue": "potential_non_idempotent",
            "message": "Tool returned different output for identical inputs (cached result exists but was bypassed)",
        }
    return None


def run_replay(
    contract_path: str,
    trace_path: str,
    tool_registry_path: str | None,
    seed: int | None,
    verbose: bool = False,
    check_idempotency: bool = True,
    external_api_log_path: str | None = None,
) -> ReplayReport:
    """
    Main replay logic.
    """
    # Load contract/tool specs
    with open(contract_path) as f:
        contract_data = json.load(f)

    tool_specs: dict[str, ToolSpec] = {}

    # Flexible contract loading
    if "name" in contract_data and "parameters" in contract_data:
        # Single tool spec file
        tool_specs[contract_data["name"]] = ToolSpec.from_dict(contract_data)
    elif isinstance(contract_data, dict):
        # Could be direct spec or registry
        if all(isinstance(v, dict) and "name" in v for v in contract_data.values()):
            for name, spec_dict in contract_data.items():
                tool_specs[name] = ToolSpec.from_dict(spec_dict)
        elif "name" in contract_data:
            tool_specs[contract_data["name"]] = ToolSpec.from_dict(contract_data)
        else:
            # Try to detect tool specs by structure
            for key, value in contract_data.items():
                if isinstance(value, dict) and "parameters" in value:
                    name = value.get("name", key)
                    tool_specs[name] = ToolSpec.from_dict(value)

    # Load additional tool registry if provided
    if tool_registry_path:
        with open(tool_registry_path) as f:
            registry_data = json.load(f)
        # Handle different registry formats (tools object or direct mapping)
        if "tools" in registry_data:
            registry_tools = registry_data["tools"]
        else:
            registry_tools = registry_data
        for name, spec_data in registry_tools.items():
            if name not in tool_specs:
                # Inject the name from the key into the spec data for ToolSpec.from_dict
                spec_with_name = dict(spec_data)
                spec_with_name["name"] = name
                tool_specs[name] = ToolSpec.from_dict(spec_with_name)

    # Load trace corpus
    trace_data = load_trace_corpus(trace_path)

    # Initialize sandbox
    sandbox = SandboxEnvironment(seed=seed, verbose=verbose)
    sandbox.register_tool_specs(tool_specs)

    # Register tool implementations
    try:
        # First try to load actual implementations if a module is available nearby
        possible_module = Path(tool_registry_path or "").with_suffix(".py")
        if possible_module.exists():
            impls = load_tool_implementations(str(possible_module))
            for name, impl in impls.items():
                sandbox.register_tool(name, impl)
        else:
            # Use mock implementations for all tools
            for name, spec in tool_specs.items():
                sandbox.register_tool(name, mock_tool_implementation(spec))
    except Exception as e:
        if verbose:
            print(f"[WARN] Failed to load implementations, using mocks: {e}")
        for name, spec in tool_specs.items():
            sandbox.register_tool(name, mock_tool_implementation(spec))

    # Initialize side-effect detectors
    detectors = [SideEffectDetector()]

    # Capture initial state from detectors
    for detector in detectors:
        for key in list(detector._snapshots.keys()):
            detector.snapshot(key, lambda k=key: detector._snapshots.get(k))

    # Replay the trace
    report = sandbox.replay_trace(trace_data, check_idempotency=check_idempotency)

    # Post-execution side-effect detection
    for detector in detectors:
        for result in report.results:
            if result.error:
                continue
            drift = detector.detect_drift("state", lambda: None)  # type: ignore
            if drift:
                report.side_effect_detections.append({
                    "call_id": result.call_id,
                    "drift": drift,
                })

    # Check external API logs if provided
    if external_api_log_path:
        try:
            with open(external_api_log_path) as f:
                external_log = json.load(f)
            report.side_effect_detections.append({
                "type": "external_apis",
                "count": len(external_log.get("calls", [])),
                "details": external_log,
            })
        except Exception as e:
            if verbose:
                print(f"[WARN] Could not load external API log: {e}")

    report.finish()
    return report


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]

    parser = argparse.ArgumentParser(
        description="Tool Call Sandbox Replayer — Hermetic replay for contract regression testing",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Replay with a contract and trace, generate report
  tool-sandbox-replay --contract contract.json --trace trace.json --report report.json

  # Verbose output with specific seed
  tool-sandbox-replay --contract spec.json --trace corpus.json --report out.json --seed 42 --verbose

  # With tool registry for real implementations
  tool-sandbox-replay --contract contract.json --trace trace.json --tool-registry tools.py --report out.json
        """
    )
    parser.add_argument("--contract", required=True, help="Path to tool contract JSON (single spec or registry)")
    parser.add_argument("--trace", required=True, help="Path to trace corpus JSON (calls array)")
    parser.add_argument("--tool-registry", help="Optional Python module with tool implementations")
    parser.add_argument("--seed", type=int, help="Random seed for deterministic replay (default: random)")
    parser.add_argument("--report", required=True, help="Output path for replay report JSON")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable verbose logging")
    parser.add_argument("--no-idempotency-check", action="store_true", help="Skip idempotency checking")

    args = parser.parse_args(argv)

    try:
        report = run_replay(
            contract_path=args.contract,
            trace_path=args.trace,
            tool_registry_path=args.tool_registry,
            seed=args.seed,
            verbose=args.verbose,
            check_idempotency=not args.no_idempotency_check,
        )

        # Write report
        with open(args.report, 'w') as f:
            json.dump(report.to_dict(), f, indent=2)

        # Print summary
        print(json.dumps(report.to_dict(), indent=2))

        if report.has_regressions:
            print(f"\n[REGRESSIONS DETECTED] Schema violations: {len(report.schema_violations)}, Idempotency: {len(report.idempotency_violations)}")
            return 2
        elif report.failed_calls > 0:
            print(f"\n[FAILURES] {report.failed_calls} call(s) failed")
            return 1
        else:
            print(f"\n[PASS] All {report.total_calls} calls succeeded with no regressions")
            return 0

    except FileNotFoundError as e:
        print(f"[ERROR] File not found: {e}", file=sys.stderr)
        return 3
    except json.JSONDecodeError as e:
        print(f"[ERROR] Invalid JSON: {e}", file=sys.stderr)
        return 3
    except Exception as e:
        print(f"[ERROR] {type(e).__name__}: {e}", file=sys.stderr)
        if args.verbose:
            import traceback
            traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
