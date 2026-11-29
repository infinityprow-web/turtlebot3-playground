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
from urllib.parse import parse_qs, urlparse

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
            'DROP TABLE IF EXISTS subscriptions, usage, sessions, users CASCADE'
        )
    s.init()
    return s


def new_user(store, email='p@example.com'):
    return store.user_id_for_email(email)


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


def test_same_google_email_is_always_the_same_account(store):
    first = store.user_id_for_email('Same@example.com')
    assert store.user_id_for_email('same@example.com') == first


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


def _fake_google(code, redirect_uri):
    """Stands in for Google: only the code 'good-code' is a valid sign-in."""
    from web import google_auth

    if code != 'good-code':
        raise google_auth.GoogleSignInError('bad code')
    return 'person@example.com'


def _google_client(store, monkeypatch):
    from starlette.testclient import TestClient
    from web import app as web_app
    from web import google_auth

    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'test-client-id')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET', 'test-client-secret')
    monkeypatch.setattr(google_auth, 'verified_email', _fake_google)
    web_app.STORE.database_url = store.database_url
    return TestClient(web_app.app), web_app


def _state_from(url):
    return parse_qs(urlparse(url).query)['state'][0]


def test_terminal_google_sign_in_returns_a_bearer_token(store, monkeypatch):
    client, _ = _google_client(store, monkeypatch)
    begun = client.post('/api/cli/begin').json()
    assert begun['url'].startswith('https://accounts.google.com/')
    state = _state_from(begun['url'])
    assert client.get('/api/cli/poll', params={'id': begun['poll']}).json() == {'status': 'pending'}

    done = client.get(f'/api/auth/google/callback?state={state}&code=good-code')
    assert done.status_code == 200
    token = client.get('/api/cli/poll', params={'id': begun['poll']}).json()['token']
    me = client.get('/api/me', headers={'Authorization': f'Bearer {token}'}).json()
    assert me['signed_in'] and me['email'] == 'person@example.com'
    # the token is handed out once, and a state works once
    assert client.get('/api/cli/poll', params={'id': begun['poll']}).status_code == 404
    again = client.get(
        f'/api/auth/google/callback?state={state}&code=good-code', follow_redirects=False
    )
    assert again.headers['location'].endswith('auth=failed')


def test_website_google_sign_in_sets_a_session_cookie(store, monkeypatch):
    client, _ = _google_client(store, monkeypatch)
    start = client.get('/api/auth/google/start', follow_redirects=False)
    state = _state_from(start.headers['location'])
    done = client.get(
        f'/api/auth/google/callback?state={state}&code=good-code', follow_redirects=False
    )
    assert done.status_code == 303 and done.headers['location'].endswith('auth=ok')
    cookie = done.cookies['tb3_session']
    me = client.get('/api/me', headers={'cookie': f'tb3_session={cookie}'}).json()
    assert me['signed_in'] and me['email'] == 'person@example.com'


def test_google_callback_rejects_a_wrong_state_or_code(store, monkeypatch):
    client, _ = _google_client(store, monkeypatch)
    forged = client.get(
        '/api/auth/google/callback?state=made-up&code=good-code', follow_redirects=False
    )
    assert forged.headers['location'].endswith('auth=failed')

    start = client.get('/api/auth/google/start', follow_redirects=False)
    state = _state_from(start.headers['location'])
    refused = client.get(
        f'/api/auth/google/callback?state={state}&code=bad-code', follow_redirects=False
    )
    assert refused.headers['location'].endswith('auth=failed')


def test_google_sign_in_says_so_when_not_configured(store, monkeypatch):
    from starlette.testclient import TestClient
    from web import app as web_app

    monkeypatch.delenv('GOOGLE_CLIENT_ID', raising=False)
    web_app.STORE.database_url = store.database_url
    client = TestClient(web_app.app)
    assert client.post('/api/cli/begin').status_code == 503
