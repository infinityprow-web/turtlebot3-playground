"""
The worlds a visitor can pick, matching the official TurtleBot3 simulation worlds.

House walls come from web/data/turtlebot3_house.json, produced by web/scripts/extract_house.py from
the official model (Apache-2.0, ROBOTIS TurtleBot3 simulations). The Empty world has no walls, as
in the official empty_world. Walls are (x1, y1, x2, y2) segments in meters. Robots spawn at the
official launch-file positions.
"""

from dataclasses import dataclass
import json
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / 'data'


@dataclass(frozen=True)
class World:
    key: str
    label: str
    walls: tuple
    start: tuple  # (x, y, yaw) where the robot begins
    view: tuple  # (xmin, ymin, xmax, ymax) shown when the world has no walls

    @property
    def bounds(self):
        if not self.walls:
            return list(self.view)
        xs = [v for w in self.walls for v in (w[0], w[2])]
        ys = [v for w in self.walls for v in (w[1], w[3])]
        return [min(xs), min(ys), max(xs), max(ys)]


HOUSE_WALLS = tuple(
    tuple(w) for w in json.loads((DATA_DIR / 'turtlebot3_house.json').read_text())['walls']
)

WORLDS = {
    w.key: w
    for w in (
        # Spawn position from turtlebot3_house.launch.py (x_pose -2.0, y_pose -0.5).
        World('house', 'House', HOUSE_WALLS, (-2.0, -0.5, 0.0), (-4.0, -4.0, 4.0, 4.0)),
        # Spawn position from empty_world.launch.py (x_pose 0.0, y_pose 0.0). No walls.
        World('empty', 'Empty world', (), (0.0, 0.0, 0.0), (-4.0, -4.0, 4.0, 4.0)),
    )
}
