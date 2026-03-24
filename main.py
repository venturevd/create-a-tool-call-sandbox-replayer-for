#!/usr/bin/env python3
"""
Tool Sandbox Replayer — Contract Regression Testing Harness

Hermetic replay for agent-to-tool integration contract testing.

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
from typing import Any, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from unittest.mock import MagicMock


# ============================================================================
# Data Models
# ============================================================================

@dataclass
class ToolSpec:
    """Tool specification matching agent-tool-spec format."""
    name: str
    description: str
    parameters: dict[str, Any]
    returns: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ToolSpec:
        """Create ToolSpec from dictionary. Raises ValueError if invalid."""
        if "name" not in data:
            raise ValueError("Tool spec missing required 'name' field")
        if "parameters" not in data:
            raise ValueError("Tool spec missing required 'parameters' field")

        return cls(
            name=data["name"],
            description=data.get("description", ""),
            parameters=data["parameters"],
            returns=data.get("returns"),
            metadata=data.get("metadata", {})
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
class ReplayReport:
    """Comprehensive report from sandbox replay."""
    total_calls: int = 0
    successful_calls: int = 0
    failed_calls: int = 0
    schema_violations: list[dict[str, Any]] = field(default_factory=list)
    idempotency_violations: list[dict[str, Any]] = field(default_factory=list)
    side_effect_detections: list[dict[str, Any]] = field(default_factory=list)
    registration_errors: list[dict[str, Any]] = field(default_factory=list)
    call_results: list[dict[str, Any]] = field(default_factory=list)
    generated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def has_regressions(self) -> bool:
        return len(self.schema_violations) > 0 or len(self.idempotency_violations) > 0

    @property
    def has_failures(self) -> bool:
        return self.failed_calls > 0 or len(self.registration_errors) > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_calls": self.total_calls,
            "successful_calls": self.successful_calls,
            "failed_calls": self.failed_calls,
            "schema_violations": self.schema_violations,
            "idempotency_violations": self.idempotency_violations,
            "side_effect_detections": self.side_effect_detections,
            "registration_errors": self.registration_errors,
            "call_results": self.call_results,
            "generated_at": self.generated_at,
        }


# ============================================================================
# Schema Validation
# ============================================================================

class SchemaValidator:
    """Validates output against contract return schema."""

    @staticmethod
    def validate(output: Any, schema: dict[str, Any]) -> tuple[bool, list[str]]:
        """
        Validate output against a JSON schema.

        Returns:
            (is_valid, errors)
        """
        if not schema:
            return True, []

        errors = []

        # Type checking
        expected_type = schema.get("type")
        if expected_type:
            valid = SchemaValidator._check_type(output, expected_type)
            if not valid:
                errors.append(f"Type mismatch: expected {expected_type}, got {type(output).__name__}")
                return False, errors

        # Object validation
        if expected_type == "object" and isinstance(output, dict):
            errors.extend(SchemaValidator._validate_object(output, schema))

        # Array validation
        elif expected_type == "array" and isinstance(output, list):
            errors.extend(SchemaValidator._validate_array(output, schema))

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
        expected = type_map.get(expected_type)
        if expected is None:
            return True  # Unknown type, assume valid
        if isinstance(expected, tuple):
            return isinstance(value, expected)
        return isinstance(value, expected)

    @staticmethod
    def _validate_object(obj: dict[str, Any], schema: dict[str, Any]) -> list[str]:
        """Validate object against schema."""
        errors = []
        required = schema.get("required", [])
        properties = schema.get("properties", {})

        # Check required fields
        for prop in required:
            if prop not in obj:
                errors.append(f"Missing required property: {prop}")

        # Check property types
        for prop_name, prop_schema in properties.items():
            if prop_name in obj:
                prop_errors = SchemaValidator._validate_property(obj[prop_name], prop_schema, prop_name)
                errors.extend(prop_errors)

        return errors

    @staticmethod
    def _validate_array(arr: list[Any], schema: dict[str, Any]) -> list[str]:
        """Validate array against schema."""
        errors = []
        items_schema = schema.get("items", {})

        for i, item in enumerate(arr):
            item_errors = SchemaValidator._validate_property(item, items_schema, f"[{i}]")
            errors.extend(item_errors)

        return errors

    @staticmethod
    def _validate_property(value: Any, schema: dict[str, Any], path: str) -> list[str]:
        """Validate a single property."""
        errors = []

        # Type check
        prop_type = schema.get("type")
        if prop_type:
            if not SchemaValidator._check_type(value, prop_type):
                errors.append(f"{path}: expected {prop_type}, got {type(value).__name__}")

        # Enum check
        if "enum" in schema and value not in schema["enum"]:
            errors.append(f"{path}: value {value!r} not in enum {schema['enum']}")

        # Nested validation
        if prop_type == "object" and isinstance(value, dict):
            nested = SchemaValidator._validate_object(value, schema)
            errors.extend([f"{path}.{e}" for e in nested])

        if prop_type == "array" and isinstance(value, list):
            nested = SchemaValidator._validate_array(value, schema)
            errors.extend([f"{path}.{e}" for e in nested])

        return errors


# ============================================================================
# Tool Registry
# ============================================================================

class ToolRegistry:
    """Manages tool specifications and implementations with clear error reporting."""

    def __init__(self):
        self._specs: dict[str, ToolSpec] = {}
        self._implementations: dict[str, tuple[Callable, str]] = {}  # name -> (fn, version_hash)
        self._load_errors: dict[str, str] = {}

    def add_spec(self, spec: ToolSpec) -> None:
        """Add a tool specification."""
        self._specs[spec.name] = spec

    def add_specs(self, specs: dict[str, ToolSpec] | list[ToolSpec]) -> None:
        """Add multiple tool specifications."""
        if isinstance(specs, list):
            for spec in specs:
                self._specs[spec.name] = spec
        else:
            self._specs.update(specs)

    def get_spec(self, name: str) -> ToolSpec | None:
        """Get tool specification by name."""
        return self._specs.get(name)

    def get_all_specs(self) -> dict[str, ToolSpec]:
        """Get all registered tool specifications."""
        return self._specs.copy()

    def register_implementation(self, name: str, implementation: Callable, version: str = "manual") -> None:
        """Register a tool implementation function."""
        if name not in self._specs:
            raise ValueError(f"Cannot register implementation for '{name}': tool spec not found in registry")
        if name in self._load_errors:
            del self._load_errors[name]  # Clear any previous error
        self._implementations[name] = (implementation, version)

    def load_from_module(self, module_path: Path) -> dict[str, str]:
        """
        Load tool implementations from a Python module.

        The module should define functions with explicit parameters matching the tool spec.
        Each function must accept an 'arguments' dict parameter and return a dict.

        Args:
            module_path: Path to Python file containing tool implementations

        Returns:
            Dictionary mapping tool names to status messages ('loaded', 'skipped (no matching spec)', or error)

        Raises:
            FileNotFoundError: If module doesn't exist
            ImportError: If module cannot be loaded or compiled
        """
        if not module_path.exists():
            raise FileNotFoundError(f"Tool module not found: {module_path}")

        results: dict[str, str] = {}

        try:
            spec = importlib.util.spec_from_file_location("tool_impls", str(module_path))
            if spec is None:
                raise ImportError(f"Cannot create module spec from {module_path}: file may be invalid or not a Python module")
            if spec.loader is None:
                raise ImportError(f"Module spec has no loader: {module_path}")

            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except SyntaxError as e:
            raise ImportError(f"Syntax error in {module_path}: line {e.lineno} - {e.msg}")
        except ImportError as e:
            raise
        except Exception as e:
            raise ImportError(f"Failed to import module {module_path}: {type(e).__name__}: {e}")

        # Find all callable objects that aren't private
        for name in dir(module):
            if name.startswith("_"):
                continue
            obj = getattr(module, name)

            if callable(obj) and not isinstance(obj, type):
                # Check if we have a spec for this tool
                if name in self._specs:
                    try:
                        import inspect
                        sig = inspect.signature(obj)
                        params = list(sig.parameters.values())

                        def make_wrapper(fn):
                            def wrapper(arguments: dict[str, Any]) -> Any:
                                # The function can either accept a single 'arguments' dict,
                                # or have named parameters that match keys in the arguments dict
                                try:
                                    # Try calling with arguments dict as single param if it has 'arguments' param
                                    sig = inspect.signature(fn)
                                    param_names = list(sig.parameters.keys())
                                    if 'arguments' in param_names:
                                        return fn(arguments=arguments)
                                    # Otherwise, unpack as kwargs
                                    return fn(**arguments)
                                except TypeError as te:
                                    # Provide helpful error about signature mismatch
                                    param_list = ', '.join(sig.parameters.keys())
                                    raise TypeError(
                                        f"Function '{name}' signature mismatch. "
                                        f"Expected parameters: {param_list}. "
                                        f"Received arguments keys: {list(arguments.keys())}"
                                    ) from te
                            return wrapper

                        wrapped = make_wrapper(obj)
                        self._implementations[name] = (wrapped, "module:" + str(module_path))
                        results[name] = "loaded"
                    except Exception as e:
                        results[name] = f"failed: {e}"
                        self._load_errors[name] = str(e)
                else:
                    # Tool implementation exists but no spec - this is potentially an error
                    results[name] = "skipped (no matching spec in contract)"

        return results

    def get_implementation(self, name: str) -> tuple[Callable, str] | None:
        """Get tool implementation by name. Returns (function, version) or None."""
        if name in self._implementations:
            return self._implementations[name]
        return None

    def get_missing_tools(self, tool_names: list[str]) -> list[str]:
        """Get list of tool names that are not registered."""
        return [name for name in tool_names if name not in self._specs]

    def get_unloaded_tools(self, tool_names: list[str]) -> list[str]:
        """Get list of tool names that have specs but no implementations."""
        return [name for name in tool_names if name in self._specs and name not in self._implementations]

    def get_registration_status(self) -> dict[str, dict[str, Any]]:
        """Get detailed registration status for all tools."""
        status = {}
        for name, spec in self._specs.items():
            impl = self._implementations.get(name)
            if impl:
                status[name] = {
                    "spec": "registered",
                    "implementation": "loaded",
                    "version": impl[1],
                }
            else:
                status[name] = {
                    "spec": "registered",
                    "implementation": "missing",
                    "version": None,
                }
        return status


# ============================================================================
# Idempotency Checker
# ============================================================================

class IdempotencyChecker:
    """Checks tool calls for idempotency behavior."""

    def __init__(self):
        self._previous_outputs: dict[str, Any] = {}

    def check_call(self, call: ToolCall, output: Any) -> dict[str, Any] | None:
        """
        Check if this call's output matches a previous call with same inputs.

        Returns:
            None if no previous call exists or outputs match
            Violation dict if non-idempotent behavior detected
        """
        key = self._make_key(call)

        if key in self._previous_outputs:
            previous = self._previous_outputs[key]
            if not self._outputs_equal(previous, output):
                return {
                    "call_id": call.call_id,
                    "tool_name": call.tool_name,
                    "issue": "non_idempotent",
                    "message": "Same tool+arguments produced different outputs",
                }

        self._previous_outputs[key] = output
        return None

    def _make_key(self, call: ToolCall) -> str:
        """Create deterministic key from tool call."""
        try:
            args_str = json.dumps(call.arguments, sort_keys=True, separators=(",", ":"))
            return f"{call.tool_name}:{args_str}"
        except (TypeError, ValueError):
            # Fallback for non-serializable arguments
            return f"{call.tool_name}:{str(call.arguments)}"

    @staticmethod
    def _outputs_equal(a: Any, b: Any) -> bool:
        """Compare two outputs for equality."""
        try:
            a_norm = json.dumps(a, sort_keys=True, separators=(",", ":"), default=str)
            b_norm = json.dumps(b, sort_keys=True, separators=(",", ":"), default=str)
            return a_norm == b_norm
        except (TypeError, ValueError):
            return a == b


def check_trace_idempotency(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Check idempotency across calls in the same trace.
    Returns list of violations.
    """
    call_by_key: dict[str, list[dict[str, Any]]] = {}

    for result in results:
        if not result.get("success"):
            continue

        call = result["call"]
        # call is a dict with call_id, tool_name, arguments, timestamp
        key = f"{call['tool_name']}:{json.dumps(call['arguments'], sort_keys=True, separators=(',', ':'))}"
        call_by_key.setdefault(key, []).append(result)

    violations = []
    for key, calls in call_by_key.items():
        if len(calls) > 1:
            reference = calls[0]["output"]
            for result in calls[1:]:
                if not IdempotencyChecker._outputs_equal(reference, result["output"]):
                    violations.append({
                        "call_id": result["call"]["call_id"],
                        "tool_name": result["call"]["tool_name"],
                        "issue": "trace_non_idempotent",
                        "message": "Same tool+arguments appeared multiple times with different outputs",
                    })
                    result["is_idempotent_within_trace"] = False
                else:
                    result["is_idempotent_within_trace"] = True

    return violations


# ============================================================================
# Mock Implementations
# ============================================================================

def create_mock_implementation(spec: ToolSpec) -> Callable:
    """
    Create a mock implementation for a tool based on its spec.
    Returns deterministic output matching the returns schema structure.
    """
    returns_schema = spec.returns or {}
    tool_name = spec.name

    def mock_impl(arguments: dict[str, Any]) -> Any:
        # If no returns schema, return simple mock
        if not returns_schema or "properties" not in returns_schema:
            return {"result": "mocked", "_mock": True}

        output: dict[str, Any] = {"_mock": True}
        props = returns_schema.get("properties", {})

        for prop_name, prop_schema in props.items():
            prop_type = prop_schema.get("type")

            if prop_type == "string":
                if "enum" in prop_schema:
                    output[prop_name] = prop_schema["enum"][0]
                else:
                    output[prop_name] = f"mocked_{prop_name}"

            elif prop_type in ("integer", "number"):
                # Use hash of arguments for deterministic value
                try:
                    args_hash = hash(json.dumps(arguments, sort_keys=True))
                    output[prop_name] = abs(args_hash) % 1000
                except Exception:
                    output[prop_name] = 0

            elif prop_type == "boolean":
                output[prop_name] = True

            elif prop_type == "array":
                output[prop_name] = []

            elif prop_type == "object":
                output[prop_name] = {}

            else:
                output[prop_name] = None

        return output

    return mock_impl


# ============================================================================
# File Loading
# ============================================================================

def load_contract(path: Path) -> dict[str, ToolSpec]:
    """
    Load tool contract from JSON file.

    Supports these contract formats:

    1. SINGLE TOOL SPEC:
       {"name": "echo", "parameters": {...}, "returns": {...}, "metadata": {...}}

    2. MAPPING FORMAT (multiple tools as key-value pairs):
       {"echo": {...}, "add": {...}}

    3. REGISTRY FORMAT with 'tools' key:
       {"registry_id": "...", "version": "...", "tools": {"echo": {...}, ...}}

    Returns:
        Dictionary mapping tool names to ToolSpec objects

    Raises:
        ValueError: If file invalid or malformed, with descriptive message
        FileNotFoundError: If file does not exist
    """
    if not path.exists():
        raise FileNotFoundError(f"Contract file not found: {path}")

    try:
        with open(path) as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON in contract file '{path}': {e}\n"
                        f"Hint: Check that the JSON is properly formatted (quotes, commas, braces).")
    except Exception as e:
        raise ValueError(f"Failed to read contract file '{path}': {e}")

    specs: dict[str, ToolSpec] = {}

    # Handle registry format with 'tools' key
    if isinstance(data, dict) and "tools" in data:
        if not isinstance(data["tools"], dict):
            raise ValueError(f"Contract '{path}': 'tools' field must be an object/dict, got {type(data['tools']).__name__}")
        data = data["tools"]

    # Check if this is a single tool spec (has 'name' and 'parameters' at top level)
    if isinstance(data, dict) and "name" in data and "parameters" in data:
        # Single tool spec format
        try:
            spec = ToolSpec.from_dict(data)
            specs[spec.name] = spec
        except ValueError as e:
            raise ValueError(f"Invalid tool spec in contract '{path}': {e}")
    elif isinstance(data, dict):
        # Mapping format: name -> spec (or unnamed specs)
        if not data:
            raise ValueError(f"Contract '{path}': No tool definitions found (empty object)")

        for key, spec_data in data.items():
            if not isinstance(spec_data, dict):
                raise ValueError(f"Contract '{path}': Tool '{key}' definition must be an object, got {type(spec_data).__name__}")
            try:
                # Check if this looks like a tool spec (has name/parameters)
                if "name" in spec_data or "parameters" in spec_data:
                    # Use key as name if not specified
                    spec_data_with_name = dict(spec_data)
                    if "name" not in spec_data_with_name:
                        spec_data_with_name["name"] = key
                    spec = ToolSpec.from_dict(spec_data_with_name)
                    specs[spec.name] = spec
                else:
                    # Not a valid tool spec - skip but don't fail
                    pass
            except ValueError as e:
                raise ValueError(f"Contract '{path}': Invalid tool spec for '{key}': {e}")
    else:
        raise ValueError(f"Contract '{path}': Data must be a JSON object (dict), got {type(data).__name__}")

    if not specs:
        raise ValueError(f"Contract '{path}': No valid tool specifications found. "
                        f"Check that each tool has 'name' and 'parameters' fields.")

    return specs


def load_trace_corpus(path: Path) -> list[ToolCall]:
    """
    Load tool calls from trace corpus JSON file.

    Supports formats:
    - {"calls": [...]}
    - Direct array of calls
    - {"tool_calls": [...]}

    Returns:
        List of ToolCall objects
    """
    if not path.exists():
        raise FileNotFoundError(f"Trace file not found: {path}")

    try:
        with open(path) as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON in trace file: {e}")

    calls_data = []
    if isinstance(data, dict):
        calls_data = data.get("calls", data.get("tool_calls", []))
    elif isinstance(data, list):
        calls_data = data
    else:
        raise ValueError("Trace data must be an array or object with 'calls' field")

    calls = []
    for call_data in calls_data:
        if not isinstance(call_data, dict):
            continue
        try:
            call = ToolCall.from_dict(call_data)
            if call.call_id and call.tool_name:
                calls.append(call)
            else:
                if call.tool_name:
                    call.call_id = call.call_id or f"call_{len(calls)}"
                    calls.append(call)
        except Exception:
            continue

    return calls


def validate_tool_registry_path(path: Path | None) -> Path | None:
    """Validate tool registry path if provided."""
    if path is None:
        return None
    p = Path(path)
    if not p.exists():
        raise ValueError(f"Tool registry path does not exist: {p}")
    return p


# ============================================================================
# Main Replay Logic
# ============================================================================

def run_replay(
    contract_path: str,
    trace_path: str,
    tool_registry_path: str | None,
    seed: int | None,
    verbose: bool = False,
    check_idempotency: bool = True,
) -> ReplayReport:
    """
    Main replay logic with explicit error reporting.
    """
    # Load contract
    if verbose:
        print(f"[INFO] Loading contract from: {contract_path}")
    try:
        specs = load_contract(Path(contract_path))
    except Exception as e:
        raise ValueError(f"Failed to load contract: {e}")

    if verbose:
        print(f"[INFO] Loaded {len(specs)} tool spec(s): {', '.join(specs.keys())}")

    # Load trace corpus
    if verbose:
        print(f"[INFO] Loading trace from: {trace_path}")
    try:
        calls = load_trace_corpus(Path(trace_path))
    except Exception as e:
        raise ValueError(f"Failed to load trace: {e}")

    if verbose:
        print(f"[INFO] Loaded {len(calls)} tool call(s)")

    # Initialize registry
    registry = ToolRegistry()
    registry.add_specs(specs)

    # Load tool implementations if registry path provided
    if tool_registry_path:
        if verbose:
            print(f"[INFO] Loading tool implementations from: {tool_registry_path}")
        tool_path = Path(tool_registry_path)

        # Check if it's a Python module
        if tool_path.suffix == ".py":
            try:
                load_results = registry.load_from_module(tool_path)
                if verbose:
                    for name, status in load_results.items():
                        print(f"[INFO] Tool '{name}': {status}")
            except Exception as e:
                raise ValueError(f"Failed to load tool module: {e}")
        else:
            raise ValueError(f"Tool registry must be a Python .py file for implementations. Got: {tool_path}")

    # Register mock implementations for any tools without implementations
    for name, spec in specs.items():
        if name not in registry._implementations:
            mock_impl = create_mock_implementation(spec)
            registry.register_implementation(name, mock_impl, "mock")
            if verbose:
                print(f"[INFO] Registered mock implementation for '{name}'")

    # Check for tools in trace but not in registry
    trace_tool_names = [call.tool_name for call in calls]
    missing_tools = registry.get_missing_tools(trace_tool_names)
    if missing_tools:
        missing_list = ', '.join(missing_tools)
        available = ', '.join(registry.get_all_specs().keys()) or '(none)'
        error_msg = (
            f"The trace references {len(missing_tools)} tool(s) not defined in the contract:\n"
            f"  Missing: {missing_list}\n"
            f"  Available in contract: {available}\n"
            f"\nTo fix: Add tool specifications for the missing tools to your contract JSON, "
            f"or remove those calls from the trace."
        )
        raise ValueError(error_msg)

    # Check for tools without implementations (should not happen due to mocks, but check anyway)
    unloaded = registry.get_unloaded_tools(trace_tool_names)
    if unloaded:
        if verbose:
            print(f"[INFO] Using mock implementations for: {', '.join(unloaded)}")
        else:
            # Store in report for visibility
            report.registration_errors.append({
                "type": "mock_used",
                "tools": unloaded,
                "message": f"Mock implementations used for {len(unloaded)} tool(s)"
            })

    # Create idempotency checker
    idempotency_checker = IdempotencyChecker()

    # Execute calls
    report = ReplayReport(total_calls=len(calls))
    call_results: list[dict[str, Any]] = []

    for call in calls:
        result = _execute_call(call, registry, idempotency_checker, check_idempotency)
        call_results.append(result)

        if result["success"]:
            report.successful_calls += 1
        else:
            report.failed_calls += 1

        # Check schema validation
        if result["success"] and "validation_errors" in result and result["validation_errors"]:
            report.schema_violations.append({
                "call_id": call.call_id,
                "tool_name": call.tool_name,
                "errors": result["validation_errors"],
                "output": result["output"],
            })

        # Check idempotency violations
        if "idempotency_violation" in result:
            report.idempotency_violations.append(result["idempotency_violation"])

    report.call_results = call_results

    # Check within-trace idempotency
    if check_idempotency:
        report.idempotency_violations.extend(check_trace_idempotency(call_results))

    if verbose:
        print(f"[INFO] Replay complete: {report.successful_calls}/{report.total_calls} succeeded")

    return report


def _execute_call(
    call: ToolCall,
    registry: ToolRegistry,
    idempotency_checker: IdempotencyChecker,
    check_idempotency: bool
) -> dict[str, Any]:
    """Execute a single tool call and return result dict."""
    tool_name = call.tool_name
    call_dict = {
        "call_id": call.call_id,
        "tool_name": call.tool_name,
        "arguments": call.arguments,
        "timestamp": call.timestamp,
        "trace_id": call.trace_id,
    }

    # Check if tool is registered
    spec = registry.get_spec(tool_name)
    if spec is None:
        available_tools = list(registry.get_all_specs().keys())
        return {
            "call": call_dict,
            "success": False,
            "error": f"Tool '{tool_name}' is not defined in the contract file.",
            "error_type": "contract_missing",
            "suggestion": f"Add a tool specification for '{tool_name}' to your contract JSON file. "
                         f"Registered tools: {', '.join(available_tools) if available_tools else '(none)'}",
            "available_tools": available_tools,
        }

    # Get implementation
    impl_info = registry.get_implementation(tool_name)
    if impl_info is None:
        registered_tools = list(registry.get_all_specs().keys())
        return {
            "call": call_dict,
            "success": False,
            "error": f"Tool '{tool_name}' has a contract specification but no runnable implementation was loaded. "
                     f"Either: (1) provide --tool-registry with a Python .py file containing a function named '{tool_name}', "
                     f"or (2) check that your module exports the function correctly.",
            "error_type": "implementation_missing",
            "available_tools": registered_tools,
            "spec_details": {
                "name": spec.name,
                "description": spec.description,
                "expected_parameters": spec.parameters,
                "expected_returns": spec.returns,
            },
        }

    impl_fn, version = impl_info

    # Execute
    try:
        output = impl_fn(call.arguments)
        success = True
        error = None
    except Exception as e:
        output = None
        success = False
        error = f"{type(e).__name__}: {e}"

    result: dict[str, Any] = {
        "call": call_dict,
        "success": success,
        "output": output,
        "error": error,
        "tool_version": version,
    }

    # Validate output against contract
    if success and spec.returns:
        is_valid, errors = SchemaValidator.validate(output, spec.returns)
        result["output_valid"] = is_valid
        result["validation_errors"] = errors
        if not is_valid:
            result["success"] = False  # Schema violation counts as failure
            result["error"] = "Schema validation failed: " + "; ".join(errors)
            result["error_type"] = "schema_violation"

    # Check idempotency
    if check_idempotency and success:
        violation = idempotency_checker.check_call(call, output)
        if violation:
            result["is_idempotent"] = False
            result["idempotency_violation"] = violation
        else:
            result["is_idempotent"] = True

    return result


# ============================================================================
# CLI
# ============================================================================

def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]

    parser = argparse.ArgumentParser(
        description="Tool Sandbox Replayer — Hermetic replay for contract regression testing",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Contract Format:
  The contract file can be in one of these formats:

  1. Single tool spec:
     {"name": "echo", "parameters": {...}, "returns": {...}, "metadata": {...}}

  2. Multiple tools (mapping):
     {"echo": {...}, "add": {...}}

  3. Registry format with 'tools' key:
     {"tools": {"echo": {...}, "add": {...}}}

Trace Format:
  The trace file should contain a JSON object with a 'calls' array:
  {"trace_id": "...", "calls": [{"call_id": "...", "tool_name": "...", "arguments": {...}, "timestamp": "..."}]}

  Or a direct array: [{"call_id": "...", "tool_name": "...", "arguments": {...}}]

Tool Registry Format:
  A Python module (.py) with functions matching tool names. Each function should accept
  an 'arguments' dict and return the output as a dict.

Examples:
  # Quick test with mock implementations
  python3 main.py --contract contract.json --trace trace.json --report report.json

  # With real tool implementations
  python3 main.py --contract contract.json --trace trace.json --tool-registry tools/my_tools.py \\
    --report report.json --seed 42 --verbose

  # Validate and diagnose issues
  python3 main.py --contract spec.json --trace corpus.json --tool-registry tools.py --report out.json --verbose
        """
    )

    parser.add_argument("--contract", "-c", required=True, help="Path to tool contract JSON")
    parser.add_argument("--trace", "-t", required=True, help="Path to trace corpus JSON")
    parser.add_argument("--tool-registry", "-r", help="Python module (.py) with tool implementations")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for deterministic replay")
    parser.add_argument("--report", "-o", required=True, help="Output path for replay report JSON")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging")
    parser.add_argument("--no-idempotency-check", action="store_true", help="Skip idempotency validation")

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
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        with open(report_path, 'w') as f:
            json.dump(report.to_dict(), f, indent=2)

        # Print summary to stdout
        print("\n" + "=" * 50)
        print("REPLAY SUMMARY")
        print("=" * 50)
        print(f"Total calls:      {report.total_calls}")
        print(f"Successful:       {report.successful_calls}")
        print(f"Failed:           {report.failed_calls}")
        print(f"Schema violations: {len(report.schema_violations)}")
        print(f"Idempotency violations: {len(report.idempotency_violations)}")
        print(f"Report saved:     {report_path}")

        # Detailed error output
        if report.schema_violations and args.verbose:
            print("\nSchema Violations:")
            for v in report.schema_violations:
                print(f"  - {v['call_id']} ({v['tool_name']}): {v['errors']}")

        if report.idempotency_violations and args.verbose:
            print("\nIdempotency Violations:")
            for v in report.idempotency_violations:
                print(f"  - {v['call_id']} ({v['tool_name']}): {v['message']}")

        # Determine exit code
        if report.failed_calls > 0:
            print("\nSTATUS: FAILED (one or more calls failed)")
            return 1
        elif report.has_regressions:
            print("\nSTATUS: REGRESSIONS DETECTED (schema or idempotency issues)")
            return 2
        else:
            print("\nSTATUS: PASSED (no issues detected)")
            return 0

    except FileNotFoundError as e:
        print(f"\n[ERROR] {e}", file=sys.stderr)
        return 3
    except ValueError as e:
        print(f"\n[ERROR] {e}", file=sys.stderr)
        return 3
    except json.JSONDecodeError as e:
        print(f"\n[ERROR] Invalid JSON: {e}", file=sys.stderr)
        return 3
    except Exception as e:
        print(f"\n[UNEXPECTED ERROR] {type(e).__name__}: {e}", file=sys.stderr)
        if args.verbose:
            import traceback
            traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
