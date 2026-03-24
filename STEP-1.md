# Step 1: Core: Create CLI interface

**File to create:** `main.py`
**Estimated size:** ~120 lines

## Instructions

Write a Python script that: Write a Python script that implements a CLI tool with argparse for the following arguments:
--contract <path>: Path to the integration contract file
--trace <path>: Path to the trace corpus file
--tool-registry <path>: Path to the tool registry file
--seed <n>: Random seed for deterministic execution
--report <out>: Output report path
The script should parse these arguments and provide a help message when --help is used.

## Verification

Run: `python3 main.py --help`
