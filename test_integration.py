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
    load_tool_registry,
    SandboxReplayEngine,
    ReplayReport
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

        contract = load_contract(Path(f.name))
        assert contract.name == "test_tool"
        assert contract.description == "Test tool"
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


def test_load_tool_registry():
    """Test tool registry loading."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump({
            "tools": {
                "test_tool": {
                    "module_path": "nonexistent.py",
                    "description": "A test tool"
                }
            }
        }, f)
        f.flush()

        registry = load_tool_registry(Path(f.name))
        assert "test_tool" in registry.tools
        assert registry.tools["test_tool"]["description"] == "A test tool"
        print("PASS: test_load_tool_registry")


def test_replay_engine_initialization():
    """Test SandboxReplayEngine initialization."""
    registry = load_tool_registry(Path("test_data/registry.json"))
    contract = load_contract(Path("test_data/contract.json"))

    engine = SandboxReplayEngine(
        registry=registry,
        contract=contract,
        seed=42,
        tool_path=Path("tools")
    )
    assert engine.seed == 42
    assert engine.contract.name == "echo"
    print("PASS: test_replay_engine_initialization")


def test_missing_file_error():
    """Test error handling for missing files."""
    try:
        load_contract(Path("nonexistent.json"))
        assert False, "Should have raised ValueError"
    except ValueError as e:
        assert "not found" in str(e).lower() or "failed" in str(e).lower()
        print("PASS: test_missing_file_error")


if __name__ == "__main__":
    print("Running integration tests...")
    test_load_contract()
    test_load_trace_corpus()
    test_load_tool_registry()
    test_replay_engine_initialization()
    test_missing_file_error()
    print("\nAll tests passed!")
