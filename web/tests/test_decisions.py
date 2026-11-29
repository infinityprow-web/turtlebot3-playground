"""
Tests for typed decisions and escalation in the web simulator.

Run from the project root:  pytest web/tests/test_decisions.py
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from web.sim import classify, ESCALATE_AFTER_STOPS, SimRobot  # noqa: E402
from web.tools import call_tool  # noqa: E402
from web.worlds import World, WORLDS  # noqa: E402


def robot_with_wall_at(x_wall):
    """A robot at the origin facing +x, with one wall across its path at x = x_wall."""
    world = World(
        'test', 'Test', walls=((x_wall, -2.0, x_wall, 2.0),), start=(0.0, 0.0, 0.0),
        view=(-4.0, -4.0, 4.0, 4.0),
    )
    return SimRobot(world, realtime=False)


def test_classify_sorts_each_result_type():
    assert classify('move_forward 1.0 m: moved 1.00 m of 1.00 m') == 'done'
    assert classify('move_forward 2.0 m: Stopped after 0.70 m: obstacle 0.30 m away') == (
        'obstacle_stop'
    )
    assert classify('move_forward 1.0 m: Not moved: reached the 10.0 m distance limit this '
                    'message') == 'limit_reached'
    assert classify('move_forward 1.0 m: ESCALATE: obstacles stopped the robot 2 times') == (
        'escalated'
    )
    assert classify('move_forward 1.0 m: Error: stopped') == 'stopped_by_user'
    assert classify('set_velocity: not moved: velocity is 0') == 'rejected'


def test_successful_move_is_recorded_as_done():
    r = SimRobot(WORLDS['empty'], realtime=False)
    call_tool(r, 'move_forward', {'distance': 1.0})
    assert r.memory()['decisions'][-1] == {'action': 'move_forward 1.0 m', 'decision': 'done'}


# --- failure-oriented tests ----------------------------------------------------------------


def test_obstacle_stop_is_recorded_and_counted():
    r = robot_with_wall_at(1.0)
    text, _ = call_tool(r, 'move_forward', {'distance': 2.0})
    assert 'obstacle' in text
    assert r.memory()['decisions'][-1]['decision'] == 'obstacle_stop'
    assert r.stops_this_message == 1


def test_escalates_after_repeated_obstacle_stops():
    """A wrong plan (driving into a wall again and again) is caught and handed to the user."""
    r = robot_with_wall_at(1.0)
    for _ in range(ESCALATE_AFTER_STOPS):
        call_tool(r, 'move_forward', {'distance': 2.0})
    x_before = r.pose()['x']
    text, _ = call_tool(r, 'move_forward', {'distance': 0.1})
    assert 'ESCALATE' in text
    assert r.pose()['x'] == x_before  # it did not move
    assert r.memory()['decisions'][-1]['decision'] == 'escalated'


def test_escalation_also_blocks_timed_drives_but_not_turns():
    r = robot_with_wall_at(1.0)
    for _ in range(ESCALATE_AFTER_STOPS):
        call_tool(r, 'move_forward', {'distance': 2.0})
    text, _ = call_tool(r, 'set_linear_velocity', {'velocity': 0.1, 'duration': 1.0})
    assert 'ESCALATE' in text
    # Turning in place cannot hit the wall ahead, so the user can still turn the robot away.
    text, _ = call_tool(r, 'turn_robot', {'angle': 3.14})
    assert 'ESCALATE' not in text


def test_new_message_clears_escalation():
    """The user's next instruction is the human decision that releases the robot."""
    r = robot_with_wall_at(1.0)
    for _ in range(ESCALATE_AFTER_STOPS):
        call_tool(r, 'move_forward', {'distance': 2.0})
    r.start_request()
    call_tool(r, 'turn_robot', {'angle': 3.14})
    text, _ = call_tool(r, 'move_forward', {'distance': 0.5})
    assert 'ESCALATE' not in text
    assert 'moved' in text


def test_reset_memory_clears_decisions():
    r = SimRobot(WORLDS['empty'], realtime=False)
    call_tool(r, 'move_forward', {'distance': 0.5})
    r.reset_memory()
    assert r.memory()['decisions'] == []
