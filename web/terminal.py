"""
Terminal chat for the TurtleBot3 Playground.

Your messages go to the playground server, which makes the Claude calls with the server's own API
key. This file contains no key and does not need one. It stores only a session token, in your home
folder, readable by you only.

This file is standalone: it needs Python 3.8+ and httpx (pip install httpx). You can share this one
file.

Usage:

    python terminal.py                 # uses DEFAULT_SITE, or the TB3_SITE environment variable
    python terminal.py --site https://your-playground.onrender.com --world empty

In the chat:

    /world house|empty|random   switch worlds; random makes a new map (this resets the robot and your chat)
    /stop                stop the robot
    /me                  show how many messages you have left
    /quit                leave (Ctrl-D also works)
"""

import argparse
import json
import os
from pathlib import Path
import sys
import time
import webbrowser

import httpx

DEFAULT_SITE = os.environ.get('TB3_SITE', 'http://localhost:8000')
SIGN_IN_TIMEOUT_S = 5 * 60
POLL_INTERVAL_S = 2
TOKEN_FILE = Path.home() / '.config' / 'turtlebot3-playground' / 'token'
WORLDS = ('house', 'empty', 'random')  # random = a new random map each time it is chosen


def load_token():
    try:
        return TOKEN_FILE.read_text().strip() or None
    except OSError:
        return None


def save_token(token):
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as handle:
        handle.write(token)


def forget_token():
    TOKEN_FILE.unlink(missing_ok=True)


def error_text(response):
    try:
        return response.json().get('error', f'The server returned {response.status_code}.')
    except ValueError:
        return f'The server returned {response.status_code}.'


def sign_in(client):
    """
    Sign in with Google in the browser, then keep the session token.

    The server gives us a Google sign-in link and a poll id. We open the link in the browser and
    poll until the browser finishes the sign-in. Returns the token, or None.
    """
    response = client.post('/api/cli/begin')
    if response.status_code != 200:
        print(error_text(response))
        return None
    begun = response.json()
    print('Opening your browser to sign in with Google.')
    print(f'If it does not open, copy this link into a browser:\n{begun["url"]}')
    webbrowser.open(begun['url'])
    print('Waiting for the sign-in to finish (Ctrl-C to cancel)...')
    deadline = time.monotonic() + SIGN_IN_TIMEOUT_S
    while time.monotonic() < deadline:
        time.sleep(POLL_INTERVAL_S)
        response = client.get('/api/cli/poll', params={'id': begun['poll']})
        if response.status_code != 200:
            print(error_text(response))
            return None
        body = response.json()
        if 'token' in body:
            save_token(body['token'])
            print('Signed in.')
            return body['token']
    print('Sign-in timed out. Run the terminal again to start over.')
    return None


def show_usage(client, headers):
    response = client.get('/api/me', headers=headers)
    if response.status_code == 200 and response.json().get('signed_in'):
        info = response.json()
        if info['paid']:
            print('[unlimited messages]')
        else:
            print(
                f"[{info['limit'] - info['used']} of {info['limit']} messages left "
                'in this 12-hour window]'
            )


def chat_turn(client, headers, text):
    """
    Send one message and print the reply as it streams in.

    Returns False if the sign-in has expired.
    """
    with client.stream('POST', '/api/chat', json={'message': text}, headers=headers) as response:
        if response.status_code != 200:
            response.read()
            if response.status_code == 401:
                return False
            if response.status_code == 402:
                resets = response.json().get('resets_at', 'a later time')
                print(
                    f'Your free messages are used up. They refill at {resets}. '
                    'Subscribe on the website for unlimited chat.'
                )
            else:
                print(error_text(response))
            return True
        printed = False
        for line in response.iter_lines():
            if not line.startswith('data: '):
                continue
            event = json.loads(line[6:])
            if event['type'] == 'text':
                if not printed:
                    print('claude> ', end='', flush=True)
                    printed = True
                print(event['text'], end='', flush=True)
            elif event['type'] == 'error':
                print(event['message'])
        if printed:
            print()
    return True


def main():
    parser = argparse.ArgumentParser(
        description='Chat with the TurtleBot3 playground from your terminal.'
    )
    parser.add_argument(
        '--site',
        default=DEFAULT_SITE,
        help='playground address, e.g. https://example.onrender.com',
    )
    parser.add_argument('--world', choices=WORLDS, default='house')
    args = parser.parse_args()

    with httpx.Client(
        base_url=args.site.rstrip('/'), timeout=httpx.Timeout(30.0, read=180.0)
    ) as client:
        token = load_token()
        headers = {'Authorization': f'Bearer {token}'} if token else {}
        if not token or client.get('/api/me', headers=headers).json().get('signed_in') is False:
            token = sign_in(client)
            if not token:
                sys.exit('Not signed in.')
            headers = {'Authorization': f'Bearer {token}'}

        response = client.post('/api/world', json={'world': args.world}, headers=headers)
        if response.status_code == 401:
            forget_token()
            sys.exit('Your sign-in expired. Run this again to sign in.')
        print('Connected. Type a message, or /quit to leave. Commands: /world, /stop, /me.')
        show_usage(client, headers)

        while True:
            try:
                line = input('you> ').strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line:
                continue
            if line == '/quit':
                break
            if line == '/me':
                show_usage(client, headers)
                continue
            if line == '/stop':
                client.post('/api/stop', headers=headers)
                continue
            if line.startswith('/world'):
                parts = line.split()
                if len(parts) != 2 or parts[1] not in WORLDS:
                    print(f"Usage: /world {'|'.join(WORLDS)}")
                    continue
                response = client.post('/api/world', json={'world': parts[1]}, headers=headers)
                print(
                    f'Switched to {parts[1]}.'
                    if response.status_code == 200
                    else error_text(response)
                )
                continue
            if not chat_turn(client, headers, line):
                forget_token()
                print('Your sign-in expired. Run this again to sign in.')
                break


if __name__ == '__main__':
    main()
