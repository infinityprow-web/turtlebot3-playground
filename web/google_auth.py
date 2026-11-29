"""
Google sign-in (OpenID Connect, authorization code flow).

The site sends the visitor to Google. Google sends them back with a one-time code. The server
trades that code for an access token, asks Google who the account is, and accepts only a verified
email address. The server keeps the client secret; the browser never sees it.

Needs GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET (from a Google Cloud OAuth "Web application"
client). The redirect URI must be exactly PUBLIC_BASE_URL + /api/auth/google/callback.
"""

import os
from urllib.parse import urlencode

import httpx

AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
USERINFO_URL = 'https://openidconnect.googleapis.com/v1/userinfo'


class GoogleNotConfigured(RuntimeError):
    pass


class GoogleSignInError(RuntimeError):
    pass


def _setting(name):
    value = os.environ.get(name, '').strip()
    if not value:
        raise GoogleNotConfigured(f'{name} is not set')
    return value


def authorize_url(redirect_uri, state):
    """The Google page that asks the visitor to choose an account and allow access."""
    query = urlencode(
        {
            'client_id': _setting('GOOGLE_CLIENT_ID'),
            'redirect_uri': redirect_uri,
            'response_type': 'code',
            'scope': 'openid email',
            'state': state,
            'prompt': 'select_account',
        }
    )
    return f'{AUTH_URL}?{query}'


def verified_email(code, redirect_uri):
    """Trade the code for the signed-in Google account's email. Raises GoogleSignInError."""
    token = httpx.post(
        TOKEN_URL,
        data={
            'code': code,
            'client_id': _setting('GOOGLE_CLIENT_ID'),
            'client_secret': _setting('GOOGLE_CLIENT_SECRET'),
            'redirect_uri': redirect_uri,
            'grant_type': 'authorization_code',
        },
        timeout=10,
    )
    if token.status_code != 200:
        raise GoogleSignInError(f'Google refused the sign-in code ({token.status_code}).')
    access_token = token.json().get('access_token')
    if not access_token:
        raise GoogleSignInError('Google did not return an access token.')
    info = httpx.get(
        USERINFO_URL, headers={'Authorization': f'Bearer {access_token}'}, timeout=10
    )
    if info.status_code != 200:
        raise GoogleSignInError(f'Google did not return the account ({info.status_code}).')
    data = info.json()
    email = str(data.get('email', '')).strip().lower()
    if not email or data.get('email_verified') is not True:
        raise GoogleSignInError('Google did not verify this email address.')
    return email
