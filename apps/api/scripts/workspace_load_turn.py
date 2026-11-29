def pending_turn(response, turn, elapsed_ms):
    if response.status_code not in {202, 502, 504}:
        return False
    turn.update(outcome="awaiting_transport_settlement", transport_error=f"HTTP_{response.status_code}",
                transport_elapsed_ms=elapsed_ms)
    return True


def settled_outcome(turn, expected_timeout):
    if turn.get("status") == 202:
        return "completed_after_acceptance"
    return "completed_after_transport_timeout" if expected_timeout else "transport_timeout_latency_regression"
