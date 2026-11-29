import math
import os
import re
import signal
import threading
import time
import traceback
from typing import Annotated

from fastmcp import FastMCP
from node import MoveTurte
from pydantic import Field
import rclpy

MAX_DISTANCE_M = 10.0
LIDAR_RANGE_M = 3.5  # the lidar cannot see farther, so long moves are split into segments
STOP_MARGIN_M = 0.3  # stop this far short of anything seen in the direction of travel
MAX_TOTAL_DISTANCE_M = 10.0  # move_forward and move_backward combined, per user message
MAX_TOTAL_TIME_S = 10.0  # drive time of the set_* tools and turn_robot combined, per user message

mcp = FastMCP('turtlebot3')
robot = None
_budget = {'distance': 0.0, 'time': 0.0}  # used so far for the current user message


def _drive_limited(linear, angular, duration, sector):
    """Run a timed drive, cut short if this message has used up its drive-time total."""
    if duration < 0.005:
        return f'not driven: duration {duration} s is too short (minimum 0.005 s)'
    # Hold the lock so a concurrent call cannot read the same remaining budget.
    with robot.motion_lock:
        allowed = max(0.0, min(duration, MAX_TOTAL_TIME_S - _budget['time']))
        if allowed < 0.005:
            return (
                f'not driven: reached the {MAX_TOTAL_TIME_S} s drive time limit for this message'
            )
        robot.remember_position()
        # robot.drive reports only text, so measure the time actually driven (a stop or
        # obstacle cuts it short). Charge it even if the drive raises.
        start = time.monotonic()
        try:
            result = robot.drive(linear, angular, allowed, sector, STOP_MARGIN_M)
        finally:
            _budget['time'] += min(allowed, time.monotonic() - start)
        if result.startswith('stopped after') and linear != 0.0:
            # robot.drive stops only once the obstacle is within STOP_MARGIN_M.
            found = re.search(r'obstacle ([0-9.]+) m', result)
            distance = float(found.group(1)) if found else STOP_MARGIN_M
            robot.remember_obstacle(distance, behind=linear < 0)
    if duration - allowed > 0.005:
        result += (
            f'; stopped at the {MAX_TOTAL_TIME_S} s total drive time limit for this message '
            f'({duration - allowed:.2f} s of the request not done)'
        )
    return result


def _turn_limited(angle):
    """Turn to a heading, counting the time into this message's drive-time total."""
    with robot.motion_lock:
        allowed = MAX_TOTAL_TIME_S - _budget['time']
        if allowed < 0.005:
            return (
                f'not turned: reached the {MAX_TOTAL_TIME_S} s drive time limit for this message'
            )
        # allowed is at most MAX_TOTAL_TIME_S, below turn_to's own 30 s timeout, so a timeout
        # here always means the budget ran out.
        start = time.monotonic()
        try:
            result = robot.turn_to(angle, timeout=allowed)
        finally:
            _budget['time'] += min(allowed, time.monotonic() - start)
    if result.startswith('Error: timed out'):
        result += f'; stopped at the {MAX_TOTAL_TIME_S} s total drive time limit for this message'
    return result


def _record(text):
    """Save the robot's position and this action to memory, then return the action's result."""
    robot.remember_position()
    robot.log_event(text)
    return text


def _segmented_move(distance, direction, sector_center):
    """Drive in segments, scanning the sector ahead (or behind) before each one."""
    if distance < 0.005:
        return f'not moved: distance {distance} m is too short (minimum 0.005 m)'
    # Hold the lock for the whole move so another tool call cannot clear a stop between segments.
    stops_on_arrival = robot.stop_count
    with robot.motion_lock:
        # A stop issued while this move waited for the lock cancels it.
        if robot.stop_count != stops_on_arrival:
            return 'Error: stopped'
        robot.clear_stop()
        error = robot._wait_for_odom('pose_x')
        if error:
            return error
        startx, starty = robot.pose_x, robot.pose_y
        requested = distance
        distance = min(distance, MAX_TOTAL_DISTANCE_M - _budget['distance'])
        if distance < 0.005:
            return f'Not moved: reached the {MAX_TOTAL_DISTANCE_M} m distance limit this message'
        robot.remember_position()
        travelled = 0.0
        while distance - travelled > 0.005:
            try:
                ranges = robot.ranges_in_sector(sector_center)
            except RuntimeError as exc:
                return f'Error after {travelled:.2f} m: {exc}'
            # An obstacle just past the lidar range is unseen at segment start. Capping the segment
            # at
            # LIDAR_RANGE_M - STOP_MARGIN_M keeps it at least STOP_MARGIN_M away when the next scan
            # happens.
            segment = min(distance - travelled, LIDAR_RANGE_M - STOP_MARGIN_M)
            seen = [r for r in ranges if r is not None]
            if seen:
                clear = min(seen) - STOP_MARGIN_M
                if clear < segment:
                    segment = clear
            if segment < 0.005:
                robot.remember_obstacle(min(seen), behind=direction < 0)
                return f'Stopped after {travelled:.2f} m: obstacle {min(seen):.2f} m away'

            try:
                result = robot.move_forward(segment, direction)
            finally:
                # Measure from odometry, not from the requested segments: each segment can end
                # up to 0.005 m short, and adding the requested lengths would let those errors
                # build up over a long move. Charge it even if the segment raises.
                moved = math.hypot(robot.pose_x - startx, robot.pose_y - starty)
                _budget['distance'] += moved - travelled
                travelled = moved
                robot.remember_position()
            if result.startswith('Error'):
                return result
        if requested - distance > 0.005:
            return (
                f'moved {travelled:.2f} m of {requested:.2f} m; stopped at the '
                f'{MAX_TOTAL_DISTANCE_M} m total distance limit for this message'
            )
        return f'moved {travelled:.2f} m of {distance:.2f} m'


@mcp.tool(
    name='move_forward',
    description=(
        'Move the TurtleBot3 forward a distance in meters. It stops within 0.005 m of the target. '
        'Before every segment it scans the 60 degrees in front and stops '
        f'{STOP_MARGIN_M} m short of any obstacle, so it reports how far it got. '
        f'Distances above {MAX_DISTANCE_M} m are rejected.'
    ),
)
def move_forward(
    distance: Annotated[
        float,
        Field(
            gt=0,
            le=MAX_DISTANCE_M,
            description='Distance in meters to move forward. Must be positive.',
        ),
    ],
) -> str:
    return _record(f'move_forward {distance} m: {_segmented_move(distance, 1.0, 0.0)}')


@mcp.tool(
    name='move_backward',
    description=(
        'Move the TurtleBot3 backward a distance in meters. It stops within 0.005 m of the '
        'target. '
        'Before every segment it scans the 60 degrees behind and stops '
        f'{STOP_MARGIN_M} m short of any obstacle, so it reports how far it got. '
        f'Distances above {MAX_DISTANCE_M} m are rejected.'
    ),
)
def move_backward(
    distance: Annotated[
        float,
        Field(
            gt=0,
            le=MAX_DISTANCE_M,
            description='Distance in meters to move backward. Must be positive.',
        ),
    ],
) -> str:
    return _record(f'move_backward {distance} m: {_segmented_move(distance, -1.0, math.pi)}')


MAX_LINEAR_MPS = 0.2
MAX_ANGULAR_RPS = 1.0
MAX_VELOCITY_DURATION_S = 10.0


@mcp.tool(
    name='set_linear_velocity',
    description=(
        'Drive the TurtleBot3 at a constant linear velocity for a duration, then stop. Positive '
        'is forward, '
        f'negative is backward. Speed is limited to {MAX_LINEAR_MPS} m/s and duration to '
        f'{MAX_VELOCITY_DURATION_S} s. It scans the 60 degrees in the direction of travel and '
        f'stops '
        f'{STOP_MARGIN_M} m short of any obstacle, so it reports how far it got. '
        'Use move_forward or move_backward when you know the distance.'
    ),
)
def set_linear_velocity(
    velocity: Annotated[
        float,
        Field(
            ge=-MAX_LINEAR_MPS,
            le=MAX_LINEAR_MPS,
            description='Linear velocity in m/s. Positive is forward, negative is backward.',
        ),
    ],
    duration: Annotated[
        float,
        Field(gt=0, le=MAX_VELOCITY_DURATION_S, description='How long to drive, in seconds.'),
    ],
) -> str:
    if velocity == 0:
        result = 'not moved: velocity is 0'
    else:
        robot.clear_stop()
        sector = 0.0 if velocity >= 0 else math.pi
        result = _drive_limited(velocity, 0.0, duration, sector)
    return _record(f'set_linear_velocity {velocity} m/s for {duration} s: {result}')


@mcp.tool(
    name='set_angular_velocity',
    description=(
        'Spin the TurtleBot3 in place at a constant angular velocity for a duration, then stop. '
        'Positive is '
        f'counterclockwise. Speed is limited to {MAX_ANGULAR_RPS} rad/s and duration to '
        f'{MAX_VELOCITY_DURATION_S} s. It does not check for obstacles. Use turn_robot to reach a '
        f'heading.'
    ),
)
def set_angular_velocity(
    velocity: Annotated[
        float,
        Field(
            ge=-MAX_ANGULAR_RPS,
            le=MAX_ANGULAR_RPS,
            description='Angular velocity in rad/s. Positive is counterclockwise.',
        ),
    ],
    duration: Annotated[
        float, Field(gt=0, le=MAX_VELOCITY_DURATION_S, description='How long to spin, in seconds.')
    ],
) -> str:
    if velocity == 0:
        result = 'not moved: velocity is 0'
    else:
        robot.clear_stop()
        result = _drive_limited(0.0, velocity, duration, 0.0)
    return _record(f'set_angular_velocity {velocity} rad/s for {duration} s: {result}')


@mcp.tool(
    name='set_velocity',
    description=(
        'Drive the TurtleBot3 with linear and angular velocity at the same time, for a duration, '
        'then stop. '
        'Use this for curved paths such as circles, where both velocities must act together. '
        'Linear speed '
        f'is limited to {MAX_LINEAR_MPS} m/s, angular speed to {MAX_ANGULAR_RPS} rad/s, and '
        f'duration to '
        f'{MAX_VELOCITY_DURATION_S} s. When moving forward or backward it stops {STOP_MARGIN_M} m '
        f'short of '
        'any obstacle in the direction of travel, and reports how far it got.'
    ),
)
def set_velocity(
    linear: Annotated[
        float,
        Field(
            ge=-MAX_LINEAR_MPS,
            le=MAX_LINEAR_MPS,
            description='Linear velocity in m/s. Positive is forward, negative is backward.',
        ),
    ],
    angular: Annotated[
        float,
        Field(
            ge=-MAX_ANGULAR_RPS,
            le=MAX_ANGULAR_RPS,
            description='Angular velocity in rad/s. Positive is counterclockwise.',
        ),
    ],
    duration: Annotated[
        float,
        Field(gt=0, le=MAX_VELOCITY_DURATION_S, description='How long to drive, in seconds.'),
    ],
) -> str:
    if linear == 0 and angular == 0:
        result = 'not moved: velocity is 0'
    else:
        robot.clear_stop()
        sector = 0.0 if linear >= 0 else math.pi
        result = _drive_limited(linear, angular, duration, sector)
    return _record(
        f'set_velocity linear {linear} m/s, angular {angular} rad/s for {duration} s: {result}'
    )


@mcp.tool(
    name='turn_robot',
    description=(
        'Turn the TurtleBot3 in place to an absolute heading, in radians. '
        'Positive is counterclockwise. '
        'Turn time counts toward the 10 s drive-time total per user message (shared with '
        'the set_* tools), so a turn can be cut short when that total runs out.'
    ),
)
def turn_robot(
    angle: Annotated[
        float,
        Field(
            ge=-4 * math.pi,
            le=4 * math.pi,
            allow_inf_nan=False,
            description='Heading to turn to, in radians. Wrapped to [-pi, pi].',
        ),
    ],
) -> str:
    robot.clear_stop()
    return _record(f'turn_robot {angle:.3f} rad: {_turn_limited(angle)}')


@mcp.tool(
    name='get_memory',
    description=(
        'Get what the TurtleBot3 has already done and seen, in odom-frame meters from where it '
        'started. Returns visited_m (cells the robot has been in), blocked_m (cells where an '
        'obstacle '
        'stopped a move), and events (recent moves and turns with their results).'
    ),
)
def get_memory() -> dict:
    return robot.get_memory()


@mcp.tool(
    name='reset_memory',
    description=(
        'Forget all visited cells, blocked cells, and events. '
        'Use when starting a new maze.'
    ),
)
def reset_memory() -> str:
    return robot.reset_memory()


@mcp.tool(
    name='start_request',
    description='Reset the per-message distance and drive-time totals. Called by the chat client, '
    'not by Claude.',
)
def start_request() -> str:
    with robot.motion_lock:
        _budget['distance'] = 0.0
        _budget['time'] = 0.0
    return 'limits reset'


@mcp.tool(
    name='stop',
    description='Stop the TurtleBot3 immediately, cancelling any move or turn in progress.',
)
def stop() -> str:
    return robot.stop()


@mcp.tool(
    name='get_pose',
    description=(
        "Get the TurtleBot3's current position in meters (x, y) and heading in radians, "
        'from odometry. Positive heading is counterclockwise. Use this before turn_robot.'
    ),
)
def get_pose() -> dict:
    return robot.get_pose()


@mcp.tool(
    name='scan_front',
    description=(
        'Scan the lidar for obstacles in the 60 degrees directly in front of the TurtleBot3 '
        '(30 degrees to each side of straight ahead). Returns one distance in meters per lidar '
        'beam in '
        'that sector, ordered from the right edge to the left edge. '
        "The lidar's range is 0.12 m to 3.5 m; "
        'a beam with no return (nothing within 3.5 m) is null. Call this before move_forward.'
    ),
)
def scan_front() -> list[float | None]:
    return robot.ranges_in_sector(0.0)


@mcp.tool(
    name='scan_360',
    description=(
        'Scan the lidar all the way around the TurtleBot3. Returns one [angle_deg, distance_m] '
        'pair per '
        'lidar beam. angle_deg is 0 straight ahead, positive counterclockwise, from -180 to 180. '
        "distance_m is null where nothing is within the lidar's 3.5 m range. "
        'Use this to find the most '
        'open direction before turning.'
    ),
)
def scan_360() -> list[tuple[float, float | None]]:
    return robot.all_ranges()


def _client_gone(parent_pid):
    """Return True once the chat client has died and the server was reparented."""
    # stdin is not checked: while serving, the MCP stdio transport points fd 0 at /dev/null.
    # If the client closes stdin mid-move, it sends SIGTERM about 2 s later, which halts the
    # robot through the signal handler.
    return os.getppid() != parent_pid


def _halt_and_exit(spin_thread, code=0):
    """Stop any motion, publish zero velocity, stop spinning, and exit the process."""
    # The client sends SIGKILL 2 s after SIGTERM, so all of this must finish well within that.
    start = time.monotonic()
    try:
        # Wait for the running motion to end, and keep the lock so no queued motion starts
        # after the zero. A motion can clear the stop while it holds the lock, so stop again
        # on every pass; each stop also publishes zero.
        while True:
            robot.stop()
            remaining = max(0.0, start + 1.5 - time.monotonic())
            if robot.motion_lock.acquire(timeout=min(0.1, remaining)) or remaining == 0.0:
                break
        # Repeat the zero so DDS delivers it before the process goes away.
        for _ in range(3):
            robot._publish_stop()
            time.sleep(0.05)
        rclpy.try_shutdown()
        spin_thread.join(timeout=max(0.0, start + 1.85 - time.monotonic()))
    finally:
        # mcp.run() cannot return while a sync tool runs in its worker thread, so exit directly.
        os._exit(code)


def _watch_client(parent_pid, spin_thread, terminate, exit_code):
    """Halt the robot and exit when the client goes away or a termination signal arrives."""
    while not terminate.wait(0.2):
        if _client_gone(parent_pid):
            break
    _halt_and_exit(spin_thread, exit_code[0])


def main():
    global robot
    rclpy.init()
    robot = MoveTurte()

    # Odometry callbacks must run while a move is looping, so spin on a background thread.
    spin_thread = threading.Thread(target=rclpy.spin, args=(robot,), daemon=True)
    spin_thread.start()

    # An orphaned server would keep driving until its move ends, and a running tool keeps
    # mcp.run() from returning, so watch for the client going away on a separate thread.
    terminate = threading.Event()
    exit_code = [0]  # set before terminate, so the watcher reads it after its wait returns
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, lambda *_: terminate.set())
    watcher = threading.Thread(
        target=_watch_client,
        args=(os.getppid(), spin_thread, terminate, exit_code),
        daemon=True,
    )
    watcher.start()

    try:
        mcp.run()
    except BaseException:
        # The watcher exits with os._exit, so report the error here, before handing off.
        traceback.print_exc()
        exit_code[0] = 1
    finally:
        # The watcher publishes zero velocity, stops spinning and exits the process.
        terminate.set()
        watcher.join()


if __name__ == '__main__':
    main()
