"""Email sign-in: sends the login link and holds the cookie settings. Storage is in db.py."""
import logging
import os

import httpx

log = logging.getLogger("turtlebot3_web")
SESSION_COOKIE = "tb3_session"
SESSION_MAX_AGE_S = 30 * 24 * 3600


def send_login_email(email, link):
    """Email the sign-in link with Resend. Without RESEND_API_KEY, the link is printed to the log only when
    PRINT_LOGIN_LINKS=1 is set (for local development). Otherwise sign-in fails loudly."""
    api_key = os.environ.get("RESEND_API_KEY")
    if not api_key:
        if os.environ.get("PRINT_LOGIN_LINKS") == "1":
            log.warning("sign-in link for %s: %s", email, link)
            return
        raise RuntimeError("RESEND_API_KEY is not set, so sign-in emails cannot be sent")
    response = httpx.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "from": os.environ.get("EMAIL_FROM", "onboarding@resend.dev"),
            "to": [email],
            "subject": "Your sign-in link for the TurtleBot3 Playground",
            "html": (
                f'<p><a href="{link}">Sign in to the TurtleBot3 Playground</a></p>'
                "<p>This link works once and expires in 15 minutes. If you did not ask for it, ignore this email.</p>"
            ),
        },
        timeout=10,
    )
    response.raise_for_status()
