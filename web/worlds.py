"""
The worlds a visitor can pick, matching the official TurtleBot3 simulation worlds.

House walls come from web/data/turtlebot3_house.json, produced by web/scripts/extract_house.py from
the official model (Apache-2.0, ROBOTIS TurtleBot3 simulations). The Empty world has no walls, as
in the official empty_world. Walls are (x1, y1, x2, y2) segments in meters. Robots spawn at the
official launch-file positions.
"""

from dataclasses import dataclass
import json
import math
from pathlib import Path
import random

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

# --- random maps ----------------------------------------------------------------

RANDOM_ARENA = (-4.0, -4.0, 4.0, 4.0)
ROOM_MAX_SIDE = 4.0  # a room longer than this on its longer side is split again
DOOR_WIDTH = 0.9


def random_world(seed):
    """
    A house-like map built from `seed`: the same seed always gives the same map.

    The arena is split into rooms, recursively. Each split is a wall with one doorway in it, so
    every room connects to every other room. The robot starts at the centre of a random room.
    """
    rng = random.Random(seed)
    x0, y0, x1, y1 = RANDOM_ARENA
    walls = [(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)]
    rooms = []
    _split(rng, RANDOM_ARENA, walls, rooms)
    rx0, ry0, rx1, ry1 = rng.choice(rooms)
    start = ((rx0 + rx1) / 2, (ry0 + ry1) / 2, rng.uniform(-math.pi, math.pi))
    return World(
        key=f'random-{seed}',
        label='Random map',
        walls=tuple(walls),
        start=start,
        view=RANDOM_ARENA,
    )


def _split(rng, box, walls, rooms):
    x0, y0, x1, y1 = box
    width, height = x1 - x0, y1 - y0
    if max(width, height) <= ROOM_MAX_SIDE:
        rooms.append(box)
        return
    margin = DOOR_WIDTH / 2 + 0.3
    if width >= height:
        cut = x0 + width * rng.uniform(0.35, 0.65)
        door = rng.uniform(y0 + margin, y1 - margin)
        walls += [(cut, y0, cut, door - DOOR_WIDTH / 2), (cut, door + DOOR_WIDTH / 2, cut, y1)]
        _split(rng, (x0, y0, cut, y1), walls, rooms)
        _split(rng, (cut, y0, x1, y1), walls, rooms)
    else:
        cut = y0 + height * rng.uniform(0.35, 0.65)
        door = rng.uniform(x0 + margin, x1 - margin)
        walls += [(x0, cut, door - DOOR_WIDTH / 2, cut), (door + DOOR_WIDTH / 2, cut, x1, cut)]
        _split(rng, (x0, y0, x1, cut), walls, rooms)
        _split(rng, (x0, cut, x1, y1), walls, rooms)
