# TurtleBot3 Playground

**Chat with Claude, and watch it drive a TurtleBot3 in the official House and Empty worlds, or in random maps.**

Ask it to move, turn, follow a curve, or check what's around it. Claude picks the robot commands, the simulator runs
them, and the map, lidar, and velocity topics update live in your browser. The map is drawn in the style of RViz, the ROS 2
visualiser, so you can see what the robot sees.

It is also a learning tool. Ask *"How does the robot know where it is?"* or *"What is ROS 2?"* and it explains in
plain words, using the same topics and messages a real TurtleBot3 uses.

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
- **Random map:** a new house-like layout each time you press **New map** (or choose `random` in the terminal). Every
  room has a doorway, so the robot can reach all of them.

## Quick start (run it locally)

You need Python 3.12, a Postgres database, and an Anthropic API key.

```bash
pip install -r web/requirements.txt
export DATABASE_URL=postgresql://user:password@localhost/turtlebot3
export ANTHROPIC_API_KEY=your-key-here
export GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com      # see web/README.md, Google sign-in setup
export GOOGLE_CLIENT_SECRET=your-client-secret
uvicorn web.app:app --port 8000
```

Open <http://localhost:8000>, or chat from a terminal instead (see below).

## Chat from the terminal

The terminal client (`web/terminal.py`) chats with the playground server, which makes the Claude calls. It holds no
API key, so you don't need one on your computer. It needs Python 3.8 or newer and the `httpx` library, and a web browser
for the one-time Google sign-in.

### Setup

1. **Install httpx.** From the project folder:

   ```bash
   python3 -m pip install httpx
   ```

   On Ubuntu 24.04 and newer this fails with `error: externally-managed-environment`. Install with:

   ```bash
   python3 -m pip install --user --break-system-packages httpx
   ```

   Or use a virtual environment, and run the chat with its Python:

   ```bash
   python3 -m venv ~/tb3 && ~/tb3/bin/pip install httpx
   ~/tb3/bin/python web/terminal.py --site https://turtlebot3-playground.onrender.com
   ```

2. **Start the chat.** To use the live site:

   ```bash
   python3 web/terminal.py --site https://turtlebot3-playground.onrender.com
   ```

   To use a server you run yourself (see Quick start above), leave out `--site`. It defaults to `http://localhost:8000`.
   You can also pick the starting world with `--world house`, `--world empty`, or `--world random`.

3. **Sign in with Google.** The first time, the terminal prints a Google link and opens it in your browser. Pick your
   Google account and allow access. The browser then shows "Signed in", and the terminal prints `Signed in.` and starts
   the chat. If the browser doesn't open, copy the link the terminal printed into a browser yourself.

   The terminal waits up to 5 minutes for the sign-in. Press Ctrl-C to cancel. Your session is saved in
   `~/.config/turtlebot3-playground/token` (readable only by you), so you won't have to sign in again on this computer.

### Commands in the chat

| Command | Action |
| --- | --- |
| `/world house`, `/world empty`, or `/world random` | Switch worlds. `random` makes a new random map each time. This resets the robot and your chat. |
| `/stop` | Stop the robot |
| `/me` | Show how many messages you have left |
| `/quit` | Leave (Ctrl-D also works) |

### Sign-in problems

| Message | What to do |
| --- | --- |
| "Google sign-in is not set up on the server yet." | The server has no Google client secret. The site owner must set `GOOGLE_CLIENT_SECRET` (see [web/README.md](web/README.md#google-sign-in-setup)). |
| "Google sign-in did not finish. Please try again." | Start the terminal again. If it keeps happening, check that the callback address in the Google client matches the server address exactly. |
| "This sign-in has expired. Start again." | The sign-in was not finished in time, or the server restarted or was redeployed while you were signing in. Start the terminal again. |
| "Sign-in timed out." | The browser step wasn't finished in 5 minutes. Start the terminal again. |
| The browser shows Google's "Access blocked" page | The app isn't published yet, and your Google account isn't a test user. Ask the site owner to publish it. |

To sign out on this computer, delete the token file: `rm ~/.config/turtlebot3-playground/token`.

See [web/README.md](web/README.md) for every setting, the Stripe setup, and the file list.

## Deploy to Render

[`render.yaml`](render.yaml) describes the service: it installs `web/requirements.txt` and runs uvicorn behind Render's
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

## ROS 2 package

The same tools also control a real TurtleBot3 through ROS 2. The package lives in [`claude_turtlebot3/`](claude_turtlebot3/).

Requires ROS 2 Jazzy and a TurtleBot3 publishing `/odom` and `/scan`.

```bash
source /opt/ros/jazzy/setup.bash
colcon build --packages-select claude_turtlebot3
source install/setup.bash
colcon test --packages-select claude_turtlebot3
```

Chat with Claude, which drives the robot through the MCP server. Put `ANTHROPIC_API_KEY` in
`claude_turtlebot3/.env`, or export it:

```bash
source /opt/ros/jazzy/setup.bash
PYTHONPATH=$PWD/.venv/lib/python3.12/site-packages:$PYTHONPATH /usr/bin/python3 claude_turtlebot3/claude_client.py
```

| Module | Role |
| --- | --- |
| `claude_turtlebot3/node.py` | The ROS node. Publishes `/cmd_vel`, stores odometry and the latest scan. |
| `claude_turtlebot3/server.py` | The MCP server that exposes the robot tools. |
| `claude_turtlebot3/claude_client.py` | The terminal chat loop, with a 25-message window. |

## Tests

```bash
pytest web/tests                 # simulator and tools; database tests are skipped without a database
TEST_DATABASE_URL=postgresql://user:password@localhost/turtlebot3_test pytest web/tests   # everything
pytest test                      # ROS package style checks (flake8, pep257)
```

## Limits and known gaps

- **Simulation only.** The simulator is not Gazebo or ROS 2. It follows the same speed, stop and memory limits as the
  real robot, and it simulates the lidar by ray casting against the walls.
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
