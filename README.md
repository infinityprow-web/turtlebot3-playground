# TurtleBot3 Playground

**Chat with Claude, and watch it drive a TurtleBot3 in the official House and Empty worlds, or in random maps.**

Ask it to move, turn, follow a curve, or check what's around it. Claude picks the robot commands, the simulator runs
them, and the map, lidar, and velocity topics update live in your browser. The map is drawn in the style of RViz, the ROS 2
visualiser, so you can see what the robot sees.

It is also a learning tool. Ask *"How does the robot know where it is?"* or *"What is ROS 2?"* and it explains in
plain words, using the same topics and messages a real TurtleBot3 uses.

This repo has two parts:

- **The website** (`web/`): the browser playground above, with its own simulator. You don't need ROS for it.
- **The ROS 2 chat** (`claude_turtlebot3/`): a terminal chat that drives a TurtleBot3 in Gazebo, or a real robot. See
  [Chat in the terminal (ROS 2 and Gazebo)](#chat-in-the-terminal-ros-2-and-gazebo).

**Live demo:** https://turtlebot3-playground.onrender.com

![The playground map, with live telemetry for /cmd_vel, /odom and /scan](docs/map-and-telemetry.png)

## Features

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
- **Accounts and subscriptions.** Google sign-in (no password to manage), a free tier, and a Stripe subscription for unlimited chat.

## Pricing

- Sign in with your Google account. The site never sees your Google password.
- Each account gets **25 free chat messages every 12 hours**. The page shows how many are left and when they refill.
- **Subscribe** through Stripe for unlimited chat. Card details are entered only on Stripe's pages, and the site never
  stores them.
- Viewing the map is free and needs no account.

The operator sets the subscription price in Stripe. See [Stripe setup](web/README.md#stripe-setup) to connect your own
account.

## Worlds

- **House:** the official TurtleBot3 house, with its walls taken from the official model.
- **Empty world:** the official empty world, with no walls.
- **Random map:** a new house-like layout each time you press **New map**. Every room has a doorway, so the robot can
  reach all of them.

## Quick start (run the website locally)

You need Python 3.12, a Postgres database, and an Anthropic API key.

```bash
pip install -r web/requirements.txt
export DATABASE_URL=postgresql://user:password@localhost/turtlebot3
export ANTHROPIC_API_KEY=your-key-here
export GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com      # see web/README.md, Google sign-in setup
export GOOGLE_CLIENT_SECRET=your-client-secret
uvicorn web.app:app --port 8000
```

Open <http://localhost:8000>. See [web/README.md](web/README.md) for every setting, the Stripe setup, and the file list.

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
ANTHROPIC_API_KEY=your-key-here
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

## Deploy to Render

[`render.yaml`](render.yaml) describes the website service: it installs `web/requirements.txt` and runs uvicorn behind Render's
proxy. Set these secrets in the Render dashboard:

| Variable | Purpose |
| --- | --- |
| `ANTHROPIC_API_KEY` | Claude API key (server-side only) |
| `DATABASE_URL` | Postgres connection string |
| `PUBLIC_BASE_URL` | Your public address, used for the Google return address and Stripe return pages |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Google sign-in (see `web/README.md`) |
| `STRIPE_SECRET_KEY`, `STRIPE_PRICE_ID`, `STRIPE_WEBHOOK_SECRET` | Subscriptions |

## Architecture

```
browser ──► FastAPI/Starlette (web/app.py) ──► Claude Messages API (tool use)
   │                 │                                   │
   │  polls /api/state, streams /api/chat (SSE)          │ tool calls
   │                 ▼                                   ▼
   └── map, topics  SimRobot (web/sim.py) ◄──── tools (web/tools.py)
                     ray-cast lidar · differential-drive motion · 0.25 m memory
                     │
                     ▼
                  Postgres (accounts, sessions, usage, subscriptions)
```

- `web/sim.py` simulates the robot in pure Python and publishes simulated topics for the page.
- `web/tools.py` defines the tools Claude sees. Names and limits match the ROS package.
- `web/app.py` serves the page, runs the Claude tool loop in a worker thread, and streams events.
- `web/static/` is the page: an RViz-style map, live telemetry, the topic console, and the chat. No build step.

## Tests

```bash
pytest web/tests                 # simulator, tools, and random maps; database tests are skipped without a database
TEST_DATABASE_URL=postgresql://user:password@localhost/turtlebot3_test pytest web/tests   # everything
pytest test                      # ROS package style checks (flake8, pep257)
```

## Limits and known gaps

- **The website's simulator is not Gazebo or ROS 2.** It follows the same speed, stop and memory limits as the real
  robot, and it simulates the lidar by ray casting against the walls. The ROS chat uses Gazebo or a real robot.
- **Obstacles to the side are not checked** by the move tools, the same as the real robot.
- **Chat history is kept in memory.** Restarting the server clears chat history and robot positions. Accounts, usage
  and subscriptions are stored in Postgres.
- **Rate limits use the client IP.** Run behind a reverse proxy with `--proxy-headers --forwarded-allow-ips '*'`.
- **Add a Terms page** before you take payments. A draft privacy page is at `web/static/privacy.html`
  (`/static/privacy.html` on the site). Review it before relying on it.

## Credits

The worlds and the House walls come from the TurtleBot3 simulations by ROBOTIS,
[turtlebot3_simulations](https://github.com/ROBOTIS-GIT/turtlebot3_simulations), licensed under Apache-2.0.

## License

Apache-2.0. See [LICENSE](LICENSE).
