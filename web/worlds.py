"""The worlds a visitor can pick. Walls are (x1, y1, x2, y2) segments in meters."""
from dataclasses import dataclass


def _rect(x1, y1, x2, y2):
    return [(x1, y1, x2, y1), (x2, y1, x2, y2), (x2, y2, x1, y2), (x1, y2, x1, y1)]


@dataclass(frozen=True)
class World:
    id: str
    label: str
    walls: tuple
    start: tuple  # (x, y, yaw) where the robot begins

    @property
    def bounds(self):
        xs = [v for w in self.walls for v in (w[0], w[2])]
        ys = [v for w in self.walls for v in (w[1], w[3])]
        return [min(xs), min(ys), max(xs), max(ys)]


HOUSE_WALLS = tuple(
    _rect(0, 0, 8, 6)                  # outside walls
    + [(4, 0, 4, 2.4), (4, 3.6, 4, 6)]  # divider with a door between y 2.4 and 3.6
    + [(4, 3, 6.5, 3)]                 # wall splitting the right side, with a gap at the east end
    + _rect(1.0, 1.0, 2.0, 2.0)        # table
    + _rect(2.5, 4.5, 3.8, 5.3)        # sofa
    + _rect(6.0, 4.4, 7.4, 5.2)        # bed
)

WORLDS = {
    w.id: w
    for w in (
        World("house", "House", HOUSE_WALLS, (0.8, 4.2, 0.0)),
        World("empty", "Empty world", tuple(_rect(-4, -4, 4, 4)), (0.0, 0.0, 0.0)),
    )
}
