"""
Email sign-in: sends the login link and holds the cookie settings.

Storage is in db.py.
"""

import logging
import os

import httpx

log = logging.getLogger('turtlebot3_web')
SESSION_COOKIE = 'tb3_session'
SESSION_MAX_AGE_S = 30 * 24 * 3600


def send_email(to, subject, html, dev_text):
    """
    Send one email with Resend.

    Without RESEND_API_KEY, `dev_text` is logged only when PRINT_LOGIN_LINKS=1 (local development).
    Otherwise sending fails loudly, so nothing is silently dropped.
    """
    api_key = os.environ.get('RESEND_API_KEY')
    if not api_key:
        if os.environ.get('PRINT_LOGIN_LINKS') == '1':
            log.warning('%s (%s): %s', subject, to, dev_text)
            return
        raise RuntimeError('RESEND_API_KEY is not set, so emails cannot be sent')
    response = httpx.post(
        'https://api.resend.com/emails',
        headers={'Authorization': f'Bearer {api_key}'},
        json={
            'from': os.environ.get('EMAIL_FROM', 'onboarding@resend.dev'),
            'to': [to],
            'subject': subject,
            'html': html,
        },
        timeout=10,
    )
    response.raise_for_status()


def send_login_email(email, link):
    send_email(
        email,
        'Your sign-in link for the TurtleBot3 Playground',
        (
            f'<p><a href="{link}">Sign in to the TurtleBot3 Playground</a></p>'
            '<p>This link works once and expires in 15 minutes. If you did not ask for it, ignore '
            'this email.</p>'
        ),
        dev_text=f'sign-in link: {link}',
    )


def send_login_code(email, code):
    send_email(
        email,
        'Your sign-in code for the TurtleBot3 Playground',
        (
            f'<p>Your sign-in code is <strong>{code}</strong>.</p>'
            '<p>It works once and expires in 15 minutes. If you did not ask for it, ignore this '
            'email.</p>'
        ),
        dev_text=f'sign-in code: {code}',
    )
