#!/usr/bin/env python3
"""
Contract Loader for Tool Sandbox Replayer

Loads and validates integration contracts from JSON files.
Provides CLI for validating contract files independently.

Usage:
    python3 contract_loader.py --contract <path>
    python3 contract_loader.py --validate <path>
"""

from __future__ import annotations
import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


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
        """Create a Contract from a dictionary."""
        return cls(
            name=data.get("name", "unknown"),
            description=data.get("description", ""),
            parameters=data.get("parameters", {}),
            returns=data.get("returns", {}),
            metadata=data.get("metadata", {})
        )

    def to_dict(self) -> dict[str, Any]:
        """Convert Contract to a dictionary."""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
            "returns": self.returns,
            "metadata": self.metadata
        }

    def validate(self) -> list[str]:
        """
        Validate the contract structure and required fields.

        Returns:
            List of validation errors. Empty list means valid.
        """
        errors = []

        # Check required fields
        if not self.name or self.name == "unknown":
            errors.append("Contract must have a 'name' field")

        if not self.description:
            errors.append("Contract must have a 'description' field")

        # Validate parameters schema
        if not isinstance(self.parameters, dict):
            errors.append("'parameters' must be a JSON Schema object")
        else:
            param_errors = self._validate_schema_structure(self.parameters, "parameters")
            errors.extend(param_errors)

        # Validate returns schema
        if not isinstance(self.returns, dict):
            errors.append("'returns' must be a JSON Schema object")
        else:
            return_errors = self._validate_schema_structure(self.returns, "returns")
            errors.extend(return_errors)

        # Validate metadata (optional but should be dict)
        if not isinstance(self.metadata, dict):
            errors.append("'metadata' must be an object")

        return errors

    @staticmethod
    def _validate_schema_structure(schema: dict[str, Any], field_name: str) -> list[str]:
        """
        Validate a JSON schema structure.

        Args:
            schema: The schema dictionary to validate
            field_name: Name of the field (for error messages)

        Returns:
            List of validation errors
        """
        errors = []

        # Check for type field
        if "type" not in schema:
            errors.append(f"{field_name}: missing 'type' field")
        else:
            valid_types = ["object", "array", "string", "number", "integer", "boolean", "null"]
            if schema["type"] not in valid_types:
                errors.append(f"{field_name}: invalid type '{schema['type']}'")

        # If type is object, check properties structure
        if schema.get("type") == "object":
            if "properties" not in schema:
                errors.append(f"{field_name}: object type must have 'properties' field")
            elif not isinstance(schema["properties"], dict):
                errors.append(f"{field_name}: 'properties' must be an object")

        # If type is array, check items schema
        if schema.get("type") == "array":
            if "items" not in schema:
                errors.append(f"{field_name}: array type must have 'items' field")

        return errors


def load_contract(path: Path) -> Contract:
    """
    Load an integration contract from a JSON file.

    Args:
        path: Path to the contract JSON file

    Returns:
        Contract object

    Raises:
        ValueError: If the file cannot be loaded or parsed
        FileNotFoundError: If the file does not exist
    """
    if not path.exists():
        raise FileNotFoundError(f"Contract file not found: {path}")

    try:
        content = path.read_text()
        data = json.loads(content)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON in contract file: {e}")
    except Exception as e:
        raise ValueError(f"Failed to read contract file: {e}")

    contract = Contract.from_dict(data)

    # Run validation
    errors = contract.validate()
    if errors:
        error_msg = "Contract validation failed:\n" + "\n".join(f"  - {e}" for e in errors)
        raise ValueError(error_msg)

    return contract


def validate_contract_file(path: Path) -> bool:
    """
    Validate a contract file and print results.

    Args:
        path: Path to the contract file

    Returns:
        True if valid, False otherwise
    """
    try:
        contract = load_contract(path)
        print(f"Contract: {contract.name}")
        print(f"Description: {contract.description}")
        print(f"Parameters: {contract.parameters.get('type', 'unknown')} type")
        print(f"Returns: {contract.returns.get('type', 'unknown')} type")
        print(f"Metadata: {len(contract.metadata)} entries")
        print("\nValidation: PASSED")
        return True
    except Exception as e:
        print(f"Validation: FAILED")
        print(f"Error: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(
        description="Contract Loader - Load and validate integration contracts",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Validate a contract file
  python3 contract_loader.py --contract contract.json

  # Just validate without loading (check structure only)
  python3 contract_loader.py --validate contract.json
        """
    )

    parser.add_argument(
        "--contract", "-c",
        required=False,
        help="Path to the contract JSON file to load"
    )

    parser.add_argument(
        "--validate", "-v",
        required=False,
        help="Path to the contract JSON file to validate"
    )

    args = parser.parse_args()

    if not args.contract and not args.validate:
        parser.print_help()
        return 0

    result = False
    path = Path(args.contract or args.validate)

    if args.validate:
        print(f"Validating: {path}")
        result = validate_contract_file(path)
    else:
        try:
            contract = load_contract(path)
            print(f"Loaded contract: {contract.name}")
            print(f"Description: {contract.description}")
            print("\nContract structure is valid.")
            result = True
        except Exception as e:
            print(f"Error loading contract: {e}", file=sys.stderr)
            result = False

    return 0 if result else 1


if __name__ == "__main__":
    sys.exit(main())
