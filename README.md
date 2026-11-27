# TurtleBot3 Playground

A browser demo where you chat with Claude to drive a simulated TurtleBot3. Pick a world (House or Empty),
type what you want the robot to do ("move forward 1 meter", "go in a circle", "scan around you"), and watch it
move on the map. Nothing needs to be installed on your computer, and no ROS is needed.

## Run it locally

Requires Python 3.12 and an Anthropic API key.

```bash
pip install -r web/requirements.txt
export ANTHROPIC_API_KEY=your-key-here
uvicorn web.app:app --port 8000
```

Open http://localhost:8000. To run the tests:

```bash
pytest web/tests
```

## Deploy on Render

`render.yaml` describes the service. In Render, choose **New → Blueprint**, pick this repo, and enter
`ANTHROPIC_API_KEY` when asked. Every push to `main` redeploys.

The chat is rate limited per visitor (`CHAT_RATE_PER_HOUR`, default 20) and per day in total
(`CHAT_DAILY_TOTAL`, default 300). Each message uses your Anthropic API credits, so set a spending limit in the
Anthropic console.

## More

[web/README.md](web/README.md) covers the settings, how the simulator works, the file layout, and known limits.

## Credits

The House and Empty worlds are the official TurtleBot3 simulation worlds from
[ROBOTIS turtlebot3_simulations](https://github.com/ROBOTIS-GIT/turtlebot3_simulations), licensed under Apache-2.0.
The House walls are extracted from the official model.
