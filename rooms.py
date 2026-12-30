"""Volatile Jellyfin Web rooms. Only nginx may handle browser authentication."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
import re
import secrets
import threading
import time

MAX_VIEWERS = 8
PEER_TIMEOUT = 60 * 60
ROOM_LIFETIME = 24 * 60 * 60
MAX_ROOMS = 32
ROOMS = {}
CHANGED = threading.Condition()
ENTRY = '/lan-sync/enter'
MEMBER = '/lan-sync/room'


def seconds(value):
    if type(value) not in (float, int) or not 0 <= value <= 604800 or not math.isfinite(value):
        raise ValueError
    return value


def cleanup(now):
    for code, room in list(ROOMS.items()):
        for key, last in list(room['peers'].items()):
            if now - last >= PEER_TIMEOUT:
                del room['peers'][key]
        if not room['peers'] or now - room['created'] >= ROOM_LIFETIME:
            del ROOMS[code]


def update(data, now):
    """Call under CHANGED. Positions are seconds on the server's monotonic clock."""
    cleanup(now)
    op = data['op']
    code = data.get('room', '')
    key = data.get('peer', '')
    if not isinstance(code, str) or not isinstance(key, str):
        raise ValueError
    if op in ('create', 'join'):
        item = data['item']
        length = seconds(data['duration'])
        if not isinstance(item, str) or not re.fullmatch('[0-9a-f]{32}', item) or length <= 0:
            raise ValueError
    if op == 'create':
        position = min(length, seconds(data['pos']))
        if len(ROOMS) >= MAX_ROOMS:
            return 503, {'error': 'All rooms are busy. Try again later.'}
        while True:
            code = str(100000 + secrets.randbelow(900000))
            if code not in ROOMS:
                break
        ROOMS[code] = dict(peers={}, item=item, duration=length, created=now,
                           at=now, pos=position, playing=False, seq=1)
    room = ROOMS.get(code)
    if room is None:
        return 404, {'error': 'Room not found. Check the code or create a new room.'}
    peers = room['peers']
    if op in ('join', 'create'):
        if len(peers) >= MAX_VIEWERS:
            return 409, {'error': 'This room already has eight viewers.'}
        if item != room['item'] or abs(length - room['duration']) > 2:
            return 409, {'error': 'Open the same title and version as the other viewers.'}
        key = secrets.token_urlsafe(24)
    elif key not in peers:
        return 410, {'error': 'You disconnected. Join again with the room code.'}
    if op == 'leave':
        del peers[key]
        if not peers:
            del ROOMS[code]
        return 200, {}
    if op == 'set':
        if type(data['playing']) is not bool:
            raise ValueError
        room.update(pos=min(seconds(data['pos']), room['duration']), playing=data['playing'],
                    seq=room['seq'] + 1, at=now)
    elif op not in ('create', 'join', 'poll'):
        raise ValueError
    peers[key] = now
    pos = room['pos'] + (now - room['at'] if room['playing'] else 0)
    return 200, dict(room=code, peer=key, count=len(peers), capacity=MAX_VIEWERS,
                     pos=min(room['duration'], pos), playing=room['playing'] and pos < room['duration'],
                     seq=room['seq'])


def serve(path, data):
    # Only the entry location can mint a membership. nginx checks /Users/Me there.
    if not isinstance(data, dict):
        raise ValueError
    op = data['op']
    if not ((path == ENTRY and op in ('create', 'join')) or
            (path == MEMBER and op in ('poll', 'set', 'leave'))):
        return 403, {'error': 'Invalid room operation.'}
    with CHANGED:
        status, state = update(data, time.monotonic())
        if status == 200 and op != 'poll':
            CHANGED.notify_all()
        elif (status == 200 and state['seq'] == data.get('seq')
              and state['count'] == data.get('count')):
            # Wake on a command rather than adding a whole poll interval to each pause.
            CHANGED.wait(timeout=1.25)
            return update(data, time.monotonic())
        return status, state


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, status, body):
        body = json.dumps(body, separators=(',', ':')).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.headers.get('Origin') != self.server.origin:
            return self.send_json(403, {'error': 'Open Jellyfin on its local site.'})
        try:
            length = int(self.headers.get('Content-Length', 0))
            if not 0 < length <= 1024 or self.headers.get_content_type() != 'application/json':
                raise ValueError
            status, body = serve(self.path, json.loads(self.rfile.read(length)))
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            status, body = 400, {'error': 'Invalid room request. Reload Jellyfin.'}
        self.send_json(status, body)


class Server(ThreadingHTTPServer):
    next_cleanup = 0
    request_queue_size = 64

    def service_actions(self):
        now = time.monotonic()
        if now > self.next_cleanup:
            with CHANGED:
                cleanup(now)
            self.next_cleanup = now + 20


if __name__ == '__main__':
    origin = os.environ['JELLYFIN_ORIGIN']
    if not re.fullmatch(r'https://[a-zA-Z0-9.-]+(?::[0-9]+)?', origin):
        raise SystemExit('Set JELLYFIN_ORIGIN to the HTTPS origin without a trailing slash.')
    with Server(('127.0.0.1', 17328), Handler) as httpd:
        httpd.origin = origin
        httpd.serve_forever()
