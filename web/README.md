# TurtleBot3 Playground

A browser demo for learning robotics with Claude. Pick a world (House or Empty world), then chat with Claude
to drive a simulated TurtleBot3. Nothing needs to be installed on the visitor's computer: the simulator runs
in the server, and the map is drawn in the page.

This folder does not use ROS. It is separate from the ROS 2 package in the parent folder, which controls a
real robot.

## What you can do in the page

- **Pick a world.** The official TurtleBot3 House (walls from the official model) or the official Empty world (no walls). Switching resets the robot and the chat.
- **Chat with Claude.** Ask it to move, turn, scan, or stop the robot, for example:
  - "move forward 1 meter"
  - "turn to face the wall"
  - "go in a circle"
  - "scan around you and find the most open direction"
- **Watch the map.** The trail is where the robot has been. The faint blue lines are lidar beams.
- **Stop** halts the robot at any time.

Claude only controls the robot. Requests for anything else (rewriting a document, writing code) get a short
reply and no movement.

## Run it locally

Requires Python 3.12 and an Anthropic API key.

```bash
pip install -r web/requirements.txt
export ANTHROPIC_API_KEY=your-key-here     # or put it in web/.env
uvicorn web.app:app --port 8000
```

Run the command from the package root (the folder that contains `web/`). Then open
<http://localhost:8000>.

To run the tests:

```bash
pytest web/tests
```

## Settings

Set these as environment variables before starting the server.

| Variable | Default | Meaning |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | (none) | Required for chat. Read only on the server; it is never sent to the page. |
| `CHAT_RATE_PER_HOUR` | `20` | Chat messages allowed per visitor IP address per hour. |
| `CHAT_DAILY_TOTAL` | `300` | Chat messages allowed across all visitors per day. |

The model is set by `MODEL` in `app.py`. Each reply is capped at 1024 tokens.

## Files

- `app.py`: the web server. It serves the page, runs the Claude tool loop, streams replies, and keeps one
  simulated robot per browser session. Sessions are dropped after 30 minutes idle.
- `sim.py`: the simulator. It handles motion, lidar (ray casting against walls), and the 0.25 m memory grid.
  Limits match the ROS package: 0.2 m/s, 1.0 rad/s, 10 s, and a 0.3 m stop margin.
- `tools.py`: the tool definitions Claude sees, and the code that runs them. Names and descriptions match
  `claude_turtlebot3/server.py`.
- `prompt.py`: the system prompt. It is based on `claude_turtlebot3/claude_client.py`, written for beginners.
- `worlds.py`: the worlds, with their start poses (the official launch-file spawn positions). Add a world here and in the page's drop-down.
- `data/turtlebot3_house.json`: the House walls, extracted from the official model.
- `scripts/extract_house.py`: regenerates that JSON. Run it with the path to `turtlebot3_house/model.sdf`.
- `static/`: the page (`index.html`, `app.js`, `style.css`). No build step.
- `tests/test_sim.py`: tests for the simulator and tools.

## Credits

The worlds come from the TurtleBot3 simulations by ROBOTIS, [turtlebot3_simulations](https://github.com/ROBOTIS-GIT/turtlebot3_simulations),
licensed under Apache-2.0. The House walls are extracted from the official `turtlebot3_house` model. Like the official
model, the furniture has no collision, so the simulated robot passes through it.

## Limits and known gaps

- **Chat history is kept in memory.** Restarting the server clears all sessions.
- **Rate limits use the client IP.** Behind a reverse proxy, every visitor shares the proxy's address unless the
  proxy is configured to pass the real address. Fix this before a public launch.
- **No sign-in.** Anyone with the link can use the demo, and each use costs API credits up to the limits above.
- **Simulation only.** Obstacles to the side of the robot are not checked by the move tools, the same as the
  real robot.
- **Not deployed.** Public hosting needs HTTPS and a reverse proxy, such as nginx or Caddy, in front of uvicorn.
