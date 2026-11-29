"""
Tests for the web simulator.

Run from the project root:  pytest web/tests
"""

import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from web.sim import SimRobot  # noqa: E402
from web.tools import call_tool  # noqa: E402
from web.worlds import World, WORLDS  # noqa: E402


def robot_with_wall_at(x_wall):
    """Return a robot at the origin facing +x, with one wall across its path at x = x_wall."""
    world = World(
        key='test',
        label='test',
        walls=((x_wall, -2.0, x_wall, 2.0),),
        start=(0.0, 0.0, 0.0),
        view=(-4.0, -4.0, 4.0, 4.0),
    )
    return SimRobot(world, realtime=False)


def test_forward_move_stops_short_of_wall():
    robot = robot_with_wall_at(1.0)
    result = robot.move(5.0, 1)
    x, _, _ = robot._current_pose()
    assert 'obstacle' in result
    assert 0.68 <= x <= 0.72  # wall at 1.0 minus the 0.3 m stop margin


def test_turn_reaches_absolute_heading():
    robot = SimRobot(WORLDS['empty'], realtime=False)
    result = robot.turn_to(1.0)
    assert 'target angle reached' in result
    assert abs(robot.pose()['heading_rad'] - 1.0) < 0.03


def test_linear_velocity_drives_for_the_duration():
    robot = SimRobot(WORLDS['empty'], realtime=False)
    text, is_error = call_tool(robot, 'set_linear_velocity', {'velocity': 0.1, 'duration': 1.0})
    assert not is_error
    assert 'drove for' in text
    assert abs(robot.pose()['x'] - 0.1) < 0.01


def test_velocity_above_limit_is_rejected():
    robot = SimRobot(WORLDS['empty'], realtime=False)
    text, is_error = call_tool(robot, 'set_linear_velocity', {'velocity': 0.9, 'duration': 1.0})
    assert is_error
    assert 'between' in text


def test_set_velocity_moves_in_a_circle():
    robot = SimRobot(WORLDS['empty'], realtime=False)
    text, is_error = call_tool(
        robot, 'set_velocity', {'linear': 0.1, 'angular': 0.5, 'duration': 2.0}
    )
    assert not is_error
    pose = robot.pose()
    assert abs(pose['heading_rad'] - 1.0) < 0.05
    assert math.hypot(pose['x'], pose['y']) > 0.1


def test_scan_front_is_empty_beyond_lidar_range():
    robot = SimRobot(WORLDS['empty'], realtime=False)  # walls are 4 m away
    ranges = robot.sector_ranges(0.0)
    assert len(ranges) == 61
    assert all(r is None for r in ranges)


def test_scan_front_sees_a_wall_inside_range():
    robot = robot_with_wall_at(2.0)
    ranges = robot.sector_ranges(0.0)
    assert any(r is not None and abs(r - 2.0) < 0.01 for r in ranges)


def test_scan_360_has_one_entry_per_degree():
    robot = SimRobot(WORLDS['house'], realtime=False)
    scan = robot.all_ranges()
    assert len(scan) == 360
    assert scan[0][0] == -180


def test_memory_records_visits_and_resets():
    robot = robot_with_wall_at(5.0)
    call_tool(robot, 'move_forward', {'distance': 1.0})
    memory = robot.memory()
    assert memory['visited_m']
    assert memory['events']
    call_tool(robot, 'reset_memory', {})
    memory = robot.memory()
    assert memory['visited_m'] == [] and memory['events'] == []


def test_blocked_move_marks_blocked_cell():
    robot = robot_with_wall_at(1.0)
    robot.move(5.0, 1)
    robot._mark_blocked(0.3, behind=False)  # same call the move makes on an obstacle
    assert robot.memory()['blocked_m']


def _distance_to_segment(px, py, seg):
    x1, y1, x2, y2 = seg
    ex, ey = x2 - x1, y2 - y1
    s = max(0.0, min(1.0, ((px - x1) * ex + (py - y1) * ey) / (ex * ex + ey * ey)))
    return math.hypot(px - (x1 + s * ex), py - (y1 + s * ey))


def test_house_is_the_official_layout():
    house = WORLDS['house']
    assert len(house.walls) == 216  # 54 box collisions, four edges each
    expected = [-7.575, -5.35, 7.5775, 5.35]
    assert all(abs(a - b) < 0.01 for a, b in zip(house.bounds, expected))


def test_spawn_points_are_clear_of_walls():
    from web.sim import ROBOT_RADIUS_M

    for world in WORLDS.values():
        x, y, _ = world.start
        clearance = min((_distance_to_segment(x, y, w) for w in world.walls), default=math.inf)
        assert clearance > ROBOT_RADIUS_M, world.key


def test_empty_world_has_no_walls_and_lidar_sees_nothing():
    robot = SimRobot(WORLDS['empty'], realtime=False)
    assert WORLDS['empty'].walls == ()
    assert all(r is None for r in robot.sector_ranges(0.0))
    text, is_error = call_tool(robot, 'set_linear_velocity', {'velocity': 0.2, 'duration': 1.0})
    assert not is_error and 'drove for' in text  # nothing to hit, so it drives the full time


def test_house_lidar_sees_real_walls():
    robot = SimRobot(WORLDS['house'], realtime=False)
    assert any(r is not None for r in robot.sector_ranges(0.0))


def test_unknown_tool_is_an_error():
    robot = SimRobot(WORLDS['empty'], realtime=False)
    _, is_error = call_tool(robot, 'fly', {})
    assert is_error


def test_move_publishes_cmd_vel_and_returns_to_zero():
    robot = SimRobot(WORLDS['empty'], realtime=False)
    robot.move(0.5, 1)
    cmds = [t['text'] for t in robot.topic_log if t['topic'] == '/cmd_vel']
    assert cmds[0].startswith('linear.x=0.')  # first publish is a positive linear command
    assert cmds[-1] == 'linear.x=0.000  angular.z=0.000'  # the motion ends by publishing zero
    assert robot.snapshot()['cmd'] == {'linear': 0.0, 'angular': 0.0}


def test_snapshot_reports_topics_memory_and_busy_flag():
    robot = SimRobot(WORLDS['empty'], realtime=False)
    robot.drive(0.1, 0.0, 0.2, 0.0)
    snap = robot.snapshot()
    assert snap['busy'] is False
    assert snap['origin'] == [WORLDS['empty'].start[0], WORLDS['empty'].start[1]]
    assert snap['topics'] and snap['topics'][-1]['id'] == robot.topic_seq
    fields = {'id', 'time', 'topic', 'type', 'publisher', 'text'}
    assert all(fields <= set(t) for t in snap['topics'])
    assert snap['memory']['visited']  # the start cell is recorded


def test_scan_tools_log_to_the_scan_topic():
    robot = SimRobot(WORLDS['house'], realtime=False)
    robot.sector_ranges(0.0)
    assert any(t['topic'] == '/scan' for t in robot.topic_log)
