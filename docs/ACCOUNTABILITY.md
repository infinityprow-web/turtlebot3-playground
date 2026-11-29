# Decisions, accountability and testing

How the TurtleBot3 agent decides what to do, how it stays accountable, and how it fails.
The website (`web/`) has everything below. The ROS 2 terminal chat has decisions 1-4; it does not
have escalation yet (see Limitations).

## Workflow

A user types a request in plain words (for example "drive forward until you're near the wall").
Claude picks robot tools. Each tool call goes through the rules below before the robot moves, and
its result is classified and logged. Claude reports the result in one sentence.

```
user text -> Claude (LLM) picks a tool -> escalation check -> limit check -> lidar check
          -> motion -> result text -> typed decision logged -> Claude replies
```

## Decision map

| # | Decision | Type | Made by | Why this approach |
| --- | --- | --- | --- | --- |
| 1 | Which tool to call, with which numbers | Routing + extraction | LLM (Claude) | Turning free text ("go a bit left, then 2 m") into tool calls needs language understanding. |
| 2 | Is something too close to keep moving? | Threshold rule | Code: stop if the nearest lidar return in the 60 degree sector ahead is within 0.3 m | Safety must not depend on the model. A fixed rule is predictable and testable. |
| 3 | Is the message over its budget? | Threshold rule | Code: 10 m of moves and 10 s of drive time per user message | Caps what one message can do, even if the model loops. |
| 4 | What happened? (outcome type) | Classification | Code: `classify()` in `web/sim.py` sorts every result into `done`, `obstacle_stop`, `limit_reached`, `escalated`, `stopped_by_user`, `rejected` or `error` | Gives an inspectable, typed record instead of free text. |
| 5 | Should the robot stop and ask the human? | Confidence threshold + escalation | Code: after 2 obstacle stops in one message, motion tools return `ESCALATE` and refuse to move | Two stops in a row mean the model's plan is not working. A rule hands control back to the user instead of letting the model keep guessing. |

## Accountability layer

- **Data sources and state:** odometry pose, the lidar scan, the per-message budget, the
  visited/blocked memory grid, the event log, and the typed decision log. `get_memory` returns all
  of them.
- **Permissions:** the model can only call the listed tools. Speed, distance and time limits are
  enforced in code, are not tool arguments, and cannot be changed from chat. `start_request` (which
  resets the budgets and the escalation count) is called only by the chat server, never by the
  model.
- **Confidence threshold:** 2 obstacle stops per message (`ESCALATE_AFTER_STOPS`).
- **Human intervention:** on `ESCALATE` the system prompt tells Claude to stop calling movement
  tools and ask the user what to do. The user's next message is the human decision that clears it.
  The user can also press Stop at any time, which cancels the move in progress.
- **Recovery and undo:** every move is logged with its result and position, so the user can ask
  the robot to drive back. Turning in place is still allowed during escalation so the robot can be
  pointed away from the obstacle. Nothing the robot does is irreversible in the simulator.

## Testing evidence

Run: `pytest web/tests/test_sim.py web/tests/test_worlds.py web/tests/test_budget_web.py web/tests/test_decisions.py`
(34 tests, all passing). The database and chat tests need the full `web/requirements.txt`.

| # | Test | File | Failure-oriented |
| --- | --- | --- | --- |
| 1 | Forward move stops 0.3 m short of a wall | test_sim.py | yes |
| 2 | Lidar sees a wall inside its range | test_sim.py | |
| 3 | 10 m distance total per message | test_budget_web.py | yes |
| 4 | 10 s drive time shared with turns | test_budget_web.py | yes |
| 5 | Every result type is classified correctly | test_decisions.py | |
| 6 | A successful move is logged as `done` | test_decisions.py | |
| 7 | An obstacle stop is logged and counted | test_decisions.py | yes |
| 8 | Escalates after repeated obstacle stops and does not move | test_decisions.py | yes |
| 9 | Escalation blocks timed drives but allows turning away | test_decisions.py | yes |
| 10 | A new user message clears escalation | test_decisions.py | |
| 11 | Reset memory clears the decision log | test_decisions.py | |

**Incorrect decision example:** ask the robot to "drive forward 3 m" facing a wall 1 m away, then
"try again". The first move stops 0.3 m short (decision 2). The retry stops again. On the next try
the tool returns `ESCALATE` and Claude asks the user what to do instead of pushing into the wall.
This is shown in the demo video.

## Limitations

- Obstacles to the side are not checked; only the 60 degrees in the direction of travel.
- No path planning: the robot moves in straight lines and does not route around walls.
- The website's simulator is not Gazebo. It ray-casts the lidar against wall segments.
- Escalation counts obstacle stops only. It does not detect other bad plans, such as spinning in
  place.
- The ROS 2 terminal chat does not have escalation yet; its prompt already handles `ESCALATE`.

## AI assistance

This project was built with help from Claude Code (Anthropic). The House world comes from ROBOTIS
[turtlebot3_simulations](https://github.com/ROBOTIS-GIT/turtlebot3_simulations) (Apache-2.0).
