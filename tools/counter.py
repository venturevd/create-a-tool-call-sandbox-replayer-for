# Module-level state to simulate non-idempotent behavior
_call_count = 0

def get_count() -> dict:
    """Returns an incrementing counter (non-idempotent)."""
    global _call_count
    _call_count += 1
    return {
        "count": _call_count,
        "type": "counter_result"
    }
