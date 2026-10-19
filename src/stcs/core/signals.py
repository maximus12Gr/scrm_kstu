"""Fixed two-phase signal plan with mandatory clearance intervals."""


DEFAULT_SIGNAL_PLAN = {
    "green_seconds": 30,
    "yellow_seconds": 3,
    "all_red_seconds": 1,
}


def get_signal(
    intersection_id,
    time_seconds,
    green_seconds=30,
    yellow_seconds=3,
    all_red_seconds=1,
):
    """Return the signal aspect at an intersection and model time."""
    del intersection_id  # The first fixed plan uses the same cycle at every node.
    durations = (green_seconds, yellow_seconds, all_red_seconds)
    if any(not isinstance(value, int) or isinstance(value, bool) or value <= 0 for value in durations):
        raise ValueError("Signal phase durations must be positive integers")
    if not isinstance(time_seconds, (int, float)) or isinstance(time_seconds, bool) or time_seconds < 0:
        raise ValueError("time_seconds must be a non-negative number")

    cycle = 2 * (green_seconds + yellow_seconds + all_red_seconds)
    t = time_seconds % cycle
    if t < green_seconds:
        return "NS_GREEN"
    t -= green_seconds
    if t < yellow_seconds:
        return "NS_YELLOW"
    t -= yellow_seconds
    if t < all_red_seconds:
        return "ALL_RED"
    t -= all_red_seconds
    if t < green_seconds:
        return "EW_GREEN"
    t -= green_seconds
    if t < yellow_seconds:
        return "EW_YELLOW"
    return "ALL_RED"
