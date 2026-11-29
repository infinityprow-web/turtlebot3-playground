# Accountability Layer

An agent that moves a physical (or simulated) robot needs more than a good prompt. This project puts every safety-critical rule in **code the model cannot change**, and uses the prompt only for judgment calls. This document covers the four parts of the accountability layer: **permissions, confidence, human escalation, and recovery**. Each part lists where it lives in the code and which tests check it.

See also: [DECISIONS.md](DECISIONS.md) for the full decision map.

---

## 1. Permissions — what the agent is allowed to do

**Principle:** least privilege. The model can only act through a fixed list of tools. Each tool validates its inputs and enforces its own limits.

| Control | How it works | Where |
|---|---|---|
| Fixed tool list | The model can call only the movement, sensing, memory, and `stop` tools. Any other name returns `unknown tool` as an error. | `TOOL_SPECS` in `web/tools.py`, MCP tools in `server.py` |
| Model can't raise its own limits | `start_request` (which resets the per-message totals) is never offered to the model. Only the chat client calls it, once per user message. | `claude_client.py`, `web/tools.py` |
| Hard physical limits | Speed ≤ 0.2 m/s linear, ≤ 1.0 rad/s angular. Single move ≤ 10 m. Duration ≤ 10 s. Turn angle within ±4π. | `server.py` constants, `_number` / `_positive` validators |
| Per-message budgets | 10 m total distance and 10 s total drive time per user message, so one message can't send the robot on a long trip. | `MAX_TOTAL_DISTANCE_M`, `MAX_TOTAL_TIME_S` |
| No autonomous motion | The prompt forbids moving on the agent's own initiative or because a non-robot message mentions direction. | System prompt |
| User authentication (web) | Chat requires sign-in. Unauthenticated requests get 401. Stripe webhooks with a bad signature get 400. | `web/auth.py`, `web/google_auth.py`, `web/billing.py` |
| Usage limits | 25 messages per 12 hours on the free tier (402 when used up). Concurrent requests can't both spend the last message. | `claude_client.py`, `web/app.py` |

**Tests:** `test_unknown_tool_is_an_error`, `test_velocity_above_limit_is_rejected`, `test_model_cannot_reset_the_totals`, `test_distance_total_is_10_m_per_message`, `test_drive_time_total_is_10_s_shared_with_turns`, `test_chat_requires_sign_in`, `test_webhook_rejects_bad_signature`, `test_free_window_allows_25_then_blocks`, `test_two_requests_cannot_both_spend_the_last_message`, `test_chat_returns_402_when_free_window_is_used`

---

## 2. Confidence — how the agent knows what it claims

**Principle:** the agent states only what its sensors confirm, and treats a missing reading as unknown, not as clear.

| Control | How it works |
|---|---|
| Sensor-grounded claims | There is no map. The prompt requires the agent to describe surroundings only from `scan_360` and `get_memory` results. |
| Explicit unknowns | Lidar beams with no return (beyond 3.5 m) come back as `null`, not as a made-up distance. |
| Measured results, not intended ones | Moves report the distance actually travelled, measured from odometry (for example `Stopped after 2.4 m: obstacle 0.3 m away`), not the distance requested. |
| Re-checking during motion | The path is re-scanned before every segment (max 3.2 m), so a long move never relies on one old reading. |
| Look before acting | The prompt requires `get_pose` before a relative turn and `scan_360` before moving into unknown space. |
| Known blind spots stated | The agent is told that the sides are **not** checked during straight moves and that it can't see around walls. It must say so instead of assuming the way is clear. |

**Confidence threshold (website):** after 2 obstacle stops in one user message (`ESCALATE_AFTER_STOPS` in `web/sim.py`), the plan is treated as not working. Moves and timed drives return `ESCALATE` and refuse to run until the user sends a new message. Every action is also classified into a typed decision (`classify()` in `web/sim.py`) and logged in `get_memory`. Details: [docs/ACCOUNTABILITY.md](docs/ACCOUNTABILITY.md).

**Current limitation:** the agent does not output a numeric confidence score for scans, and the ROS terminal chat does not have the escalation threshold yet. Its confidence comes from evidence: every claim traces back to a tool result.

**Tests:** `test_scan_front_is_empty_beyond_lidar_range`, `test_scan_front_sees_a_wall_inside_range`, `test_scan_360_has_one_entry_per_degree`, `test_house_lidar_sees_real_walls`, `test_memory_records_visits_and_resets`

---

## 3. Human escalation — when control goes back to the user

**Principle:** when something unexpected happens, the agent reports it and stops. It does not improvise.

| Trigger | Agent behaviour |
|---|---|
| Obstacle stops a move early | Report the distance travelled and the obstacle, then **wait for the next instruction**. Never choose another route or direction on its own. |
| A tool returns an error | Report it in plain language and wait. |
| Per-message limit reached | Say the robot stopped at the limit. The user must send a new message to continue, which is an explicit human decision. |
| Request to change the limits | Refuse and state the limit. Only the developer can change limits, in code. |
| Off-topic or unclear request | Don't act. Say it only controls the TurtleBot3. |
| 2 obstacle stops in one message (website) | Motion tools return `ESCALATE`. The agent stops calling them and asks the user what to do next. |
| 15 tool rounds in one turn | The client ends the turn and asks the user to send a new message. This stops runaway loops. |
| Human override at any time | Typing `stop` or pressing Ctrl-C cancels the turn and calls the `stop` tool immediately. At the prompt, `stop` halts the robot without asking Claude at all. |

**Tests:** `test_stop_during_the_stream_ends_the_turn_and_drops_it`, `test_stop_before_the_reply_starts_leaves_no_partial_turn`, `test_forward_move_stops_short_of_wall`

---

## 4. Recovery — getting back to a safe state

**Principle:** every failure ends with the robot stopped and the conversation in a consistent state.

| Failure | Recovery |
|---|---|
| Tool error or exception | Caught and returned to the model as an error result, so the chat keeps going instead of crashing. |
| Lidar fails mid-move | The move stops and reports `Error after X m: ...` with the distance travelled so far. |
| API error or cut-off reply | The unfinished turn is removed from history and the user is asked to retry, so a half-finished tool call is never replayed. |
| User stops a turn | The unfinished turn is replaced in history by a note that the user stopped it. The robot gets a `stop` call with a 5 s timeout. |
| Chat client exits or crashes | The MCP server checks its parent process every 0.2 s. If the parent is gone, or it gets SIGTERM, SIGHUP, or SIGINT, it publishes zero velocity several times and exits within about 1.85 s, before the client's SIGKILL. |
| Client quits normally | Sends a final `stop` before closing the connection. |
| Robot server disconnects | The client prints "robot server stopped" and exits cleanly. |
| Corrupt usage file | The message counter starts fresh instead of crashing. |
| Blocked cell | Recorded in memory (`blocked_m`) so later decisions can avoid it. `reset_memory` clears it for a new run. |

**Tests:** `test_unknown_tool_is_an_error`, `test_blocked_move_marks_blocked_cell`, `test_move_publishes_cmd_vel_and_returns_to_zero`, `test_chat_cancel` suite, `test_google_callback_rejects_a_wrong_state_or_code`

---

## Test summary

The project has more than 40 automated tests (`web/tests/`, `test/`). These are the failure-oriented ones:

1. `test_velocity_above_limit_is_rejected`: out-of-range input is refused
2. `test_unknown_tool_is_an_error`: the model can't call tools that don't exist
3. `test_forward_move_stops_short_of_wall`: the robot stops before a collision
4. `test_model_cannot_reset_the_totals`: the model can't escape its budget
5. `test_chat_requires_sign_in`: unauthenticated access is rejected (401)
6. `test_webhook_rejects_bad_signature`: forged payment events are rejected (400)
7. `test_free_window_allows_25_then_blocks`: the usage limit holds
8. `test_google_callback_rejects_a_wrong_state_or_code`: forged sign-in is rejected
9. `test_escalates_after_repeated_obstacle_stops`: a failing plan is handed back to the user
10. `test_escalation_also_blocks_timed_drives_but_not_turns`: escalation can't be bypassed with a different motion tool

Run them with:

```bash
pytest web/tests
colcon test --packages-select claude_turtlebot3   # flake8, pep257, copyright
```
