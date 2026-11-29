# Build trail

How this project got built: the commits, the decisions, the dead ends, and who runs it next.
Times are commit times in 2026. Built with help from Claude Code (Anthropic).

## Before the hack days (Nov 27)

Problem analysis and a first version, before the hackathon's hack days began on Nov 28.

- First playground, README, and the official TurtleBot3 House and Empty worlds.
- Email sign-in, a free message window, and Stripe subscriptions for the website.
- A standalone terminal client.

## During the hack days (Nov 28-30)

- **Nov 28:** RViz-style map and live ROS topics on the website; Postgres on Render; restyle.
- **Nov 28:** Google sign-in replaced email sign-in; privacy page; random maps.
- **Nov 28:** The ROS 2 chat became the only terminal client and the main path; the website became a
  side option.
- **Nov 28:** Per-message distance (10 m) and drive-time (10 s) limits; `start_request` guard so
  only the chat server can reset them; the prompt forbids rerouting around obstacles.
- **Nov 29:** Fixed a race where Stop could be cleared between move segments, an abort on exit, and
  a stale-scan check; synced the website's limits with the server.
- **Nov 29:** Typed decision log, escalation after repeated obstacle stops, 7 new tests, and
  [ACCOUNTABILITY.md](ACCOUNTABILITY.md).

## Key decisions

| Decision | Why |
| --- | --- |
| Safety rules (stop margin, limits, escalation) live in code, not only in the prompt | A model can ignore a prompt; it cannot skip a check inside the tool. |
| The LLM only picks tools and words; it never sets limits | Keeps the dangerous numbers out of the model's hands. |
| No rerouting around obstacles | Without path planning, a "creative" detour is the most likely way to hit something. Stopping and asking is safer. |
| Escalate after 2 obstacle stops per message | One stop is normal. Two in a row means the plan is not working, so a human should decide. |
| Website keeps its own simulator | Lets anyone try the agent with no ROS install, with the same limits as the real robot. |

## Dead ends

- **Email sign-in:** replaced by Google sign-in the next day; managing passwords and magic links
  was more work than it was worth.
- **Two terminal clients:** a standalone client and a ROS client. Merged into one ROS chat to stop
  the two drifting apart.
- **Website as the main path:** the README first led with the website; it now leads with ROS 2 and
  Gazebo, since that is the real robot stack.
- **Summing requested segment lengths for the distance limit:** small per-segment errors added up,
  so distance is now measured from odometry.

## Who pilots it next

Rayan (rayandes@buffalo.edu), computer engineering student at the University at Buffalo, maintains
the repository. Setup from a clean install is in the README.
