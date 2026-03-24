def echo(message: str, uppercase: bool = False) -> dict:
    """Echo back the message with optional uppercase transformation."""
    result = message
    if uppercase:
        result = result.upper()
    return {
        "message": result,
        "original_length": len(message),
        "type": "echo_result"
    }


def add(a: int, b: int) -> dict:
    """Add two numbers."""
    return {
        "sum": a + b,
        "operation": "addition"
    }


def create_item(name: str, tags: list = None) -> dict:
    """Create a new item (side-effect simulation)."""
    if tags is None:
        tags = []
    return {
        "id": f"item_{hash(name) % 10000}",
        "name": name,
        "tags": tags,
        "created": True,
        "status": "created"
    }
