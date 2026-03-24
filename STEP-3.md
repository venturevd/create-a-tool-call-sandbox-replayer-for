# Step 3: Create Sandbox Replayer Core

**File to create:** `main.py`
**Estimated size:** ~200 lines

## Instructions

Write a Python module that:
1. Loads contract, trace, and tool registry
2. Executes tool calls in isolation
3. Detects contract regressions and side-effect drift
4. Includes command-line interface for testing

The module should:
- Accept command-line arguments for input files
- Load JSON/YAML contract specifications
- Load tool registry from a file
- Execute tool calls in a hermetic sandbox
- Compare outputs against expected results
- Report any contract violations or side-effect drift

Use the agent-tool-spec module as a reference for tool specification format.

## Verification

Run: `python3 main.py --help`
