# TurtleBot3 Playground

A browser demo for learning robotics with Claude. Pick a world (the official TurtleBot3 House or Empty world), then
chat with Claude to drive a simulated TurtleBot3. Visitors sign in with email. Each account gets 25 chat messages
per 12 hours for free, and a Stripe subscription gives unlimited chat.

This folder does not use ROS. It simulates the robot in Python, and it is separate from the ROS 2 package in the
parent folder, which controls a real robot.

## What you can do in the page

- **View the map.** Anyone can open the page and see the robot and the world.
- **Sign in.** Enter your email and open the link we send. There is no password. Sign-in is needed to chat.
- **Pick a world.** The official TurtleBot3 House (walls from the official model) or Empty world (no walls).
  Switching resets your robot and your chat.
- **Chat with Claude.** Ask it to move, turn, scan, drive in a circle, or explain how the robot works and what ROS 2
  is. Replies are short.
- **Watch the robot.** The map is drawn like RViz: the green path is the robot's odometry, the red points are lidar
  hits, and the axes show the robot's frame. Live `/cmd_vel`, `/odom`, and `/scan` values sit below the map, and a
  simulated topic console shows each message as it is published.
- **See the reasoning.** The chat shows the model's text and tool calls as they happen. Set `WEB_SHOW_THINKING=1` to
  stream its extended thinking too.
- **Stop** halts the robot at any time.

Claude only controls the robot. Requests for anything else (rewriting a document, writing code) get a short reply
and no movement.

## Terminal chat

`web/terminal.py` is a standalone terminal client. It needs only Python 3.8+ and httpx, and it contains no API key:

```bash
pip install httpx
python terminal.py --site https://YOUR-PLAYGROUND-ADDRESS
```

It asks for your email and a 6-digit code, then keeps a session token in `~/.config/turtlebot3-playground/token`
(readable by you only). Messages go to the playground server, which makes the Claude calls with its own key, so
the key never leaves the server. The same 25 free messages per 12 hours apply, and the same subscription unlocks
unlimited chat.

In the chat: `/world house|empty`, `/stop`, `/me`, and `/quit`.

## Accounts, limits, and subscriptions

- Each signed-in account gets **25 chat messages per 12-hour window**. The page shows how many are left and when the
  window resets.
- When the window is used up, chat shows a paywall with a **Subscribe** button. Subscribing opens Stripe Checkout,
  and paid accounts have unlimited chat. **Manage subscription** opens the Stripe Customer Portal to cancel or change
  payment details.
- Sign-in links work once and expire after 15 minutes. Sessions last 30 days.
- The card details are entered only on Stripe's pages. The site never stores them.

## Run it locally

Requires Python 3.12, a Postgres database, and an Anthropic API key.

```bash
pip install -r web/requirements.txt
export DATABASE_URL=postgresql://user:password@localhost/turtlebot3
export ANTHROPIC_API_KEY=your-key-here     # or put these in web/.env
export PRINT_LOGIN_LINKS=1                 # prints sign-in links to the terminal instead of emailing them
uvicorn web.app:app --port 8000
```

Run the command from the package root (the folder that contains `web/`). Then open <http://localhost:8000>. The
tables are created on startup.

To run the tests, point `TEST_DATABASE_URL` at a database you can write to. Its tables are dropped and recreated.
Without it, the database tests are skipped:

```bash
TEST_DATABASE_URL=postgresql://user:password@localhost/turtlebot3_test pytest web/tests
```

## Settings

Set these as environment variables before starting the server.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | (none, required) | Postgres database for accounts, usage, and subscriptions. |
| `ANTHROPIC_API_KEY` | (none) | Required for chat. Read only on the server; it is never sent to the page. |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | The site's public address. Used in sign-in links and Stripe return pages. |
| `RESEND_API_KEY` | (none) | Sends sign-in emails through Resend. Without it, sign-in fails unless `PRINT_LOGIN_LINKS=1`. |
| `EMAIL_FROM` | `onboarding@resend.dev` | Sender address. Use a verified domain address to email anyone. |
| `PRINT_LOGIN_LINKS` | off | Set to `1` for local development to print sign-in links in the log. Never set it in production. |
| `STRIPE_SECRET_KEY` | (none) | Stripe secret key. Without it, subscriptions are unavailable. |
| `STRIPE_PRICE_ID` | (none) | The Stripe price for the monthly subscription. |
| `STRIPE_WEBHOOK_SECRET` | (none) | Signing secret for the Stripe webhook. |
| `CHAT_RATE_PER_HOUR` | `20` | Chat messages allowed per visitor IP address per hour (abuse limit). |
| `CHAT_DAILY_TOTAL` | `300` | Chat messages allowed across all visitors per day (cost limit). |

The model is set by `MODEL` in `app.py`. Each reply is capped at 1024 tokens.

### Stripe setup

1. In the Stripe dashboard (test mode first), create a product with a monthly recurring price. Copy its price ID into
   `STRIPE_PRICE_ID`.
2. Copy the secret key into `STRIPE_SECRET_KEY`.
3. Add a webhook endpoint at `PUBLIC_BASE_URL/api/stripe/webhook`. Subscribe it to `checkout.session.completed`,
   `customer.subscription.created`, `customer.subscription.updated`, and `customer.subscription.deleted`. Copy its
   signing secret into `STRIPE_WEBHOOK_SECRET`.
4. Test with card `4242 4242 4242 4242`. Switch to live keys only after the test run works.

## Files

- `app.py`: the web server. It serves the page, handles sign-in, enforces the free window and the paywall, runs the
  Claude tool loop, and keeps one simulated robot per signed-in account.
- `db.py`: Postgres tables and the single-statement counters for the free window.
- `auth.py`: sign-in emails and the session cookie settings.
- `billing.py`: Stripe Checkout, the Customer Portal, and the webhook.
- `sim.py`: the simulator. It handles motion, lidar (ray casting against walls), and the 0.25 m memory grid.
  Limits match the ROS package: 0.2 m/s, 1.0 rad/s, 10 s, and a 0.3 m stop margin.
- `tools.py`: the tool definitions Claude sees, and the code that runs them. Names and descriptions match
  `claude_turtlebot3/server.py`.
- `prompt.py`: the system prompt. It is based on `claude_turtlebot3/claude_client.py`, written for beginners, and it
  explains ROS 2 briefly when asked.
- `worlds.py`: the worlds, with their start poses (the official launch-file spawn positions). Add a world here and in
  the page's drop-down.
- `data/turtlebot3_house.json`: the House walls, extracted from the official model.
- `scripts/extract_house.py`: regenerates that JSON. Run it with the path to `turtlebot3_house/model.sdf`.
- `static/`: the page (`index.html`, `app.js`, `style.css`). No build step.
- `terminal.py`: the standalone terminal client. Share this one file; it has no key.
- `tests/test_sim.py`: tests for the simulator and tools.
- `tests/test_access.py`: tests for the free window, sign-in, and the Stripe webhook (needs `TEST_DATABASE_URL`).

## Credits

The worlds come from the TurtleBot3 simulations by ROBOTIS,
[turtlebot3_simulations](https://github.com/ROBOTIS-GIT/turtlebot3_simulations), licensed under Apache-2.0. The House
walls are extracted from the official `turtlebot3_house` model. Like the official model, the furniture has no
collision, so the simulated robot passes through it.

## Limits and known gaps

- **Chat history is kept in memory.** Restarting the server clears chat history and robot positions. Accounts,
  usage, and subscriptions are kept in Postgres.
- **Rate limits use the client IP.** Start uvicorn with `--proxy-headers --forwarded-allow-ips '*'` behind a reverse
  proxy such as Render's, so the real visitor address is used.
- **Simulation only.** Obstacles to the side of the robot are not checked by the move tools, the same as the real
  robot.
- **Terms and privacy.** Add a Terms and Privacy page before you take payments.
- **Free-tier database.** Render's free Postgres expires after 30 days. Use a free external Postgres such as Neon or
  Supabase.
