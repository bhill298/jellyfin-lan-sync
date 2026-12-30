import concurrent.futures
import http.client
import json
import time
import unittest

import rooms


class Rooms(unittest.TestCase):
    def setUp(self):
        rooms.ROOMS.clear()
        self.addCleanup(rooms.ROOMS.clear)
        self.item = '1' * 32
        code, self.host = rooms.update(dict(op='create', pos=90, duration=7200, item=self.item), 0)
        self.assertEqual(code, 200)
        self.room = self.host['room']

    def join(self, **kw):
        return rooms.update(dict({'op':'join', 'room':self.room, 'duration':7200,
                                  'item':self.item}, **kw), 1)

    def poll(self, peer, now):
        return rooms.update(dict(op='poll', room=self.room, peer=peer['peer']), now)

    def test_item_and_version(self):
        self.assertRegex(self.room, '^[1-9][0-9]{5}$')
        self.assertFalse(self.host['playing'])
        self.assertEqual(self.join(item='2'*32)[0], 409)
        self.assertEqual(self.join(duration=7197)[0], 409)
        self.assertEqual(self.join(duration=7200.1)[0], 200)
        self.assertEqual(self.poll(self.host, 2)[1]['count'], 2)

    def test_capacity_and_controls(self):
        peers = [self.host] + [self.join()[1] for _ in range(7)]
        self.assertEqual(self.join()[0], 409)
        self.assertEqual(len({p['peer'] for p in peers}), 8)
        rooms.update(dict(op='set', room=self.room, peer=peers[-1]['peer'],
                          pos=100, playing=True), 3)
        for peer in peers:
            code, data = self.poll(peer, 7)
            self.assertEqual((code, data['seq'], data['pos'], data['count']), (200, 2, 104, 8))
        self.assertEqual(self.poll(self.host, 3000)[1]['capacity'], 8)
        for peer in peers:
            rooms.update(dict(op='leave', room=self.room, peer=peer['peer']), 3001)
        self.assertFalse(rooms.ROOMS)

    def test_timeout(self):
        guest = self.join()[1]
        self.assertEqual(self.poll(self.host, 3599)[1]['count'], 2)
        self.assertEqual(self.poll(guest, 3601)[0], 410)
        self.assertEqual(self.poll(self.host, 3601)[1]['count'], 1)
        self.assertEqual(self.poll(self.host, 7201)[0], 404)

    def test_expiration(self):
        for now in range(1800, 86400, 1800):
            self.assertEqual(self.poll(self.host, now)[0], 200)
        self.assertEqual(self.poll(self.host, 86399)[0], 200)
        self.assertEqual(self.poll(self.host, 86400)[0], 404)

    def test_invalid_updates(self):
        bad = dict(op='set', room=self.room, peer=self.host['peer'], pos=0, playing=True)
        for pos in (True, -1, 700000, '0', float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                rooms.update(dict(bad, pos=pos), 1)
        with self.assertRaises(ValueError):
            rooms.update(dict(bad, playing=1), 1)
        self.assertEqual(rooms.update(dict(bad, peer='invalid'), 1)[0], 410)
        self.assertEqual(self.poll(self.host, 2)[1]['pos'], 90)

    def test_http_boundaries(self):
        server = rooms.Server(('127.0.0.1', 0), rooms.Handler)
        server.origin = 'https://jellyfin.example.com'
        server.timeout = 2
        with server, concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            def request(path, data, origin=server.origin):
                job = pool.submit(server.handle_request)
                c = http.client.HTTPConnection(*server.server_address, timeout=3)
                try:
                    c.request('POST', path, json.dumps(data),
                              {'Content-Type':'application/json', 'Origin':origin})
                    result = c.getresponse()
                    self.assertEqual(result.getheader('Cache-Control'), 'no-store')
                    result.read()
                    job.result(3)
                    return result.status
                finally:
                    c.close()
            body = dict(op='create', item=self.item, duration=120, pos=0)
            self.assertEqual(request(rooms.MEMBER, body), 403)
            self.assertEqual(request(rooms.ENTRY, body, 'https://other.example.com'), 403)
            self.assertEqual(request(rooms.ENTRY, dict(body, pos='x'*1024)), 400)
            self.assertEqual(request(rooms.ENTRY, body), 200)

    def test_long_poll(self):
        status, host = rooms.serve(rooms.ENTRY, dict(op='create', item=self.item,
                                                     duration=7200, pos=0))
        self.assertEqual(status, 200)
        member = dict(room=host['room'], peer=host['peer'])
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            poll = pool.submit(rooms.serve, rooms.MEMBER, dict(member, op='poll', seq=1, count=1))
            time.sleep(.03)
            rooms.serve(rooms.MEMBER, dict(member, op='set', pos=40, playing=False))
            self.assertEqual(poll.result(.9)[1]['pos'], 40)

    def synced_room(self):
        def enter(op, code=''):
            return rooms.update(dict(op=op, sync=True, item=self.item, duration=7200,
                                     pos=5, room=code), 0)[1]
        first = enter('create')
        self.room = first['room']
        return first, enter('join', self.room)

    def send(self, peer, op, now, **options):
        status, data = rooms.update(dict(room=self.room, peer=peer['peer'], op=op, **options), now)
        self.assertEqual(status, 200)
        return data

    def test_seeking_freezes_the_clock_until_everyone_is_ready(self):
        first, second = self.synced_room()
        target = self.send(first, 'seek', 1, pos=190, playing=True)
        self.assertEqual(target['waiting'], 2)
        ready = self.send(second, 'ready', 2, seq=target['seq'])
        self.assertFalse(ready['needsReady'])
        self.assertFalse(ready['playing'])
        self.assertEqual(self.poll(first, 4)[1]['pos'], 190)
        self.assertEqual(self.send(second, 'ready', 5, seq=target['seq'])['waiting'], 1)
        released = self.send(first, 'ready', 6, seq=target['seq'])
        self.assertTrue(released['playing'])
        self.assertEqual(self.poll(second, 9)[1]['pos'], 193)

    def test_late_ready_cannot_release_new_seek_or_undo_pause(self):
        first, second = self.synced_room()
        a = self.send(first, 'seek', 1, pos=10, playing=True)
        b = self.send(second, 'seek', 2, pos=450, playing=True)
        self.send(first, 'ready', 3, seq=b['seq'])
        stale = self.send(second, 'ready', 4, seq=a['seq'])
        self.assertEqual((stale['waiting'], stale['pos']), (1, 450))
        self.send(first, 'set', 5, pos=450, playing=False)
        self.assertFalse(self.send(second, 'ready', 6, seq=b['seq'])['playing'])
        self.send(second, 'seek', 7, pos=90, playing=False)
        self.assertEqual(self.poll(first, 10)[1]['pos'], 90)

    def test_rebuffer_and_peer_exit(self):
        first, second = self.synced_room()
        start = self.send(first, 'set', 1, pos=7, playing=True)
        self.send(second, 'ready', 1.2, seq=start['seq'])
        go = self.send(first, 'ready', 2, seq=start['seq'])
        self.assertTrue(go['playing'])
        hold = self.send(second, 'buffer', 5, seq=go['seq'])
        self.assertEqual((hold['waiting'], hold['pos']), (2, 10))
        self.send(first, 'ready', 6, seq=hold['seq'])
        self.send(second, 'leave', 7)
        self.assertEqual(self.poll(first, 10)[1]['pos'], 13)

    def test_offline_viewer_does_not_block_playback_but_can_return(self):
        first, second = self.synced_room()
        state = self.send(first, 'seek', 1, pos=40, playing=True)
        self.send(first, 'ready', 2, seq=state['seq'])
        self.assertTrue(self.poll(first, 9)[1]['playing'])
        self.assertEqual(self.poll(second, 11)[1]['pos'], 42)

    def test_buffer_timeout_pauses_and_allows_retry(self):
        first, second = self.synced_room()
        self.send(first, 'seek', 1, pos=77, playing=True)
        for t in range(2, 32):
            self.poll(first, t)
            self.poll(second, t)
        timeout = self.poll(first, 32)[1]
        self.assertEqual((timeout['waiting'], timeout['timedOut'], timeout['playing']), (0, True, False))
        retry = self.send(second, 'set', 33, pos=77, playing=True)
        self.assertEqual((retry['waiting'], retry['timedOut']), (2, False))

    def test_legacy_clients_do_not_owe_ready_reports(self):
        peer = self.join(sync=True)[1]
        state = self.send(peer, 'seek', 3, pos=82, playing=True)
        self.assertEqual(state['waiting'], 1)
        self.assertTrue(self.send(peer, 'ready', 4, seq=state['seq'])['playing'])
