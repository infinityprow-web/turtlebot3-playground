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


def _num(description, low=None, high=None, positive=False):
    spec = {'type': 'number', 'description': description}
    if positive:
        spec['exclusiveMinimum'] = 0  # like the server's Field(gt=0)
    if low is not None:
        spec['minimum'] = low
    if high is not None:
        spec['maximum'] = high
    return spec


MAX_TURN_RAD = 4 * math.pi  # the server's turn_robot limit

TOOL_SPECS = [
    {
        'name': 'move_forward',
        'description': (
            'Move the TurtleBot3 forward a distance in meters. It stops within 0.005 m of the '
            'target. '
            'Before every segment it scans the 60 degrees in front and stops '
            f'{STOP_MARGIN_M} m short of any obstacle, so it reports how far it got. '
            f'Distances above {MAX_DISTANCE_M} m are rejected.'
        ),
        'input_schema': _schema(
            {
                'distance': _num(
                    'Distance in meters to move forward. Must be positive.',
                    high=MAX_DISTANCE_M,
                    positive=True,
                )
            },
            ['distance'],
        ),
    },
    {
        'name': 'move_backward',
        'description': (
            'Move the TurtleBot3 backward a distance in meters. It stops within 0.005 m of the '
            'target. '
            'Before every segment it scans the 60 degrees behind and stops '
            f'{STOP_MARGIN_M} m short of any obstacle, so it reports how far it got. '
            f'Distances above {MAX_DISTANCE_M} m are rejected.'
        ),
        'input_schema': _schema(
            {
                'distance': _num(
                    'Distance in meters to move backward. Must be positive.',
                    high=MAX_DISTANCE_M,
                    positive=True,
                )
            },
            ['distance'],
        ),
    },
    {
        'name': 'turn_robot',
        'description': (
            'Turn the TurtleBot3 in place to an absolute heading, in radians. '
            'Positive is counterclockwise. '
            'Turn time counts toward the 10 s drive-time total per user message (shared with '
            'the set_* tools), so a turn can be cut short when that total runs out.'
        ),
        'input_schema': _schema(
            {
                'angle': _num(
                    'Heading to turn to, in radians. Wrapped to [-pi, pi].',
                    -MAX_TURN_RAD,
                    MAX_TURN_RAD,
                )
            },
            ['angle'],
        ),
    },
    {
        'name': 'set_linear_velocity',
        'description': (
            'Drive the TurtleBot3 at a constant linear velocity for a duration, then stop. '
            'Positive '
            'is forward, '
            f'negative is backward. Speed is limited to {MAX_LINEAR_MPS} m/s and duration to '
            f'{MAX_DURATION_S} s. It scans the 60 degrees in the direction of travel and stops '
            f'{STOP_MARGIN_M} m short of any obstacle, so it reports how far it got. '
            'Use move_forward or move_backward when you know the distance.'
        ),
        'input_schema': _schema(
            {
                'velocity': _num(
                    'Linear velocity in m/s. Positive is forward, negative is backward.',
                    -MAX_LINEAR_MPS,
                    MAX_LINEAR_MPS,
                ),
                'duration': _num(
                    'How long to drive, in seconds.', high=MAX_DURATION_S, positive=True
                ),
            },
            ['velocity', 'duration'],
        ),
    },
    {
        'name': 'set_angular_velocity',
        'description': (
            'Spin the TurtleBot3 in place at a constant angular velocity for a duration, then '
            'stop. '
            'Positive is counterclockwise. '
            f'Speed is limited to {MAX_ANGULAR_RPS} rad/s and duration to {MAX_DURATION_S} s. '
            'It does not check for obstacles. Use turn_robot to reach a heading.'
        ),
        'input_schema': _schema(
            {
                'velocity': _num(
                    'Angular velocity in rad/s. Positive is counterclockwise.',
                    -MAX_ANGULAR_RPS,
                    MAX_ANGULAR_RPS,
                ),
                'duration': _num(
                    'How long to spin, in seconds.', high=MAX_DURATION_S, positive=True
                ),
            },
            ['velocity', 'duration'],
        ),
    },
    {
        'name': 'set_velocity',
        'description': (
            'Drive the TurtleBot3 with linear and angular velocity at the same time, for a '
            'duration, '
            'then stop. '
            'Use this for curved paths such as circles, where both velocities must act together. '
            f'Linear speed is limited to {MAX_LINEAR_MPS} m/s, angular speed to {MAX_ANGULAR_RPS} '
            f'rad/s, and duration to {MAX_DURATION_S} s. When moving forward or backward it stops '
            f'{STOP_MARGIN_M} m short of any obstacle in the direction of travel, and reports how '
            'far it got.'
        ),
        'input_schema': _schema(
            {
                'linear': _num(
                    'Linear velocity in m/s. Positive is forward, negative is backward.',
                    -MAX_LINEAR_MPS,
                    MAX_LINEAR_MPS,
                ),
                'angular': _num(
                    'Angular velocity in rad/s. Positive is counterclockwise.',
                    -MAX_ANGULAR_RPS,
                    MAX_ANGULAR_RPS,
                ),
                'duration': _num(
                    'How long to drive, in seconds.', high=MAX_DURATION_S, positive=True
                ),
            },
            ['linear', 'angular', 'duration'],
        ),
    },
    {
        'name': 'stop',
        'description': 'Stop the TurtleBot3 immediately, cancelling any move or turn in progress.',
        'input_schema': _schema({}, []),
    },
    {
        'name': 'get_pose',
        'description': (
            "Get the TurtleBot3's current position in meters (x, y) and heading in radians, from "
            'odometry. Positive heading is counterclockwise. Use this before turn_robot.'
        ),
        'input_schema': _schema({}, []),
    },
    {
        'name': 'scan_front',
        'description': (
            'Scan the lidar for obstacles in the 60 degrees directly in front of the TurtleBot3 '
            '(30 degrees to each side of straight ahead). Returns one distance in meters per '
            'lidar '
            'beam in that sector, ordered from the right edge to the left edge. '
            "The lidar's range is 0.12 m to 3.5 m; a beam with no return (nothing within 3.5 m) "
            'is '
            'null. Call this before move_forward.'
        ),
        'input_schema': _schema({}, []),
    },
    {
        'name': 'scan_360',
        'description': (
            'Scan the lidar all the way around the TurtleBot3. Returns one '
            '[angle_deg, distance_m] '
            'pair per lidar beam. angle_deg is 0 straight ahead, positive counterclockwise, from '
            "-180 to 180. distance_m is null where nothing is within the lidar's 3.5 m range. "
            'Use this to find the most open direction before turning.'
        ),
        'input_schema': _schema({}, []),
    },
    {
        'name': 'get_memory',
        'description': (
            'Get what the TurtleBot3 has already done and seen, in odom-frame meters from where '
            'it '
            'started. Returns visited_m (cells the robot has been in), blocked_m (cells where an '
            'obstacle stopped a move), and events (recent moves and turns with their results).'
        ),
        'input_schema': _schema({}, []),
    },
    {
        'name': 'reset_memory',
        'description': (
            'Forget all visited cells, blocked cells, and events. Use when starting a new maze.'
        ),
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


def _positive(args, key, high):
    """Return a number in (0, high], like the server's Field(gt=0, le=high)."""
    value = _number(args, key, 0.0, high)
    if value <= 0:
        raise ValueError(f'{key} must be greater than 0')
    return value


def _drive(robot, linear, angular, duration):
    """Run a timed drive under the per-message drive-time total; zero velocity charges nothing."""
    if linear == 0 and angular == 0:
        return 'not moved: velocity is 0'
    sector = 0.0 if linear >= 0 else math.pi
    return robot.drive_limited(linear, angular, duration, sector)


def _run(robot, name, args):
    # The per-message totals are reset only by the chat handler (SimRobot.start_request), never
    # through a tool, so the model cannot clear them.
    if name == 'move_forward' or name == 'move_backward':
        direction = 1 if name == 'move_forward' else -1
        distance = _positive(args, 'distance', MAX_DISTANCE_M)
        result = robot.move_limited(distance, direction)
        return robot.record(f'{name} {distance} m: {result}')
    if name == 'turn_robot':
        angle = _number(args, 'angle', -MAX_TURN_RAD, MAX_TURN_RAD)
        return robot.record(f'turn_robot {angle:.3f} rad: {robot.turn_limited(angle)}')
    if name == 'set_linear_velocity':
        velocity = _number(args, 'velocity', -MAX_LINEAR_MPS, MAX_LINEAR_MPS)
        duration = _positive(args, 'duration', MAX_DURATION_S)
        result = _drive(robot, velocity, 0.0, duration)
        return robot.record(f'{name} {velocity} m/s for {duration} s: {result}')
    if name == 'set_angular_velocity':
        velocity = _number(args, 'velocity', -MAX_ANGULAR_RPS, MAX_ANGULAR_RPS)
        duration = _positive(args, 'duration', MAX_DURATION_S)
        result = _drive(robot, 0.0, velocity, duration)
        return robot.record(f'{name} {velocity} rad/s for {duration} s: {result}')
    if name == 'set_velocity':
        linear = _number(args, 'linear', -MAX_LINEAR_MPS, MAX_LINEAR_MPS)
        angular = _number(args, 'angular', -MAX_ANGULAR_RPS, MAX_ANGULAR_RPS)
        duration = _positive(args, 'duration', MAX_DURATION_S)
        result = _drive(robot, linear, angular, duration)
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
