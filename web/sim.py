"""
TurtleBot3-style simulator for the web demo.

Pure Python, no ROS.

Behavior follows claude_turtlebot3/node.py and server.py: the same speed and duration limits, the
same 0.3 m stop margin, and the same 0.25 m memory cells. Lidar is simulated by ray casting against
wall segments.
"""

from collections import deque
import math
import threading
import time

MAX_LINEAR_MPS = 0.2
MAX_ANGULAR_RPS = 1.0
MAX_DURATION_S = 10.0
MAX_DISTANCE_M = 10.0
MAX_TOTAL_DISTANCE_M = 10.0  # move_forward and move_backward combined, per user message
MAX_TOTAL_TIME_S = 10.0  # drive time of the set_* tools and turn_robot combined, per user message
LIDAR_MIN_M = 0.12
LIDAR_RANGE_M = 3.5
SECTOR_HALF_RAD = math.radians(30)
STOP_MARGIN_M = 0.3
ROBOT_RADIUS_M = 0.105
MEMORY_CELL_M = 0.25
MEMORY_EVENTS = 200
TURN_TOLERANCE_RAD = 0.02
TURN_TIMEOUT_S = 30.0
TURN_MAX_SPEED = 1.0
STEP_S = 0.02
TRAIL_SPACING_M = 0.05
TRAIL_MAX = 2000
TOPIC_LOG_MAX = 300
TOPIC_SNAPSHOT = 60
ODOM_LOG_PERIOD_S = 0.25
SCAN_LOG_PERIOD_S = 0.5
# After this many obstacle stops in one user message, motion tools refuse and ask for the user.
ESCALATE_AFTER_STOPS = 2
DECISIONS_MAX = 200

# Names and types the page shows for the simulated ROS graph. They match the real bringup nodes.
CMD_TOPIC = ('/cmd_vel', 'geometry_msgs/msg/TwistStamped', '/move_turtlebot3')
ODOM_TOPIC = ('/odom', 'nav_msgs/msg/Odometry', '/turtlebot3_node')
SCAN_TOPIC = ('/scan', 'sensor_msgs/msg/LaserScan', '/hlds_laser_publisher')


def wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


def _cell(x, y):
    return (round(x / MEMORY_CELL_M), round(y / MEMORY_CELL_M))


def _ray_distance(x, y, angle, walls):
    """Distance from (x, y) along `angle` to the nearest wall segment, or infinity."""
    dx, dy = math.cos(angle), math.sin(angle)
    best = math.inf
    for x1, y1, x2, y2 in walls:
        ex, ey = x2 - x1, y2 - y1
        denom = dx * ey - dy * ex
        if abs(denom) < 1e-12:
            continue
        wx, wy = x1 - x, y1 - y
        t = (wx * ey - wy * ex) / denom
        s = (wx * dy - wy * dx) / denom
        if t >= 0 and 0 <= s <= 1 and t < best:
            best = t
    return best


def _segment_distance(px, py, x1, y1, x2, y2):
    ex, ey = x2 - x1, y2 - y1
    length_sq = ex * ex + ey * ey
    s = (
        0.0
        if length_sq == 0
        else max(0.0, min(1.0, ((px - x1) * ex + (py - y1) * ey) / length_sq))
    )
    return math.hypot(px - (x1 + s * ex), py - (y1 + s * ey))


DECISION_TYPES = ('done', 'obstacle_stop', 'limit_reached', 'escalated', 'stopped_by_user',
                  'rejected', 'error')


def classify(text):
    """
    Sort an action's result text into one of DECISION_TYPES.

    The order matters: a result can mention a limit and an obstacle, and escalation wins over both.
    """
    lower = text.lower()
    if 'escalate:' in lower:
        return 'escalated'
    if 'error: stopped' in lower:
        return 'stopped_by_user'
    if 'obstacle' in lower or 'hit a wall' in lower:
        return 'obstacle_stop'
    if 'limit' in lower:
        return 'limit_reached'
    if 'not moved' in lower or 'not driven' in lower or 'not turned' in lower:
        return 'rejected'
    if 'error' in lower:
        return 'error'
    return 'done'


def _beam_degrees(center=None):
    """
    Beam angles in degrees relative to the heading, one degree apart.

    With `center` (radians), only the 30 degrees either side of it, ordered from the right edge to
    the left edge.
    """
    if center is None:
        return list(range(-180, 180))
    beams = []
    for deg in range(-180, 180):
        offset = wrap(math.radians(deg) - center)
        if abs(offset) <= SECTOR_HALF_RAD + 1e-9:
            beams.append((offset, deg))
    beams.sort()
    return [deg for _, deg in beams]


class SimRobot:
    def __init__(self, world, realtime=True):
        self.world = world
        self.realtime = realtime
        self.state_lock = threading.Lock()  # guards pose, trail and memory
        self.motion_lock = threading.Lock()  # one motion at a time, like node.py
        self.stop_event = threading.Event()
        self.x0, self.y0, self.yaw0 = world.start
        self.x, self.y, self.yaw = world.start
        self.trail = [(self.x, self.y)]
        self.visited = {_cell(0.0, 0.0)}
        self.blocked = set()
        self.events = deque(maxlen=MEMORY_EVENTS)
        self.cmd = (0.0, 0.0)  # last velocity published on /cmd_vel
        self.topic_log = deque(maxlen=TOPIC_LOG_MAX)
        self.topic_seq = 0
        self._last_odom_log = -math.inf
        self._last_scan_log = -math.inf
        self.used_distance = 0.0  # per-message totals, reset by start_request
        self.used_time = 0.0
        self._motion_elapsed = 0.0  # simulated seconds of the drive or turn in progress
        self.stops_this_message = 0  # obstacle stops since start_request, for escalation
        self.decisions = deque(maxlen=DECISIONS_MAX)  # typed record of every action's outcome

    # --- simulated ROS messages -------------------------------------------------

    def log_topic(self, topic, msg_type, publisher, text):
        """Record one simulated ROS message for the page's topic console."""
        self.topic_seq += 1
        self.topic_log.append(
            {
                'id': self.topic_seq,
                'time': time.time(),
                'topic': topic,
                'type': msg_type,
                'publisher': publisher,
                'text': text,
            }
        )

    def _set_cmd(self, linear, angular):
        if (linear, angular) == self.cmd:
            return
        self.cmd = (linear, angular)
        topic, msg_type, publisher = CMD_TOPIC
        text = f'linear.x={linear:.3f}  angular.z={angular:.3f}'
        self.log_topic(topic, msg_type, publisher, text)

    def _log_odom(self, force=False):
        now = time.monotonic()
        if not force and now - self._last_odom_log < ODOM_LOG_PERIOD_S:
            return
        self._last_odom_log = now
        rx, ry = self._rel(self.x, self.y)
        topic, msg_type, publisher = ODOM_TOPIC
        self.log_topic(
            topic,
            msg_type,
            publisher,
            f'x={rx:.3f}  y={ry:.3f}  yaw={wrap(self.yaw - self.yaw0):.3f}',
        )

    def _log_scan(self, ranges):
        now = time.monotonic()
        if now - self._last_scan_log < SCAN_LOG_PERIOD_S:
            return
        self._last_scan_log = now
        hits = [r for r in ranges if r is not None]
        if hits:
            text = f'{len(ranges)} beams, nearest {min(hits):.2f} m'
        else:
            text = f'{len(ranges)} beams, nothing within {LIDAR_RANGE_M} m'
        topic, msg_type, publisher = SCAN_TOPIC
        self.log_topic(topic, msg_type, publisher, text)

    # --- physics and sensing -------------------------------------------------

    def _rel(self, x, y):
        """World coordinates to coordinates relative to the start pose (the odom-style frame)."""
        return x - self.x0, y - self.y0

    def _sleep(self):
        if self.realtime:
            time.sleep(STEP_S)

    def _integrate(self, linear, angular):
        """
        Advance one step.

        Returns False, with the pose unchanged, if the step would enter a wall.
        """
        self._set_cmd(linear, angular)
        with self.state_lock:
            mid = self.yaw + angular * STEP_S / 2
            nx = self.x + linear * math.cos(mid) * STEP_S
            ny = self.y + linear * math.sin(mid) * STEP_S
            clearance = min(
                (_segment_distance(nx, ny, *w) for w in self.world.walls), default=math.inf
            )
            if linear and clearance < ROBOT_RADIUS_M:
                return False
            self.x, self.y = nx, ny
            self.yaw = wrap(self.yaw + angular * STEP_S)
            self._log_odom()
            last_x, last_y = self.trail[-1]
            if math.hypot(nx - last_x, ny - last_y) >= TRAIL_SPACING_M:
                self.trail.append((nx, ny))
                del self.trail[:-TRAIL_MAX]
            return True

    def _distance(self, x, y, yaw, rel_rad):
        d = _ray_distance(x, y, yaw + rel_rad, self.world.walls)
        return round(d, 3) if LIDAR_MIN_M <= d <= LIDAR_RANGE_M else None

    def _ranges(self, x, y, yaw, center=None):
        """(degrees, distance or None) for each beam, as in _beam_degrees."""
        return [
            (deg, self._distance(x, y, yaw, math.radians(deg))) for deg in _beam_degrees(center)
        ]

    def _current_pose(self):
        with self.state_lock:
            return self.x, self.y, self.yaw

    def _seen_ahead(self, center):
        x, y, yaw = self._current_pose()
        ranges = [d for _, d in self._ranges(x, y, yaw, center)]
        self._log_scan(ranges)
        return [d for d in ranges if d is not None]

    def _mark_blocked(self, distance, behind):
        with self.state_lock:
            heading = self.yaw + (math.pi if behind else 0.0)
            bx, by = self._rel(
                self.x + distance * math.cos(heading), self.y + distance * math.sin(heading)
            )
            self.blocked.add(_cell(bx, by))

    # --- motion ----------------------------------------------------------------

    def _move(self, distance, direction):
        """
        Drive `distance` meters: forward for direction 1, backward for -1.

        The move stops short of obstacles.
        """
        sector = 0.0 if direction > 0 else math.pi
        self.stop_event.clear()
        start_x, start_y, _ = self._current_pose()
        traveled = 0.0
        while distance - traveled >= 0.005:
            if self.stop_event.is_set():
                return 'Error: stopped'
            seen = self._seen_ahead(sector)
            if seen and min(seen) <= STOP_MARGIN_M:
                self._mark_blocked(min(seen), behind=direction < 0)
                return f'Stopped after {traveled:.2f} m: obstacle {min(seen):.2f} m away'
            remaining = distance - traveled
            speed = direction * max(0.02, min(MAX_LINEAR_MPS, 0.5 * remaining))
            if not self._integrate(speed, 0.0):
                return f'Stopped after {traveled:.2f} m: hit a wall'
            self._sleep()
            x, y, _ = self._current_pose()
            traveled = math.hypot(x - start_x, y - start_y)
        return f'moved {traveled:.2f} m of {distance:.2f} m'

    def move(self, distance, direction):
        with self.motion_lock:
            try:
                return self._move(distance, direction)
            finally:
                self._set_cmd(0.0, 0.0)
                self._log_odom(force=True)

    def _drive(self, linear, angular, seconds, sector_center):
        """
        Hold a velocity for `seconds`, then stop.

        Linear motion halts early if an obstacle is within STOP_MARGIN_M in the sector at
        `sector_center` (relative to the heading).
        """
        self.stop_event.clear()
        elapsed = self._motion_elapsed = 0.0
        while elapsed < seconds - 1e-9:
            if self.stop_event.is_set():
                return 'Error: stopped'
            if linear:
                seen = self._seen_ahead(sector_center)
                if seen and min(seen) <= STOP_MARGIN_M:
                    return f'stopped after {elapsed:.2f} s: obstacle {min(seen):.2f} m away'
            if not self._integrate(linear, angular):
                return f'stopped after {elapsed:.2f} s: hit a wall'
            self._sleep()
            elapsed = self._motion_elapsed = elapsed + STEP_S
        return f'drove for {elapsed:.2f} s'

    def drive(self, linear, angular, seconds, sector_center):
        with self.motion_lock:
            try:
                return self._drive(linear, angular, seconds, sector_center)
            finally:
                self._set_cmd(0.0, 0.0)
                self._log_odom(force=True)

    def _turn_to(self, angle, timeout=TURN_TIMEOUT_S):
        """Turn in place to heading `angle` (radians, measured from the heading at the start)."""
        target = wrap(self.yaw0 + angle)
        self.stop_event.clear()
        elapsed = self._motion_elapsed = 0.0
        while True:
            if self.stop_event.is_set():
                return 'Error: stopped'
            _, _, yaw = self._current_pose()
            error = wrap(target - yaw)
            if abs(error) < TURN_TOLERANCE_RAD:
                return f'target angle reached with {error:.3f} rad left'
            if elapsed >= timeout - 1e-9:
                return f'Error: timed out after {timeout:.1f} s, {error:.3f} rad left'
            command = max(-TURN_MAX_SPEED, min(TURN_MAX_SPEED, 1.5 * error))
            if abs(command) < 0.1:
                command = 0.1 if error > 0 else -0.1
            self._integrate(0.0, command)
            self._sleep()
            elapsed = self._motion_elapsed = elapsed + STEP_S

    def turn_to(self, angle):
        with self.motion_lock:
            try:
                return self._turn_to(angle)
            finally:
                self._set_cmd(0.0, 0.0)
                self._log_odom(force=True)

    # --- per-message totals, as in server.py ----------------------------------

    def start_request(self):
        """Reset the per-message distance and drive-time totals. Only the chat handler calls it."""
        with self.motion_lock:
            self.used_distance = 0.0
            self.used_time = 0.0
            self.stops_this_message = 0

    def escalation(self):
        """Return an ESCALATE message if motion should wait for the user, else None."""
        if self.stops_this_message >= ESCALATE_AFTER_STOPS:
            return (
                f'ESCALATE: obstacles stopped the robot {self.stops_this_message} times in this '
                'message, so it will not move again until the user gives a new instruction'
            )
        return None

    def _count_stop(self, result):
        if classify(result) == 'obstacle_stop':
            self.stops_this_message += 1

    def move_limited(self, distance, direction):
        """Move like `move`, clamped to the distance left of this message's total."""
        if distance < 0.005:
            return f'not moved: distance {distance} m is too short (minimum 0.005 m)'
        with self.motion_lock:
            escalate = self.escalation()
            if escalate:
                return escalate
            try:
                requested = distance
                distance = min(distance, MAX_TOTAL_DISTANCE_M - self.used_distance)
                if distance < 0.005:
                    return (
                        f'Not moved: reached the {MAX_TOTAL_DISTANCE_M} m distance limit this '
                        'message'
                    )
                start_x, start_y, _ = self._current_pose()
                try:
                    result = self._move(distance, direction)
                    self._count_stop(result)
                finally:
                    x, y, _ = self._current_pose()
                    traveled = math.hypot(x - start_x, y - start_y)
                    self.used_distance += traveled
                if result.startswith('moved') and requested - distance > 0.005:
                    return (
                        f'moved {traveled:.2f} m of {requested:.2f} m; stopped at the '
                        f'{MAX_TOTAL_DISTANCE_M} m total distance limit for this message'
                    )
                return result
            finally:
                self._set_cmd(0.0, 0.0)
                self._log_odom(force=True)

    def drive_limited(self, linear, angular, duration, sector_center):
        """Drive like `drive`, cut short if this message has used up its drive-time total."""
        if duration < 0.005:
            return f'not driven: duration {duration} s is too short (minimum 0.005 s)'
        with self.motion_lock:
            escalate = self.escalation() if linear else None
            if escalate:
                return escalate
            try:
                allowed = max(0.0, min(duration, MAX_TOTAL_TIME_S - self.used_time))
                if allowed < 0.005:
                    return (
                        f'not driven: reached the {MAX_TOTAL_TIME_S} s drive time limit for this '
                        'message'
                    )
                self._motion_elapsed = 0.0
                try:
                    result = self._drive(linear, angular, allowed, sector_center)
                    self._count_stop(result)
                finally:
                    self.used_time += min(allowed, self._motion_elapsed)
            finally:
                self._set_cmd(0.0, 0.0)
                self._log_odom(force=True)
        if duration - allowed > 0.005:
            result += (
                f'; stopped at the {MAX_TOTAL_TIME_S} s total drive time limit for this message '
                f'({duration - allowed:.2f} s of the request not done)'
            )
        return result

    def turn_limited(self, angle):
        """Turn like `turn_to`, counting the time into this message's drive-time total."""
        with self.motion_lock:
            try:
                allowed = MAX_TOTAL_TIME_S - self.used_time
                if allowed < 0.005:
                    return (
                        f'not turned: reached the {MAX_TOTAL_TIME_S} s drive time limit for this '
                        'message'
                    )
                self._motion_elapsed = 0.0
                try:
                    result = self._turn_to(angle, timeout=allowed)
                finally:
                    self.used_time += min(allowed, self._motion_elapsed)
            finally:
                self._set_cmd(0.0, 0.0)
                self._log_odom(force=True)
        if result.startswith('Error: timed out'):
            result += (
                f'; stopped at the {MAX_TOTAL_TIME_S} s total drive time limit for this message'
            )
        return result

    def stop(self):
        self.stop_event.set()
        return 'stopped'

    # --- readings and memory -------------------------------------------------

    def pose(self):
        x, y, yaw = self._current_pose()
        rx, ry = self._rel(x, y)
        return {
            'x': round(rx, 3),
            'y': round(ry, 3),
            'heading_rad': round(wrap(yaw - self.yaw0), 3),
        }

    def sector_ranges(self, center):
        x, y, yaw = self._current_pose()
        ranges = [d for _, d in self._ranges(x, y, yaw, center)]
        self._log_scan(ranges)
        return ranges

    def all_ranges(self):
        x, y, yaw = self._current_pose()
        beams = self._ranges(x, y, yaw)
        self._log_scan([d for _, d in beams])
        return [[deg, d] for deg, d in beams]

    def record(self, text):
        """Mark the current cell visited, log the action, and return the action's text."""
        with self.state_lock:
            self.visited.add(_cell(*self._rel(self.x, self.y)))
            self.events.append(text)
            self.decisions.append({'action': text.split(':', 1)[0], 'decision': classify(text)})
        return text

    def memory(self):
        def to_m(cells):
            return sorted(
                [round(i * MEMORY_CELL_M, 2), round(j * MEMORY_CELL_M, 2)] for i, j in cells
            )

        with self.state_lock:
            return {
                'cell_size_m': MEMORY_CELL_M,
                'visited_m': to_m(self.visited),
                'blocked_m': to_m(self.blocked),
                'events': list(self.events),
                'decisions': list(self.decisions),
            }

    def reset_memory(self):
        with self.state_lock:
            self.visited.clear()
            self.blocked.clear()
            self.events.clear()
            self.decisions.clear()
        return 'memory cleared'

    def snapshot(self):
        """Everything the page needs to draw the world and the robot."""
        x, y, yaw = self._current_pose()
        with self.state_lock:
            trail = list(self.trail)
            visited = list(self.visited)
            blocked = list(self.blocked)
        return {
            'world': self.world.key,
            'walls': self.world.walls,
            'bounds': self.world.bounds,
            'x': x,
            'y': y,
            'yaw': yaw,
            'origin': [self.x0, self.y0],
            'trail': trail,
            'beams': [[deg, d] for deg, d in self._ranges(x, y, yaw)],
            'pose': self.pose(),
            'cmd': {'linear': self.cmd[0], 'angular': self.cmd[1]},
            'busy': self.motion_lock.locked(),
            'memory': {
                'visited': [self._world_cell(c) for c in visited],
                'blocked': [self._world_cell(c) for c in blocked],
            },
            'topics': list(self.topic_log)[-TOPIC_SNAPSHOT:],
        }

    def _world_cell(self, cell):
        i, j = cell
        return [round(i * MEMORY_CELL_M + self.x0, 3), round(j * MEMORY_CELL_M + self.y0, 3)]
