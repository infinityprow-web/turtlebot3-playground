"""TurtleBot3-style simulator for the web demo. Pure Python, no ROS.

Behavior follows claude_turtlebot3/node.py and server.py: the same speed and duration limits, the same
0.3 m stop margin, and the same 0.25 m memory cells. Lidar is simulated by ray casting against wall segments.
"""
import math
import threading
import time
from collections import deque

MAX_LINEAR_MPS = 0.2
MAX_ANGULAR_RPS = 1.0
MAX_DURATION_S = 10.0
MAX_DISTANCE_M = 10.0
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
    s = 0.0 if length_sq == 0 else max(0.0, min(1.0, ((px - x1) * ex + (py - y1) * ey) / length_sq))
    return math.hypot(px - (x1 + s * ex), py - (y1 + s * ey))


def _beam_degrees(center=None):
    """Beam angles in degrees relative to the heading, one degree apart.

    With `center` (radians), only the 30 degrees either side of it, ordered from the right edge to the left edge.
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
        self.state_lock = threading.Lock()   # guards pose, trail and memory
        self.motion_lock = threading.Lock()  # one motion at a time, like node.py
        self.stop_event = threading.Event()
        self.x0, self.y0, self.yaw0 = world.start
        self.x, self.y, self.yaw = world.start
        self.trail = [(self.x, self.y)]
        self.visited = {_cell(0.0, 0.0)}
        self.blocked = set()
        self.events = deque(maxlen=MEMORY_EVENTS)

    # --- physics and sensing -------------------------------------------------

    def _rel(self, x, y):
        """World coordinates to coordinates relative to the start pose (the odom-style frame)."""
        return x - self.x0, y - self.y0

    def _sleep(self):
        if self.realtime:
            time.sleep(STEP_S)

    def _integrate(self, linear, angular):
        """Advance one step. Returns False, with the pose unchanged, if the step would enter a wall."""
        with self.state_lock:
            mid = self.yaw + angular * STEP_S / 2
            nx = self.x + linear * math.cos(mid) * STEP_S
            ny = self.y + linear * math.sin(mid) * STEP_S
            clearance = min((_segment_distance(nx, ny, *w) for w in self.world.walls), default=math.inf)
            if linear and clearance < ROBOT_RADIUS_M:
                return False
            self.x, self.y = nx, ny
            self.yaw = wrap(self.yaw + angular * STEP_S)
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
        return [(deg, self._distance(x, y, yaw, math.radians(deg))) for deg in _beam_degrees(center)]

    def _current_pose(self):
        with self.state_lock:
            return self.x, self.y, self.yaw

    def _seen_ahead(self, center):
        x, y, yaw = self._current_pose()
        return [d for _, d in self._ranges(x, y, yaw, center) if d is not None]

    def _mark_blocked(self, distance, behind):
        with self.state_lock:
            heading = self.yaw + (math.pi if behind else 0.0)
            bx, by = self._rel(self.x + distance * math.cos(heading), self.y + distance * math.sin(heading))
            self.blocked.add(_cell(bx, by))

    # --- motion ----------------------------------------------------------------

    def move(self, distance, direction):
        """Drive `distance` meters forward (direction 1) or backward (-1), stopping short of obstacles."""
        sector = 0.0 if direction > 0 else math.pi
        with self.motion_lock:
            self.stop_event.clear()
            start_x, start_y, _ = self._current_pose()
            traveled = 0.0
            while distance - traveled >= 0.005:
                if self.stop_event.is_set():
                    return "Error: stopped"
                seen = self._seen_ahead(sector)
                if seen and min(seen) <= STOP_MARGIN_M:
                    self._mark_blocked(min(seen), behind=direction < 0)
                    return f"Stopped after {traveled:.2f} m: obstacle {min(seen):.2f} m away"
                remaining = distance - traveled
                speed = direction * max(0.02, min(MAX_LINEAR_MPS, 0.5 * remaining))
                if not self._integrate(speed, 0.0):
                    return f"Stopped after {traveled:.2f} m: hit a wall"
                self._sleep()
                x, y, _ = self._current_pose()
                traveled = math.hypot(x - start_x, y - start_y)
            return f"moved {traveled:.2f} m of {distance:.2f} m"

    def drive(self, linear, angular, seconds, sector_center):
        """Hold a velocity for `seconds`, then stop. Linear motion halts early if an obstacle is within
        STOP_MARGIN_M in the sector at `sector_center` (relative to the heading)."""
        with self.motion_lock:
            self.stop_event.clear()
            elapsed = 0.0
            while elapsed < seconds - 1e-9:
                if self.stop_event.is_set():
                    return "Error: stopped"
                if linear:
                    seen = self._seen_ahead(sector_center)
                    if seen and min(seen) <= STOP_MARGIN_M:
                        return f"stopped after {elapsed:.2f} s: obstacle {min(seen):.2f} m away"
                if not self._integrate(linear, angular):
                    return f"stopped after {elapsed:.2f} s: hit a wall"
                self._sleep()
                elapsed += STEP_S
            return f"drove for {elapsed:.2f} s"

    def turn_to(self, angle):
        """Turn in place to heading `angle` (radians, measured from the heading at the start)."""
        target = wrap(self.yaw0 + angle)
        with self.motion_lock:
            self.stop_event.clear()
            elapsed = 0.0
            while True:
                if self.stop_event.is_set():
                    return "Error: stopped"
                _, _, yaw = self._current_pose()
                error = wrap(target - yaw)
                if abs(error) < TURN_TOLERANCE_RAD:
                    return f"target angle reached with {error:.3f} rad left"
                if elapsed > TURN_TIMEOUT_S:
                    return f"Error: timed out after {TURN_TIMEOUT_S:.0f} s, {error:.3f} rad left"
                command = max(-TURN_MAX_SPEED, min(TURN_MAX_SPEED, 1.5 * error))
                if abs(command) < 0.1:
                    command = 0.1 if error > 0 else -0.1
                self._integrate(0.0, command)
                self._sleep()
                elapsed += STEP_S

    def stop(self):
        self.stop_event.set()
        return "stopped"

    # --- readings and memory -------------------------------------------------

    def pose(self):
        x, y, yaw = self._current_pose()
        rx, ry = self._rel(x, y)
        return {"x": round(rx, 3), "y": round(ry, 3), "heading_rad": round(wrap(yaw - self.yaw0), 3)}

    def sector_ranges(self, center):
        x, y, yaw = self._current_pose()
        return [d for _, d in self._ranges(x, y, yaw, center)]

    def all_ranges(self):
        x, y, yaw = self._current_pose()
        return [[deg, d] for deg, d in self._ranges(x, y, yaw)]

    def record(self, text):
        """Mark the current cell visited, log the action, and return the action's text."""
        with self.state_lock:
            self.visited.add(_cell(*self._rel(self.x, self.y)))
            self.events.append(text)
        return text

    def memory(self):
        def to_m(cells):
            return sorted([round(i * MEMORY_CELL_M, 2), round(j * MEMORY_CELL_M, 2)] for i, j in cells)

        with self.state_lock:
            return {
                "cell_size_m": MEMORY_CELL_M,
                "visited_m": to_m(self.visited),
                "blocked_m": to_m(self.blocked),
                "events": list(self.events),
            }

    def reset_memory(self):
        with self.state_lock:
            self.visited.clear()
            self.blocked.clear()
            self.events.clear()
        return "memory cleared"

    def snapshot(self):
        """Everything the page needs to draw the world and the robot."""
        x, y, yaw = self._current_pose()
        with self.state_lock:
            trail = list(self.trail)
        return {
            "world": self.world.id,
            "walls": self.world.walls,
            "bounds": self.world.bounds,
            "x": x,
            "y": y,
            "yaw": yaw,
            "trail": trail,
            "beams": [[deg, d] for deg, d in self._ranges(x, y, yaw)],
            "pose": self.pose(),
        }
