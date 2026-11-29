"""
Web server for the TurtleBot3 playground.

It serves the page, signs visitors in by email, runs the Claude tool loop, enforces the
free-message window and the Stripe subscription paywall, and keeps one simulated robot per
signed-in account.

Run from the project root:

    DATABASE_URL=postgresql://... ANTHROPIC_API_KEY=... uvicorn web.app:app --port 8000
"""

import asyncio
from collections import deque
from contextlib import asynccontextmanager
from datetime import date
import json
import logging
import os
from pathlib import Path
import queue
import re
import secrets
import threading
import time

import anthropic
from dotenv import load_dotenv
from starlette.applications import Starlette
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
import stripe

from . import billing, google_auth
from .auth import SESSION_COOKIE, SESSION_MAX_AGE_S
from .db import FREE_MESSAGES_PER_WINDOW, Store, utc_now
from .prompt import SYSTEM_PROMPT
from .sim import SimRobot
from .tools import call_tool, TOOL_SPECS
from .worlds import random_world, WORLDS

load_dotenv(Path(__file__).resolve().parent / '.env')

log = logging.getLogger('turtlebot3_web')
MODEL = 'claude-haiku-5-5'
STATIC_DIR = Path(__file__).resolve().parent / 'static'
MAX_MESSAGE_CHARS = 2000
MAX_HISTORY = 60
# Set WEB_SHOW_THINKING=1 to ask Claude for extended thinking and stream it to the page.
SHOW_THINKING = os.environ.get('WEB_SHOW_THINKING') == '1'
THINKING_BUDGET = 2048
TOOL_TOPIC_TYPE = 'claude_turtlebot3/msg/ToolCall'  # page-only topic, not a real ROS message
CHAT_PUBLISHER = '/claude_chat'
SESSION_IDLE_S = 30 * 60
RATE_PER_HOUR = int(os.environ.get('CHAT_RATE_PER_HOUR', '20'))
DAILY_TOTAL = int(os.environ.get('CHAT_DAILY_TOTAL', '300'))
OAUTH_TTL_S = 10 * 60  # how long a Google sign-in may take to finish

STORE = Store(os.environ.get('DATABASE_URL', ''))


def base_url():
    return os.environ.get('PUBLIC_BASE_URL', 'http://localhost:8000').rstrip('/')


class Robot:
    """One signed-in account's simulated robot and chat history."""

    def __init__(self):
        self.robot = SimRobot(WORLDS['house'])
        self.messages = []
        self.busy = False
        self.cancel = threading.Event()  # set by "Stop chat" to end the reply in progress
        self.last_seen = time.time()
        self.lock = threading.Lock()  # guards busy


ROBOTS = {}
ROBOTS_LOCK = threading.Lock()


def robot_for(user_id):
    """
    Return the robot for this account, created on first use.

    Old idle robots are dropped.
    """
    now = time.time()
    with ROBOTS_LOCK:
        for key in [
            k for k, r in ROBOTS.items() if now - r.last_seen > SESSION_IDLE_S and not r.busy
        ]:
            del ROBOTS[key]
        entry = ROBOTS.get(user_id)
        if entry is None:
            entry = ROBOTS[user_id] = Robot()
        entry.last_seen = now
        return entry


class Limiter:
    """Sliding-window counter per key, used for IP and daily caps."""

    def __init__(self):
        self.lock = threading.Lock()
        self.hits = {}
        self.day = None
        self.day_count = 0

    def allow(self, key, limit, window_s):
        now = time.time()
        with self.lock:
            bucket = self.hits.setdefault(key, deque())
            while bucket and now - bucket[0] > window_s:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True

    def allow_chat(self, ip):
        """
        Per-IP hourly limit plus a daily total across all visitors.

        Returns a refusal message or None.
        """
        if date.today() != self.day:
            with self.lock:
                self.day, self.day_count = date.today(), 0
        if self.day_count >= DAILY_TOTAL:
            return 'The demo has reached its daily limit. Please try again tomorrow.'
        if not self.allow(f'chat:{ip}', RATE_PER_HOUR, 3600):
            return 'You are sending messages too fast. Please wait a while and try again.'
        with self.lock:
            self.day_count += 1
        return None


LIMITS = Limiter()


def _trim(messages):
    """Keep the history short, cutting only at a plain user message so tool pairs stay together."""
    if len(messages) <= MAX_HISTORY:
        return
    cut = len(messages) - MAX_HISTORY
    while cut < len(messages) and not (
        messages[cut]['role'] == 'user' and isinstance(messages[cut]['content'], str)
    ):
        cut += 1
    del messages[:cut]


class ChatCancelled(Exception):
    """Raised inside _run_chat when the visitor presses "Stop chat"."""


def _run_chat(robot, text, events):
    """Worker thread: run the Claude tool loop and queue text, thinking and tool steps."""
    start = len(robot.messages)
    try:
        _trim(robot.messages)
        robot.messages.append({'role': 'user', 'content': text})
        # Fresh 10 m / 10 s totals for this user message only, like start_request in
        # claude_client.py. Done once here, outside the tool loop and never through a tool.
        robot.robot.start_request()
        client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
        while True:
            if robot.cancel.is_set():
                raise ChatCancelled()
            kwargs = {
                'model': MODEL,
                'max_tokens': 1024,
                'system': [
                    {'type': 'text', 'text': SYSTEM_PROMPT, 'cache_control': {'type': 'ephemeral'}}
                ],
                'tools': TOOL_SPECS,
                'messages': robot.messages,
            }
            if SHOW_THINKING:
                kwargs['max_tokens'] = 4096
                kwargs['thinking'] = {'type': 'enabled', 'budget_tokens': THINKING_BUDGET}
            with client.messages.stream(**kwargs) as stream:
                for event in stream:
                    if robot.cancel.is_set():
                        break
                    if event.type != 'content_block_delta':
                        continue
                    if event.delta.type == 'text_delta':
                        events.put({'type': 'text', 'text': event.delta.text})
                    elif event.delta.type == 'thinking_delta':
                        events.put({'type': 'thinking', 'text': event.delta.thinking})
                if robot.cancel.is_set():
                    raise ChatCancelled()
                response = stream.get_final_message()
            robot.messages.append({'role': 'assistant', 'content': response.content})
            if response.stop_reason != 'tool_use':
                break
            results = []
            for block in response.content:
                if block.type != 'tool_use':
                    continue
                if robot.cancel.is_set():
                    raise ChatCancelled()
                call = f'{block.name} {json.dumps(block.input)}'
                events.put({'type': 'tool_call', 'name': block.name, 'input': block.input})
                robot.robot.log_topic(
                    '/claude/tool', TOOL_TOPIC_TYPE, CHAT_PUBLISHER, f'call {call}'
                )
                output, is_error = call_tool(robot.robot, block.name, block.input)
                events.put(
                    {
                        'type': 'tool_result',
                        'name': block.name,
                        'output': output,
                        'is_error': is_error,
                    }
                )
                robot.robot.log_topic(
                    '/claude/tool',
                    TOOL_TOPIC_TYPE,
                    CHAT_PUBLISHER,
                    f'result {block.name}: {output}',
                )
                results.append(
                    {
                        'type': 'tool_result',
                        'tool_use_id': block.id,
                        'content': output,
                        'is_error': is_error,
                    }
                )
            robot.messages.append({'role': 'user', 'content': results})
    except ChatCancelled:
        del robot.messages[start:]  # drop the unfinished turn so the next message starts clean
        robot.robot.stop()
        events.put({'type': 'cancelled'})
    except Exception:
        log.exception('chat failed')
        del robot.messages[start:]  # drop the unfinished turn so the next message starts clean
        events.put({'type': 'error', 'message': 'Something went wrong. Please try again.'})
    finally:
        with robot.lock:
            robot.busy = False
        events.put(None)


def current_user(request):
    """
    (user_id, email) for the signed-in visitor, or None.

    The website sends a cookie; the terminal app sends the same kind of session as a bearer token.
    """
    auth = request.headers.get('authorization', '')
    token = auth[7:] if auth.lower().startswith('bearer ') else request.cookies.get(SESSION_COOKIE)
    return STORE.user_for_session(token, utc_now())


def _json_error(message, status):
    return JSONResponse({'error': message}, status_code=status)


async def me(request):
    user = current_user(request)
    if user is None:
        return JSONResponse({'signed_in': False, 'limit': FREE_MESSAGES_PER_WINDOW})
    user_id, email = user
    used, resets_at = STORE.usage_for(user_id, utc_now())
    subscribed = STORE.is_subscribed(user_id)
    return JSONResponse(
        {
            'signed_in': True,
            'email': email,
            'paid': subscribed,
            'used': used,
            'limit': FREE_MESSAGES_PER_WINDOW,
            'resets_at': resets_at.isoformat() if resets_at else None,
            'billing_enabled': bool(os.environ.get('STRIPE_SECRET_KEY')),
        }
    )


async def index(request):
    return FileResponse(STATIC_DIR / 'index.html')


async def state(request):
    """
    Return the map.

    Anyone can view it; signed-in visitors see their own robot.
    """
    user = current_user(request)
    if user is None:
        return JSONResponse(SimRobot(WORLDS['house']).snapshot())
    return JSONResponse(robot_for(user[0]).robot.snapshot())


# --- sign in with Google -----------------------------------------------------
# A Google sign-in starts with a one-time `state` value that the callback must return. The website
# gets a session cookie. The terminal app gets a poll id, opens the Google page in Chrome, and
# polls until the callback has stored its session token.

OAUTH_STATES = {}  # state -> {'expires', 'poll'}; 'poll' is set for terminal sign-ins
CLI_LOGINS = {}  # poll id -> {'expires', 'token', 'failed'}
LOGINS_LOCK = threading.Lock()


def _redirect_uri():
    return f'{base_url()}/api/auth/google/callback'


def _prune(now):
    """Drop expired entries. Call with LOGINS_LOCK held."""
    for table in (OAUTH_STATES, CLI_LOGINS):
        for key in [k for k, v in table.items() if v['expires'] < now]:
            del table[key]


def _new_state(poll=None):
    state = secrets.token_urlsafe(32)
    with LOGINS_LOCK:
        _prune(time.time())
        OAUTH_STATES[state] = {'expires': time.time() + OAUTH_TTL_S, 'poll': poll}
    return state


def _mark_cli_failed(poll):
    with LOGINS_LOCK:
        if poll in CLI_LOGINS:
            CLI_LOGINS[poll]['failed'] = True


async def auth_google_start(request):
    """Send the visitor to Google to sign in."""
    try:
        url = google_auth.authorize_url(_redirect_uri(), _new_state())
    except google_auth.GoogleNotConfigured:
        log.error('Google sign-in is not configured (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET)')
        return RedirectResponse('/?auth=unavailable', status_code=303)
    return RedirectResponse(url, status_code=303)


async def auth_google_callback(request):
    """Google sends the visitor back here with a code. Check the state, then sign them in."""
    state = request.query_params.get('state', '')
    code = request.query_params.get('code', '')
    with LOGINS_LOCK:
        entry = OAUTH_STATES.pop(state, None)
    if entry is None or entry['expires'] < time.time() or not code:
        return RedirectResponse('/?auth=failed', status_code=303)
    try:
        email = google_auth.verified_email(code, _redirect_uri())
    except Exception:
        log.exception('google sign-in failed')
        if entry['poll']:
            _mark_cli_failed(entry['poll'])
        return RedirectResponse('/?auth=failed', status_code=303)
    raw = STORE.create_session(STORE.user_id_for_email(email), utc_now())
    if entry['poll']:
        with LOGINS_LOCK:
            if entry['poll'] in CLI_LOGINS:
                CLI_LOGINS[entry['poll']]['token'] = raw
        return HTMLResponse('<p>Signed in. You can close this tab and go back to the terminal.</p>')
    response = RedirectResponse('/?auth=ok', status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        raw,
        max_age=SESSION_MAX_AGE_S,
        httponly=True,
        secure=True,
        samesite='lax',
        path='/',
    )
    return response


async def cli_begin(request):
    """Start a Google sign-in for the terminal app. It opens `url` and polls with `poll`."""
    poll = secrets.token_urlsafe(24)
    try:
        url = google_auth.authorize_url(_redirect_uri(), _new_state(poll=poll))
    except google_auth.GoogleNotConfigured:
        return _json_error('Google sign-in is not set up on the server yet.', 503)
    with LOGINS_LOCK:
        CLI_LOGINS[poll] = {'expires': time.time() + OAUTH_TTL_S, 'token': None, 'failed': False}
    return JSONResponse({'url': url, 'poll': poll})


async def cli_poll(request):
    """Return the session token once the browser sign-in has finished."""
    poll = request.query_params.get('id', '')
    with LOGINS_LOCK:
        entry = CLI_LOGINS.get(poll)
        if entry is None or entry['expires'] < time.time():
            CLI_LOGINS.pop(poll, None)
            return _json_error('This sign-in has expired. Start again.', 404)
        if entry['failed']:
            del CLI_LOGINS[poll]
            return _json_error('Google sign-in did not finish. Please try again.', 400)
        if entry['token'] is None:
            return JSONResponse({'status': 'pending'})
        token = entry['token']
        del CLI_LOGINS[poll]
    return JSONResponse({'token': token})


async def auth_logout(request):
    STORE.delete_session(request.cookies.get(SESSION_COOKIE))
    response = JSONResponse({'ok': True})
    response.delete_cookie(SESSION_COOKIE, path='/')
    return response


async def chat(request):
    user = current_user(request)
    if user is None:
        return _json_error('Sign in to chat with the robot.', 401)
    user_id = user[0]
    try:
        body = await request.json()
    except ValueError:
        return _json_error('bad request', 400)
    text = str(body.get('message', '')).strip()[:MAX_MESSAGE_CHARS]
    if not text:
        return _json_error('bad request', 400)

    client_ip = request.client.host if request.client else 'unknown'
    refusal = LIMITS.allow_chat(client_ip)
    if refusal:
        return _json_error(refusal, 429)

    if not STORE.is_subscribed(user_id):
        allowed, used, resets_at = STORE.spend_message(user_id, utc_now())
        if not allowed:
            return JSONResponse(
                {
                    'error': 'limit',
                    'message': 'You have used your free messages for now.',
                    'resets_at': resets_at.isoformat(),
                    'limit': FREE_MESSAGES_PER_WINDOW,
                },
                status_code=402,
            )

    robot = robot_for(user_id)
    with robot.lock:
        if robot.busy:
            return _json_error('Still answering your last message.', 409)
        robot.busy = True
        robot.cancel.clear()

    events = queue.Queue()
    threading.Thread(target=_run_chat, args=(robot, text, events), daemon=True).start()

    async def stream():
        while True:
            event = await asyncio.to_thread(events.get)
            if event is None:
                break
            yield f'data: {json.dumps(event)}\n\n'

    return StreamingResponse(
        stream(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache'}
    )


async def chat_cancel(request):
    """Stop the reply in progress and the robot. Only the signed-in visitor's own robot is affected."""
    user = current_user(request)
    if user is None:
        return _json_error('Sign in first.', 401)
    robot = robot_for(user[0])
    with robot.lock:
        busy = robot.busy
        if busy:
            robot.cancel.set()
    robot.robot.stop()
    return JSONResponse({'ok': True, 'cancelled': busy})


async def set_world(request):
    user = current_user(request)
    if user is None:
        return _json_error('Sign in first.', 401)
    try:
        body = await request.json()
    except ValueError:
        return _json_error('bad request', 400)
    world_id = body.get('world')
    if world_id == 'random':
        # a new seed each time, so every press of "New map" gives a different map
        world = random_world(secrets.randbelow(10 ** 9))
    elif world_id in WORLDS:
        world = WORLDS[world_id]
    else:
        return _json_error('bad request', 400)
    robot = robot_for(user[0])
    with robot.lock:
        if robot.busy:
            return _json_error('Wait for the robot to finish first.', 409)
        robot.robot.stop()
        robot.robot = SimRobot(world)
        robot.messages = []
    return JSONResponse(robot.robot.snapshot())


async def stop(request):
    user = current_user(request)
    if user is None:
        return _json_error('Sign in first.', 401)
    robot_for(user[0]).robot.stop()
    return JSONResponse({'ok': True})


async def checkout(request):
    user = current_user(request)
    if user is None:
        return _json_error('Sign in first.', 401)
    user_id, email = user
    existing = STORE.subscription_for(user_id)
    if existing and existing[1] in ('active', 'trialing'):
        return _json_error('You already have an active subscription.', 409)
    try:
        url = billing.checkout_url(user_id, email, existing[0] if existing else None, base_url())
    except billing.BillingNotConfigured:
        return _json_error('Subscriptions are not available right now.', 503)
    return JSONResponse({'url': url})


async def portal(request):
    user = current_user(request)
    if user is None:
        return _json_error('Sign in first.', 401)
    existing = STORE.subscription_for(user[0])
    if not existing or not existing[0]:
        return _json_error('You do not have a subscription yet.', 404)
    try:
        url = billing.portal_url(existing[0], base_url())
    except billing.BillingNotConfigured:
        return _json_error('Subscriptions are not available right now.', 503)
    return JSONResponse({'url': url})


async def stripe_webhook(request):
    payload = await request.body()
    signature = request.headers.get('stripe-signature', '')
    try:
        billing.handle_webhook(STORE, payload, signature)
    except stripe.SignatureVerificationError:
        return _json_error('bad signature', 400)
    except billing.BillingNotConfigured:
        return _json_error('billing is not configured', 503)
    except (ValueError, KeyError):
        return _json_error('bad event', 400)
    return JSONResponse({'ok': True})


@asynccontextmanager
async def lifespan(app):
    if not os.environ.get('DATABASE_URL'):
        raise RuntimeError('DATABASE_URL is not set')
    STORE.init()
    yield


app = Starlette(
    routes=[
        Route('/', index),
        Route('/api/me', me),
        Route('/api/state', state),
        Route('/api/auth/google/start', auth_google_start),
        Route('/api/auth/google/callback', auth_google_callback),
        Route('/api/auth/logout', auth_logout, methods=['POST']),
        Route('/api/cli/begin', cli_begin, methods=['POST']),
        Route('/api/cli/poll', cli_poll),
        Route('/api/chat', chat, methods=['POST']),
        Route('/api/chat/cancel', chat_cancel, methods=['POST']),
        Route('/api/world', set_world, methods=['POST']),
        Route('/api/stop', stop, methods=['POST']),
        Route('/api/billing/checkout', checkout, methods=['POST']),
        Route('/api/billing/portal', portal, methods=['POST']),
        Route('/api/stripe/webhook', stripe_webhook, methods=['POST']),
        Mount('/static', StaticFiles(directory=STATIC_DIR), name='static'),
    ],
    lifespan=lifespan,
)
