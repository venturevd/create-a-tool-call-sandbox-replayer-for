# Call counter for testing non-idempotent behavior
_call_count = 0

def get_count(arguments: dict) -> dict:
    """Returns an incrementing counter (non-idempotent)."""
    global _call_count
    _call_count += 1
    return {
        "count": _call_count,
        "type": "counter_result"
    }


def echo(arguments: dict) -> dict:
    """Echo tool implementation."""
    message = arguments.get("message", "")
    uppercase = arguments.get("uppercase", False)
    result = message.upper() if uppercase else message
    return {
        "message": result,
        "original_length": len(message),
        "type": "echo_result"
    }
