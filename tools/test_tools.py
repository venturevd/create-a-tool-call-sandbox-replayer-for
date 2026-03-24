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
    return {
        "sum": a + b,
        "operation": "addition"
    }
