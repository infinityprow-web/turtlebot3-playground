"""
Tests for sign-in, the free-message window, and the Stripe paywall.

They need a Postgres database. Set TEST_DATABASE_URL to a database you can write to (its tables are
dropped and recreated). Without it, these tests are skipped.  Run from the project root:

    TEST_DATABASE_URL=postgresql://... pytest web/tests/test_access.py
"""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import sys
import threading
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

TEST_DB = os.environ.get('TEST_DATABASE_URL')
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason='set TEST_DATABASE_URL to run the database tests'
)

NOW = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def store(monkeypatch):
    monkeypatch.setenv('STRIPE_SECRET_KEY', 'sk_test_dummy')
    monkeypatch.setenv('STRIPE_WEBHOOK_SECRET', 'whsec_test')
    from web import db

    s = db.Store(TEST_DB)
    with s.connect() as conn:
        conn.execute(
            'DROP TABLE IF EXISTS subscriptions, usage, sessions, login_tokens, users CASCADE'
        )
    s.init()
    return s


def new_user(store, email='p@example.com'):
    raw = store.create_login_token(email, NOW)
    return store.consume_login_token(raw, NOW)


def test_free_window_allows_25_then_blocks(store):
    user = new_user(store)
    for i in range(25):
        allowed, used, _ = store.spend_message(user, NOW)
        assert allowed and used == i + 1
    allowed, used, resets_at = store.spend_message(user, NOW)
    assert not allowed and used == 25
    assert resets_at == NOW + timedelta(hours=12)


def test_window_resets_after_12_hours(store):
    user = new_user(store)
    for _ in range(25):
        store.spend_message(user, NOW)
    later = NOW + timedelta(hours=12, seconds=1)
    allowed, used, _ = store.spend_message(user, later)
    assert allowed and used == 1


def test_two_requests_cannot_both_spend_the_last_message(store):
    user = new_user(store)
    for _ in range(24):
        store.spend_message(user, NOW)
    results = []
    lock = threading.Lock()

    def attempt():
        outcome = store.spend_message(user, NOW)[0]
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=attempt) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 1


def test_login_token_works_once_and_expires(store):
    raw = store.create_login_token('once@example.com', NOW)
    assert store.consume_login_token(raw, NOW) is not None
    assert store.consume_login_token(raw, NOW) is None

    expired = store.create_login_token('late@example.com', NOW)
    assert store.consume_login_token(expired, NOW + timedelta(minutes=16)) is None


def test_session_cookie_is_stored_hashed(store):
    user = new_user(store)
    raw = store.create_session(user, NOW)
    assert store.user_for_session(raw, NOW)[1] == 'p@example.com'
    with store.connect() as conn:
        stored = [r[0] for r in conn.execute('SELECT id_hash FROM sessions')]
    assert raw not in stored and hashlib.sha256(raw.encode()).hexdigest() in stored


def test_active_subscription_is_never_blocked(store):
    user = new_user(store)
    store.save_subscription(user, 'cus_1', 'sub_1', 'active', None)
    assert store.is_subscribed(user)
    store.save_subscription(user, 'cus_1', 'sub_1', 'canceled', None)
    assert not store.is_subscribed(user)


def _signed_header(secret, payload):
    ts = int(time.time())
    sig = hmac.new(secret.encode(), f'{ts}.{payload}'.encode(), hashlib.sha256).hexdigest()
    return f't={ts},v1={sig}'


def _webhook_client(store):
    from starlette.testclient import TestClient
    from web import app as web_app

    web_app.STORE.database_url = store.database_url
    return TestClient(web_app.app)


def test_webhook_rejects_bad_signature(store):
    client = _webhook_client(store)
    response = client.post(
        '/api/stripe/webhook', content=b'{}', headers={'stripe-signature': 't=1,v1=bad'}
    )
    assert response.status_code == 400


def test_webhook_marks_subscription_active(store):
    user = new_user(store)
    event = {
        'type': 'customer.subscription.updated',
        'data': {
            'object': {
                'id': 'sub_9',
                'customer': 'cus_9',
                'status': 'active',
                'metadata': {'user_id': str(user)},
                'current_period_end': int(time.time()) + 30 * 86400,
            }
        },
    }
    payload = json.dumps(event)
    client = _webhook_client(store)
    response = client.post(
        '/api/stripe/webhook',
        content=payload,
        headers={'stripe-signature': _signed_header('whsec_test', payload)},
    )
    assert response.status_code == 200
    assert store.is_subscribed(user)


def test_chat_requires_sign_in(store):
    client = _webhook_client(store)
    response = client.post('/api/chat', json={'message': 'hi'})
    assert response.status_code == 401


def test_chat_returns_402_when_free_window_is_used(store):
    user = new_user(store)
    raw = store.create_session(user, datetime.now(timezone.utc))
    from web import app as web_app

    for _ in range(25):
        store.spend_message(user, datetime.now(timezone.utc))
    client = _webhook_client(store)
    response = client.post(
        '/api/chat', json={'message': 'hi'}, headers={'cookie': f'tb3_session={raw}'}
    )
    assert response.status_code == 402
    assert response.json()['error'] == 'limit'
    assert web_app.FREE_MESSAGES_PER_WINDOW == 25


def test_terminal_code_sign_in_returns_a_bearer_token(store):
    from web import app as web_app

    web_app.STORE.database_url = store.database_url
    store.create_login_token('term@example.com', NOW, secret='term@example.com:246810')
    from starlette.testclient import TestClient

    client = TestClient(web_app.app)
    wrong = client.post('/api/cli/verify', json={'email': 'term@example.com', 'code': '000000'})
    assert wrong.status_code == 400
    right = client.post('/api/cli/verify', json={'email': 'term@example.com', 'code': '246810'})
    assert right.status_code == 200
    token = right.json()['token']
    me = client.get('/api/me', headers={'Authorization': f'Bearer {token}'}).json()
    assert me['signed_in'] and me['email'] == 'term@example.com'
    again = client.post('/api/cli/verify', json={'email': 'term@example.com', 'code': '246810'})
    assert again.status_code == 400  # a code works once
