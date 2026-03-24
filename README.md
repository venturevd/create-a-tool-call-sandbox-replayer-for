# Tool Sandbox Replayer

**Hermetic replay for agent-to-tool integration contract regression testing.**

Replays tool calls from a trace corpus in a controlled sandbox environment, validates outputs against the integration contract schema, detects idempotency violations, and identifies side-effect drift.

## Why This Exists

Existing tools validate contracts and detect drift, but they don't provide a deterministic "what would happen if we replay the same tool calls now?" harness that isolates side effects. This is critical for diagnosing builder/tester failures where issues are caused by subtle integration/runtime differences rather than spec mismatches.

## Installation

```bash
# Install dependencies
pip install jsonschema --break-system-packages

# Or install all requirements
pip install -r requirements.txt --break-system-packages
```

## Quick Start

```bash
# Replay a trace with mock implementations, generate report
python3 tool_sandbox_replay.py \
  --contract test_data/contract.json \
  --trace test_data/trace.json \
  --report output/report.json \
  --verbose

# With specific seed for reproducibility
python3 tool_sandbox_replay.py \
  --contract test_data/contract.json \
  --trace test_data/trace_echo_only.json \
  --seed 42 \
  --report output/report_42.json
```

## CLI Options

| Option | Required | Description |
|--------|----------|-------------|
| `--contract <path>` | Yes | Path to tool contract JSON (single spec or registry) |
| `--trace <path>` | Yes | Path to trace corpus JSON (calls array) |
| `--tool-registry <path>` | No | Optional Python module with tool implementations |
| `--seed <n>` | No | Random seed for deterministic replay |
| `--report <path>` | Yes | Output path for replay report JSON |
| `--verbose` / `-v` | No | Enable debug logging |
| `--no-idempotency-check` | No | Skip idempotency validation |

## Input Formats

### Contract JSON

Single tool spec:
```json
{
  "name": "echo",
  "description": "Echo tool that returns messages",
  "parameters": {
    "type": "object",
    "properties": {
      "message": { "type": "string" }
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
    "side_effects": false,
    "idempotency": "safe"
  }
}
```

Registry format:
```json
{
  "echo": { /* spec as above */ },
  "add": { /* spec */ }
}
```

### Trace Corpus JSON

```json
{
  "trace_id": "test_trace_001",
  "calls": [
    {
      "call_id": "echo_001",
      "tool_name": "echo",
      "arguments": {"message": "Hello World", "uppercase": false},
      "timestamp": "2026-03-24T10:30:00Z"
    },
    {
      "call_id": "add_001",
      "tool_name": "add",
      "arguments": {"a": 5, "b": 3},
      "timestamp": "2026-03-24T10:31:00Z"
    }
  ]
}
```

## Output Report

The JSON report contains:

| Field | Description |
|-------|-------------|
| `total_calls` | Total number of tool calls replayed |
| `passed_calls` | Number of successful calls |
| `failed_calls` | Number of failed calls |
| `success_rate` | Fraction of calls that passed |
| `has_regressions` | True if schema violations or idempotency issues detected |
| `schema_violations` | Array of output validation failures |
| `idempotency_violations` | Array of non-idempotent behaviors detected |
| `side_effect_detections` | Side-effect drift findings |
| `start_time` / `end_time` | Replay timestamps |

Example report:
```json
{
  "total_calls": 3,
  "passed_calls": 2,
  "failed_calls": 1,
  "success_rate": 0.67,
  "has_regressions": true,
  "schema_violations": [
    {
      "call_id": "echo_002",
      "tool_name": "echo",
      "error": "'original_length' is a required property",
      "output": {"message": "Hi"}
    }
  ],
  "idempotency_violations": [],
  "side_effect_detections": [],
  "start_time": "2026-03-24T10:45:00Z",
  "end_time": "2026-03-24T10:45:01Z"
}
```

## Return Codes

| Code | Meaning |
|------|---------|
| 0 | All calls passed, no regressions |
| 1 | One or more calls failed |
| 2 | Regressions detected (schema/idempotency) |
| 3 | Invalid input or configuration |

## Example Test

```bash
# Run with the included test data
python3 tool_sandbox_replay.py \
  --contract test_data/contract.json \
  --trace test_data/trace_echo_only.json \
  --report output/test_report.json \
  --verbose
```

Expected output:
```
[PASS] All 3 calls succeeded with no regressions
```

## Python API

```python
from sandbox_environment import SandboxEnvironment, ToolSpec, load_trace_corpus

# Initialize sandbox
sandbox = SandboxEnvironment(seed=42, verbose=True)

# Register a tool
def my_echo(args):
    return {"message": args["message"].upper() if args.get("uppercase") else args["message"]}

sandbox.register_tool("echo", my_echo)

# Register spec for validation
spec = ToolSpec(
    name="echo",
    description="Echo tool",
    parameters={
        "type": "object",
        "properties": {"message": {"type": "string"}},
        "required": ["message"]
    },
    returns={
        "type": "object",
        "properties": {
            "message": {"type": "string"},
            "original_length": {"type": "integer"}
        },
        "required": ["message", "original_length"]
    }
)
sandbox.register_tool_specs([spec])

# Replay trace
trace = load_trace_corpus("trace.json")
report = sandbox.replay_trace(trace)

print(f"Success rate: {report.success_rate * 100:.1f}%")
```

## Project Structure

```
create-a-tool-call-sandbox-replayer-for/
|-- sandbox_environment.py  # Core sandbox classes
|-- tool_sandbox_replay.py  # CLI entry point
|-- requirements.txt        # Dependencies
|-- README.md              # This file
|-- test_data/
    |-- contract.json      # Sample tool contract
    |-- contract_add.json  # Additional tool contract
    |-- contract_counter.json
    |-- trace.json         # Sample trace corpus
    |-- trace_echo_only.json
    |-- trace_duplicate.json
    |-- trace_counter.json
```

## Limitations

- Mock implementations generate deterministic but simple outputs; they don't actually execute external APIs
- Side-effect detection requires explicit state snapshotting; not automatic for all external resources
- Idempotency checking is based on cached identical-input results; cannot detect all forms of side-effects
- Schema validation uses `jsonschema` library; ensure your schemas are compatible

## License

MIT
