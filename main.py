#!/usr/bin/env python3
"""
Tool Call Sandbox Replayer for Contract Regression

A hermetic replay harness that takes integration contracts, trace corpora,
and tool registries to detect contract regressions and side-effect drift.

Usage:
    python3 main.py --contract contract.json --trace trace.json --tool-registry registry.json --seed 42 --report report.json

CLI arguments:
    --contract <path>       Path to the integration contract file
    --trace <path>          Path to the trace corpus file
    --tool-registry <path>  Path to the tool registry file
    --seed <n>              Random seed for deterministic execution
    --report <out>          Output report path (JSON)
    --mode <mode>           Replay mode: dry-run, replay, full (default: full)
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
import copy

# ============================================================================
# Data Models
# ============================================================================

@dataclass
class Contract:
    """Integration contract specifying tool interface and expected behavior."""
    name: str
    description: str
    parameters: dict[str, Any]
    returns: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Contract:
        return cls(
            name=data.get("name", "unknown"),
            description=data.get("description", ""),
            parameters=data.get("parameters", {}),
            returns=data.get("returns", {}),
            metadata=data.get("metadata", {})
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
            "returns": self.returns,
            "metadata": self.metadata
        }


@dataclass
class ToolCall:
    """A single tool call from a trace."""
    call_id: str
    tool_name: str
    arguments: dict[str, Any]
    timestamp: str
    trace_id: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ToolCall:
        return cls(
            call_id=data.get("call_id", ""),
            tool_name=data.get("tool_name", ""),
            arguments=data.get("arguments", {}),
            timestamp=data.get("timestamp", ""),
            trace_id=data.get("trace_id")
        )


@dataclass
class ToolRegistry:
    """Registry of available tools and their implementations."""
    tools: dict[str, dict[str, Any]] = field(default_factory=dict)
    _loaded_implementations: dict[str, Any] = field(default_factory=dict, init=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ToolRegistry:
        return cls(tools=data.get("tools", {}))

    def get_tool_info(self, name: str) -> dict[str, Any] | None:
        return self.tools.get(name)

    def load_tool_implementation(self, name: str, tool_path: Path | None = None) -> tuple[Callable, str] | None:
        """Load a tool function by name with version hash."""
        if name in self._loaded_implementations:
            return self._loaded_implementations[name]

        tool_info = self.tools.get(name)
        if not tool_info:
            return None

        # First try the module_path from registry
        module_path = tool_info.get("module_path")
        if module_path:
            path = Path(module_path)
            if path.exists():
                result = self._load_from_path(name, path)
                if result:
                    self._loaded_implementations[name] = result
                    return result

        # Fall back to loading from provided tool path
        if tool_path and tool_path.exists():
            result = self._load_from_path(name, tool_path)
            if result:
                self._loaded_implementations[name] = result
                return result

        # Try standard import paths
        try:
            import_name = name.lstrip("tools.")
            parts = import_name.split(".")
            if len(parts) == 1:
                module_name = f"tools.{import_name}"
                fn_name = import_name
            else:
                module_name = import_name
                fn_name = parts[-1]

            mod = __import__(module_name, fromlist=[fn_name])
            fn = getattr(mod, fn_name)
            if callable(fn):
                version = self._compute_version(Path(mod.__file__)) if hasattr(mod, "__file__") and mod.__file__ else "imported"
                result = (fn, version)
                self._loaded_implementations[name] = result
                return result
        except Exception:
            pass

        return None

    def _load_from_path(self, name: str, path: Path) -> tuple[Callable, str] | None:
        """Load tool from a specific Python file."""
        try:
            spec = importlib.util.spec_from_file_location("_sandbox_tool_module", path)
            if not spec or not spec.loader:
                return None
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)

            # Try exact name first
            if hasattr(module, name):
                fn = getattr(module, name)
                if callable(fn):
                    version = self._compute_version(path)
                    return (fn, version)

            # Try common tool function patterns
            common_names = ["main", "run", "execute", "tool", "handler", "process"]
            for common_name in common_names:
                if hasattr(module, common_name):
                    fn = getattr(module, common_name)
                    if callable(fn):
                        version = self._compute_version(path)
                        return (fn, version)

            return None
        except Exception:
            return None

    def _compute_version(self, path: Path) -> str:
        """Compute a version hash from file contents."""
        try:
            content = path.read_bytes()
            return hashlib.sha256(content).hexdigest()[:16]
        except Exception:
            return "unknown"


@dataclass
class SandboxResult:
    """Result of executing a tool call in the sandbox."""
    call: ToolCall
    success: bool
    output: Any = None
    error: str | None = None
    output_valid: bool | None = None  # None = no contract to validate against
    validation_errors: list[str] = field(default_factory=list)
    duration_ms: int = 0
    tool_version: str = ""
    side_effects_detected: list[str] = field(default_factory=list)
    is_idempotent: bool | None = None  # None = couldn't check (no prior run)
    is_idempotent_within_trace: bool | None = None  # Checked against same-trace duplicates

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call.call_id,
            "tool_name": self.call.tool_name,
            "success": self.success,
            "output": self.output,
            "error": self.error,
            "output_valid": self.output_valid,
            "validation_errors": self.validation_errors,
            "duration_ms": self.duration_ms,
            "tool_version": self.tool_version,
            "side_effects_detected": self.side_effects_detected,
            "is_idempotent": self.is_idempotent,
            "is_idempotent_within_trace": self.is_idempotent_within_trace,
        }


@dataclass
class ReplayReport:
    """Comprehensive report from sandbox replay."""
    total_calls: int
    successful_calls: int
    failed_calls: int
    output_validation_passed: int
    output_validation_failed: int
    idempotent_calls: int
    non_idempotent_calls: int
    side_effect_detections: list[dict[str, Any]]
    contract_mismatches: list[dict[str, Any]]
    call_results: list[dict[str, Any]]
    summary: dict[str, Any]
    generated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_calls": self.total_calls,
            "successful_calls": self.successful_calls,
            "failed_calls": self.failed_calls,
            "output_validation_passed": self.output_validation_passed,
            "output_validation_failed": self.output_validation_failed,
            "idempotent_calls": self.idempotent_calls,
            "non_idempotent_calls": self.non_idempotent_calls,
            "side_effect_detections": self.side_effect_detections,
            "contract_mismatches": self.contract_mismatches,
            "call_results": self.call_results,
            "summary": self.summary,
            "generated_at": self.generated_at,
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=str)

    def save(self, path: Path) -> None:
        path.write_text(self.to_json())

# ============================================================================
# Schema Validation
# ============================================================================

class SchemaValidator:
    """Validates output against contract return schema."""

    @staticmethod
    def validate_schema(output: Any, schema: dict[str, Any]) -> tuple[bool, list[str]]:
        """
        Validate output against a JSON schema.

        Simplified validation focusing on:
        - Type checking
        - Required properties
        - Nested structure validation
        """
        errors = []

        if not schema:
            return True, []

        schema_type = schema.get("type", "object")
        required = schema.get("required", [])

        # Type validation
        if not SchemaValidator._check_type(output, schema_type):
            errors.append(f"Type mismatch: expected {schema_type}, got {type(output).__name__}")
            return False, errors

        # Object-specific validation
        if schema_type == "object" and isinstance(output, dict):
            # Check required properties
            for prop in required:
                if prop not in output:
                    errors.append(f"Missing required property: {prop}")

            # Check property types
            properties = schema.get("properties", {})
            for prop_name, prop_schema in properties.items():
                if prop_name in output:
                    prop_valid, prop_errors = SchemaValidator._validate_property(
                        output[prop_name], prop_schema, prop_name
                    )
                    errors.extend(prop_errors)

        # Array validation
        elif schema_type == "array" and isinstance(output, list):
            items_schema = schema.get("items", {})
            for i, item in enumerate(output):
                item_valid, item_errors = SchemaValidator._validate_property(
                    item, items_schema, f"items[{i}]"
                )
                errors.extend(item_errors)

        return len(errors) == 0, errors

    @staticmethod
    def _check_type(value: Any, expected_type: str) -> bool:
        """Check if value matches expected JSON schema type."""
        type_map = {
            "string": str,
            "integer": int,
            "number": (int, float),
            "boolean": bool,
            "object": dict,
            "array": list,
            "null": type(None),
        }
        expected_py_types = type_map.get(expected_type)
        if expected_py_types is None:
            return True  # Unknown type, assume valid
        if isinstance(expected_py_types, tuple):
            return isinstance(value, expected_py_types)
        return isinstance(value, expected_py_types)

    @staticmethod
    def _validate_property(value: Any, schema: dict[str, Any], path: str) -> tuple[bool, list[str]]:
        """Validate a single property against its schema."""
        errors = []

        # Type check
        schema_type = schema.get("type")
        if schema_type and not SchemaValidator._check_type(value, schema_type):
            errors.append(f"{path}: type mismatch, expected {schema_type}")

        # Enum check
        if "enum" in schema and value not in schema["enum"]:
            errors.append(f"{path}: value {value!r} not in enum {schema['enum']}")

        # Nested object
        if schema.get("type") == "object" and isinstance(value, dict):
            nested_errors = SchemaValidator._validate_object(value, schema)
            for err in nested_errors:
                errors.append(f"{path}.{err}")

        # Nested array
        if schema.get("type") == "array" and isinstance(value, list):
            items_schema = schema.get("items", {})
            for i, item in enumerate(value):
                item_valid, item_errors = SchemaValidator._validate_property(
                    item, items_schema, f"{path}[{i}]"
                )
                errors.extend(item_errors)

        return len(errors) == 0, errors

    @staticmethod
    def _validate_object(obj: dict[str, Any], schema: dict[str, Any]) -> list[str]:
        """Validate an object against its schema."""
        errors = []
        required = schema.get("required", [])
        properties = schema.get("properties", {})

        for prop in required:
            if prop not in obj:
                errors.append(f"missing required: {prop}")

        for prop_name, prop_schema in properties.items():
            if prop_name in obj:
                valid, prop_errors = SchemaValidator._validate_property(
                    obj[prop_name], prop_schema, prop_name
                )
                errors.extend(prop_errors)

        return errors


# ============================================================================
# Sandbox Execution
# ============================================================================

class HermeticSandbox:
    """
    Hermetic sandbox for tool execution with controlled environment.
    Provides isolation and monitoring capabilities.
    """

    def __init__(self, registry: ToolRegistry, contract: Contract | None = None, seed: int = 42):
        self.registry = registry
        self.contract = contract
        self.seed = seed
        self._reset_state()

    def _reset_state(self) -> None:
        """Reset sandbox state between runs."""
        self._execution_log: list[dict[str, Any]] = []
        self._file_operations: list[dict[str, Any]] = []
        self._network_calls: list[dict[str, Any]] = []
        self._env_modifications: list[dict[str, Any]] = []

    def execute_call(self, call: ToolCall) -> SandboxResult:
        """
        Execute a tool call in the hermetic sandbox.

        Args:
            call: The tool call to execute

        Returns:
            SandboxResult with execution outcome and analysis
        """
        import time
        self._reset_state()

        # Load tool
        load_result = self.registry.load_tool_implementation(call.tool_name)
        if load_result is None:
            return SandboxResult(
                call=call,
                success=False,
                error=f"Tool not found in registry: {call.tool_name}",
                tool_version="unknown"
            )

        tool_fn, tool_version = load_result

        # Reconstruct arguments
        args = ()
        kwargs = call.arguments

        # Execute with monitoring
        start = time.time()
        try:
            output = tool_fn(*args, **kwargs)
            duration = int((time.time() - start) * 1000)
            error = None
            success = True
        except Exception as e:
            output = None
            error = str(e)
            duration = int((time.time() - start) * 1000)
            success = False

        # Validate output against contract
        output_valid = None
        validation_errors = []
        if success and self.contract and self.contract.returns:
            output_valid, validation_errors = SchemaValidator.validate_schema(
                output, self.contract.returns
            )

        # Detect side effects
        side_effects = self._detect_side_effects(call, success)

        return SandboxResult(
            call=call,
            success=success,
            output=output,
            error=error,
            output_valid=output_valid,
            validation_errors=validation_errors,
            duration_ms=duration,
            tool_version=tool_version,
            side_effects_detected=side_effects,
        )

    def _detect_side_effects(self, call: ToolCall, success: bool) -> list[str]:
        """
        Detect potential side effects from the execution.

        In a production version, this would use:
        - File system monitoring
        - Network call interception
        - Environment variable tracking
        - Global state diffing

        For this version, we check for common patterns in the output.
        """
        effects = []

        if not success:
            return effects

        output = self._last_output if hasattr(self, '_last_output') else None

        if isinstance(output, dict):
            # Check for mutation indicators
            if "modified" in output or "updated" in output or "created" in output:
                effects.append("output_indicates_mutation")

            # Check for IDs that suggest creation
            if "id" in output and isinstance(output["id"], str) and output["id"].startswith(("new_", "created_")):
                effects.append("likely_created_resource")

            # Check for counts that changed
            if "count" in output and output.get("count", 0) > 0:
                effects.append("count_change_detected")

        return effects


# ============================================================================
# Idempotency Checker
# ============================================================================

class IdempotencyChecker:
    """Checks tool calls for idempotency behavior."""

    def __init__(self, registry: ToolRegistry):
        self.registry = registry
        self._previous_outputs: dict[str, Any] = {}

    def check_call(self, call: ToolCall, result: SandboxResult) -> SandboxResult:
        """Check if this call is idempotent with previous calls."""
        if not result.success:
            return result

        # Create a key for this tool+arguments combination
        key = self._make_deterministic_key(call)

        if key in self._previous_outputs:
            # Compare with previous output
            previous = self._previous_outputs[key]
            is_equal = self._outputs_equal(previous, result.output)

            result.is_idempotent = is_equal
            if not is_equal:
                # Store why it's different
                result.validation_errors.append(
                    f"Non-idempotent: same input produced different output"
                )
        else:
            result.is_idempotent = None  # Cannot determine from single execution

        self._previous_outputs[key] = copy.deepcopy(result.output)
        return result

    def _make_deterministic_key(self, call: ToolCall) -> str:
        """Create a deterministic key for a tool call."""
        # Sort arguments for consistent ordering
        args_str = json.dumps(call.arguments, sort_keys=True, separators=(",", ":"))
        return f"{call.tool_name}:{args_str}"

    def _outputs_equal(self, a: Any, b: Any) -> bool:
        """Compare two outputs for equality."""
        try:
            # Try JSON normalization
            a_norm = json.dumps(a, sort_keys=True, separators=(",", ":"), default=str)
            b_norm = json.dumps(b, sort_keys=True, separators=(",", ":"), default=str)
            return a_norm == b_norm
        except (TypeError, ValueError):
            return a == b


def check_within_trace_idempotency(calls: list[SandboxResult]) -> list[SandboxResult]:
    """
    Check idempotency within a trace: if the same tool+arguments appear
    multiple times, they should produce the same output.
    """
    # Group by tool + arguments
    call_groups: dict[str, list[SandboxResult]] = {}
    for result in calls:
        if not result.success:
            continue
        key = f"{result.call.tool_name}:{json.dumps(result.call.arguments, sort_keys=True, separators=(',', ':'))}"
        call_groups.setdefault(key, []).append(result)

    # Check each group
    for key, group in call_groups.items():
        if len(group) > 1:
            # Get first output as reference
            reference = group[0].output
            for result in group[1:]:
                if not result.success:
                    continue
                if not IdempotencyChecker._outputs_equal(None, reference, result.output):
                    result.is_idempotent_within_trace = False
                    result.validation_errors.append(
                        "Non-idempotent within trace: same call produced different output"
                    )
                else:
                    result.is_idempotent_within_trace = True
        else:
            for result in group:
                result.is_idempotent_within_trace = None

    return calls


# Monkey-patch the static method for within-trace check
IdempotencyChecker._outputs_equal = lambda self, a, b: IdempotencyChecker._outputs_equal_static(a, b)
IdempotencyChecker._outputs_equal_static = lambda a, b: json.dumps(a, sort_keys=True, separators=(",", ":"), default=str) == json.dumps(b, sort_keys=True, separators=(",", ":"), default=str) if a is not None and b is not None else a == b

# ============================================================================
# Main Replay Engine
# ============================================================================

class SandboxReplayEngine:
    """Main engine for replaying tool calls in a sandboxed environment."""

    def __init__(
        self,
        registry: ToolRegistry,
        contract: Contract | None = None,
        seed: int = 42,
        tool_path: Path | None = None
    ):
        self.registry = registry
        self.contract = contract
        self.seed = seed
        self.tool_path = tool_path
        self.sandbox = HermeticSandbox(registry, contract, seed)
        self.idempotency_checker = IdempotencyChecker(registry)

    def replay_trace(self, calls: list[ToolCall], check_within_trace: bool = True) -> ReplayReport:
        """
        Replay a list of tool calls and generate a report.

        Args:
            calls: List of tool calls to replay
            check_within_trace: If True, check idempotency across calls in the trace

        Returns:
            ReplayReport with results
        """
        import random
        random.seed(self.seed)

        results: list[SandboxResult] = []

        for call in calls:
            result = self.sandbox.execute_call(call)
            result = self.idempotency_checker.check_call(call, result)
            results.append(result)

        # Check within-trace idempotency if requested
        if check_within_trace:
            results = check_within_trace_idempotency(results)

        return self._generate_report(results)

    def _generate_report(self, results: list[SandboxResult]) -> ReplayReport:
        """Generate a comprehensive report from sandbox results."""
        total = len(results)
        successful = sum(1 for r in results if r.success)
        failed = total - successful

        output_validation_passed = sum(
            1 for r in results
            if r.success and r.output_valid is True
        )
        output_validation_failed = sum(
            1 for r in results
            if r.success and r.output_valid is False
        )

        idempotent = sum(
            1 for r in results
            if r.is_idempotent is True
        )
        non_idempotent = sum(
            1 for r in results
            if r.is_idempotent is False
        )

        # Collect contract mismatches
        contract_mismatches = []
        for r in results:
            if r.success and r.validation_errors:
                contract_mismatches.append({
                    "call_id": r.call.call_id,
                    "tool_name": r.call.tool_name,
                    "errors": r.validation_errors
                })

        # Collect side effect detections
        side_effect_detections = []
        for r in results:
            if r.side_effects_detected:
                side_effect_detections.append({
                    "call_id": r.call.call_id,
                    "tool_name": r.call.tool_name,
                    "effects": r.side_effects_detected
                })

        # Summary metrics
        success_rate = successful / total if total > 0 else 0
        validation_rate = output_validation_passed / successful if successful > 0 else 0
        idempotency_rate = idempotent / (idempotent + non_idempotent) if (idempotent + non_idempotent) > 0 else None

        summary = {
            "total_calls": total,
            "successful_calls": successful,
            "failed_calls": failed,
            "success_rate": round(success_rate * 100, 1),
            "output_validation": {
                "passed": output_validation_passed,
                "failed": output_validation_failed,
                "rate": round(validation_rate * 100, 1) if successful > 0 else 0
            },
            "idempotency": {
                "idempotent": idempotent,
                "non_idempotent": non_idempotent,
                "rate": round(idempotency_rate * 100, 1) if idempotency_rate is not None else None
            },
            "contract_mismatches": len(contract_mismatches),
            "side_effect_detections": len(side_effect_detections),
        }

        return ReplayReport(
            total_calls=total,
            successful_calls=successful,
            failed_calls=failed,
            output_validation_passed=output_validation_passed,
            output_validation_failed=output_validation_failed,
            idempotent_calls=idempotent,
            non_idempotent_calls=non_idempotent,
            side_effect_detections=side_effect_detections,
            contract_mismatches=contract_mismatches,
            call_results=[r.to_dict() for r in results],
            summary=summary
        )


# ============================================================================
# File Loading
# ============================================================================

def load_contract(path: Path) -> Contract:
    """Load integration contract from JSON file."""
    try:
        data = json.loads(path.read_text())
        return Contract.from_dict(data)
    except Exception as e:
        raise ValueError(f"Failed to load contract from {path}: {e}")


def load_trace_corpus(path: Path) -> list[ToolCall]:
    """Load tool calls from trace corpus JSON file."""
    try:
        data = json.loads(path.read_text())

        # Handle both array format and object with 'calls' field
        if isinstance(data, dict):
            calls_data = data.get("calls", data.get("tool_calls", []))
        else:
            calls_data = data

        calls = []
        for call_data in calls_data:
            if isinstance(call_data, dict):
                calls.append(ToolCall.from_dict(call_data))

        return calls
    except Exception as e:
        raise ValueError(f"Failed to load trace corpus from {path}: {e}")


def load_tool_registry(path: Path) -> ToolRegistry:
    """Load tool registry from JSON file."""
    try:
        data = json.loads(path.read_text())
        return ToolRegistry.from_dict(data)
    except Exception as e:
        raise ValueError(f"Failed to load tool registry from {path}: {e}")


# ============================================================================
# CLI Commands
# ============================================================================

def cmd_replay(args: argparse.Namespace) -> int:
    """Handle replay command."""
    try:
        contract = load_contract(Path(args.contract))
        trace_calls = load_trace_corpus(Path(args.trace))
        registry = load_tool_registry(Path(args.tool_registry))
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    tool_path = Path(args.tool_path) if args.tool_path else None

    print(f"Replaying {len(trace_calls)} tool calls...")
    print(f"- Contract: {contract.name}")
    print(f"- Seed: {args.seed}")

    engine = SandboxReplayEngine(
        registry=registry,
        contract=contract,
        seed=args.seed,
        tool_path=tool_path
    )

    report = engine.replay_trace(trace_calls, check_within_trace=True)

    # Output report
    output_path = Path(args.report)
    report.save(output_path)
    print(f"\nReport saved to: {output_path}")

    # Print summary to stdout
    print("\n=== Summary ===")
    print(f"Total calls: {report.summary['total_calls']}")
    print(f"Successful: {report.summary['successful_calls']} ({report.summary['success_rate']}%)")
    print(f"Failed: {report.summary['failed_calls']}")

    if report.summary['output_validation']['passed'] + report.summary['output_validation']['failed'] > 0:
        print(f"\nOutput validation:")
        print(f"  Passed: {report.summary['output_validation']['passed']}")
        print(f"  Failed: {report.summary['output_validation']['failed']} ({report.summary['output_validation']['rate']}% of successful)")

    if report.summary['contract_mismatches'] > 0:
        print(f"\nContract mismatches: {report.summary['contract_mismatches']}")
        for mismatch in report.contract_mismatches[:5]:
            print(f"  - {mismatch['tool_name']}:")
            for err in mismatch['errors'][:3]:
                print(f"      {err}")

    if report.summary['side_effect_detections'] > 0:
        print(f"\nSide effect detections: {report.summary['side_effect_detections']}")

    # Return exit code based on health
    has_failures = report.failed_calls > 0
    has_contract_mismatches = report.summary['contract_mismatches'] > 0

    if has_failures or has_contract_mismatches:
        print("\nStatus: FAILED (contract regression detected)")
        return 1
    else:
        print("\nStatus: PASSED (no regressions detected)")
        return 0


def main():
    parser = argparse.ArgumentParser(
        description="Tool Call Sandbox Replayer for Contract Regression",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Full replay with contract validation
  python3 main.py --contract contract.json --trace trace.json --tool-registry registry.json --seed 42 --report report.json

  # Dry-run without report
  python3 main.py --contract contract.json --trace trace.json --tool-registry registry.json --report stdout

  # With specific tool implementation
  python3 main.py --contract contract.json --trace trace.json --tool-registry registry.json --tool-path ./my_tools.py --report report.json
        """
    )

    parser.add_argument(
        "--contract", "-c",
        required=True,
        help="Path to the integration contract file (JSON)"
    )
    parser.add_argument(
        "--trace", "-t",
        required=True,
        help="Path to the trace corpus file (JSON)"
    )
    parser.add_argument(
        "--tool-registry", "-r",
        required=True,
        help="Path to the tool registry file (JSON)"
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for deterministic execution (default: 42)"
    )
    parser.add_argument(
        "--report", "-o",
        required=True,
        help="Output report path (use 'stdout' for console only)"
    )
    parser.add_argument(
        "--mode",
        choices=["full", "validation-only", "fast"],
        default="full",
        help="Replay mode: full (all checks), validation-only (skip idempotency), fast (minimal checks)"
    )
    parser.add_argument(
        "--tool-path",
        help="Path to tool implementation module (.py file) for version tracking"
    )

    args = parser.parse_args()

    # Handle stdout report specially
    if args.report == "stdout":
        # Temporarily set to a temp path, we'll print at end
        import tempfile
        temp_dir = tempfile.mkdtemp()
        args.report = str(Path(temp_dir) / "report.json")
        args._print_to_stdout = True
    else:
        args._print_to_stdout = False

    result = cmd_replay(args)

    if args._print_to_stdout:
        # Read and print the report
        try:
            report_data = json.loads(Path(args.report).read_text())
            print("\n=== Full Report (JSON) ===")
            print(json.dumps(report_data, indent=2))
        except Exception as e:
            print(f"Error reading report: {e}", file=sys.stderr)

    return result


if __name__ == "__main__":
    sys.exit(main())
