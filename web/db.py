"""
Postgres storage for accounts, sign-in, usage windows, and subscriptions.

Every write that enforces a limit is a single SQL statement, so two requests at the same time
cannot both spend the last message in a window.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import secrets

import psycopg

WINDOW = timedelta(hours=12)
FREE_MESSAGES_PER_WINDOW = 25
LOGIN_TOKEN_TTL = timedelta(minutes=15)
SESSION_TTL = timedelta(days=30)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id BIGSERIAL PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS login_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL,
    used BOOLEAN NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS sessions (
    id_hash TEXT PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
    user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    window_start TIMESTAMPTZ NOT NULL,
    messages_used INT NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS subscriptions (
    user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    stripe_customer_id TEXT,
    stripe_subscription_id TEXT UNIQUE,
    status TEXT NOT NULL,
    current_period_end TIMESTAMPTZ
);
"""

ACTIVE_STATUSES = ('active', 'trialing')


def hash_secret(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Store:
    def __init__(self, database_url):
        self.database_url = database_url

    def connect(self):
        return psycopg.connect(self.database_url, autocommit=True)

    def init(self):
        with self.connect() as conn:
            conn.execute(SCHEMA)

    # --- sign-in -------------------------------------------------------------

    def create_login_token(self, email, now, secret=None):
        """
        Store a single-use login secret for `email` and return it.

        The secret is random unless the caller gives one (the terminal sign-in uses "email:code" so
        the same code cannot match two accounts).
        """
        raw = secret or secrets.token_urlsafe(32)
        with self.connect() as conn:
            user_id = conn.execute(
                'INSERT INTO users (email) VALUES (%s) ON CONFLICT (email) DO UPDATE SET email = '
                'EXCLUDED.email '
                'RETURNING id',
                (email,),
            ).fetchone()[0]
            conn.execute(
                'INSERT INTO login_tokens (token_hash, user_id, expires_at) VALUES (%s, %s, %s)',
                (hash_secret(raw), user_id, now + LOGIN_TOKEN_TTL),
            )
        return raw

    def consume_login_token(self, raw, now):
        """
        Use a login token once.

        Returns the user id, or None if it is unknown, used, or expired.
        """
        with self.connect() as conn:
            row = conn.execute(
                'UPDATE login_tokens SET used = true WHERE token_hash = %s AND used = false AND '
                'expires_at > %s '
                'RETURNING user_id',
                (hash_secret(raw), now),
            ).fetchone()
        return row[0] if row else None

    def create_session(self, user_id, now):
        raw = secrets.token_urlsafe(32)
        with self.connect() as conn:
            conn.execute(
                'INSERT INTO sessions (id_hash, user_id, expires_at) VALUES (%s, %s, %s)',
                (hash_secret(raw), user_id, now + SESSION_TTL),
            )
        return raw

    def user_for_session(self, raw, now):
        """(user_id, email) for a valid session cookie, else None."""
        if not raw:
            return None
        with self.connect() as conn:
            return conn.execute(
                'SELECT u.id, u.email FROM sessions s JOIN users u ON u.id = s.user_id '
                'WHERE s.id_hash = %s AND s.expires_at > %s',
                (hash_secret(raw), now),
            ).fetchone()

    def delete_session(self, raw):
        if raw:
            with self.connect() as conn:
                conn.execute('DELETE FROM sessions WHERE id_hash = %s', (hash_secret(raw),))

    # --- usage limits --------------------------------------------------------

    def is_subscribed(self, user_id):
        with self.connect() as conn:
            return (
                conn.execute(
                    'SELECT 1 FROM subscriptions WHERE user_id = %s AND status = ANY(%s)',
                    (user_id, list(ACTIVE_STATUSES)),
                ).fetchone()
                is not None
            )

    def spend_message(self, user_id, now):
        """
        Count one chat message against the free window.

        Returns (allowed, messages_used, resets_at). The reset, check and increment happen in one
        statement.
        """
        cutoff = now - WINDOW
        with self.connect() as conn:
            row = conn.execute(
                """
                INSERT INTO usage (user_id, window_start, messages_used) VALUES (%(u)s, %(now)s, 1)
                ON CONFLICT (user_id) DO UPDATE SET
                    window_start = CASE WHEN usage.window_start <= %(cutoff)s THEN %(now)s
                                        ELSE usage.window_start END,
                    messages_used = CASE WHEN usage.window_start <= %(cutoff)s THEN 1
                                         ELSE usage.messages_used + 1 END
                WHERE usage.window_start <= %(cutoff)s OR usage.messages_used < %(limit)s
                RETURNING messages_used, window_start
                """,
                {'u': user_id, 'now': now, 'cutoff': cutoff, 'limit': FREE_MESSAGES_PER_WINDOW},
            ).fetchone()
            if row:
                return True, row[0], row[1] + WINDOW
            used, window_start = conn.execute(
                'SELECT messages_used, window_start FROM usage WHERE user_id = %s', (user_id,)
            ).fetchone()
            return False, used, window_start + WINDOW

    def usage_for(self, user_id, now):
        """(messages_used, resets_at) for the free window, as the page shows it."""
        with self.connect() as conn:
            row = conn.execute(
                'SELECT messages_used, window_start FROM usage WHERE user_id = %s', (user_id,)
            ).fetchone()
        if row is None or row[1] <= now - WINDOW:
            return 0, None
        return row[0], row[1] + WINDOW

    # --- subscriptions -------------------------------------------------------

    def subscription_for(self, user_id):
        with self.connect() as conn:
            return conn.execute(
                'SELECT stripe_customer_id, status FROM subscriptions WHERE user_id = %s',
                (user_id,),
            ).fetchone()

    def save_subscription(self, user_id, customer_id, subscription_id, status, period_end):
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO subscriptions (user_id, stripe_customer_id, stripe_subscription_id,
                                           status, current_period_end)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (user_id) DO UPDATE SET
                    stripe_customer_id = EXCLUDED.stripe_customer_id,
                    stripe_subscription_id = EXCLUDED.stripe_subscription_id,
                    status = EXCLUDED.status,
                    current_period_end = EXCLUDED.current_period_end
                """,
                (user_id, customer_id, subscription_id, status, period_end),
            )


def utc_now():
    return datetime.now(timezone.utc)
