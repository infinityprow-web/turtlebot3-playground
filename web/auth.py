"""
Session cookie settings. Sign-in itself is in google_auth.py (Google) and app.py (the routes).

Storage is in db.py.
"""

SESSION_COOKIE = 'tb3_session'
SESSION_MAX_AGE_S = 30 * 24 * 3600
