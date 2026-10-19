"""Direction and turn helpers for the fixed 3x3 demonstration network."""


_DIRECTIONS = ("NORTH", "EAST", "SOUTH", "WEST")
_BOUNDARY_HEADING = {
    "north": "SOUTH",  # a vehicle enters from the north, heading south
    "east": "WEST",
    "south": "NORTH",
    "west": "EAST",
}


def get_direction(from_point, to_point, boundary_sides=None):
    """Return the cardinal travel direction between adjacent points."""
    boundary_sides = boundary_sides or {}

    if from_point in boundary_sides:
        return _BOUNDARY_HEADING.get(boundary_sides[from_point])
    if to_point in boundary_sides:
        return {
            "north": "NORTH",
            "east": "EAST",
            "south": "SOUTH",
            "west": "WEST",
        }.get(boundary_sides[to_point])

    try:
        a = int(from_point[1:])
        b = int(to_point[1:])
    except (TypeError, ValueError, IndexError):
        return None

    row_a, col_a = divmod(a - 1, 3)
    row_b, col_b = divmod(b - 1, 3)
    if row_a == row_b and col_b == col_a + 1:
        return "EAST"
    if row_a == row_b and col_b == col_a - 1:
        return "WEST"
    if col_a == col_b and row_b == row_a + 1:
        return "SOUTH"
    if col_a == col_b and row_b == row_a - 1:
        return "NORTH"
    return None


def turn_direction(incoming_direction, outgoing_direction):
    """Return STRAIGHT, RIGHT or LEFT for two travel directions."""
    if incoming_direction not in _DIRECTIONS or outgoing_direction not in _DIRECTIONS:
        return None

    difference = (
        _DIRECTIONS.index(outgoing_direction)
        - _DIRECTIONS.index(incoming_direction)
    ) % 4
    return {0: "STRAIGHT", 1: "RIGHT", 3: "LEFT"}.get(difference)


def choose_next_road(incoming_road, outgoing_roads, rng, boundary_sides=None):
    """Choose a legal next road using the incoming road's turn probabilities."""
    boundary_sides = boundary_sides or {}
    intersection = incoming_road["to"]
    incoming_direction = get_direction(
        incoming_road["from"], intersection, boundary_sides
    )
    if incoming_direction is None:
        return None

    probabilities = incoming_road.get(
        "turn_probabilities",
        {"straight": 0.70, "right": 0.15, "left": 0.15},
    )
    movement_names = {
        "STRAIGHT": "straight",
        "RIGHT": "right",
        "LEFT": "left",
    }
    candidates = []
    weights = []

    for road in outgoing_roads:
        outgoing_direction = get_direction(
            intersection, road["to"], boundary_sides
        )
        movement = turn_direction(incoming_direction, outgoing_direction)
        if movement is None:
            continue
        probability = probabilities.get(movement_names[movement], 0)
        if probability > 0:
            candidates.append(road)
            weights.append(probability)

    if not candidates:
        return None
    return rng.choices(candidates, weights=weights, k=1)[0]
