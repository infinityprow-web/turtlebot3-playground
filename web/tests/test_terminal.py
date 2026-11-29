"""
Tests for the terminal app's Google sign-in. They need a Postgres database.

The test runs the real terminal sign-in against the real server. Google's account check and the
browser are stood in for: the "browser" opens the sign-in link and then sends the visitor back to
the callback, as Google would after the visitor picks an account. Set TEST_DATABASE_URL to a
database you can write to (its tables are dropped and recreated).

    TEST_DATABASE_URL=postgresql://... pytest web/tests/test_terminal.py
"""

from pathlib import Path
import os
import sys
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

TEST_DB = os.environ.get('TEST_DATABASE_URL')
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason='set TEST_DATABASE_URL to run the database tests'
)


@pytest.fixture()
def setup_server(monkeypatch, tmp_path):
    from starlette.testclient import TestClient
    from web import app as web_app, db, google_auth, terminal

    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'test-client-id')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET', 'test-client-secret')
    store = db.Store(TEST_DB)
    with store.connect() as conn:
        conn.execute('DROP TABLE IF EXISTS subscriptions, usage, sessions, users CASCADE')
    store.init()
    web_app.STORE.database_url = TEST_DB
    monkeypatch.setattr(terminal, 'TOKEN_FILE', tmp_path / 'token')  # never touch the real token
    monkeypatch.setattr(terminal, 'POLL_INTERVAL_S', 0)
    client = TestClient(web_app.app)
    return client, web_app, google_auth, terminal, monkeypatch


def test_terminal_sign_in_finishes_with_a_saved_session(setup_server):
    client, web_app, google_auth, terminal, monkeypatch = setup_server
    monkeypatch.setattr(
        google_auth, 'verified_email', lambda code, redirect_uri: 'term@example.com'
    )
    opened = []

    def browser_open(url):
        # the visitor signs in on Google, and Google sends them back to the callback
        opened.append(url)
        state = parse_qs(urlparse(url).query)['state'][0]
        client.get(f'/api/auth/google/callback?state={state}&code=good')
        return True

    monkeypatch.setattr(terminal.webbrowser, 'open', browser_open)
    token = terminal.sign_in(client)

    assert opened and opened[0].startswith('https://accounts.google.com/')
    assert token and terminal.load_token() == token
    me = client.get('/api/me', headers={'Authorization': f'Bearer {token}'}).json()
    assert me['signed_in'] and me['email'] == 'term@example.com'


def test_terminal_sign_in_reports_a_refused_google_sign_in(setup_server, capsys):
    client, _, google_auth, terminal, monkeypatch = setup_server

    def refuse(code, redirect_uri):
        raise google_auth.GoogleSignInError('refused')

    monkeypatch.setattr(google_auth, 'verified_email', refuse)

    def browser_open(url):
        state = parse_qs(urlparse(url).query)['state'][0]
        client.get(f'/api/auth/google/callback?state={state}&code=bad')
        return True

    monkeypatch.setattr(terminal.webbrowser, 'open', browser_open)
    assert terminal.sign_in(client) is None
    assert terminal.load_token() is None
    assert 'did not finish' in capsys.readouterr().out
