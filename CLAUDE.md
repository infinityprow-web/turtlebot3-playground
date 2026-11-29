# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

One repo, two products that share a design:

- **ROS 2 package** (root: `setup.py`, `package.xml`, `claude_turtlebot3/`). `ament_python`, distro `jazzy`. It exposes
  a real TurtleBot3's motion and lidar as MCP tools and includes a Messages API chat client that drives the robot.
- **Browser playground** (`web/`). A Starlette app that serves a page, a Python simulator of the robot, and a Claude
  tool loop. It does not use ROS, and `colcon` does not install it. It is deployed to Render (`render.yaml`) and
  published at https://turtlebot3-playground.onrender.com.

The web app and the ROS package expose the same tool names, limits and prompt, so a change in one must be mirrored in
the other (see Gotchas).

## Commands

ROS package (run from the workspace root, the folder above this one, after sourcing ROS):

```bash
source /opt/ros/jazzy/setup.bash
colcon build --packages-select claude_turtlebot3
source install/setup.bash
colcon test --packages-select claude_turtlebot3
colcon test-result --verbose
```

Lint tests run directly. These are the ament flake8 and pep257 checks. `test_copyright.py` is skipped on purpose.

```bash
/usr/bin/python3 -m pytest test                 # all
/usr/bin/python3 -m pytest test/test_flake8.py  # one
```

Web playground tests:

```bash
pytest web/tests                                                              # simulator and tools; DB tests skip
pytest web/tests/test_sim.py::test_move_publishes_cmd_vel_and_returns_to_zero # one test
TEST_DATABASE_URL=postgresql://user:pass@localhost/turtlebot3_test pytest web/tests   # includes DB tests
```

The database tests drop and recreate their tables, so point `TEST_DATABASE_URL` at a throwaway database. If ROS is
sourced, its pytest plugins can fail to load in the web tests. Add
`-p no:launch_testing -p no:launch -p no:ament_copyright -p no:ament_flake8 -p no:ament_pep257` to skip them.

Run the playground locally (from the repo root):

```bash
pip install -r web/requirements.txt
DATABASE_URL=postgresql://... ANTHROPIC_API_KEY=... PRINT_LOGIN_LINKS=1 uvicorn web.app:app --port 8000
python web/terminal.py      # terminal client against the server; needs httpx
```

`PRINT_LOGIN_LINKS=1` prints sign-in codes to the server log instead of sending email. `WEB_SHOW_THINKING=1` asks the
model for extended thinking and streams it to the page. That path is not yet verified against the live API.

Chat with Claude, which drives the real robot (needs `/odom` and `/scan` publishing):

```bash
source /opt/ros/jazzy/setup.bash
PYTHONPATH=$PWD/.venv/lib/python3.12/site-packages:$PYTHONPATH /usr/bin/python3 claude_turtlebot3/claude_client.py
```

The system `/usr/bin/python3` has `rclpy`, and `.venv` does not, so the venv's packages go on `PYTHONPATH` instead.
`claude_client.py` reads `ANTHROPIC_API_KEY` or `API_KEY` from `claude_turtlebot3/.env`.

## Architecture

### ROS side: three modules, one motion path

- `node.py` (`MoveTurte`) publishes `TwistStamped` on `/cmd_vel`, and keeps the latest odometry (`pose_x`, `pose_y`,
  `yaw`) and `LaserScan`. Every motion (`move_forward`, `turn_to`, `drive`) runs under `motion_lock`, and the finally
  block always publishes zero velocity. `stop()` sets `stop_event` from another thread, and the running motion checks it.
- `server.py` (FastMCP, `mcp = FastMCP('turtlebot3')`) holds the tools. Long moves go through `_segmented_move`, which
  holds `motion_lock` for the whole move and splits it into segments of at most 3.5 m. Before each segment it scans the
  60-degree sector in the direction of travel and stops 0.3 m short of anything seen. Every action goes through
  `_record`, which logs it and marks the cell visited. `main()` spins the node on a daemon thread, so odometry and scans
  keep updating while `mcp.run()` blocks on stdio.
- `claude_client.py` starts `server.py` as an MCP stdio subprocess, passing the full environment so it sees ROS. It
  converts the MCP tools into Anthropic tool definitions and runs the `tool_use` loop. It enforces a local 25-message
  window per 12 hours, stored in `claude_turtlebot3/.chat_usage.json`.

Data flow: user → `claude_client.py` → Messages API → `tool_use` → MCP stdio → `server.py` tool → `MoveTurte` →
`/cmd_vel` → robot. `/odom` and `/scan` callbacks run on the spin thread.

### Web side: simulator, tool loop, and page

- `web/sim.py` (`SimRobot`) is the simulator. It uses the same speed, duration and stop limits as the ROS package, ray
  casts lidar against the world's wall segments, and keeps the 0.25 m memory grid. Motion runs under `motion_lock`. The
  public `move`, `drive` and `turn_to` wrap private `_move`, `_drive` and `_turn_to`, and clear the command afterwards.
  It also keeps a simulated ROS graph: `log_topic` appends to `topic_log`, and `_set_cmd`, `_log_odom` and `_log_scan`
  publish the `/cmd_vel`, `/odom` and `/scan` entries, throttled by wall-clock time. `snapshot()` is what `/api/state`
  returns: pose, beams, trail, `cmd`, `busy`, `memory` (in world metres), and the last `topics` entries, each with a
  monotonic `id`.
- `web/tools.py` holds the tool specs Claude sees, and `call_tool`, which runs them against a `SimRobot`. Its
  descriptions copy `server.py`.
- `web/app.py` (Starlette) keeps one `SimRobot` per signed-in account (`robot_for`), with a lock and a `busy` flag, so a
  second message cannot start while one is running. `POST /api/chat` starts `_run_chat` in a worker thread and streams
  its events back as server-sent events. The events are `text`, `thinking`, `tool_call` (`name`, `input`),
  `tool_result` (`name`, `output`, `is_error`) and `error` (`message`), followed by a `None` sentinel. Each tool call and
  result is also written to the robot's topic log as `/claude/tool`.
- `web/db.py` is the Postgres store. Message counters are single SQL statements, so concurrent requests cannot overspend
  the free window. `web/auth.py` sends sign-in links and codes, and `web/billing.py` handles Stripe Checkout, the
  Customer Portal and the webhook. `web/worlds.py` defines the House (walls from `web/data/turtlebot3_house.json`) and
  the Empty world.
- `web/static/` (`index.html`, `app.js`, `style.css`) has no build step. The page polls `/api/state` every 200 ms and
  draws an RViz-style top-down map in `draw()`: screen x = `ox - y*scale`, screen y = `oy - x*scale`, so x points up the
  screen. The topic console appends only entries whose `id` is newer than the last one shown, and it resets when the
  robot's log restarts.
- `web/terminal.py` is a standalone terminal client that talks to the same API with a session token. It holds no key.

## Gotchas

- **Keep the copies in sync.** `web/tools.py` copies the tool specs from `claude_turtlebot3/server.py`, and
  `web/prompt.py` copies `SYSTEM_PROMPT` from `claude_turtlebot3/claude_client.py`. The simulator's limits in
  `web/sim.py` copy `node.py` and `server.py`. Update all of them together.
- **Stop is not sticky.** Each motion clears the stop flag when it starts, so a stop that arrives while nothing is moving
  does nothing. This holds on both the ROS side and the simulator.
- **Obstacle checks are forward and backward only.** Both sides scan the 60-degree sector in the direction of travel.
  Obstacles to the side are not seen.
- **Memory is not persistent.** On the ROS side, `visited_cells`, `blocked_cells` and `events` are lost on restart, and
  odometry starts at (0, 0) on each run. On the web side, robots and chat history live in process memory.
- **Validation happens at the tool boundary.** The ROS tools use Pydantic `Field` limits (`gt=0`, `le=10`), which also
  reject NaN and infinity. `node.py` still checks `isfinite` for direct callers.
- **Real robot.** Motion against live topics moves hardware. Test ROS-side changes with stubs: replace
  `speed_publisher`, and set `pose_*`, `yaw` and `latest_scan` by hand.
- **Dependencies live in two places.** `package.xml` lists `fastmcp` for ROS. `anthropic` and `python-dotenv` are only in
  `.venv`. `web/requirements.txt` lists what the web app needs. Keep them in sync when you add an import.
- **Untested against the live API.** The tool loop and `WEB_SHOW_THINKING` have only run against a stand-in client that
  returns scripted responses.
- **Terminal message limit.** `claude_client.py` counts messages in `.chat_usage.json`. Deleting that file resets the
  count. Nothing enforces the count on a server.
- **`.claude/` is not in this repo.** It holds local agent definitions and a Stop hook that asks for a review of changed
  code. A fresh clone will not have them.
