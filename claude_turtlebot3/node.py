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
SECTOR_HALF_ANGLE_RAD = math.radians(30)
MEMORY_CELL_M = 0.25
MEMORY_EVENTS = 200


def _wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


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
        self.linear_k = 0.5
        self.angular_k = 1.5

        self.speed_publisher = self.create_publisher(TwistStamped, '/cmd_vel', 10)

        self.create_subscription(LaserScan, '/scan', self.laser_callback, 10)

        self.create_subscription(Odometry, '/odom', self.pose_callback, 10)

    def _wait_for_odom(self, attr):
        """
        Block until `attr` is set by odometry.

        Returns an error string on timeout, else None.
        """
        wait_start = time.time()
        while getattr(self, attr) is None:
            if time.time() - wait_start > ODOM_WAIT_S:
                return 'Error: no odometry received on /odom'
            time.sleep(0.05)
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
        self.stop_count += 1
        self.stop_event.set()
        self._publish_stop()
        return 'stopped'

    def move_forward(self, distance, direction=1.0):
        """
        Drive `distance` meters along the heading.

        direction is +1 forward, -1 backward.
        """
        # NaN fails every comparison, so without isfinite it would drive forever (remaining never <
        # 0.005).
        if not math.isfinite(distance) or distance < 0:
            raise ValueError(f'Distance of {distance} is invalid')

        # Only one motion runs at a time; overlapping tool calls would fight over /cmd_vel.
        with self.motion_lock:
            error = self._wait_for_odom('pose_x')
            if error:
                return error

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
        # Only one motion runs at a time; overlapping tool calls would fight over /cmd_vel.
        with self.motion_lock:
            speed = TwistStamped()
            speed.twist.linear.x = linear
            speed.twist.angular.z = angular
            start = time.time()
            try:
                while rclpy.ok() and time.time() - start < seconds:
                    if self.stop_event.is_set():
                        return 'Error: stopped'
                    if linear != 0.0:
                        seen = [r for r in self.ranges_in_sector(sector_center) if r is not None]
                        if seen and min(seen) <= stop_margin:
                            return (
                                f'stopped after {time.time() - start:.2f} s: '
                                f'obstacle {min(seen):.2f} m away'
                            )
                    speed.header.stamp = self.get_clock().now().to_msg()
                    self.speed_publisher.publish(speed)
                    # Sleep no longer than the time left, so a short duration is not overrun by a
                    # full loop.
                    time.sleep(min(0.05, max(0.0, seconds - (time.time() - start))))
                return f'drove for {time.time() - start:.2f} s'
            finally:
                # Also runs when a scan is missing and raises, so the robot never keeps the last
                # velocity.
                self._publish_stop()

    def turn_to(self, angle):
        """Rotate in place until the robot's yaw matches `angle` (radians, odom frame)."""
        # NaN survives _wrap and would never meet the tolerance, so the robot would spin until the
        # timeout.
        if not math.isfinite(angle):
            return f'Error: angle {angle} is not a finite number'
        with self.motion_lock:
            error = self._wait_for_odom('yaw')
            if error:
                return error

            speed = TwistStamped()
            start = time.time()

            while rclpy.ok():
                if self.stop_event.is_set():
                    self._publish_stop()
                    return 'Error: stopped'

                error = _wrap(angle - self.yaw)
                timed_out = time.time() - start > TURN_TIMEOUT_S

                if abs(error) < TURN_TOLERANCE_RAD or timed_out:
                    self._publish_stop()
                    if abs(error) < TURN_TOLERANCE_RAD:
                        return f'target angle reached with {error:.3f} rad left'
                    return f'Error: timed out after {TURN_TIMEOUT_S:.0f} s, {error:.3f} rad left'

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
        # pose_x is written last: move_forward waits on it, then reads pose_y and yaw.
        self.pose_y = p.y
        self.yaw = yaw
        self.pose_x = p.x

    def laser_callback(self, msg):
        self.latest_scan = msg

    def _scan(self):
        """Latest scan, or raise if none has arrived yet."""
        if self.latest_scan is None:
            raise RuntimeError('no lidar data received on /scan yet')
        return self.latest_scan

    def ranges_in_sector(self, center):
        """
        Return distances in meters for beams within 30 degrees of `center`.

        Here 0 is ahead and pi is behind.

        Ordered from the clockwise edge to the counterclockwise edge. A beam with no return (inf or
        NaN) is None. Raises RuntimeError if no scan has arrived yet.
        """
        scan = self._scan()
        beams = []
        for i, r in enumerate(scan.ranges):
            # /scan angles run 0..2pi counterclockwise; measure each beam relative to `center`.
            angle = _wrap(scan.angle_min + i * scan.angle_increment - center)
            if abs(angle) <= SECTOR_HALF_ANGLE_RAD:
                beams.append((angle, r if math.isfinite(r) else None))
        # An empty or partial scan has no data for this sector; refuse rather than report a clear
        # path.
        if not beams:
            raise RuntimeError('no lidar beams in this sector yet; refusing to move blind')
        # Scan order starts at angle_min, so a sector around 0 would come out as 0..+30 then
        # -30..0.
        return [r for _, r in sorted(beams, key=lambda b: b[0])]

    def all_ranges(self):
        """
        Every beam as (angle_deg, distance_m), angle 0 = ahead, positive = counterclockwise.

        distance_m is None where there is no return. Raises RuntimeError if no scan has arrived
        yet.
        """
        scan = self._scan()
        beams = []
        for i, r in enumerate(scan.ranges):
            angle = _wrap(scan.angle_min + i * scan.angle_increment)
            beams.append((math.degrees(angle), r if math.isfinite(r) else None))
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
