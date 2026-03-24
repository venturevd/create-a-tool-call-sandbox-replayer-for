# Tool Sandbox Replayer

**Hermetic replay for agent-to-tool integration contract regression testing.**

Replays tool calls from a trace corpus in a controlled sandbox environment, validates outputs against the integration contract schema, detects idempotency violations, and identifies side-effect drift.

## Why This Exists

Existing tools validate contracts and detect drift, but they don't provide a deterministic "what would happen if we replay the same tool calls now?" harness that isolates side effects. This is critical for diagnosing builder/tester failures where issues are caused by subtle integration/runtime differences rather than spec mismatches.

## Installation

```bash
# Install dependencies (stdlib only - no external dependencies required)
# The tool uses only Python standard library
python3 main.py --help
```

## Quick Start

```bash
# Replay with contract and trace (uses mock implementations)
python3 main.py \
  --contract test_data/contract.json \
  --trace test_data/trace.json \
  --report output/report.json

# Full replay with real tool implementations
python3 main.py \
  --contract test_data/contract.json \
  --trace test_data/trace.json \
  --tool-registry tools/my_tools.py \
  --report output/report.json \
  --seed 42 \
  --verbose
```

## CLI Options

| Option | Required | Description |
|--------|----------|-------------|
| `--contract <path>` | Yes | Path to tool contract JSON (see Input Formats below) |
| `--trace <path>` | Yes | Path to trace corpus JSON (calls array) |
| `--tool-registry <path>` | No | Python module (.py) with tool implementations |
| `--seed <n>` | No | Random seed for deterministic replay (default: 42) |
| `--report <path>` | Yes | Output path for replay report JSON (use `stdout` for console) |
| `--verbose` / `-v` | No | Enable debug logging |
| `--no-idempotency-check` | No | Skip idempotency validation |

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | All calls passed, no regressions |
| 1 | One or more calls failed |
| 2 | Regressions detected (schema/idempotency) |
| 3 | Invalid input or configuration error |

## Input Formats

### Contract JSON

The contract file defines tool specifications. **Important: The implementation expected a 'tools' key but actually supports all three formats below.**

Supported formats:

**Format 1: Single Tool Spec**
```json
{
  "name": "echo",
  "description": "Echo tool that returns messages",
  "parameters": {
    "type": "object",
    "properties": {
      "message": { "type": "string" },
      "uppercase": { "type": "boolean", "default": false }
    },
    "required": ["message"]
  },
  "returns": {
    "type": "object",
    "properties": {
      "message": { "type": "string" },
      "original_length": { "type": "integer" }
    },
    "required": ["message", "original_length"]
  },
  "metadata": {
    "category": "io",
    "side_effects": false
  }
}
```

**Format 2: Multiple Tools (Mapping)**
```json
{
  "echo": {
    "name": "echo",
    "description": "Echo tool",
    "parameters": { "type": "object", "properties": { "message": { "type": "string" } } },
    "returns": { "type": "object", "properties": { "message": { "type": "string" } } }
  },
  "add": {
    "name": "add",
    "description": "Add two numbers",
    "parameters": {
      "type": "object",
      "properties": {
        "a": { "type": "number" },
        "b": { "type": "number" }
      },
      "required": ["a", "b"]
    },
    "returns": {
      "type": "object",
      "properties": {
        "result": { "type": "number" }
      },
      "required": ["result"]
    }
  }
}
```

**Format 3: Registry with 'tools' object**
```json
{
  "registry_id": "my-tools-v1",
  "version": "1.0.0",
  "tools": {
    "echo": { /* tool spec as above */ },
    "add": { /* tool spec */ }
  }
}
```
When using this format, the loader extracts the `tools` object automatically. Use this when organizing many tools together.

**Quick Reference: What format to use?**
- **1 tool** → Format 1 (simplest)
- **A few tools** → Format 2 (compact mapping)
- **Many tools or with metadata** → Format 3 (registry with 'tools' key)

### Trace Corpus JSON

The trace corpus contains tool calls to replay:

```json
{
  "trace_id": "test_trace_001",
  "calls": [
    {
      "call_id": "echo_001",
      "tool_name": "echo",
      "arguments": { "message": "Hello World", "uppercase": false },
      "timestamp": "2026-03-24T10:30:00Z"
    },
    {
      "call_id": "add_001",
      "tool_name": "add",
      "arguments": { "a": 5, "b": 3 },
      "timestamp": "2026-03-24T10:31:00Z"
    }
  ]
}
```

Alternatively, you can provide a direct array of calls:
```json
[
  {
    "call_id": "echo_001",
    "tool_name": "echo",
    "arguments": { "message": "Hello" }
  }
]
```

### Tool Implementation Module (Python)

The `--tool-registry` argument expects a Python module (.py file) containing tool functions:

```python
# tools/my_tools.py

def echo(arguments: dict) -> dict:
    """
    Echo tool implementation.

    Args:
        arguments: {"message": str, "uppercase": bool (optional)}

    Returns:
        {"message": str, "original_length": int, "type": str}
    """
    message = arguments.get("message", "")
    uppercase = arguments.get("uppercase", False)

    result = message.upper() if uppercase else message

    return {
        "message": result,
        "original_length": len(message),
        "type": "echo_result"
    }

def add(arguments: dict) -> dict:
    """Add two numbers."""
    a = arguments.get("a", 0)
    b = arguments.get("b", 0)
    return {"result": a + b}
```

**Important:** The function name must exactly match the tool name from the contract.

## Output Report

The JSON report contains:

| Field | Description |
|-------|-------------|
| `total_calls` | Total number of tool calls replayed |
| `successful_calls` | Number of successful calls |
| `failed_calls` | Number of failed calls |
| `schema_violations` | Array of output validation failures |
| `idempotency_violations` | Array of non-idempotent behaviors detected |
| `registration_errors` | Errors related to tool registration |
| `call_results` | Detailed results for each call |
| `generated_at` | Report generation timestamp |

Example report showing schema violation:
```json
{
  "total_calls": 3,
  "successful_calls": 2,
  "failed_calls": 1,
  "schema_violations": [
    {
      "call_id": "echo_002",
      "tool_name": "echo",
      "errors": ["Missing required property: original_length"],
      "output": {"message": "Hi"}
    }
  ],
  "idempotency_violations": [],
  "registration_errors": [],
  "generated_at": "2026-03-24T10:45:00.000Z"
}
```

## Example Test

```bash
# Run with the included test data
python3 main.py \
  --contract test_data/contract.json \
  --trace test_data/trace_echo_only.json \
  --report output/test_report.json \
  --verbose
```

Expected output:
```
[INFO] Loading contract from: test_data/contract.json
[INFO] Loaded 1 tool spec(s): echo
[INFO] Loading trace from: test_data/trace_echo_only.json
[INFO] Loaded 3 tool call(s)
[INFO] Registered mock implementation for 'echo'
[INFO] Starting replay...

==================================================
REPLAY SUMMARY
==================================================
Total calls:     3
Successful:      3
Failed:          0
Schema violations: 0
Idempotency violations: 0
Report saved:    output/test_report.json

STATUS: PASSED (no issues detected)
```

## Python API

```python
from main import (
    ToolRegistry, ToolSpec, ToolCall,
    load_contract, load_trace_corpus, Replayer
)
from pathlib import Path

# Load contract
specs = load_contract(Path("contract.json"))

# Initialize registry
registry = ToolRegistry()
registry.add_specs(specs)

# Register your tool implementations
def my_echo(args):
    return {
        "message": args["message"].upper() if args.get("uppercase") else args["message"],
        "original_length": len(args["message"]),
        "type": "echo_result"
    }

registry.register_implementation("echo", my_echo, "v1.0")

# Load trace
calls = load_trace_corpus(Path("trace.json"))

# Replay
replayer = Replayer(registry=registry, seed=42, verbose=True)
report = replayer.replay(calls)

print(f"Success rate: {report.successful_calls}/{report.total_calls}")
if report.has_regressions:
    print("Regressions detected!")
    for violation in report.schema_violations:
        print(f"  - {violation['tool_name']}: {violation['errors']}")
```

## Common Issues and Error Messages

### "Tool 'X' is not defined in the contract file"
**Cause:** The trace contains a tool call for a tool not specified in your contract JSON.

**Fix:** Add a tool specification for 'X' to your contract file, or remove those calls from the trace.

Example contract addition:
```json
{
  "tools": {
    "X": {
      "name": "X",
      "description": "Tool X",
      "parameters": { "type": "object", "properties": {} },
      "returns": { "type": "object", "properties": {} }
    }
  }
}
```

---

### "Tool 'X' has a contract specification but no runnable implementation was loaded"
**Cause:** The tool exists in the contract but the Python module either:
- Wasn't provided via `--tool-registry`
- Doesn't contain a function named 'X'
- The function has a signature mismatch

**Fix:** Provide `--tool-registry tools/my_tools.py` with a function like:
```python
def X(arguments: dict) -> dict:
    # your implementation
    return {"result": "ok"}
```

**Function signature options:**
1. Accept `arguments` dict directly: `def X(arguments: dict)`
2. Accept named parameters matching keys: `def X(param1, param2)` - will be called as `X(**arguments)`

---

### "Schema validation failed: Missing required property: ..."
**Cause:** The tool's output doesn't match the `returns` schema. A required field is missing or has wrong type.

**Fix:** Check your tool implementation returns **all** required fields from the contract's `returns.properties` section.

Example - contract expects:
```json
"returns": {
  "type": "object",
  "properties": {
    "message": {"type": "string"},
    "original_length": {"type": "integer"}
  },
  "required": ["message", "original_length"]
}
```
Your function must return: `{"message": "...", "original_length": 123}`

---

### "Non-idempotent: same input produced different output"
**Cause:** The same tool call (tool name + arguments) appeared multiple times in the trace and returned different outputs.

**Fix:** Check if your tool uses:
- Random values without seeding
- Timestamps
- External API calls with varying responses
- Global mutable state

For non-deterministic tools, either make them deterministic or denylist from idempotency checking with `--no-idempotency-check`.

---

### "Function signature mismatch. Expected parameters: ..., Received arguments keys: ..."
**Cause:** Your tool function parameters don't match the keys in the `arguments` dict from the trace.

**Fix:** Either:
- Change function to accept `**kwargs`: `def X(**arguments)`
- Or ensure the trace arguments match your parameter names exactly

---

### "Tool registry must be a Python .py file for implementations"
**Cause:** The `--tool-registry` argument points to a non-Python file or directory.

**Fix:** Provide a `.py` file path: `--tool-registry tools/my_tools.py`

---

### "Failed to load tool module: Syntax error"
**Cause:** Your Python module has syntax errors.

**Fix:** Run `python3 -m py_compile tools/my_tools.py` to check for syntax errors and fix them.

---

### "Invalid JSON in contract file"
**Cause:** The contract JSON is malformed (missing quotes, commas, braces).

**Fix:** Validate with `python3 -m json.tool contract.json` to see the syntax error.

## Project Structure

```
create-a-tool-call-sandbox-replayer-for/
|-- main.py              # Main CLI and replay engine
|-- README.md            # This file
|-- requirements.txt     # Python dependencies (empty - stdlib only)
|-- test_data/
|   |-- contract.json    # Sample tool contract
|   |-- trace.json       # Sample trace corpus
|-- tools/
|   |-- my_tools.py      # Example tool implementations
|-- output/              # Generated reports (created on run)
```

## Limitations

- **Mock implementations** generate deterministic but simple outputs; they don't execute external APIs
- **Schema validation** focuses on structure and types, not semantic correctness
- **Side-effect detection** requires manual state snapshotting; not automatic
- **Idempotency checking** is based on output equality - two different valid outputs with the same semantics may trigger false positives

## License

MIT
