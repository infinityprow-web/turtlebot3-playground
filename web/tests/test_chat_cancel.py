"""
Tests for "Stop chat" in web/app.py. They use a fake Claude client, so they need no database and no API key.

Run from the project root:

    pytest web/tests/test_chat_cancel.py
"""

from pathlib import Path
import queue
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from web import app as web_app  # noqa: E402


def text_event(text):
    return SimpleNamespace(
        type='content_block_delta', delta=SimpleNamespace(type='text_delta', text=text)
    )


def final_message(stop_reason='end_turn'):
    return SimpleNamespace(
        stop_reason=stop_reason, content=[SimpleNamespace(type='text', text='done')]
    )


class FakeStream:
    """Stands in for client.messages.stream(...): yields events, then gives the final message."""

    def __init__(self, events, final, after_first=None):
        self._events = events
        self._final = final
        self._after_first = after_first

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for i, event in enumerate(self._events):
            yield event
            if i == 0 and self._after_first:
                self._after_first()

    def get_final_message(self):
        return self._final


class FakeClient:
    def __init__(self, streams):
        self.messages = self
        self._streams = list(streams)

    def stream(self, **kwargs):
        return self._streams.pop(0)


def drain(events):
    out = []
    while True:
        item = events.get_nowait()
        if item is None:
            return out
        out.append(item)


def new_robot():
    robot = web_app.Robot()
    robot.busy = True
    return robot


def test_a_normal_reply_still_finishes(monkeypatch):
    stream = FakeStream([text_event('hi')], final_message())
    monkeypatch.setattr(web_app.anthropic, 'Anthropic', lambda **kw: FakeClient([stream]))
    robot = new_robot()
    events = queue.Queue()
    web_app._run_chat(robot, 'hello', events)
    assert drain(events) == [{'type': 'text', 'text': 'hi'}]
    assert len(robot.messages) == 2  # the user's message and the reply


def test_stop_before_the_reply_starts_leaves_no_partial_turn(monkeypatch):
    monkeypatch.setattr(web_app.anthropic, 'Anthropic', lambda **kw: FakeClient([]))
    robot = new_robot()
    robot.cancel.set()
    events = queue.Queue()
    web_app._run_chat(robot, 'hello', events)
    assert drain(events) == [{'type': 'cancelled'}]
    assert robot.messages == []


def test_stop_during_the_stream_ends_the_turn_and_drops_it(monkeypatch):
    robot = new_robot()
    stream = FakeStream(
        [text_event('first'), text_event('second')],
        final_message(),
        after_first=robot.cancel.set,
    )
    monkeypatch.setattr(web_app.anthropic, 'Anthropic', lambda **kw: FakeClient([stream]))
    events = queue.Queue()
    web_app._run_chat(robot, 'hello', events)
    assert drain(events) == [{'type': 'text', 'text': 'first'}, {'type': 'cancelled'}]
    assert robot.messages == []
