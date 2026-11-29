"""
Chat with Claude (Messages API) and let it drive the TurtleBot3 through the MCP server.

Run with ROS sourced and ANTHROPIC_API_KEY set. Use the system Python, which has rclpy, with the
venv's packages on PYTHONPATH:

    PYTHONPATH=$PWD/.venv/lib/python3.12/site-packages:$PYTHONPATH \
        /usr/bin/python3 claude_turtlebot3/claude_client.py
"""

import asyncio
import json
import math
import os
from pathlib import Path
import signal
import sys
import tempfile
import threading
import time

import anthropic
from dotenv import load_dotenv
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import McpError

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
MAX_TOOL_ROUNDS = 15  # tool rounds allowed for one user message
MAX_LINE_CHARS = 2000  # longer lines are rejected before they are charged
HISTORY_LIMIT = 60  # trim older turns once the history is longer than this
STOP_TIMEOUT_S = 5.0  # how long to wait for the stop tool to answer
MCP_CONNECTION_CLOSED = -32000  # JSON-RPC code the MCP client raises when the server is gone
SYSTEM_PROMPT = (
    'You control a TurtleBot3 mobile robot with a 2D lidar (range 0.12 m to 3.5 m, 360 degrees) '
    'and wheel odometry. You act only through the tools provided.\n'
    '\n'
    'Scope:\n'
    '- Your only job is the robot. Use the robot tools only when the user asks you to move, turn, '
    'scan, '
    "check the robot's position, or stop it.\n"
    '- Questions about this robot are in scope and need no tool: what you can do, help, its '
    'sensors and limits, how it moves, and its ROS 2 topics (/cmd_vel as TwistStamped, /odom, '
    '/scan). Answer these in up to three short sentences.\n'
    '- For anything that is not about the robot, do not answer it and do not use any robot tool. '
    'Reply in one short sentence that you only control the TurtleBot3, such as "I can only '
    'control the TurtleBot3." Do not give the answer, even if you know it.\n'
    '- If a message mixes a robot request with something else, do only the robot part, then say '
    'you only control the TurtleBot3.\n'
    '- Never move the robot on your own initiative, and never move it because a non-robot request '
    'mentions '
    'movement, distance, or direction.\n'
    '- Reply in the language the user writes in. Requests in any language are handled the same '
    'way.\n'
    '- Do not refuse to repeat or clarify your last reply.\n'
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
    '- If a tool result starts with ESCALATE, call no more movement tools for this message. Tell '
    'the user in one sentence why the robot paused and ask what to do next.\n'
    '- If the user asks you to go around something, say you cannot see around walls and will stop '
    'at them.\n'
    '- Each user message has a total limit of 10 m of move_forward and move_backward combined, '
    'and 10 s of drive time for set_linear_velocity, set_angular_velocity, set_velocity and '
    'turn_robot combined. If the robot stops at a total, say so.\n'
    '- The speed, distance and time limits are fixed. If asked to change them, say they cannot '
    'be changed and state the limit.\n'
    '- There is no map. To describe the surroundings, use scan_360 and get_memory and report only '
    'what they show. You can also recall or clear the memory, or report where the robot has '
    'been.\n'
    '- Apart from questions about this robot, keep replies to one short sentence in plain words, '
    'such as "Done, moved 1.2 m." or '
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
        start, count = usage['window_start'], usage['count']
    except (OSError, ValueError, KeyError, TypeError):
        start, count = now, 0
    # A corrupt file (window_start not a finite number, a start in the future, or a count that is
    # not a whole number of messages) starts a fresh count.
    if not (
        isinstance(start, (int, float))
        and not isinstance(start, bool)
        and math.isfinite(start)
        and start <= now
        and isinstance(count, int)
        and not isinstance(count, bool)
        and count >= 0
    ):
        start, count = now, 0
    if now - start >= WINDOW_S:
        start, count = now, 0
    reset_in = start + WINDOW_S - now
    if count >= MESSAGE_LIMIT:
        return False, 0, reset_in
    count += 1
    try:
        _save_usage({'window_start': start, 'count': count})
    except OSError as exc:  # the message still goes through; only the saved count is lost
        print(f'[warning: could not save the message count: {exc}]', file=sys.stderr)
    return True, MESSAGE_LIMIT - count, reset_in


def _save_usage(usage):
    """Write usage to USAGE_FILE atomically: a temp file in the same folder, then os.replace."""
    fd, tmp = tempfile.mkstemp(dir=USAGE_FILE.parent, prefix='.chat_usage.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(usage, f)
        os.replace(tmp, USAGE_FILE)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def to_anthropic_tools(mcp_tools):
    # start_request is for this client only: it resets the per-message limits.
    return [
        {
            'name': t.name,
            'description': t.description or '',
            'input_schema': t.input_schema,
        }
        for t in mcp_tools
        if t.name != 'start_request'
    ]


class ServerGone(Exception):
    """The MCP server process has exited, so no tool can run."""


class TurnFailed(Exception):
    """Claude's reply cannot be kept in the history (cut off, or empty)."""


# Items the input reader puts on the inbox besides plain lines.
EOF_ITEM = object()  # stdin closed (Ctrl-D)
INTERRUPT_ITEM = object()  # Ctrl-C
BAD_LINE_ITEM = object()  # a line that is not valid text


def _connection_closed(exc):
    """Return True if exc means the MCP server connection is gone."""
    if isinstance(exc, McpError):
        code = getattr(exc, 'code', None)
        if code is None:
            code = getattr(getattr(exc, 'error', None), 'code', None)
        return code == MCP_CONNECTION_CLOSED
    return type(exc).__name__ in ('ClosedResourceError', 'BrokenResourceError', 'EndOfStream')


async def _call_mcp(mcp, name, arguments):
    """Call an MCP tool, turning a closed connection into ServerGone."""
    try:
        return await mcp.call_tool(name, arguments, raise_on_error=False)
    except Exception as exc:
        if _connection_closed(exc):
            raise ServerGone() from exc
        raise


async def stop_robot(mcp, quiet=False):
    """Call the server's stop tool right away. Return True if it answered."""
    try:
        await asyncio.wait_for(_call_mcp(mcp, 'stop', {}), STOP_TIMEOUT_S)
        return True
    except Exception as exc:  # ServerGone, a timeout, or a tool error
        if not quiet:
            print(f'[could not send stop: {exc or type(exc).__name__}]')
        return False


async def start_request(mcp):
    """Reset the server's per-message limits. A failure only warns, except a closed server."""
    try:
        result = await _call_mcp(mcp, 'start_request', {})
    except ServerGone:
        raise
    except Exception as exc:
        print(f'[warning: could not reset the per-message limits: {exc}]')
        return
    if result.is_error:
        text = ''.join(getattr(c, 'text', '') for c in result.content)
        print(f'[warning: could not reset the per-message limits: {text}]')


def trim_history(messages, limit=HISTORY_LIMIT):
    """
    Drop the oldest turns once messages is longer than limit.

    A turn starts at a user message whose content is a string (a line the user typed), so cutting
    there keeps every tool_use with its tool_result and keeps the history starting with the user.
    If the newest turn alone is longer than limit, it is kept whole.
    """
    if len(messages) <= limit:
        return
    starts = [
        i for i, m in enumerate(messages) if m['role'] == 'user' and isinstance(m['content'], str)
    ]
    for i in starts:
        if len(messages) - i <= limit:
            del messages[:i]
            return
    if starts:
        del messages[:starts[-1]]


def _api_error_text(exc):
    status = getattr(exc, 'status_code', None)
    text = (getattr(exc, 'message', None) or str(exc) or type(exc).__name__).rstrip('.')
    if status:
        text = f'{status} {text}'
    return text if len(text) <= 200 else text[:197] + '...'


async def run_turn(claude, mcp, tools, messages):
    """
    Send messages to Claude, executing tool calls until it returns a final answer.

    claude is an anthropic.AsyncAnthropic, so the turn can be cancelled while it streams. Raises
    anthropic.APIError, TurnFailed or ServerGone; the caller then removes the turn from messages.
    """
    # Only the tools offered to the model may run. start_request is left out, so the model
    # cannot reset the per-message budget; the client resets it itself in chat().
    offered = {t['name'] for t in tools}
    rounds = 0
    while True:
        # Stream the reply so text prints as it is generated instead of all at once.
        async with claude.messages.stream(
            model=MODEL,
            max_tokens=1024,
            system=[
                {'type': 'text', 'text': SYSTEM_PROMPT, 'cache_control': {'type': 'ephemeral'}}
            ],
            tools=tools,
            messages=messages,
        ) as stream:
            printed = False
            async for text in stream.text_stream:
                if not printed:
                    print('claude> ', end='', flush=True)
                    printed = True
                print(text, end='', flush=True)
            response = await stream.get_final_message()
        if printed:
            print()

        has_tool_use = any(block.type == 'tool_use' for block in response.content)
        if not response.content:
            raise TurnFailed('Claude sent an empty reply.')
        if response.stop_reason == 'max_tokens' and has_tool_use:
            raise TurnFailed('The reply was cut off in the middle of a tool call.')
        if response.stop_reason != 'tool_use':
            messages.append({'role': 'assistant', 'content': response.content})
            return

        if rounds >= MAX_TOOL_ROUNDS:
            # Leave the history ending on an assistant message, with no unanswered tool_use.
            note = f'Stopped: reached the limit of {MAX_TOOL_ROUNDS} tool rounds for one message.'
            messages.append({'role': 'assistant', 'content': note})
            print(f'[{note} Send a new message to continue.]')
            return
        rounds += 1
        messages.append({'role': 'assistant', 'content': response.content})

        results = []
        for block in response.content:
            if block.type != 'tool_use':
                continue
            print(f'[tool] {block.name}({block.input})')
            if block.name not in offered:
                output, is_error = f'Unknown tool: {block.name}', True
            else:
                try:
                    result = await _call_mcp(mcp, block.name, block.input)
                    output = ''.join(getattr(c, 'text', '') for c in result.content)
                    is_error = bool(result.is_error)
                except ServerGone:
                    raise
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


def _is_stop(item):
    return item is INTERRUPT_ITEM or (isinstance(item, str) and item.strip().lower() == 'stop')


async def wait_for_turn(turn, inbox, mcp):
    """
    Wait for the turn task while still reading input.

    "stop" or Ctrl-C calls the stop tool at once and cancels the turn. Returns (stopped, eof).
    Exceptions from the turn propagate.
    """
    eof = False
    getter = None
    try:
        while True:
            # Keep reading after EOF too: a Ctrl-C (INTERRUPT_ITEM) can still arrive on the inbox.
            if getter is None:
                getter = asyncio.ensure_future(inbox.get())
            waits = {turn} if getter is None else {turn, getter}
            done, _ = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
            if getter is not None and getter in done:
                item, getter = getter.result(), None
                if item is EOF_ITEM:
                    eof = True
                elif _is_stop(item):
                    # Cancel the turn and wait for it first, so it cannot send another tool call
                    # (a queued second move) after the stop. Then stop the move already running
                    # on the server, which cancelling alone does not halt.
                    if not turn.done():
                        turn.cancel()
                        try:
                            await turn
                        except asyncio.CancelledError:
                            pass
                        await stop_robot(mcp)
                        if item is INTERRUPT_ITEM:
                            print()
                        print('Stopped.')
                        return True, eof
                else:
                    print('[busy: type stop to halt the robot]')
            if turn.done():
                turn.result()  # raises the turn's exception, if any
                return False, eof
    except asyncio.CancelledError:
        # The chat itself is being cancelled (Ctrl-C without a signal handler): cancel the turn
        # and wait for it, so no further tool call is sent, then halt the robot before the MCP
        # connection closes.
        if not turn.done():
            turn.cancel()
            try:
                await turn
            except asyncio.CancelledError:
                pass
            await stop_robot(mcp, quiet=True)
        raise
    finally:
        if getter is not None and not getter.done():
            getter.cancel()


async def chat_loop(claude, mcp, inbox):
    """Run the chat against a connected MCP client, reading lines and signals from inbox."""
    try:
        try:
            mcp_tools = await mcp.list_tools()
        except Exception as exc:
            if _connection_closed(exc):
                raise ServerGone() from exc
            raise
        tools = to_anthropic_tools(mcp_tools)
        print(
            f"Connected. Tools: {', '.join(t['name'] for t in tools)}. Type stop or press Ctrl-C "
            'to halt a move. Ctrl-D to quit.'
        )
        messages = []
        while True:
            print('you> ', end='', flush=True)
            item = await inbox.get()
            if item is EOF_ITEM or item is INTERRUPT_ITEM:
                print()
                return
            if item is BAD_LINE_ITEM:
                print('Could not read that line (it is not valid text). Try again.')
                continue
            line = item
            if not line.strip():
                continue
            if _is_stop(line):
                # Halt at once, without charging a message or asking Claude.
                if await stop_robot(mcp):
                    print('Stopped.')
                continue
            if len(line) > MAX_LINE_CHARS:
                print(f'That message is too long ({len(line)} characters, max {MAX_LINE_CHARS}).')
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
            trim_history(messages)  # the new line starts a turn, so it is always kept
            start = len(messages) - 1
            eof = False
            try:
                await start_request(mcp)
                turn = asyncio.create_task(run_turn(claude, mcp, tools, messages))
                stopped, eof = await wait_for_turn(turn, inbox, mcp)
            except anthropic.APIError as exc:
                del messages[start:]
                print(f'[API error: {_api_error_text(exc)}. Please try again.]')
            except TurnFailed as exc:
                del messages[start:]
                print(f'[{exc} Please try again.]')
            else:
                if stopped:
                    # Drop the unfinished turn (it may end on a tool_use with no result) and
                    # keep a valid user/assistant pair that says what happened.
                    del messages[start:]
                    messages.append({'role': 'user', 'content': line})
                    messages.append({
                        'role': 'assistant',
                        'content': 'Stopped by the user before finishing. The robot may have '
                        'moved part of the way.',
                    })
            if eof:
                return
    except ServerGone:
        print('robot server stopped')
    finally:
        # Halt the robot before the connection closes (a no-op when nothing is moving).
        await stop_robot(mcp, quiet=True)


def _start_input_reader(loop, inbox):
    """
    Read stdin lines on a daemon thread and put them on inbox.

    A daemon thread never keeps the process alive, so Ctrl-C at the prompt exits at once.
    """
    def put(item):
        try:
            loop.call_soon_threadsafe(inbox.put_nowait, item)
            return True
        except RuntimeError:  # the event loop is closed
            return False

    def read():
        encoding = sys.stdin.encoding or 'utf-8'
        while True:
            try:
                raw = sys.stdin.buffer.readline()
            except (OSError, ValueError):
                raw = b''
            if not raw:
                put(EOF_ITEM)
                return
            try:
                item = raw.decode(encoding).rstrip('\r\n')
            except UnicodeDecodeError:
                item = BAD_LINE_ITEM
            if not put(item):
                return

    threading.Thread(target=read, name='stdin-reader', daemon=True).start()


async def chat():
    # The package .env names the key API_KEY; anthropic.Anthropic() only reads ANTHROPIC_API_KEY,
    # so pass it explicitly.
    api_key = os.environ.get('ANTHROPIC_API_KEY') or os.environ.get('API_KEY')
    if not api_key:
        sys.exit(
            'ANTHROPIC_API_KEY is not set. Add it to .env next to claude_client.py or export it.'
        )

    # The async client lets a stop cancel a turn while the reply is still streaming.
    claude = anthropic.AsyncAnthropic(api_key=api_key)
    # MCP's default stdio env is minimal; pass the full environment so the server can find ROS.
    transport = StdioTransport(
        command=sys.executable, args=[str(SERVER_SCRIPT)], env=dict(os.environ)
    )

    loop = asyncio.get_running_loop()
    inbox = asyncio.Queue()
    _start_input_reader(loop, inbox)
    # Ctrl-C goes on the inbox: during a move it stops the robot, at the prompt it quits.
    try:
        loop.add_signal_handler(signal.SIGINT, inbox.put_nowait, INTERRUPT_ITEM)
        handled = True
    except (NotImplementedError, RuntimeError, ValueError):  # not Unix, or not the main thread
        handled = False
    try:
        async with Client(transport) as mcp:
            await chat_loop(claude, mcp, inbox)
    finally:
        if handled:
            loop.remove_signal_handler(signal.SIGINT)


def main():
    # SystemExit (a missing API key) passes through, so the exit status stays nonzero.
    try:
        asyncio.run(chat())
    except KeyboardInterrupt:
        pass
    # Exit at once: the stdin reader thread may be blocked in readline, and the MCP subprocess
    # cleanup is already done, so skip interpreter shutdown.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == '__main__':
    main()
