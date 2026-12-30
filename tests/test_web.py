"""Isolated browser checks. No Jellyfin accounts, network or media files needed."""
from pathlib import Path
import time
import unittest

import rooms

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


PLAYER = Path(__file__).resolve().parents[1] / 'player.js'
HTML = """
<div class="skinHeader osdHeader">
  <button aria-controls="app-sync-play-menu">SyncPlay</button>
</div>
<div class="videoPlayerContainer"><video></video></div>
<script>
const v = document.querySelector('video');
let pos = 5, paused = true, seeking = false, state = 4, hold = false;
function ready() {
  seeking = false; state = 4;
  v.dispatchEvent(new Event('seeked'));
  v.dispatchEvent(new Event('canplay'));
}
Object.defineProperties(v, {
  currentTime: {get:()=>pos, set:n=>{
    pos=n;seeking=true;state=1;
    v.dispatchEvent(new Event('seeking'));
    if (!hold) ready();
  }},
  paused: {get:()=>paused}, seeking:{get:()=>seeking}, readyState:{get:()=>state}, duration:{get:()=>600}
});
v.play = async () => {paused=false;v.dispatchEvent(new Event('play'));};
v.pause = () => {paused=true;v.dispatchEvent(new Event('pause'));};
window.ApiClient = {
  serverAddress:()=>location.origin, getCurrentUserId:()=>'viewer',
  accessToken:()=>'test-only', deviceId:()=>'browser',
  getSessions:async()=>[{UserId:'viewer',DeviceId:'browser',NowPlayingItem:{
    Id:'a'.repeat(32),RunTimeTicks:6000000000}}]
};
</script>
"""


@unittest.skipUnless(sync_playwright, 'Install Playwright and Chrome for browser tests')
class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(channel='chrome', headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        rooms.ROOMS.clear()
        self.addCleanup(rooms.ROOMS.clear)
        self.errors = []
        self.page = self.browser.new_page(viewport={'width': 360, 'height': 640})
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(3000)
        self.page.on('pageerror', lambda e: self.errors.append(str(e)))
        self.page.route('**/*', self.respond)
        self.page.goto('https://test.invalid/web/#/video')
        self.page.add_script_tag(path=str(PLAYER))
        self.toggle = self.page.locator('#jellyfin-lan-sync #toggle')
        self.toggle.wait_for()

    def respond(self, route):
        request = route.request
        if request.resource_type == 'document':
            return route.fulfill(content_type='text/html', body=HTML)
        if request.method != 'POST':
            return route.abort()
        entry = request.url.endswith(rooms.ENTRY)
        if ('authorization' in request.headers) != entry:
            self.errors.append('Incorrect authorization boundary')
        # Never block Playwright's route callback waiting for the next action.
        status, body = rooms.update(request.post_data_json, time.monotonic())
        route.fulfill(status=status, json=body)

    def create(self):
        self.toggle.click()
        self.page.locator('#create').click()
        self.page.locator('#code').wait_for()
        self.assertRegex(self.page.locator('#code').inner_text(), '^[1-9][0-9]{5}$')

    def test_modes_and_header(self):
        self.create()
        self.page.locator('#close').click()
        self.page.locator('button[aria-controls]').click()
        self.assertIn('Leave LAN Sync', self.page.locator('#note').inner_text())
        self.page.locator('#leave').click()
        self.page.evaluate("""()=>{let el=document.createElement('span');
            el.id='sync-play-active-subheader';document.body.append(el)}""")
        self.toggle.wait_for(state='hidden')
        self.page.evaluate("()=>document.querySelector('#sync-play-active-subheader').remove()")
        self.toggle.wait_for()
        self.page.evaluate("()=>document.querySelector('video').remove()")
        self.toggle.wait_for(state='detached')
        self.assertFalse(rooms.ROOMS)
        self.assertFalse(self.errors)

    def test_rate_cleanup(self):
        self.create()
        self.page.locator('#close').click()
        room = next(iter(rooms.ROOMS.values()))
        room['playing'] = True
        room['at'] = time.monotonic()
        room['seq'] += 1
        self.page.wait_for_function('()=>!v.paused')
        self.page.wait_for_function('()=>v.playbackRate>1')
        self.toggle.click()
        self.page.locator('#leave').click()
        self.assertEqual(self.page.evaluate('()=>v.playbackRate'), 1)
        self.assertFalse(self.errors)

    def second_viewer(self):
        self.create()
        self.page.locator('#close').click()
        code = next(iter(rooms.ROOMS))
        _, peer = rooms.update(dict(op='join', room=code, item='a'*32, duration=600,
                                    sync=True), time.monotonic())
        return rooms.ROOMS[code], dict(room=code, peer=peer['peer'])

    def wait_until(self, predicate):
        for _ in range(100):
            if predicate():
                return
            self.page.wait_for_timeout(25)
        self.fail('Timed out waiting for a room transition')

    def test_seek_announced_while_buffering_and_playing_intent_kept(self):
        room, peer = self.second_viewer()
        self.page.evaluate('()=>{hold=true;paused=false;v.currentTime=30}')
        self.wait_until(lambda: room['pos'] == 30 and len(room['waiting']) == 2)
        self.assertTrue(self.page.evaluate('()=>v.seeking && v.paused'))
        first = room['seq']
        self.page.evaluate('()=>{v.currentTime=250}')
        self.wait_until(lambda: room['pos'] == 250 and room['seq'] > first)
        rooms.update(dict(peer, op='ready', seq=first), time.monotonic())
        self.page.evaluate('ready()')
        self.wait_until(lambda: room['waiting'] == {peer['peer']})
        self.assertTrue(self.page.evaluate('v.paused'))
        rooms.update(dict(peer, op='ready', seq=room['seq']), time.monotonic())
        self.page.wait_for_function('()=>!v.paused')
        self.assertFalse(self.errors)

    def test_new_target_interrupts_remote_seek_without_echo(self):
        room, peer = self.second_viewer()
        self.page.evaluate('hold=true')
        for pos in (40, 310):
            response = rooms.update(dict(peer, op='seek', pos=pos, playing=False), time.monotonic())[1]
            self.page.wait_for_function('target=>v.currentTime===target && v.seeking', arg=pos)
        self.page.evaluate('ready()')
        self.page.wait_for_timeout(180)
        self.assertEqual(room['seq'], response['seq'])
        self.assertTrue(self.page.evaluate('v.paused'))
        self.assertFalse(self.errors)

    def test_stalled_player_recovers_while_group_clock_is_frozen(self):
        room, peer = self.second_viewer()
        self.page.evaluate('v.play()')
        self.wait_until(lambda: room['waiting'] == {peer['peer']})
        rooms.update(dict(peer, op='ready', seq=room['seq']), time.monotonic())
        self.page.wait_for_function('()=>!v.paused')
        self.page.evaluate('()=>{state=2;hold=true;v.dispatchEvent(new Event("waiting"))}')
        self.wait_until(lambda: len(room['waiting']) == 2)
        self.assertFalse(room['playing'])
        rooms.update(dict(peer, op='ready', seq=room['seq']), time.monotonic())
        self.page.wait_for_function('()=>v.paused')
        self.page.evaluate('ready()')
        self.page.wait_for_function('()=>!v.paused')
        self.assertTrue(room['playing'])
        self.assertFalse(self.errors)
