# AI Chatbot That Moves Around a TurtleBot3

Talk to an AI chatbot and it drives a TurtleBot3 through the official House and Empty worlds. Ask it to move
somewhere, follow a curve, or check what is around it, and it decides which robot commands to run, runs them in a
physics simulation, and reports back. The map, the robot, and its lidar readings update live in your browser.

It is also a learning tool. Ask it how the robot knows where it is, or what ROS 2 is, and it explains in plain words.

Nothing to install: the simulator runs on the server, and the page is all you need.

## What it can do

- **Move with intent.** Forward and backward moves in meters, turns to an absolute heading, and timed drives at a
  set speed. It can also combine linear and angular speed to drive circles and arcs.
- **Sense before it moves.** A simulated 360° lidar (0.12 m to 3.5 m) feeds the chatbot. It can scan the area in
  front or all around, and it stops 0.3 m short of anything in its path.
- **Remember.** It keeps a map of the cells it has visited and the spots where it was blocked, so it can avoid
  retrying a dead end.
- **Explain briefly.** Replies are short and plain, not a log of every command it ran.

## Accounts and pricing

- Sign in with your email. There is no password: we send a one-time link.
- Each account gets **25 free chat messages every 12 hours**. The page shows how many are left and when they refill.
- **Subscribe** through Stripe for unlimited chat. Card details are entered only on Stripe's pages.
- Viewing the map doesn't need an account. Chatting does.

## Worlds

- **House:** the official TurtleBot3 house layout, with rooms, doors, and walls.
- **Empty world:** the official empty world, with no walls.

## Learning ROS 2 with the chatbot

ROS 2 is a robot software framework. Small programs called **nodes** pass messages to each other on named
**topics**. A node that sends messages is a *publisher*, and one that receives them is a *subscriber*.

On a real TurtleBot3, the control node `move_turtlebot3` works like this:

| Topic | Direction | Message | What it means |
| --- | --- | --- | --- |
| `/cmd_vel` | node publishes | `TwistStamped` | Speed commands: how fast to drive forward and how fast to turn |
| `/odom` | node subscribes | `Odometry` | Where the robot is, from its wheels |
| `/scan` | node subscribes | `LaserScan` | What the lidar sees, one distance per beam |

The chatbot's tools follow the same pattern. A tool such as `set_velocity` sends speed commands, like `/cmd_vel`,
and `get_pose` and `scan_front` read back the same kinds of data as `/odom` and `/scan`. The web demo simulates
the robot in plain Python rather than running ROS 2 itself, but it keeps this design, so what you learn here applies
to real ROS 2 robots.

Try asking the chatbot: *"How does the robot know where it is?"* or *"What is ROS 2?"*

## Simulation

The robot lives in a physics-based simulation on the server. It uses differential-drive motion with the same speed
and stop limits as a real TurtleBot3 (0.2 m/s linear, 1.0 rad/s angular, 0.3 m stop margin), and the lidar works by
ray casting against the walls of the official worlds. Each signed-in account gets its own robot, and the simulation
resets when you switch worlds.

## Website

Live site: _link coming soon_. Once the site is deployed, the address goes here.

You don't need an API key to use the live site. The server uses the project's own key, so visitors only need a
browser and an email address.

## Terminal chat

Prefer the terminal? Download the single file `web/terminal.py`. It has no API key in it. Install httpx and run it:

```bash
pip install httpx
python terminal.py --site https://YOUR-PLAYGROUND-ADDRESS
```

Sign in with your email and the 6-digit code we send. Your messages are answered by the playground server, which holds
the key. The 25-free-messages-per-12-hours rule and the subscription apply in the terminal too.

## Run it locally

Requires Python 3.12, a Postgres database, and an Anthropic API key.

```bash
pip install -r web/requirements.txt
export DATABASE_URL=postgresql://user:password@localhost/turtlebot3
export ANTHROPIC_API_KEY=your-key-here
export PRINT_LOGIN_LINKS=1
uvicorn web.app:app --port 8000
```

`PRINT_LOGIN_LINKS=1` prints sign-in links in the terminal instead of emailing them, which is handy locally.
Open http://localhost:8000. To run the tests, set `TEST_DATABASE_URL` to a database you can write to, then run
`pytest web/tests`.

## Deploy on Render

`render.yaml` describes the service. In Render, choose **New → Blueprint**, pick this repo, and fill in the secrets it
asks for:

- `ANTHROPIC_API_KEY`, `DATABASE_URL` (a free external Postgres such as Neon or Supabase), `PUBLIC_BASE_URL` (your
  Render address), `RESEND_API_KEY` and `EMAIL_FROM` (for sign-in emails), and `STRIPE_SECRET_KEY`,
  `STRIPE_PRICE_ID`, and `STRIPE_WEBHOOK_SECRET` (for subscriptions).

Add a Stripe webhook endpoint at `PUBLIC_BASE_URL/api/stripe/webhook`. The full steps are in
[web/README.md](web/README.md#stripe-setup). Each push to `main` redeploys.

Every chat message uses your Anthropic API credits. The per-account free window limits that, and you should also set a
spending limit in the Anthropic console.

## Learn more

[web/README.md](web/README.md) covers the settings, the Stripe setup, how the simulator and tool loop work, the file
layout, and the known limits.

## Credits

The House and Empty worlds come from the official
[TurtleBot3 simulations by ROBOTIS](https://github.com/ROBOTIS-GIT/turtlebot3_simulations), licensed under
Apache-2.0. The House walls are extracted from the official model.
