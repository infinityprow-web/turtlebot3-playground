from collections import deque
import math
import threading
import time

from geometry_msgs.msg import TwistStamped  # TO MOVE THE TURTLE /cmd_vel
from nav_msgs.msg import Odometry  # THE LOC OF THE ROBOT /odom
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import LaserScan  # THE LIDAR SCAN /scan

ODOM_WAIT_S = 2.0
TURN_TIMEOUT_S = 30.0
TURN_TOLERANCE_RAD = 0.02
TURN_MAX_SPEED = 1.0
MOVE_STALL_S = 1.0
ODOM_MAX_AGE_S = 0.5  # refuse to start a motion on odometry older than this
SCAN_MAX_AGE_S = 0.5  # refuse to drive on a lidar scan older than this
SECTOR_HALF_ANGLE_RAD = math.radians(30)
MEMORY_CELL_M = 0.25
MEMORY_EVENTS = 200


def _wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


def _reading(r, scan):
    """Map a raw beam to meters: too close is range_min, no return or out of range is None."""
    # A missing or zero range_max must not hide every return, so it then means no upper limit.
    range_max = scan.range_max if scan.range_max > 0 else math.inf
    # Non-finite beams are None too, so all_ranges never puts Infinity into JSON.
    if not math.isfinite(r) or r > range_max:
        return None
    if r < scan.range_min:
        return scan.range_min
    return r


def _cell(x, y):
    return (round(x / MEMORY_CELL_M), round(y / MEMORY_CELL_M))


class MoveTurte(Node):
    def __init__(self):
        super().__init__('move_turtlebot3')

        # Reentrant so a multi-segment move in server.py can hold it across its move_forward calls.
        self.motion_lock = threading.RLock()
        # Set by stop() from another thread while a move or turn holds motion_lock.
        self.stop_event = threading.Event()
        # Counts stop() calls, so a clear that waited for motion_lock can tell a stop arrived
        # meanwhile.
        self.stop_count = 0
        # Map memory, in odom frame (origin = where the robot was when the node started).
        self.visited_cells = set()
        self.blocked_cells = set()
        self.events = deque(maxlen=MEMORY_EVENTS)

        self.pose_x = None
        self.pose_y = None
        self.yaw = None
        self.latest_scan = None
        # time.monotonic() of the last message; None until one arrives (or when a test sets the
        # pose or scan by hand, which then counts as fresh).
        self.odom_time = None
        self.scan_time = None
        self.linear_k = 0.5
        self.angular_k = 1.5

        self.speed_publisher = self.create_publisher(TwistStamped, '/cmd_vel', 10)

        self.create_subscription(LaserScan, '/scan', self.laser_callback, 10)

        self.create_subscription(Odometry, '/odom', self.pose_callback, 10)

    def _wait_for_odom(self, attr, fresh=False):
        """
        Block until `attr` is set by odometry.

        Returns an error string on timeout, or when `fresh` is set and the last /odom message is
        older than ODOM_MAX_AGE_S, else None.
        """
        wait_start = time.time()
        while getattr(self, attr) is None:
            if time.time() - wait_start > ODOM_WAIT_S:
                return 'Error: no odometry received on /odom'
            time.sleep(0.05)
        if fresh and self.odom_time is not None:
            age = time.monotonic() - self.odom_time
            if age > ODOM_MAX_AGE_S:
                return f'Error: odometry on /odom is stale ({age:.1f} s old); not moving'
        return None

    def _publish_stop(self):
        speed = TwistStamped()
        speed.header.stamp = self.get_clock().now().to_msg()
        self.speed_publisher.publish(speed)

    def clear_stop(self):
        # Waiting on motion_lock means a move or turn still running sees the stop before it is
        # cleared.
        # A stop issued while this call waited is kept, so a queued motion does not drive after it.
        seen = self.stop_count
        with self.motion_lock:
            if self.stop_count == seen:
                self.stop_event.clear()

    def stop(self):
        """Halt any move or turn in progress and publish zero velocity."""
        # Probe the lock before setting the event: a motion that sees the stop releases the lock,
        # and a later probe would then report that nothing was moving.
        moving = not self.motion_lock.acquire(blocking=False)
        if not moving:
            self.motion_lock.release()
        self.stop_count += 1
        self.stop_event.set()
        self._publish_stop()
        return 'stopped' if moving else 'nothing was moving'

    def move_forward(self, distance, direction=1.0):
        """
        Drive `distance` meters along the heading.

        direction is +1 forward, -1 backward.
        """
        # NaN fails every comparison, so without isfinite it would drive forever (remaining never <
        # 0.005).
        if not math.isfinite(distance) or distance < 0:
            raise ValueError(f'Distance of {distance} is invalid')
        if distance < 0.005:
            return f'Not moved: distance {distance:.4f} m is too short (minimum 0.005 m)'

        # Only one motion runs at a time; overlapping tool calls would fight over /cmd_vel.
        with self.motion_lock:
            error = self._wait_for_odom('pose_x', fresh=True)
            if error:
                return error
            # The segment scan in server.py treats an all-None sector as clear; refuse here
            # instead when the scan is missing, stale or has no valid beam in the travel sector.
            try:
                self._check_scan(0.0 if direction > 0 else math.pi)
            except RuntimeError as exc:
                return f'Error: {exc}'

            startx = self.pose_x
            starty = self.pose_y

            speed = TwistStamped()
            # Frozen odometry leaves traveled unchanged; stop instead of publishing forward speed
            # forever.
            last_traveled = 0.0
            last_progress = time.time()

            while rclpy.ok():
                if self.stop_event.is_set():
                    self._publish_stop()
                    return 'Error: stopped'

                dx = self.pose_x - startx
                dy = self.pose_y - starty

                traveled = math.hypot(dx, dy)

                if traveled != last_traveled:
                    last_traveled = traveled
                    last_progress = time.time()
                elif time.time() - last_progress > MOVE_STALL_S:
                    self._publish_stop()
                    return f'Error: odometry did not change for {MOVE_STALL_S:.0f} s'

                remaining = distance - traveled

                speed.twist.linear.x = direction * max(0.02, min(0.2, self.linear_k * remaining))

                if remaining < 0.005:
                    self._publish_stop()
                    return f'target reached with {remaining:.3f}m left'

                speed.header.stamp = self.get_clock().now().to_msg()
                self.speed_publisher.publish(speed)

                time.sleep(0.05)
            # ROS shut down mid-move: do not leave the last nonzero velocity on /cmd_vel.
            self._publish_stop()
            return 'Error: ROS shut down'

    def drive(self, linear, angular, seconds, sector_center, stop_margin):
        """
        Publish a velocity for `seconds`, then stop.

        Forward or backward motion halts early if an obstacle is within `stop_margin` meters in the
        sector at `sector_center`.
        """
        if not all(math.isfinite(v) for v in (linear, angular, seconds)):
            return 'Error: linear, angular and seconds must be finite numbers'
        if seconds < 0.005:
            return f'Not moved: duration {seconds:.4f} s is too short (minimum 0.005 s)'
        # Only one motion runs at a time; overlapping tool calls would fight over /cmd_vel.
        with self.motion_lock:
            error = self._wait_for_odom('pose_x', fresh=True)
            if error:
                return error
            speed = TwistStamped()
            speed.twist.linear.x = linear
            speed.twist.angular.z = angular
            start = time.time()
            try:
                while rclpy.ok() and time.time() - start < seconds:
                    if self.stop_event.is_set():
                        return 'Error: stopped'
                    if linear != 0.0:
                        try:
                            nearest = self.nearest_in_sector(sector_center)
                        except RuntimeError as exc:
                            return f'Error after {time.time() - start:.2f} s: {exc}'
                        if nearest is not None and nearest <= stop_margin:
                            return (
                                f'stopped after {time.time() - start:.2f} s: '
                                f'obstacle {nearest:.2f} m away'
                            )
                    speed.header.stamp = self.get_clock().now().to_msg()
                    self.speed_publisher.publish(speed)
                    # Sleep no longer than the time left, so a short duration is not overrun by a
                    # full loop.
                    time.sleep(min(0.05, max(0.0, seconds - (time.time() - start))))
                return f'drove for {time.time() - start:.2f} s'
            finally:
                # Runs on every exit, so the robot never keeps the last velocity.
                self._publish_stop()

    def turn_to(self, angle, timeout=TURN_TIMEOUT_S):
        """
        Rotate in place until the robot's yaw matches `angle` (radians, odom frame).

        Gives up after `timeout` seconds, or when odometry stops changing for MOVE_STALL_S.
        """
        # NaN survives _wrap and would never meet the tolerance, so the robot would spin until the
        # timeout.
        if not math.isfinite(angle):
            return f'Error: angle {angle} is not a finite number'
        with self.motion_lock:
            error = self._wait_for_odom('yaw', fresh=True)
            if error:
                return error

            speed = TwistStamped()
            start = time.time()
            # Frozen odometry would leave the yaw unchanged; stop instead of spinning blind.
            last_yaw = self.yaw
            last_progress = start

            while rclpy.ok():
                if self.stop_event.is_set():
                    self._publish_stop()
                    return 'Error: stopped'

                yaw = self.yaw
                error = _wrap(angle - yaw)
                timed_out = time.time() - start > timeout

                if abs(error) < TURN_TOLERANCE_RAD or timed_out:
                    self._publish_stop()
                    if abs(error) < TURN_TOLERANCE_RAD:
                        return f'target angle reached with {error:.3f} rad left'
                    return f'Error: timed out after {timeout:.1f} s, {error:.3f} rad left'

                if yaw != last_yaw:
                    last_yaw = yaw
                    last_progress = time.time()
                elif time.time() - last_progress > MOVE_STALL_S:
                    self._publish_stop()
                    return f'Error: odometry did not change for {MOVE_STALL_S:.0f} s'

                # Proportional control, with a minimum speed so the robot does not stall short of
                # the target.
                command = max(-TURN_MAX_SPEED, min(TURN_MAX_SPEED, self.angular_k * error))
                if abs(command) < 0.1:
                    command = 0.1 if error > 0 else -0.1

                speed.header.stamp = self.get_clock().now().to_msg()
                speed.twist.angular.z = command
                self.speed_publisher.publish(speed)

                time.sleep(0.05)
            # ROS shut down mid-turn: do not leave the last nonzero velocity on /cmd_vel.
            self._publish_stop()
            return 'Error: ROS shut down'

    def get_pose(self):
        """Return the odometry position (meters) and heading (radians, odom frame)."""
        error = self._wait_for_odom('pose_x')
        if error:
            raise RuntimeError(error)
        return {'x': self.pose_x, 'y': self.pose_y, 'heading_rad': self.yaw}

    def remember_position(self):
        """Mark the cell the robot is in now as visited."""
        if self.pose_x is not None:
            self.visited_cells.add(_cell(self.pose_x, self.pose_y))

    def remember_obstacle(self, distance, behind=False):
        """Mark the cell where a blocking obstacle was seen `distance` meters ahead (or behind)."""
        if self.pose_x is None:
            return
        heading = self.yaw + (math.pi if behind else 0.0)
        self.blocked_cells.add(
            _cell(
                self.pose_x + distance * math.cos(heading),
                self.pose_y + distance * math.sin(heading),
            )
        )

    def log_event(self, text):
        self.events.append(text)

    def get_memory(self):
        """Visited and blocked cells as cell-center coordinates in meters, plus recent actions."""

        def to_m(cells):
            # list() copies the set in one C call, so a move recording a cell on another thread
            # cannot break the loop.
            return sorted(
                [round(i * MEMORY_CELL_M, 2), round(j * MEMORY_CELL_M, 2)] for i, j in list(cells)
            )

        return {
            'cell_size_m': MEMORY_CELL_M,
            'visited_m': to_m(self.visited_cells),
            'blocked_m': to_m(self.blocked_cells),
            'events': list(self.events),
        }

    def reset_memory(self):
        self.visited_cells.clear()
        self.blocked_cells.clear()
        self.events.clear()
        return 'memory cleared'

    def pose_callback(self, msg):
        p = msg.pose.pose.position
        q = msg.pose.pose.orientation
        yaw = math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))
        # A NaN message would become the pose and no motion could ever reach its target; keep the
        # last good pose.
        if not all(math.isfinite(v) for v in (p.x, p.y, yaw)):
            return
        self.odom_time = time.monotonic()
        # pose_x is written last: move_forward waits on it, then reads pose_y and yaw.
        self.pose_y = p.y
        self.yaw = yaw
        self.pose_x = p.x

    def laser_callback(self, msg):
        self.scan_time = time.monotonic()
        self.latest_scan = msg

    def _scan(self):
        """Latest scan, or raise if none has arrived yet."""
        if self.latest_scan is None:
            raise RuntimeError('no lidar data received on /scan yet')
        return self.latest_scan

    @staticmethod
    def _sector_beams(scan, center):
        """Raw ranges within 30 degrees of `center`, clockwise edge first; raise if none."""
        beams = []
        for i, r in enumerate(scan.ranges):
            # /scan angles run 0..2pi counterclockwise; measure each beam relative to `center`.
            angle = _wrap(scan.angle_min + i * scan.angle_increment - center)
            if abs(angle) <= SECTOR_HALF_ANGLE_RAD:
                beams.append((angle, r))
        # An empty or partial scan has no data for this sector; refuse rather than report a clear
        # path.
        if not beams:
            raise RuntimeError('no lidar beams in this sector yet; refusing to move blind')
        # Scan order starts at angle_min, so a sector around 0 would come out as 0..+30 then
        # -30..0.
        return [r for _, r in sorted(beams, key=lambda b: b[0])]

    def ranges_in_sector(self, center):
        """
        Return distances in meters for beams within 30 degrees of `center`.

        Here 0 is ahead and pi is behind.

        Ordered from the clockwise edge to the counterclockwise edge. A beam with no return, out of
        range or NaN is None; a beam closer than range_min is range_min. Raises RuntimeError if no
        scan has arrived yet.
        """
        scan = self._scan()
        return [_reading(r, scan) for r in self._sector_beams(scan, center)]

    def nearest_in_sector(self, center):
        """
        Return the nearest reading within 30 degrees of `center`, or None if nothing is seen.

        For motion checks. Raises RuntimeError as _check_scan does.
        """
        seen = [r for r in self._check_scan(center) if r is not None]
        return min(seen) if seen else None

    def _check_scan(self, center):
        """
        Return the sector's readings for a motion check, or raise RuntimeError.

        Raises when no scan has arrived, the scan was received more than SCAN_MAX_AGE_S ago,
        or no beam in the sector has a valid reading.
        """
        scan = self._scan()
        # Freshness uses this host's receive time only. The header stamp is not compared: in
        # Gazebo it is sim time while this node's clock is wall time, and a real robot's clock
        # can differ from this host's, so a stamp check would refuse every move.
        if self.scan_time is not None:
            age = time.monotonic() - self.scan_time
            if age > SCAN_MAX_AGE_S:
                raise RuntimeError(
                    f'lidar scan on /scan is stale (received {age:.1f} s ago); refusing to move'
                )
        readings = [_reading(r, scan) for r in self._sector_beams(scan, center)]
        if all(r is None for r in readings):
            raise RuntimeError(
                'no valid lidar reading in this sector (every beam is NaN, no return or past '
                'range_max); refusing to move blind'
            )
        return readings

    def all_ranges(self):
        """
        Every beam as (angle_deg, distance_m), angle 0 = ahead, positive = counterclockwise.

        distance_m is None where there is no return, out of range or NaN, and range_min where the
        beam is closer than range_min. Raises RuntimeError if no scan has arrived yet.
        """
        scan = self._scan()
        beams = []
        for i, r in enumerate(scan.ranges):
            angle = _wrap(scan.angle_min + i * scan.angle_increment)
            beams.append((math.degrees(angle), _reading(r, scan)))
        return beams


def main():
    rclpy.init()
    node = MoveTurte()

    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        rclpy.try_shutdown()
        node.destroy_node()


if __name__ == '__main__':
    main()
