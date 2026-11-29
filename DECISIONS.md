# Decision Map

This document maps the decisions the agent makes between receiving a user message and the robot moving (or not moving). Each decision has a **type**, its **inputs**, the **possible outcomes**, and **where it is enforced** in the code. Enforcement is split on purpose: the model makes judgment calls guided by the system prompt, while the tools enforce hard limits that the model cannot override.

Applies to both front ends:
- **Terminal chat (ROS 2 + Gazebo):** `claude_turtlebot3/claude_client.py` → `claude_turtlebot3/server.py` (MCP) → `claude_turtlebot3/node.py`
- **Browser demo:** `web/app.py` → `web/tools.py` → `web/sim.py`

## Overview

```mermaid
flowchart TD
    A[User message] --> B{D1 Scope<br/>classification}
    B -- off-topic --> B1[One-sentence refusal:<br/>'I only control the TurtleBot3']
    B -- question about the robot --> B2[Answer in ≤3 sentences,<br/>no tools]
    B -- robot command / mixed --> C{D2 Tool selection}
    C -- needs context --> C1[get_pose / scan_360 /<br/>get_memory first]
    C1 --> C
    C -- motion tool --> D{D3 Argument validation}
    D -- invalid --> D1[Tool returns error<br/>robot does not move]
    D -- valid --> E{D4 Budget check<br/>10 m / 10 s per message}
    E -- exhausted --> E1[Refuse: 'reached the<br/>limit this message']
    E -- partly left --> F
    E -- available --> F{D5 Path clear?<br/>lidar sector scan}
    F -- clear --> G[Move segment]
    G --> F
    F -- obstacle ahead --> F1[Stop 0.3 m short,<br/>record blocked cell]
    G -- target reached --> H{D6 Continue or escalate}
    F1 --> H
    D1 --> H
    E1 --> H
    H -- task done --> H1[Report in one sentence]
    H -- stopped early / error --> H2[Report and WAIT<br/>for the human]
    H -- 15 tool rounds hit --> H3[End turn, ask user<br/>to send a new message]
```

## Decisions

### D1. Scope classification
| | |
|---|---|
| **Type** | Classification (model judgment) |
| **Input** | The user's message |
| **Outcomes** | `robot_command` → use tools · `robot_question` → answer without tools in ≤3 short sentences · `off_topic` → one-sentence refusal · `mixed` → do only the robot part, then say it only controls the TurtleBot3 |
| **Enforced by** | System prompt (`web/prompt.py`, client prompt in `claude_client.py`) |
| **Why** | Keeps the agent from moving the robot because a non-robot message happens to mention direction or distance. The prompt explicitly says never to move on its own initiative. |

### D2. Tool selection
| | |
|---|---|
| **Type** | Action selection (model judgment) |
| **Input** | Parsed intent plus current state (pose, scans, memory) |
| **Outcomes** | Sensing: `get_pose`, `scan_front`, `scan_360`, `get_memory` · Motion: `move_forward`, `move_backward`, `turn_robot`, `set_linear_velocity`, `set_angular_velocity`, `set_velocity` · Safety: `stop` |
| **Rules** | Call `get_pose` before a relative turn (because `turn_robot` takes an absolute heading). Use `scan_360` to find open space before moving or turning. Move in straight lines only (no path planning). |
| **Enforced by** | Model chooses; the tool list it can choose from is fixed (`TOOL_SPECS` in `web/tools.py`, MCP tool list in `server.py`). Any other name → `unknown tool` error. `start_request` is never offered to the model. |

### D3. Argument validation
| | |
|---|---|
| **Type** | Validation gate (deterministic) |
| **Input** | Tool arguments chosen by the model |
| **Outcomes** | `accept` · `reject` with a readable error returned to the model |
| **Rules** | Distance: >0 and ≤10 m. Linear speed: −0.2 to 0.2 m/s. Angular speed: −1.0 to 1.0 rad/s. Duration: >0 and ≤10 s. Turn angle: finite, within ±4π. Booleans, missing values, NaN/inf are rejected. Below-minimum moves (0.005 m / 0.005 s) and zero velocity are refused and cost nothing. |
| **Enforced by** | `_number` / `_positive` in `web/tools.py`; typed parameter limits in `server.py` |
| **Tests** | `test_velocity_above_limit_is_rejected`, `test_short_and_zero_requests_charge_nothing`, `test_unknown_tool_is_an_error` |

### D4. Budget check
| | |
|---|---|
| **Type** | Resource limit (deterministic) |
| **Input** | Distance and drive time already used this message |
| **Outcomes** | `allow` · `allow_partial` (move until the total is reached, then report how far it got) · `refuse` (`Not moved: reached the 10.0 m distance limit this message`) |
| **Rules** | 10 m total of `move_forward` + `move_backward` per user message. 10 s total of timed drives and turns per user message. Only the chat client resets the totals, at the start of each new user message. |
| **Enforced by** | `MAX_TOTAL_DISTANCE_M`, `MAX_TOTAL_TIME_S` in `server.py`; `drive_limited` / `turn_limited` in `web/sim.py` |
| **Tests** | `test_distance_total_is_10_m_per_message`, `test_drive_time_total_is_10_s_shared_with_turns`, `test_model_cannot_reset_the_totals` |

### D5. Path clear?
| | |
|---|---|
| **Type** | Safety gate (deterministic, sensor-driven) |
| **Input** | Lidar returns in the 60° sector in the direction of travel |
| **Outcomes** | `clear` → drive the next segment (max 3.2 m) · `obstacle` → stop 0.3 m short and report the distance · `blocked` (obstacle closer than the minimum segment) → don't move, mark the cell as blocked in memory |
| **Rules** | Re-scanned before every segment, so long moves are checked repeatedly. `STOP_MARGIN_M = 0.3`, `LIDAR_RANGE_M = 3.5`. |
| **Enforced by** | `move_forward` / `move_backward` / `set_linear_velocity` / `set_velocity` in `server.py` and `web/sim.py` |
| **Tests** | `test_forward_move_stops_short_of_wall`, `test_blocked_move_marks_blocked_cell`, `test_scan_front_sees_a_wall_inside_range` |

### D6. Continue or escalate
| | |
|---|---|
| **Type** | Escalation (model judgment, backed by a hard cap) |
| **Input** | The tool result: success, partial, obstacle, error, or limit reached |
| **Outcomes** | `complete` → one-sentence report ("Done, moved 1.2 m.") · `escalate_to_human` → report what happened and wait for the next instruction · `cap_reached` → end the turn after 15 tool rounds and ask for a new message |
| **Rules** | After an early stop the agent must **not** pick a different route or direction on its own. It reports and hands control back to the user. |
| **Enforced by** | System prompt rules; `MAX_TOOL_ROUNDS = 15` in `claude_client.py` |

## Example trace

> **User:** "Drive forward 5 meters."

1. **D1** → `robot_command`
2. **D2** → `move_forward(distance=5.0)`
3. **D3** → valid (0 < 5 ≤ 10)
4. **D4** → 10 m available → `allow`
5. **D5** → segment 1: clear, drive 3.2 m. Segment 2: wall 1.1 m ahead → stop 0.3 m short (0.8 m)
6. Tool result: `Stopped after 4.0 m: obstacle 0.3 m away`
7. **D6** → `escalate_to_human`: *"Stopped after 4.0 m, there's a wall ahead."* The agent waits instead of trying to drive around it.
