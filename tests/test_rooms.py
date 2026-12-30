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
