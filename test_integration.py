#!/usr/bin/env python3
"""
Basic integration tests for the Tool Call Sandbox Replayer.
"""
import json
import tempfile
from pathlib import Path
from main import (
    load_contract,
    load_trace_corpus,
    ToolRegistry,
    ReplayReport,
    run_replay,
)


def test_load_contract():
    """Test contract loading."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump({
            "name": "test_tool",
            "description": "Test tool",
            "parameters": {"type": "object", "properties": {}},
            "returns": {"type": "object", "properties": {}}
        }, f)
        f.flush()

        specs = load_contract(Path(f.name))
        assert isinstance(specs, dict)
        assert "test_tool" in specs
        assert specs["test_tool"].name == "test_tool"
        assert specs["test_tool"].description == "Test tool"
        print("PASS: test_load_contract")


def test_load_trace_corpus():
    """Test trace corpus loading."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump({
            "trace_id": "test_trace",
            "calls": [
                {
                    "call_id": "call_001",
                    "tool_name": "test_tool",
                    "arguments": {"param": "value"},
                    "timestamp": "2026-03-24T00:00:00Z"
                }
            ]
        }, f)
        f.flush()

        calls = load_trace_corpus(Path(f.name))
        assert len(calls) == 1
        assert calls[0].call_id == "call_001"
        assert calls[0].tool_name == "test_tool"
        print("PASS: test_load_trace_corpus")


def test_tool_registry():
    """Test ToolRegistry class."""
    from main import ToolSpec, ToolRegistry

    registry = ToolRegistry()
    spec = ToolSpec(
        name="test_tool",
        description="Test tool",
        parameters={"type": "object", "properties": {}},
        returns={"type": "object", "properties": {}}
    )
    registry.add_spec(spec)
    assert registry.get_spec("test_tool") is spec
    assert "test_tool" in registry.get_all_specs()
    print("PASS: test_tool_registry")


def test_replay_run():
    """Test run_replay function."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create minimal contract
        contract = {
            "name": "test_tool",
            "description": "Test tool",
            "parameters": {"type": "object", "properties": {}},
            "returns": {"type": "object", "properties": {}}
        }
        contract_path = Path(tmpdir) / "contract.json"
        with open(contract_path, 'w') as f:
            json.dump(contract, f)

        # Create minimal trace
        trace = {
            "calls": [
                {"call_id": "call_1", "tool_name": "test_tool", "arguments": {}, "timestamp": "2026-01-01T00:00:00Z"}
            ]
        }
        trace_path = Path(tmpdir) / "trace.json"
        with open(trace_path, 'w') as f:
            json.dump(trace, f)

        # Create tool module
        tools_path = Path(tmpdir) / "tools.py"
        with open(tools_path, 'w') as f:
            f.write('def test_tool(arguments): return {"result": "ok"}')

        report_path = Path(tmpdir) / "report.json"

        report = run_replay(
            contract_path=str(contract_path),
            trace_path=str(trace_path),
            tool_registry_path=str(tools_path),
            seed=42,
            verbose=False,
            check_idempotency=True,
        )

        assert report.total_calls == 1
        assert report.successful_calls == 1
        print("PASS: test_replay_run")


def test_missing_file_error():
    """Test error handling for missing files."""
    try:
        load_contract(Path("nonexistent.json"))
        assert False, "Should have raised an exception"
    except (FileNotFoundError, ValueError) as e:
        assert "not found" in str(e).lower() or "failed" in str(e).lower()
        print("PASS: test_missing_file_error")


if __name__ == "__main__":
    print("Running integration tests...")
    test_load_contract()
    test_load_trace_corpus()
    test_tool_registry()
    test_replay_run()
    test_missing_file_error()
    print("\nAll tests passed!")
