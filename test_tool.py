#!/usr/bin/env python3
"""
Quick test script for tool-sandbox-replay.
"""
import subprocess
import sys
from pathlib import Path

def test_help():
    """Test --help flag works."""
    result = subprocess.run(
        [sys.executable, "main.py", "--help"],
        capture_output=True,
        text=True
    )
    assert result.returncode == 0, f"Help failed: {result.stderr}"
    assert "Tool Sandbox Replayer" in result.stdout, "Help output missing title"
    print("PASS: --help works")

def test_basic_replay():
    """Test basic replay with mock implementations."""
    output_path = Path("output/test_basic.json")
    if output_path.exists():
        output_path.unlink()

    result = subprocess.run(
        [sys.executable, "main.py",
         "--contract", "test_data/contract.json",
         "--trace", "test_data/trace_echo_only.json",
         "--report", str(output_path)],
        capture_output=True,
        text=True
    )
    assert result.returncode == 0, f"Replay failed: {result.stderr}"
    assert output_path.exists(), "Report file not created"
    assert "PASSED" in result.stdout, "Expected PASSED in output"
    print("PASS: Basic replay works")

def test_verbose_mode():
    """Test verbose mode shows log messages."""
    result = subprocess.run(
        [sys.executable, "main.py",
         "--contract", "test_data/contract.json",
         "--trace", "test_data/trace_echo_only.json",
         "--report", "output/test_verbose.json",
         "--verbose"],
        capture_output=True,
        text=True
    )
    assert result.returncode == 0, f"Verbose replay failed: {result.stderr}"
    # Verbose output goes to stdout, not stderr
    output = result.stdout + result.stderr
    assert "[INFO]" in output, "Expected [INFO] logs in verbose mode"
    print("PASS: Verbose mode works")

def test_missing_contract():
    """Test error handling for missing contract."""
    result = subprocess.run(
        [sys.executable, "main.py",
         "--contract", "nonexistent.json",
         "--trace", "test_data/trace_echo_only.json",
         "--report", "output/test_missing.json"],
        capture_output=True,
        text=True
    )
    assert result.returncode == 3, f"Expected exit code 3, got {result.returncode}"
    assert "not found" in result.stderr.lower() or "failed" in result.stderr.lower(), \
        f"Expected error message: {result.stderr}"
    print("PASS: Missing contract error handling works")

def test_invalid_json():
    """Test error handling for invalid JSON."""
    # Create invalid JSON temporarily
    bad_file = Path("output/bad_contract.json")
    bad_file.write_text("{ invalid json }")

    result = subprocess.run(
        [sys.executable, "main.py",
         "--contract", str(bad_file),
         "--trace", "test_data/trace_echo_only.json",
         "--report", "output/test_invalid.json"],
        capture_output=True,
        text=True
    )
    bad_file.unlink(missing_ok=True)
    assert result.returncode == 3, f"Expected exit code 3, got {result.returncode}"
    print("PASS: Invalid JSON error handling works")

if __name__ == "__main__":
    print("Running tool-sandbox-replay tests...")
    test_help()
    test_basic_replay()
    test_verbose_mode()
    test_missing_contract()
    test_invalid_json()
    print("\nAll tests passed!")
