# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`claude_turtlebot3` is a ROS 2 (`ament_python`, distro `jazzy`) package. It exposes TurtleBot3 motion and lidar as MCP tools (`server.py`), and includes a Claude Messages API chat client (`claude_client.py`) that drives a real robot through those tools. The package is `claude_turtlebot3/` (the inner Python package); this directory is the package root, meant to sit in a colcon workspace `src/`. The repo is not under git. The `web/` folder is a separate browser playground with a Python simulator. It does not use ROS, and colcon does not install it (see Web playground below).

## Commands

Build and test run through colcon from the workspace root (the directory above `src/`), after sourcing ROS:

```bash
source /opt/ros/jazzy/setup.bash
colcon build --packages-select claude_turtlebot3
source install/setup.bash
colcon test --packages-select claude_turtlebot3
colcon test-result --verbose
```

Run the linter/style tests directly, or a single one:

```bash
pytest test/
pytest test/test_flake8.py
pytest test/test_pep257.py
```

`test_copyright.py` is skipped on purpose (no license header in the source files).

Chat with Claude, which controls the robot through the MCP server. It needs a running TurtleBot3 publishing `/odom` and `/scan`, and `ANTHROPIC_API_KEY` (or `API_KEY`) either exported or in `.env` next to `claude_client.py`, in `claude_turtlebot3/claude_turtlebot3/.env` (the client loads that file):

```bash
source /opt/ros/jazzy/setup.bash
PYTHONPATH=$PWD/.venv/lib/python3.12/site-packages:$PYTHONPATH /usr/bin/python3 claude_turtlebot3/claude_client.py
```

`.venv` has `anthropic`, `fastmcp`, and `python-dotenv` but not `rclpy`, and `.venv/bin/python` cannot import ROS. Run with the system `/usr/bin/python3` (which has ROS and numpy) and put the venv's site-packages on `PYTHONPATH`. The client passes its full environment to the server subprocess so the server sees the ROS setup.

Run the MCP server by itself (same `PYTHONPATH` setup): `/usr/bin/python3 claude_turtlebot3/server.py`.

Run the ROS node on its own: `python3 claude_turtlebot3/node.py`. It only spins and does not move the robot. `setup.py` defines no console_scripts, so `ros2 run` will not find it.

## Architecture

Three modules:

- `claude_turtlebot3/node.py`: `MoveTurte(rclpy.node.Node)`. Publishes `TwistStamped` on `/cmd_vel`; stores odometry (`pose_x`, `pose_y`, `yaw`) from `/odom` and the latest `LaserScan` from `/scan`. Motion (`move_forward`, `turn_to`, `drive`) runs under `motion_lock`, so only one runs at a time. `drive(linear, angular, seconds, sector_center, stop_margin)` holds a velocity for a duration, then publishes zero; linear motion halts early if an obstacle is inside `stop_margin`, and the `finally` always publishes zero, even when a scan raises. `stop()` sets `stop_event` and publishes zero from another thread, and the running motion checks that flag each loop. `ranges_in_sector(center)` returns beams within ±30° of `center` (0 = ahead, π = behind); `all_ranges()` returns every beam. Map memory (`visited_cells`, `blocked_cells`, `events`) is kept in RAM, in 0.25 m cells in the odom frame, and is reset by `reset_memory()`.
- `claude_turtlebot3/server.py`: FastMCP server (`mcp = FastMCP("turtlebot3")`). Tools: `move_forward`, `move_backward`, `turn_robot`, `set_linear_velocity`, `set_angular_velocity`, `set_velocity`, `stop`, `get_pose`, `scan_front`, `scan_360`, `get_memory`, `reset_memory`. The three velocity tools are timed (max 10 s) and capped at 0.2 m/s and 1.0 rad/s; `set_velocity` drives linear and angular together for circles. Long moves go through `_segmented_move`, which holds `motion_lock` for the whole move and splits them into ≤3.5 m segments (the lidar's range), scans the sector before each segment, and stops 0.3 m short of anything seen. Every move or turn goes through `_record`, which logs it and marks the position visited. `main()` creates the `MoveTurte`, spins it on a daemon thread so odometry and scans keep updating, then runs `mcp.run()` on stdio. `MAX_DISTANCE_M` is 10.0.
- `claude_turtlebot3/claude_client.py`: Messages API chat loop (`MODEL = "claude-haiku-5-5"`; change the constant to switch models). It starts `server.py` as an MCP stdio subprocess, turns the MCP tool list into Anthropic tool definitions, and while `stop_reason == "tool_use"` runs each call through MCP and returns the results as `tool_result` blocks. Replies stream to the terminal through `messages.stream`. `SYSTEM_PROMPT` is sent with `cache_control` set to ephemeral.

Data flow: user → `claude_client.py` → Messages API → tool_use → MCP stdio → `server.py` tool → `MoveTurte` → `/cmd_vel` → robot. `/odom` and `/scan` callbacks run on the spin thread and feed the motion loops, the sector scans, and memory.

## Web playground (`web/`)

A browser demo with a simulated TurtleBot3 (House and Empty worlds). It is not ROS: `web/sim.py` simulates the robot and ray-casts lidar against wall segments in `web/worlds.py`. Run from the package root:

```bash
pip install -r web/requirements.txt
ANTHROPIC_API_KEY=... uvicorn web.app:app --port 8000
pytest web/tests
```

`web/app.py` (Starlette) serves the page, runs the Claude tool loop in a worker thread, streams text over SSE, and keeps one `SimRobot` per browser session. `web/tools.py` holds the tool specs and runs them against the simulator. `web/static/` is the page, with no build step. `web/README.md` covers settings and limits.

Gotcha: `web/tools.py` copies the tool specs from `server.py`, and `web/prompt.py` copies `SYSTEM_PROMPT` from `claude_client.py`. Keep them in sync when either source changes.

Project tooling in `.claude/`: `overkill-reviewer` and `code-breaker` subagents (`.claude/agents/`), and a Stop hook (`.claude/settings.json` → `.claude/hooks/review-overkill.py`) that asks for a review of changed code at the end of each turn that edits the package.

## Gotchas

- **Real robot:** motion and tests against the live topics move physical hardware. Test with stubs: replace `speed_publisher` and set `pose_*`, `yaw`, and `latest_scan` by hand.
- **Obstacle checks are forward/backward only:** `_segmented_move` checks only the 60° sector in the direction of travel. Obstacles off to the side are not seen.
- **Memory is not persistent:** `visited_cells`, `blocked_cells`, and `events` are lost when the node restarts. Odom starts at (0, 0) each time, so coordinates from different runs don't line up.
- **Stop is not sticky:** `stop()` sets a flag that the next motion clears at its start. A stop that arrives while nothing is moving does nothing.
- **Import path:** `server.py` does `from node import MoveTurte`, which only works when run from inside `claude_turtlebot3/` or with that directory on `sys.path`; it is not a package-relative import.
- **Dependencies:** `package.xml` lists `fastmcp` as a ROS dependency, but it is installed only in `.venv`. `anthropic` and `python-dotenv` are also only in `.venv` and are not in `package.xml`. Keep those in sync when adding imports.
- **Style:** `node.py` fails flake8 (whitespace, comment spacing, blank lines), so `test/test_flake8.py` fails until it is cleaned up.
- **Stale docstring:** the `claude_client.py` module docstring still says to run it with `.venv/bin/python`, which cannot import `rclpy`. Use the `/usr/bin/python3` command in the Commands section instead.
- **Untested against the live API:** the tool-call loop was tested with a fake Claude response, not a real Messages API call.
- **Unverified on hardware:** the turn controller, stop, backward move, memory, and the velocity tools have only been tested with stubs.
- **Terminal message limit:** `claude_client.py` allows 25 messages per 12-hour window. It counts them in `claude_turtlebot3/.chat_usage.json` (`charge_message`). Deleting that file resets the count. The count is local and is not enforced by any server.
- **Prompt sync:** `SYSTEM_PROMPT` in `claude_client.py` lists the robot's tools by hand. Update it whenever `server.py` tools change.
