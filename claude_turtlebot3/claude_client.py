"""
Chat with Claude (Messages API) and let it drive the TurtleBot3 through the MCP server.

Run with ROS sourced and ANTHROPIC_API_KEY set. Use the system Python, which has rclpy, with the
venv's packages on PYTHONPATH:

    PYTHONPATH=$PWD/.venv/lib/python3.12/site-packages:$PYTHONPATH \
        /usr/bin/python3 claude_turtlebot3/claude_client.py
"""

import asyncio
import json
import os
from pathlib import Path
import sys
import time

import anthropic
from dotenv import load_dotenv
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

# Reads variables (including the API key) from a .env file next to this file, if present.
load_dotenv(Path(__file__).resolve().parent / '.env')

MODEL = 'claude-haiku-5-5'
SERVER_SCRIPT = Path(__file__).resolve().parent / 'server.py'
# Messages allowed per window. TB3_MESSAGE_LIMIT overrides it (for testing).
MESSAGE_LIMIT = int(os.environ.get('TB3_MESSAGE_LIMIT', '25'))
WINDOW_S = 12 * 3600  # the window length: 12 hours
USAGE_FILE = (
    Path(__file__).resolve().parent / '.chat_usage.json'
)  # local counter; delete it to reset
SYSTEM_PROMPT = (
    'You control a TurtleBot3 mobile robot with a 2D lidar (range 0.12 m to 3.5 m, 360 degrees) '
    'and wheel odometry. You act only through the tools provided.\n'
    '\n'
    'Scope:\n'
    '- Your only job is the robot. Use the robot tools only when the user asks you to move, turn, '
    'scan, '
    "check the robot's position, or stop it.\n"
    '- For anything that is not about the robot, do not answer it and do not use any robot tool. '
    'Reply in one short sentence that you only control the TurtleBot3, such as "I can only '
    'control the TurtleBot3." Do not give the answer, even if you know it.\n'
    '- Never move the robot on your own initiative, and never move it because a non-robot request '
    'mentions '
    'movement, distance, or direction.\n'
    '\n'
    'Coordinates and units:\n'
    '- Distances are in meters. Angles are in radians. Positive heading is counterclockwise.\n'
    '- Position and heading come from odometry, in the odom frame. The origin is where the robot '
    'was '
    'when the control node started, so positions from different runs do not line up.\n'
    '- 0 radians is the heading the robot had at startup, not a compass direction.\n'
    '\n'
    'Tools:\n'
    '- move_forward(distance): drive forward up to 10 m. Obstacle checks cover only the 60 '
    'degrees ahead.\n'
    '- move_backward(distance): drive backward up to 10 m. Obstacle checks cover only the 60 '
    'degrees behind.\n'
    '- set_linear_velocity(velocity, duration): drive at a constant speed in m/s (max 0.2 in '
    'magnitude; '
    'positive is forward) for up to 10 s, then stop. It checks the sector in the direction of '
    'travel '
    'and stops 0.3 m short of obstacles.\n'
    '- set_angular_velocity(velocity, duration): spin in place at a constant rate in rad/s (max '
    '1.0 in '
    'magnitude; positive is counterclockwise) for up to 10 s, then stop. No obstacle check.\n'
    '- set_velocity(linear, angular, duration): drive with linear (m/s) and angular (rad/s) '
    'velocity at the '
    'same time, for up to 10 s, then stop. Use this for circles and arcs. Do not use move_forward '
    'and '
    'turn_robot in sequence to approximate a curve.\n'
    '- turn_robot(angle): turn in place to an absolute heading in radians, wrapped to [-pi, pi]. '
    'Call get_pose first if you need a relative turn.\n'
    '- get_pose(): current x, y (meters) and heading (radians).\n'
    '- scan_front(): lidar distances for the 60 degrees straight ahead, ordered right edge to '
    'left edge. '
    'null means nothing within 3.5 m.\n'
    '- scan_360(): every lidar beam as [angle_deg, distance_m]. 0 is straight ahead, positive is '
    'counterclockwise, range -180 to 180. Use it to find the most open direction.\n'
    '- get_memory(): cells the robot has visited, cells where an obstacle stopped a move, and '
    'recent '
    'events. Each cell is 0.25 m.\n'
    '- reset_memory(): clear all memory. Use it when starting a new maze.\n'
    '- stop(): halt any move or turn in progress immediately.\n'
    '\n'
    'Safety and behavior:\n'
    '- A forward or backward move stops 0.3 m short of any obstacle in its direction of travel, '
    'and '
    'its result says how far the robot got. Obstacles to the side are not checked, so scan before '
    'turning or moving sideways past walls.\n'
    '- Move only in a straight line toward the target. The robot has no path planning.\n'
    '- If a move stops early because of an obstacle or an error, say so and wait for the next '
    'instruction. Never try a different route or new direction on your own to avoid an obstacle.\n'
    '- If the user asks you to go around something, say you cannot see around walls and will stop '
    'at them.\n'
    '- Each user message has a total limit of 10 m of move_forward and move_backward, and 10 s of '
    'set_linear_velocity, set_angular_velocity and set_velocity time. If the robot stops at that '
    'limit, say so.\n'
    '- Keep replies to one short sentence in plain words, such as "Done, moved 1.2 m." or '
    '"Stopped, '
    'obstacle 0.5 m ahead." Do not narrate steps, name tools, or list raw numbers and velocities '
    'unless '
    'the user asks for them.'
)


def charge_message(now=None):
    """
    Count one message in the current 12-hour window.

    Returns (allowed, messages_left, seconds_until_reset). The count is kept in USAGE_FILE, so it
    survives restarts.
    """
    now = time.time() if now is None else now
    try:
        usage = json.loads(USAGE_FILE.read_text())
        start, count = float(usage['window_start']), int(usage['count'])
    except (OSError, ValueError, KeyError, TypeError):
        start, count = now, 0
    if now - start >= WINDOW_S:
        start, count = now, 0
    reset_in = start + WINDOW_S - now
    if count >= MESSAGE_LIMIT:
        return False, 0, reset_in
    count += 1
    USAGE_FILE.write_text(json.dumps({'window_start': start, 'count': count}))
    return True, MESSAGE_LIMIT - count, reset_in


def to_anthropic_tools(mcp_tools):
    # start_request is for this client only: it resets the per-message limits.
    return [
        {
            'name': t.name,
            'description': t.description or '',
            'input_schema': t.inputSchema,
        }
        for t in mcp_tools
        if t.name != 'start_request'
    ]


async def run_turn(claude, mcp, tools, messages):
    """Send messages to Claude, executing tool calls until it returns a final answer."""
    # Only the tools offered to the model may run. start_request is left out, so the model
    # cannot reset the per-message budget; the client resets it itself in chat().
    offered = {t['name'] for t in tools}
    while True:
        # Stream the reply so text prints as it is generated instead of all at once.
        with claude.messages.stream(
            model=MODEL,
            max_tokens=1024,
            system=[
                {'type': 'text', 'text': SYSTEM_PROMPT, 'cache_control': {'type': 'ephemeral'}}
            ],
            tools=tools,
            messages=messages,
        ) as stream:
            printed = False
            for text in stream.text_stream:
                if not printed:
                    print('claude> ', end='', flush=True)
                    printed = True
                print(text, end='', flush=True)
            response = stream.get_final_message()
        if printed:
            print()
        messages.append({'role': 'assistant', 'content': response.content})

        if response.stop_reason != 'tool_use':
            return

        results = []
        for block in response.content:
            if block.type != 'tool_use':
                continue
            print(f'[tool] {block.name}({block.input})')
            if block.name not in offered:
                output, is_error = f'Unknown tool: {block.name}', True
            else:
                try:
                    result = await mcp.call_tool(block.name, block.input, raise_on_error=False)
                    output = ''.join(getattr(c, 'text', '') for c in result.content)
                    is_error = bool(result.is_error)
                except Exception as exc:  # report to Claude instead of crashing the chat
                    output, is_error = str(exc), True
            print(f'[tool result] {output}')
            results.append(
                {
                    'type': 'tool_result',
                    'tool_use_id': block.id,
                    'content': output,
                    'is_error': is_error,
                }
            )
        messages.append({'role': 'user', 'content': results})


async def chat():
    # The package .env names the key API_KEY; anthropic.Anthropic() only reads ANTHROPIC_API_KEY,
    # so pass it explicitly.
    api_key = os.environ.get('ANTHROPIC_API_KEY') or os.environ.get('API_KEY')
    if not api_key:
        sys.exit(
            'ANTHROPIC_API_KEY is not set. Add it to .env next to claude_client.py or export it.'
        )

    claude = anthropic.Anthropic(api_key=api_key)
    # MCP's default stdio env is minimal; pass the full environment so the server can find ROS.
    transport = StdioTransport(
        command=sys.executable, args=[str(SERVER_SCRIPT)], env=dict(os.environ)
    )

    async with Client(transport) as mcp:
        tools = to_anthropic_tools(await mcp.list_tools())
        print(f"Connected. Tools: {', '.join(t['name'] for t in tools)}. Ctrl-D to quit.")
        messages = []
        while True:
            try:
                line = await asyncio.to_thread(input, 'you> ')
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line.strip():
                continue
            allowed, left, reset_in = charge_message()
            if not allowed:
                hours, minutes = divmod(int(reset_in) // 60, 60)
                print(
                    f'Limit reached: {MESSAGE_LIMIT} messages per 12 hours. Try again in {hours}h '
                    f'{minutes}m.'
                )
                continue
            if left <= 5:
                print(f'[{left} of {MESSAGE_LIMIT} messages left in this 12-hour window]')
            messages.append({'role': 'user', 'content': line})
            await mcp.call_tool('start_request', {}, raise_on_error=False)
            await run_turn(claude, mcp, tools, messages)


def main():
    try:
        asyncio.run(chat())
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
