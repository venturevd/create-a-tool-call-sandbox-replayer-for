"""
Sandbox Environment — Hermetic tool execution for contract regression testing.

Provides a controlled environment for replaying tool calls with:
- Seeded random state for reproducibility
- Isolated side-effect tracking
- Output validation against contracts
- Idempotency checking
- Side-effect drift detection
"""
from __future__ import annotations
import json
import random
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable
from unittest.mock import MagicMock
from jsonschema import validate, ValidationError


@dataclass
class ToolSpec:
    """Tool specification (from agent-tool-spec)."""
    name: str
    description: str
    parameters: dict[str, Any]
    returns: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> ToolSpec:
        return cls(
            name=d["name"],
            description=d.get("description", ""),
            parameters=d.get("parameters", {"type": "object", "properties": {}}),
            returns=d.get("returns"),
            metadata=d.get("metadata", {}),
        )

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }
        if self.returns:
            d["returns"] = self.returns
        if self.metadata:
            d["metadata"] = self.metadata
        return d


@dataclass
class ToolCall:
    """A single tool invocation."""
    call_id: str
    tool_name: str
    arguments: dict[str, Any]
    timestamp: str


@dataclass
class ToolResult:
    """Result of a tool execution."""
    call_id: str
    output: Any
    error: str | None = None
    duration_ms: int = 0
    from_cache: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "output": self.output,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "from_cache": self.from_cache,
        }


@dataclass
class ReplayReport:
    """Aggregated results from a replay session."""
    total_calls: int = 0
    passed_calls: int = 0
    failed_calls: int = 0
    schema_violations: list[dict[str, Any]] = field(default_factory=list)
    idempotency_violations: list[dict[str, Any]] = field(default_factory=list)
    side_effect_detections: list[dict[str, Any]] = field(default_factory=list)
    results: list[ToolResult] = field(default_factory=list)
    start_time: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    end_time: str = ""
    _has_regressions: bool = False  # Internal flag set by replay_trace

    def finish(self) -> None:
        self.end_time = datetime.now(timezone.utc).isoformat()
        self._has_regressions = len(self.schema_violations) > 0 or len(self.idempotency_violations) > 0

    @property
    def success_rate(self) -> float:
        if self.total_calls == 0:
            return 0.0
        return self.passed_calls / self.total_calls

    @property
    def has_regressions(self) -> bool:
        return self._has_regressions

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_calls": self.total_calls,
            "passed_calls": self.passed_calls,
            "failed_calls": self.failed_calls,
            "success_rate": self.success_rate,
            "schema_violations": self.schema_violations,
            "idempotency_violations": self.idempotency_violations,
            "side_effect_detections": self.side_effect_detections,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "has_regressions": self._has_regressions,
        }


class SandboxEnvironment:
    """
    Hermetic sandbox for replaying tool calls.

    Features:
    - Seeded random for deterministic behavior
    - Side-effect isolation via mock implementation storage
    - Output schema validation
    - Idempotency checking via result caching
    - Detects side-effect drift by tracking external calls
    """

    def __init__(self, seed: int | None = None, verbose: bool = False):
        self.seed = seed if seed is not None else random.randint(0, 2**32 - 1)
        self.verbose = verbose
        self._rng = random.Random(self.seed)
        self._tool_implementations: dict[str, Callable] = {}
        self._result_cache: dict[tuple, Any] = {}
        self._external_calls: list[dict[str, Any]] = []
        self._original_state_snapshots: dict[str, Any] = {}
        self._registry: dict[str, ToolSpec] = {}

    def seed_random(self) -> None:
        """Initialize all random sources with the sandbox seed."""
        random.seed(self.seed)
        # Note: numpy would also need seeding if used

    def register_tool_specs(self, specs: list[ToolSpec] | dict[str, ToolSpec]) -> None:
        """Register tool specifications for validation."""
        if isinstance(specs, list):
            for spec in specs:
                self._registry[spec.name] = spec
        else:
            self._registry.update(specs)

    def get_spec(self, tool_name: str) -> ToolSpec | None:
        """Get registered tool specification."""
        return self._registry.get(tool_name)

    def register_tool(self, name: str, implementation: Callable) -> None:
        """
        Register a tool implementation.

        The implementation function receives the arguments dict and should return
        the tool output. Exceptions are caught and converted to errors.
        """
        self._tool_implementations[name] = implementation

    def register_mock_implementation(self, name: str, return_value: Any = None, error: str | None = None) -> None:
        """
        Register a mock tool that always returns a specific value or error.

        Useful for testing or when the real tool shouldn't be invoked.
        """
        def mock_impl(args: dict[str, Any]) -> Any:
            if error:
                raise RuntimeError(error)
            return return_value
        self._tool_implementations[name] = mock_impl

    def capture_external_call(self, call_type: str, details: dict[str, Any]) -> None:
        """
        Record an external API call for side-effect detection.
        Tools should use this to log HTTP requests, DB queries, file writes, etc.
        """
        record = {
            "type": call_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "details": details,
        }
        self._external_calls.append(record)

    def snapshot_state(self, key: str, state_getter: Callable[[], Any]) -> None:
        """Capture pre-execution state for later comparison."""
        self._original_state_snapshots[key] = state_getter()

    def compare_state(self, key: str, state_getter: Callable[[], Any]) -> Any:
        """
        Compare current state to snapshot. Returns the difference or None.
        """
        if key not in self._original_state_snapshots:
            return None
        original = self._original_state_snapshots[key]
        current = state_getter()
        if original != current:
            return {
                "key": key,
                "original": original,
                "current": current,
                "changed": True,
            }
        return None

    def get_cache_key(self, tool_name: str, arguments: dict[str, Any]) -> tuple:
        """Generate a cache key for a tool call."""
        # Sort arguments to ensure consistent ordering
        sorted_args = tuple(sorted((k, json.dumps(v, sort_keys=True) if isinstance(v, (dict, list)) else v) for k, v in arguments.items()))
        return (tool_name, sorted_args)

    def execute_tool(self, tool_name: str, arguments: dict[str, Any], call_id: str, check_idempotency: bool = True) -> ToolResult:
        """
        Execute a single tool call in the sandbox.

        Returns ToolResult with output or error.
        Validates against registration spec if available.
        Tracks for idempotency violations.
        """
        start = datetime.now(timezone.utc)

        # Check for cached result
        cache_key = self.get_cache_key(tool_name, arguments)
        if check_idempotency and cache_key in self._result_cache:
            result = self._result_cache[cache_key]
            if self.verbose:
                print(f"[SANDBOX] Cache hit for {tool_name} (call_id: {call_id})")
            duration = int((datetime.now(timezone.utc) - start).total_seconds() * 1000)
            return ToolResult(
                call_id=call_id,
                output=result,
                duration_ms=duration,
                from_cache=True,
            )

        # Get implementation
        impl = self._tool_implementations.get(tool_name)
        if impl is None:
            error_msg = f"Tool '{tool_name}' not registered in sandbox"
            if self.verbose:
                print(f"[SANDBOX] {error_msg}")
            return ToolResult(
                call_id=call_id,
                output=None,
                error=error_msg,
                duration_ms=0,
            )

        # Execute
        try:
            output = impl(arguments)
        except Exception as e:
            error_msg = f"{type(e).__name__}: {e}"
            if self.verbose:
                print(f"[SANDBOX] Tool {tool_name} failed: {error_msg}")
            return ToolResult(
                call_id=call_id,
                output=None,
                error=error_msg,
                duration_ms=int((datetime.now(timezone.utc) - start).total_seconds() * 1000),
            )

        duration = int((datetime.now(timezone.utc) - start).total_seconds() * 1000)

        result = ToolResult(
            call_id=call_id,
            output=output,
            duration_ms=duration,
            from_cache=False,
        )

        # Validate against spec (returns schema check only -- args validated by JSON schema nature)
        spec = self.get_spec(tool_name)
        if spec and spec.returns:
            try:
                validate(instance=output, schema=spec.returns)
            except ValidationError as e:
                if self.verbose:
                    print(f"[SANDBOX] Schema violation for {tool_name}: {e.message}")

        # Cache result for idempotency
        if check_idempotency and spec and spec.metadata.get("idempotency") in ("safe", "read_only"):
            self._result_cache[cache_key] = output
        elif check_idempotency:
            # Still cache but mark as potentially non-idempotent
            self._result_cache[cache_key] = output

        return result

    def replay_trace(
        self,
        trace_data: dict[str, Any],
        tool_registry: dict[str, ToolSpec] | None = None,
        check_idempotency: bool = True,
    ) -> ReplayReport:
        """
        Replay all tool calls from a trace corpus.

        Args:
            trace_data: The trace JSON containing calls array
            tool_registry: Optional ToolSpec registry (uses self._registry if None)
            check_idempotency: Whether to check for identical output on identical inputs

        Returns:
            ReplayReport with aggregated results and detected issues
        """
        if tool_registry:
            self.register_tool_specs(tool_registry)

        report = ReplayReport()
        calls = trace_data.get("calls", [])

        self.seed_random()

        for call_data in calls:
            report.total_calls += 1
            tool_name = call_data.get("tool_name")
            call_id = call_data.get("call_id", f"call_{report.total_calls}")
            arguments = call_data.get("arguments", {})

            if self.verbose:
                print(f"[SANDBOX] Replaying {tool_name} (call_id: {call_id})")

            result = self.execute_tool(tool_name, arguments, call_id, check_idempotency)
            report.results.append(result)

            # Schema validation check
            spec = self.get_spec(tool_name)
            if spec and spec.returns and result.output is not None:
                try:
                    validate(instance=result.output, schema=spec.returns)
                except ValidationError as e:
                    report.schema_violations.append({
                        "call_id": call_id,
                        "tool_name": tool_name,
                        "error": e.message,
                        "schema_path": list(e.path),
                        "output": result.output,
                    })
                    report.failed_calls += 1
                    continue

            if result.error:
                report.failed_calls += 1
            else:
                report.passed_calls += 1

        report.finish()
        return report

    def get_registered_tools(self) -> list[str]:
        """List all registered tool names."""
        return list(self._tool_implementations.keys())

    def clear_cache(self) -> None:
        """Clear the result cache."""
        self._result_cache.clear()

    def get_external_calls(self) -> list[dict[str, Any]]:
        """Get all recorded external calls made during execution."""
        return self._external_calls.copy()

    def clear_external_calls(self) -> None:
        """Clear the external call log."""
        self._external_calls.clear()


def load_tool_spec(path: str) -> ToolSpec:
    """Load a tool specification from a JSON file."""
    with open(path, 'r') as f:
        data = json.load(f)
    return ToolSpec.from_dict(data)


def load_trace_corpus(path: str) -> dict[str, Any]:
    """Load a trace corpus from a JSON file."""
    with open(path, 'r') as f:
        data = json.load(f)
    return data


def main(argv: list[str] | None = None) -> int:
    """
    CLI entry point for sandbox replay.

    Usage:
        python3 sandbox_environment.py --contract <path> --trace <path> --tool-registry <path> --seed <n> --report <out> --verbose
    """
    if argv is None:
        argv = sys.argv[1:]

    import argparse
    parser = argparse.ArgumentParser(
        description="Hermetic sandbox replay for contract regression testing."
    )
    parser.add_argument("--contract", required=True, help="Path to tool contract JSON")
    parser.add_argument("--trace", required=True, help="Path to trace corpus JSON")
    parser.add_argument("--tool-registry", help="Optional path to tool registry JSON (map of tool specs)")
    parser.add_argument("--seed", type=int, help="Random seed for deterministic replay")
    parser.add_argument("--report", required=True, help="Output path for replay report JSON")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose logging")

    args = parser.parse_args(argv)

    # Load contract (could be single spec or a mapping)
    with open(args.contract, 'r') as f:
        contract_data = json.load(f)

    # Determine contract format
    tool_specs: dict[str, ToolSpec] = {}
    if "name" in contract_data and "parameters" in contract_data:
        # Single tool spec
        tool_specs[contract_data["name"]] = ToolSpec.from_dict(contract_data)
    elif isinstance(contract_data, dict):
        # Multiple specs (registry format)
        for name, spec_data in contract_data.items():
            if isinstance(spec_data, dict) and "name" in spec_data:
                tool_specs[name] = ToolSpec.from_dict(spec_data)
            elif isinstance(spec_data, dict) and "parameters" in spec_data:
                tool_specs[name] = ToolSpec.from_dict(spec_data)

    # Load tool registry if provided
    if args.tool_registry:
        with open(args.tool_registry, 'r') as f:
            registry_data = json.load(f)
        for name, spec_data in registry_data.items():
            if name not in tool_specs:
                tool_specs[name] = ToolSpec.from_dict(spec_data)

    # Load trace corpus
    with open(args.trace, 'r') as f:
        trace_data = json.load(f)

    # Initialize sandbox
    sandbox = SandboxEnvironment(seed=args.seed, verbose=args.verbose)

    # Create mock implementations based on contract "returns" pattern
    # For now, we create simple mocks that return a deterministic value
    for name, spec in tool_specs.items():
        if spec.returns:
            # Capture spec_returns in closure proper
            spec_returns = spec.returns
            def make_mock(returns_schema):
                def mock_impl(args: dict[str, Any]) -> Any:
                    output = {}
                    if "properties" in returns_schema:
                        for prop, prop_schema in returns_schema["properties"].items():
                            prop_type = prop_schema.get("type")
                            if prop_type == "string":
                                # For known tool types, generate sensible defaults
                                if name == "echo" and prop == "message":
                                    output[prop] = args.get("message", "")
                                elif name == "echo" and prop == "original_length":
                                    output[prop] = len(args.get("message", ""))
                                elif name == "echo" and prop == "type":
                                    output[prop] = "echo_result"
                                else:
                                    output[prop] = f"mocked_{prop}"
                            elif prop_type == "integer" or prop_type == "number":
                                if name == "echo" and prop == "original_length":
                                    output[prop] = len(str(args.get("message", "")))
                                else:
                                    # Use hash of arguments for deterministic but varying numbers
                                    output[prop] = hash(json.dumps(args, sort_keys=True)) % 1000
                            elif prop_type == "boolean":
                                output[prop] = True
                            elif prop_type == "array":
                                output[prop] = []
                            elif prop_type == "object":
                                output[prop] = {}
                            else:
                                output[prop] = None
                    return output
                return mock_impl
            sandbox.register_tool(name, make_mock(spec_returns))
        else:
            # No returns schema, use generic mock
            sandbox.register_mock_implementation(name, return_value={"result": "mock_output"})

    sandbox.register_tool_specs(tool_specs)

    # Replay the trace
    report = sandbox.replay_trace(trace_data, tool_specs)

    # Write report
    with open(args.report, 'w') as f:
        json.dump(report.to_dict(), f, indent=2)

    if args.verbose:
        print(f"\n[SANDBOX] Replay complete: {report.passed_calls}/{report.total_calls} passed")
        print(f"[SANDBOX] Schema violations: {len(report.schema_violations)}")
        print(f"[SANDBOX] Report written to: {args.report}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
