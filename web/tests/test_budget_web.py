"""
Tests for the per-message 10 m and 10 s totals in the web simulator, matching server.py.

Run from the project root:  pytest web/tests/test_budget_web.py
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from web.sim import SimRobot  # noqa: E402
from web.tools import call_tool  # noqa: E402
from web.worlds import WORLDS  # noqa: E402


def robot():
    return SimRobot(WORLDS['empty'], realtime=False)


def test_distance_total_is_10_m_per_message():
    r = robot()
    assert 'moved 6.00 m of 6.00 m' in call_tool(r, 'move_forward', {'distance': 6.0})[0]
    text, _ = call_tool(r, 'move_backward', {'distance': 6.0})
    assert text.endswith(
        'moved 4.00 m of 6.00 m; stopped at the 10.0 m total distance limit for this message'
    )
    text, _ = call_tool(r, 'move_forward', {'distance': 1.0})
    assert text.endswith('Not moved: reached the 10.0 m distance limit this message')
    r.start_request()
    assert 'moved 1.00 m of 1.00 m' in call_tool(r, 'move_forward', {'distance': 1.0})[0]


def test_drive_time_total_is_10_s_shared_with_turns():
    r = robot()
    call_tool(r, 'set_angular_velocity', {'velocity': 0.5, 'duration': 6.0})
    text, _ = call_tool(r, 'set_velocity', {'linear': 0.1, 'angular': 0.0, 'duration': 6.0})
    assert 'stopped at the 10.0 s total drive time limit for this message' in text
    assert '(2.00 s of the request not done)' in text
    text, _ = call_tool(r, 'turn_robot', {'angle': 1.0})
    assert text.endswith('not turned: reached the 10.0 s drive time limit for this message')
    text, _ = call_tool(r, 'set_linear_velocity', {'velocity': 0.1, 'duration': 1.0})
    assert text.endswith('not driven: reached the 10.0 s drive time limit for this message')


def test_short_and_zero_requests_charge_nothing():
    r = robot()
    text, _ = call_tool(r, 'move_forward', {'distance': 0.001})
    assert text.endswith('not moved: distance 0.001 m is too short (minimum 0.005 m)')
    text, _ = call_tool(r, 'set_linear_velocity', {'velocity': 0.1, 'duration': 0.001})
    assert text.endswith('not driven: duration 0.001 s is too short (minimum 0.005 s)')
    text, _ = call_tool(r, 'set_velocity', {'linear': 0.0, 'angular': 0.0, 'duration': 5.0})
    assert text.endswith('not moved: velocity is 0')
    assert r.used_distance == 0.0 and r.used_time == 0.0
    assert call_tool(r, 'move_forward', {'distance': 0})[1]  # gt=0, like the server


def test_model_cannot_reset_the_totals():
    _, is_error = call_tool(robot(), 'start_request', {})
    assert is_error
