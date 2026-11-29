"""
Tool definitions for Claude, and the code that runs them against a SimRobot.

Names, limits and descriptions match claude_turtlebot3/server.py so the prompt works the same in
both places.
"""

import json
import math

from .sim import (
    MAX_ANGULAR_RPS,
    MAX_DISTANCE_M,
    MAX_DURATION_S,
    MAX_LINEAR_MPS,
    STOP_MARGIN_M,
)


def _schema(properties, required):
    return {'type': 'object', 'properties': properties, 'required': required}


def _num(description, low=None, high=None):
    spec = {'type': 'number', 'description': description}
    if low is not None:
        spec['minimum'] = low
    if high is not None:
        spec['maximum'] = high
    return spec


TOOL_SPECS = [
    {
        'name': 'move_forward',
        'description': (
            'Move the robot forward a distance in meters. It stops within 0.005 m of the target. '
            f'It scans the 60 degrees in front and stops {STOP_MARGIN_M} m short of any obstacle, '
            'so it reports how far it got.'
        ),
        'input_schema': _schema(
            {'distance': _num('Meters to move forward.', 0.01, MAX_DISTANCE_M)}, ['distance']
        ),
    },
    {
        'name': 'move_backward',
        'description': (
            'Move the robot backward a distance in meters. It scans the 60 degrees behind and '
            'stops '
            f'{STOP_MARGIN_M} m short of any obstacle, so it reports how far it got.'
        ),
        'input_schema': _schema(
            {'distance': _num('Meters to move backward.', 0.01, MAX_DISTANCE_M)}, ['distance']
        ),
    },
    {
        'name': 'turn_robot',
        'description': (
            'Turn the robot in place to an absolute heading in radians. 0 is the heading it had '
            'at the start. '
            'Positive is counterclockwise. Call get_pose first if you need a relative turn.'
        ),
        'input_schema': _schema({'angle': _num('Heading to turn to, in radians.')}, ['angle']),
    },
    {
        'name': 'set_linear_velocity',
        'description': (
            'Drive at a constant speed for a number of seconds, then stop. Positive velocity is '
            'forward, '
            f'negative is backward. Speed is limited to {MAX_LINEAR_MPS} m/s and time to '
            f'{MAX_DURATION_S} s. '
            f'It stops {STOP_MARGIN_M} m short of obstacles in the direction of travel.'
        ),
        'input_schema': _schema(
            {
                'velocity': _num(
                    'Speed in m/s. Positive is forward, negative is backward.',
                    -MAX_LINEAR_MPS,
                    MAX_LINEAR_MPS,
                ),
                'duration': _num('How long to drive, in seconds.', 0.01, MAX_DURATION_S),
            },
            ['velocity', 'duration'],
        ),
    },
    {
        'name': 'set_angular_velocity',
        'description': (
            'Spin in place at a constant rate for a number of seconds, then stop. Positive is '
            'counterclockwise. '
            f'Rate is limited to {MAX_ANGULAR_RPS} rad/s and time to {MAX_DURATION_S} s. No '
            f'obstacle check.'
        ),
        'input_schema': _schema(
            {
                'velocity': _num(
                    'Rate in rad/s. Positive is counterclockwise.',
                    -MAX_ANGULAR_RPS,
                    MAX_ANGULAR_RPS,
                ),
                'duration': _num('How long to spin, in seconds.', 0.01, MAX_DURATION_S),
            },
            ['velocity', 'duration'],
        ),
    },
    {
        'name': 'set_velocity',
        'description': (
            'Drive with linear and angular velocity at the same time, for a number of seconds, '
            'then stop. '
            'Use this for circles and arcs, where both must act together.'
        ),
        'input_schema': _schema(
            {
                'linear': _num(
                    'Speed in m/s. Positive is forward, negative is backward.',
                    -MAX_LINEAR_MPS,
                    MAX_LINEAR_MPS,
                ),
                'angular': _num(
                    'Rate in rad/s. Positive is counterclockwise.',
                    -MAX_ANGULAR_RPS,
                    MAX_ANGULAR_RPS,
                ),
                'duration': _num('How long to drive, in seconds.', 0.01, MAX_DURATION_S),
            },
            ['linear', 'angular', 'duration'],
        ),
    },
    {
        'name': 'stop',
        'description': 'Stop the robot immediately, cancelling any move or turn in progress.',
        'input_schema': _schema({}, []),
    },
    {
        'name': 'get_pose',
        'description': (
            "Get the robot's position in meters (x, y) and heading in radians, measured from "
            'where it started. '
            'Positive heading is counterclockwise.'
        ),
        'input_schema': _schema({}, []),
    },
    {
        'name': 'scan_front',
        'description': (
            'Scan the lidar for the 60 degrees directly in front, ordered right edge to left '
            'edge. '
            'Each value is a distance in meters, or null if nothing is within 3.5 m.'
        ),
        'input_schema': _schema({}, []),
    },
    {
        'name': 'scan_360',
        'description': (
            'Scan the lidar all the way around. Returns [angle_deg, distance_m] pairs. angle_deg '
            'is 0 straight '
            'ahead, positive counterclockwise, from -180 to 179. distance_m is null beyond 3.5 m.'
        ),
        'input_schema': _schema({}, []),
    },
    {
        'name': 'get_memory',
        'description': (
            'Get what the robot has visited and where it was blocked, in meters from its start, '
            'plus recent '
            'actions. Check this before choosing a direction, so you do not retry a blocked path.'
        ),
        'input_schema': _schema({}, []),
    },
    {
        'name': 'reset_memory',
        'description': 'Forget all visited cells, blocked cells, and recent actions.',
        'input_schema': _schema({}, []),
    },
]


def _number(args, key, low, high):
    value = args.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'{key} must be a number')
    if not low <= value <= high:
        raise ValueError(f'{key} must be between {low} and {high}')
    return float(value)


def _run(robot, name, args):
    if name == 'move_forward' or name == 'move_backward':
        direction = 1 if name == 'move_forward' else -1
        distance = _number(args, 'distance', 0.01, MAX_DISTANCE_M)
        result = robot.move(distance, direction)
        return robot.record(f'{name} {distance} m: {result}')
    if name == 'turn_robot':
        angle = _number(args, 'angle', -100.0, 100.0)
        return robot.record(f'turn_robot {angle:.3f} rad: {robot.turn_to(angle)}')
    if name in ('set_linear_velocity', 'set_angular_velocity', 'set_velocity'):
        duration = _number(args, 'duration', 0.01, MAX_DURATION_S)
        if name == 'set_linear_velocity':
            linear = _number(args, 'velocity', -MAX_LINEAR_MPS, MAX_LINEAR_MPS)
            angular = 0.0
        elif name == 'set_angular_velocity':
            linear = 0.0
            angular = _number(args, 'velocity', -MAX_ANGULAR_RPS, MAX_ANGULAR_RPS)
        else:
            linear = _number(args, 'linear', -MAX_LINEAR_MPS, MAX_LINEAR_MPS)
            angular = _number(args, 'angular', -MAX_ANGULAR_RPS, MAX_ANGULAR_RPS)
        sector = 0.0 if linear >= 0 else math.pi
        result = robot.drive(linear, angular, duration, sector)
        return robot.record(
            f'{name} linear {linear} m/s, angular {angular} rad/s for {duration} s: {result}'
        )
    if name == 'stop':
        return robot.stop()
    if name == 'get_pose':
        return json.dumps(robot.pose())
    if name == 'scan_front':
        return json.dumps([None if d is None else round(d, 2) for d in robot.sector_ranges(0.0)])
    if name == 'scan_360':
        return json.dumps(
            [[deg, None if d is None else round(d, 2)] for deg, d in robot.all_ranges()]
        )
    if name == 'get_memory':
        return json.dumps(robot.memory())
    if name == 'reset_memory':
        return robot.reset_memory()
    raise ValueError(f'unknown tool {name}')


def call_tool(robot, name, args):
    """
    Run one tool call.

    Returns (text for Claude, is_error).
    """
    try:
        return _run(robot, name, args or {}), False
    except Exception as exc:  # report to Claude instead of crashing the chat
        return str(exc), True
