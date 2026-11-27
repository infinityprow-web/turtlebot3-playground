"""Web server for the TurtleBot3 playground: serves the page, runs the Claude tool loop, and keeps one
simulated robot per visitor session.

Run from the project root:
    ANTHROPIC_API_KEY=... uvicorn web.app:app --port 8000
"""
import asyncio
import json
import logging
import os
import queue
import threading
import time
from collections import deque
from datetime import date
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .prompt import SYSTEM_PROMPT
from .sim import SimRobot
from .tools import TOOL_SPECS, call_tool
from .worlds import WORLDS

load_dotenv(Path(__file__).resolve().parent / ".env")

log = logging.getLogger("turtlebot3_web")
MODEL = "claude-haiku-5-5"
STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_MESSAGE_CHARS = 2000
MAX_HISTORY = 60
SESSION_IDLE_S = 30 * 60
RATE_PER_HOUR = int(os.environ.get("CHAT_RATE_PER_HOUR", "20"))
DAILY_TOTAL = int(os.environ.get("CHAT_DAILY_TOTAL", "300"))


class Session:
    def __init__(self, world_id):
        self.robot = SimRobot(WORLDS[world_id])
        self.messages = []
        self.busy = False
        self.last_seen = time.time()
        self.lock = threading.Lock()  # guards busy


SESSIONS = {}
SESSIONS_LOCK = threading.Lock()


def get_session(session_id, world_id="house"):
    """Return the session for `session_id`, creating it if needed. None if the id is malformed."""
    if not isinstance(session_id, str) or not 8 <= len(session_id) <= 64:
        return None
    now = time.time()
    with SESSIONS_LOCK:
        for key in [k for k, s in SESSIONS.items() if now - s.last_seen > SESSION_IDLE_S and not s.busy]:
            del SESSIONS[key]
        session = SESSIONS.get(session_id)
        if session is None:
            session = SESSIONS[session_id] = Session(world_id)
        session.last_seen = now
        return session


class RateLimiter:
    def __init__(self):
        self.lock = threading.Lock()
        self.by_ip = {}
        self.day = None
        self.day_count = 0

    def check(self, ip):
        """Count one chat message. Returns a reason string if it is refused, else None."""
        now = time.time()
        with self.lock:
            if date.today() != self.day:
                self.day, self.day_count = date.today(), 0
            if self.day_count >= DAILY_TOTAL:
                return "The demo has reached its daily limit. Please try again tomorrow."
            hits = self.by_ip.setdefault(ip, deque())
            while hits and now - hits[0] > 3600:
                hits.popleft()
            if len(hits) >= RATE_PER_HOUR:
                return "You have sent too many messages this hour. Please wait a while and try again."
            hits.append(now)
            self.day_count += 1
            return None


RATE = RateLimiter()


def _trim(messages):
    """Keep the history short, cutting only at a plain user message so tool pairs stay together."""
    if len(messages) <= MAX_HISTORY:
        return
    cut = len(messages) - MAX_HISTORY
    while cut < len(messages) and not (
        messages[cut]["role"] == "user" and isinstance(messages[cut]["content"], str)
    ):
        cut += 1
    del messages[:cut]


def _run_chat(session, text, events):
    """Worker thread: run the Claude tool loop and push text events onto `events`."""
    start = len(session.messages)
    try:
        _trim(session.messages)
        session.messages.append({"role": "user", "content": text})
        client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
        while True:
            with client.messages.stream(
                model=MODEL,
                max_tokens=1024,
                system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
                tools=TOOL_SPECS,
                messages=session.messages,
            ) as stream:
                for chunk in stream.text_stream:
                    events.put({"type": "text", "text": chunk})
                response = stream.get_final_message()
            session.messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason != "tool_use":
                break
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                output, is_error = call_tool(session.robot, block.name, block.input)
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": output,
                    "is_error": is_error,
                })
            session.messages.append({"role": "user", "content": results})
    except Exception:
        log.exception("chat failed")
        del session.messages[start:]  # drop the unfinished turn so the next message starts clean
        events.put({"type": "error", "message": "Something went wrong. Please try again."})
    finally:
        with session.lock:
            session.busy = False
        events.put(None)


async def index(request):
    return FileResponse(STATIC_DIR / "index.html")


async def state(request):
    session = get_session(request.query_params.get("session"))
    if session is None:
        return JSONResponse({"error": "bad session"}, status_code=400)
    return JSONResponse(session.robot.snapshot())


async def chat(request):
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "bad request"}, status_code=400)
    text = str(body.get("message", "")).strip()[:MAX_MESSAGE_CHARS]
    session = get_session(body.get("session"))
    if not text or session is None:
        return JSONResponse({"error": "bad request"}, status_code=400)

    ip = request.client.host if request.client else "unknown"
    refusal = RATE.check(ip)
    if refusal:
        return JSONResponse({"error": refusal}, status_code=429)

    with session.lock:
        if session.busy:
            return JSONResponse({"error": "Still answering your last message."}, status_code=409)
        session.busy = True

    events = queue.Queue()
    threading.Thread(target=_run_chat, args=(session, text, events), daemon=True).start()

    async def stream():
        while True:
            event = await asyncio.to_thread(events.get)
            if event is None:
                break
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


async def set_world(request):
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "bad request"}, status_code=400)
    world_id = body.get("world")
    session = get_session(body.get("session"))
    if session is None or world_id not in WORLDS:
        return JSONResponse({"error": "bad request"}, status_code=400)
    with session.lock:
        if session.busy:
            return JSONResponse({"error": "Wait for the robot to finish first."}, status_code=409)
        session.robot.stop()
        session.robot = SimRobot(WORLDS[world_id])
        session.messages = []
    return JSONResponse(session.robot.snapshot())


async def stop(request):
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "bad request"}, status_code=400)
    session = get_session(body.get("session"))
    if session is None:
        return JSONResponse({"error": "bad request"}, status_code=400)
    session.robot.stop()
    return JSONResponse({"ok": True})


app = Starlette(
    routes=[
        Route("/", index),
        Route("/api/state", state),
        Route("/api/chat", chat, methods=["POST"]),
        Route("/api/world", set_world, methods=["POST"]),
        Route("/api/stop", stop, methods=["POST"]),
        Mount("/static", StaticFiles(directory=STATIC_DIR), name="static"),
    ],
)
