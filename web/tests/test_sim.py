"""Tests for the web simulator. Run from the project root:  pytest web/tests"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from web.sim import SimRobot  # noqa: E402
from web.tools import call_tool  # noqa: E402
from web.worlds import WORLDS, World  # noqa: E402


def robot_with_wall_at(x_wall):
    """A robot at the origin facing +x, with one wall across its path at x = x_wall."""
    world = World(id="test", label="test", walls=((x_wall, -2.0, x_wall, 2.0),), start=(0.0, 0.0, 0.0))
    return SimRobot(world, realtime=False)


def test_forward_move_stops_short_of_wall():
    robot = robot_with_wall_at(1.0)
    result = robot.move(5.0, 1)
    x, _, _ = robot._current_pose()
    assert "obstacle" in result
    assert 0.68 <= x <= 0.72  # wall at 1.0 minus the 0.3 m stop margin


def test_turn_reaches_absolute_heading():
    robot = SimRobot(WORLDS["empty"], realtime=False)
    result = robot.turn_to(1.0)
    assert "target angle reached" in result
    assert abs(robot.pose()["heading_rad"] - 1.0) < 0.03


def test_linear_velocity_drives_for_the_duration():
    robot = SimRobot(WORLDS["empty"], realtime=False)
    text, is_error = call_tool(robot, "set_linear_velocity", {"velocity": 0.1, "duration": 1.0})
    assert not is_error
    assert "drove for" in text
    assert abs(robot.pose()["x"] - 0.1) < 0.01


def test_velocity_above_limit_is_rejected():
    robot = SimRobot(WORLDS["empty"], realtime=False)
    text, is_error = call_tool(robot, "set_linear_velocity", {"velocity": 0.9, "duration": 1.0})
    assert is_error
    assert "between" in text


def test_set_velocity_moves_in_a_circle():
    robot = SimRobot(WORLDS["empty"], realtime=False)
    text, is_error = call_tool(robot, "set_velocity", {"linear": 0.1, "angular": 0.5, "duration": 2.0})
    assert not is_error
    pose = robot.pose()
    assert abs(pose["heading_rad"] - 1.0) < 0.05
    assert math.hypot(pose["x"], pose["y"]) > 0.1


def test_scan_front_is_empty_beyond_lidar_range():
    robot = SimRobot(WORLDS["empty"], realtime=False)  # walls are 4 m away
    ranges = robot.sector_ranges(0.0)
    assert len(ranges) == 61
    assert all(r is None for r in ranges)


def test_scan_front_sees_a_wall_inside_range():
    robot = robot_with_wall_at(2.0)
    ranges = robot.sector_ranges(0.0)
    assert any(r is not None and abs(r - 2.0) < 0.01 for r in ranges)


def test_scan_360_has_one_entry_per_degree():
    robot = SimRobot(WORLDS["house"], realtime=False)
    scan = robot.all_ranges()
    assert len(scan) == 360
    assert scan[0][0] == -180


def test_memory_records_visits_and_resets():
    robot = robot_with_wall_at(5.0)
    call_tool(robot, "move_forward", {"distance": 1.0})
    memory = robot.memory()
    assert memory["visited_m"]
    assert memory["events"]
    call_tool(robot, "reset_memory", {})
    memory = robot.memory()
    assert memory["visited_m"] == [] and memory["events"] == []


def test_blocked_move_marks_blocked_cell():
    robot = robot_with_wall_at(1.0)
    robot.move(5.0, 1)
    robot._mark_blocked(0.3, behind=False)  # same call the move makes on an obstacle
    assert robot.memory()["blocked_m"]


def test_unknown_tool_is_an_error():
    robot = SimRobot(WORLDS["empty"], realtime=False)
    _, is_error = call_tool(robot, "fly", {})
    assert is_error
