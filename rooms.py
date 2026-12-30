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
# Keep an offline viewer's seat without making everyone wait for it.
ACTIVE_WINDOW = 8
BUFFER_TIMEOUT = 30
ROOMS = {}
CHANGED = threading.Condition()
ENTRY = '/lan-sync/enter'
MEMBER = '/lan-sync/room'


def seconds(value):
    if type(value) not in (float, int) or not 0 <= value <= 604800 or not math.isfinite(value):
        raise ValueError
    return value


def position(room, now):
    elapsed = now - room['at'] if room['playing'] else 0
    return min(room['duration'], room['pos'] + elapsed)


def set_position(room, now, pos, play, synchronize):
    # Freeze the clock at the new target. The sequence also identifies this
    # round of readiness reports, so a previous seek cannot start playback.
    waiting = set()
    if play and synchronize:
        waiting = {peer for peer, seen in room['peers'].items()
                   if peer in room['sync'] and now - seen < ACTIVE_WINDOW}
    room.update(pos=min(pos, room['duration']), at=now, seq=room['seq'] + 1,
                playing=play and not waiting, waiting=waiting, timedOut=False)


def check_ready(room, now):
    if not room['waiting']:
        return
    room['waiting'].intersection_update(
        key for key, seen in room['peers'].items() if now - seen < ACTIVE_WINDOW)
    if not room['waiting']:
        set_position(room, now, room['pos'], True, False)
    elif now - room['at'] >= BUFFER_TIMEOUT:
        # A connected player couldn't recover. Stay paused for a deliberate retry.
        set_position(room, now, room['pos'], False, False)
        room['timedOut'] = True


def cleanup(now):
    for code, room in list(ROOMS.items()):
        for key, last in list(room['peers'].items()):
            if now - last >= PEER_TIMEOUT:
                del room['peers'][key]
                room['sync'].discard(key)
        if not room['peers'] or now - room['created'] >= ROOM_LIFETIME:
            del ROOMS[code]
        else:
            check_ready(room, now)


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
        initial = min(length, seconds(data['pos']))
        if len(ROOMS) >= MAX_ROOMS:
            return 503, {'error': 'All rooms are busy. Try again later.'}
        while True:
            code = str(100000 + secrets.randbelow(900000))
            if code not in ROOMS:
                break
        ROOMS[code] = dict(peers={}, item=item, duration=length, created=now,
                           at=now, pos=initial, playing=False, seq=1,
                           sync=set(), waiting=set(), timedOut=False)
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
        if data.get('sync') is True:
            room['sync'].add(key)
            peers[key] = now
            if room['waiting']:
                room['waiting'].add(key)
            elif room['playing']:
                set_position(room, now, position(room, now), True, True)
    elif key not in peers:
        return 410, {'error': 'You disconnected. Join again with the room code.'}
    if op == 'leave':
        del peers[key]
        room['sync'].discard(key)
        if not peers:
            del ROOMS[code]
        else:
            check_ready(room, now)
        return 200, {}
    if op in ('set', 'seek'):
        if type(data['playing']) is not bool:
            raise ValueError
        target = seconds(data['pos'])
        peers[key] = now
        set_position(room, now, target, data['playing'], key in room['sync'])
    elif op in ('ready', 'buffer'):
        if key not in room['sync'] or type(data['seq']) is not int:
            raise ValueError
        if data['seq'] == room['seq']:
            if op == 'ready' and key in room['waiting']:
                room['waiting'].remove(key)
                if not room['waiting']:
                    set_position(room, now, room['pos'], True, False)
            elif op == 'buffer' and room['playing']:
                peers[key] = now
                set_position(room, now, position(room, now), True, True)
    elif op not in ('create', 'join', 'poll'):
        raise ValueError
    peers[key] = now
    pos = position(room, now)
    return 200, dict(room=code, peer=key, count=len(peers), capacity=MAX_VIEWERS,
                     pos=pos, playing=room['playing'] and pos < room['duration'],
                     seq=room['seq'], waiting=len(room['waiting']),
                     needsReady=key in room['waiting'], timedOut=room['timedOut'])


def serve(path, data):
    # Only the entry location can mint a membership. nginx checks /Users/Me there.
    if not isinstance(data, dict):
        raise ValueError
    op = data['op']
    if not ((path == ENTRY and op in ('create', 'join')) or
            (path == MEMBER and op in ('poll', 'set', 'seek', 'ready', 'buffer', 'leave'))):
        return 403, {'error': 'Invalid room operation.'}
    with CHANGED:
        status, state = update(data, time.monotonic())
        if status == 200 and op != 'poll':
            CHANGED.notify_all()
        elif (status == 200 and state['seq'] == data.get('seq')
              and state['count'] == data.get('count')
              and state['waiting'] == data.get('waiting', 0)):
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
