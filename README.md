# TurtleBot3 Playground

**Chat with Claude in your terminal, and watch it drive a TurtleBot3 in Gazebo.**

Ask it to move, turn, follow a curve, or check what's around it. Claude picks the robot commands, and they run on a
TurtleBot3 through ROS 2. It is also a learning tool: ask *"How does the robot know where it is?"* or *"What is ROS 2?"*
and it explains in plain words, using the same topics and messages a real TurtleBot3 uses.

This repo has two parts:

- **The ROS 2 terminal chat** (`claude_turtlebot3/`). This is the main way to use the project. See
  [Chat in the terminal](#chat-in-the-terminal-ros-2-and-gazebo).
- **The website** (`web/`). A browser version with its own Python simulator, as a side option. It doesn't need ROS. See
  [The website](#the-website-side-option).

## Chat in the terminal (ROS 2 and Gazebo)

Claude drives the TurtleBot3 through ROS 2 and an MCP server. The same chat works with a Gazebo simulation or a real
robot. It was tested on Ubuntu 24.04 with ROS 2 Jazzy and `turtlebot3_gazebo` (`TURTLEBOT3_MODEL=burger`).

You need ROS 2 Jazzy, the TurtleBot3 packages with Gazebo (`turtlebot3_simulations`), and an Anthropic API key. Each person
who runs the chat uses their own key.

### 1. Install ROS 2 and TurtleBot3

Follow the ROBOTIS TurtleBot3 installation guide for ROS 2 Jazzy. Build the simulation packages in a workspace, such as
`~/turtlebot3_ws`, so that `turtlebot3_gazebo` is available.

### 2. Get the code and build the package

```bash
mkdir -p ~/claude_ws/src && cd ~/claude_ws/src
git clone https://github.com/infinityprow-web/turtlebot3-playground.git claude_turtlebot3
cd ~/claude_ws
source /opt/ros/jazzy/setup.bash
colcon build --packages-select claude_turtlebot3
```

### 3. Install the chat's Python packages

The chat runs with the system Python, because that is the one with `rclpy`. Its other three packages go in a virtual
environment:

```bash
sudo apt install python3-venv          # only if the next command says "ensurepip is not available"
python3 -m venv ~/claude_venv
~/claude_venv/bin/pip install -r ~/claude_ws/src/claude_turtlebot3/claude_turtlebot3/requirements.txt
```

### 4. Add your API key

Create `~/claude_ws/src/claude_turtlebot3/claude_turtlebot3/.env` with this line, using your key from
https://console.anthropic.com:

```
API_KEY="your-key-here"
```

The file is git-ignored, so it stays on your computer.

### 5. Start the simulator (terminal 1)

```bash
unset LD_LIBRARY_PATH GTK_PATH GIO_MODULE_DIR LOCPATH   # run this first: avoids a snap library clash on some Ubuntu installs
source /opt/ros/jazzy/setup.bash
source ~/turtlebot3_ws/install/setup.bash     # the workspace with turtlebot3_gazebo
export TURTLEBOT3_MODEL=burger
ros2 launch turtlebot3_gazebo empty_world.launch.py
```

Wait for the Gazebo window. In another terminal, `ros2 topic list` should show `/cmd_vel`, `/odom`, and `/scan`.

### 6. Start the chat (terminal 2)

```bash
source /opt/ros/jazzy/setup.bash
cd ~/claude_ws/src/claude_turtlebot3
PYTHONPATH=$HOME/claude_venv/lib/python3.12/site-packages:$PYTHONPATH /usr/bin/python3 claude_turtlebot3/claude_client.py
```

When it prints `Connected. Tools: ...`, type a request such as `move forward 0.5 meters`. Ctrl-D quits. Each message counts
toward the limit of 25 messages per 12 hours, which is kept in `claude_turtlebot3/.chat_usage.json`.

If you use a different Python 3.12 virtual environment, change the `PYTHONPATH` path to match it.

### Troubleshooting

| Problem | Fix |
| --- | --- |
| `ModuleNotFoundError: No module named 'rclpy'` | Use `/usr/bin/python3` after sourcing `/opt/ros/jazzy/setup.bash`. |
| `ANTHROPIC_API_KEY is not set` | Create the `.env` file in step 4. |
| `No module named 'fastmcp'` or `'anthropic'` | Check the `PYTHONPATH` in step 6 points to `~/claude_venv/lib/python3.12/site-packages`. |
| The robot doesn't move, or the client reports no odometry | Make sure the simulator from step 5 is running, and that `ros2 topic list` shows `/odom`, `/scan`, and `/cmd_vel`. |
| Gazebo fails with `symbol lookup error` (libpthread) | Run the `unset` line from step 5 in the same terminal before launching. |

### Files

| Module | Role |
| --- | --- |
| `claude_turtlebot3/node.py` | The ROS node. Publishes `/cmd_vel`, stores odometry and the latest scan. |
| `claude_turtlebot3/server.py` | The MCP server that exposes the robot tools. |
| `claude_turtlebot3/claude_client.py` | The terminal chat loop, with a 25-message window. |
| `claude_turtlebot3/requirements.txt` | The three Python packages the chat needs (`anthropic`, `fastmcp`, `python-dotenv`). |

## The website (side option)

A browser version of the same idea, with a Python simulator of the robot instead of Gazebo. You don't need ROS for it.
It is useful if you can't run the terminal chat.

**Live demo:** https://turtlebot3-playground.onrender.com

![The playground map, with live telemetry for /cmd_vel, /odom and /scan](docs/map-and-telemetry.png)

- **Move with intent.** Forward and backward moves in meters, turns to an absolute heading, and timed drives at a set
  speed. Combine linear and angular speed to drive circles and arcs.
- **Sense before it moves.** A simulated 360° lidar (0.12 m to 3.5 m) feeds Claude. It scans the area ahead or all
  around, and it stops 0.3 m short of anything in its path.
- **Remember.** The robot keeps a 0.25 m grid of the cells it has visited and the spots where it was blocked, so it
  does not retry a dead end.
- **RViz-style map.** Occupancy-map colours, a 1 m grid, the robot's base_link axes, the odometry path, and lidar hits
  as points, with a scale bar.
- **Live ROS-style topics.** `/cmd_vel`, `/odom`, and `/scan` are shown with their message types and publishers, with
  live bars and readings.
- **See the reasoning.** The chat shows Claude's text and each tool call and result as they happen. Optional extended
  thinking streams the model's reasoning too.

**Worlds:** the official TurtleBot3 **House**, the **Empty world**, and **random maps**. A random map is a new
house-like layout each time you press **New map**, and every room has a doorway.

**Accounts:** sign in with Google (no password to manage). Each account gets **25 free chat messages every 12 hours**,
and a Stripe subscription gives unlimited chat. Viewing the map is free and needs no account.

To run the website on your own computer, or to deploy your own copy, see [web/README.md](web/README.md). It covers the
database, the Google sign-in setup, the environment variables, and the Render deployment ([`render.yaml`](render.yaml)).

## Tests

```bash
pytest web/tests                 # website simulator, tools, and random maps; database tests are skipped without a database
TEST_DATABASE_URL=postgresql://user:password@localhost/turtlebot3_test pytest web/tests   # everything
pytest test                      # ROS package style checks (flake8, pep257)
```

## Decisions and accountability

How the agent decides, when it stops and asks the user, and the test evidence: see
[docs/ACCOUNTABILITY.md](docs/ACCOUNTABILITY.md). How it was built: [docs/BUILD_TRAIL.md](docs/BUILD_TRAIL.md).

## Limits and known gaps

- **The website's simulator is not Gazebo or ROS 2.** It follows the same speed, stop and memory limits as the real
  robot, and it simulates the lidar by ray casting against the walls. The terminal chat uses Gazebo or a real robot.
- **Obstacles to the side are not checked** by the move tools, the same as the real robot.
- **Add a Terms page** before you take payments on the website. A draft privacy page is at `web/static/privacy.html`
  (`/static/privacy.html` on the site). Review it before relying on it.

## Credits

The worlds and the House walls come from the TurtleBot3 simulations by ROBOTIS,
[turtlebot3_simulations](https://github.com/ROBOTIS-GIT/turtlebot3_simulations), licensed under Apache-2.0.

Main libraries: [anthropic](https://pypi.org/project/anthropic/) (Claude API),
[fastmcp](https://pypi.org/project/fastmcp/) (MCP server), [starlette](https://www.starlette.io/) (website),
`rclpy` (ROS 2). See `web/requirements.txt` and `claude_turtlebot3/requirements.txt` for the full lists.

**AI assistance:** this project was built with help from Claude Code (Anthropic). At runtime, Claude chooses the robot
tools; the safety rules (stop margin, limits, escalation) are plain code.

**Timeline:** the repository was started on Nov 27, 2026. [docs/BUILD_TRAIL.md](docs/BUILD_TRAIL.md) lists what was
built when.

## License

Apache-2.0. See [LICENSE](LICENSE).
