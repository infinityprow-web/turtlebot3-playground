"""
Tests for the random maps in web/worlds.py. They need no database.

Run from the project root:

    pytest web/tests/test_worlds.py
"""

from collections import deque
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from web.sim import SimRobot  # noqa: E402
from web.worlds import random_world, RANDOM_ARENA  # noqa: E402

CLEARANCE = 0.15  # half the robot's width: keep this far from any wall
CELL = 0.1


def _point_segment_distance(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    length_sq = dx * dx + dy * dy
    t = 0.0 if length_sq == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / length_sq))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _clearance(world, x, y):
    return min(_point_segment_distance(x, y, *w) for w in world.walls)


def test_same_seed_gives_the_same_map():
    first = random_world(42)
    again = random_world(42)
    assert first.walls == again.walls
    assert first.start == again.start
    assert first.key == again.key == 'random-42'


def test_different_seeds_give_different_maps():
    assert random_world(1).walls != random_world(2).walls


def test_robot_starts_clear_of_walls_inside_the_arena():
    x0, y0, x1, y1 = RANDOM_ARENA
    for seed in range(30):
        world = random_world(seed)
        sx, sy, _ = world.start
        assert x0 < sx < x1 and y0 < sy < y1
        assert _clearance(world, sx, sy) > CLEARANCE, f'seed {seed} starts inside a wall'


def test_every_free_cell_is_reachable_from_the_start():
    x0, y0, x1, y1 = RANDOM_ARENA
    for seed in range(10):
        world = random_world(seed)
        n = round((x1 - x0) / CELL)

        def centre(i, j):
            return x0 + (i + 0.5) * CELL, y0 + (j + 0.5) * CELL

        free = {
            (i, j)
            for i in range(n)
            for j in range(n)
            if _clearance(world, *centre(i, j)) > CLEARANCE
        }
        sx, sy, _ = world.start
        start = (int((sx - x0) // CELL), int((sy - y0) // CELL))
        assert start in free

        seen = {start}
        queue = deque([start])
        while queue:
            i, j = queue.popleft()
            for nxt in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if nxt in free and nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        assert seen == free, f'seed {seed}: {len(free - seen)} free cells are cut off'


def test_the_simulator_accepts_a_random_map():
    world = random_world(7)
    robot = SimRobot(world, realtime=False)
    snap = robot.snapshot()
    assert snap['world'] == 'random-7'
    assert snap['walls'] and snap['bounds'] == [-4.0, -4.0, 4.0, 4.0]
