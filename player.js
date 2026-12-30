/* Jellyfin Web, served only from the same origin as the player. */
(() => {
  'use strict';
  const installed = Symbol.for('jellyfin-lan-sync');
  if (window[installed]) return;
  window[installed] = true;

  const host = document.createElement('div');
  host.id = 'jellyfin-lan-sync';
  const root = host.attachShadow({mode: 'open'});
  const el = id => root.getElementById(id);
  root.innerHTML = `
    <style>
      :host{display:inline-flex;align-items:center;flex:none;margin-inline:2px;
        color:#fff;font:14px/1.45 system-ui,sans-serif;letter-spacing:normal;text-align:left}
      :host([hidden]), [hidden]{display:none!important}
      *{box-sizing:border-box}
      button,input{border:0;background:#263341;color:inherit;font:inherit;border-radius:10px;padding:11px 15px}
      button{cursor:pointer;font-weight:620;white-space:nowrap}
      button:hover{filter:brightness(1.15)}
      button:focus-visible,input:focus-visible{outline:2px solid #56d3ff;outline-offset:3px}
      button:disabled{cursor:wait;opacity:.58}
      #toggle{height:36px;font-size:14px;display:flex;gap:7px;align-items:center;background:#102337ad;
        border:1px solid #abdaf43d;padding:0 12px;border-radius:22px}
      #toggle:hover{background:#205169}
      #toggle svg{color:#66d9ff}
      #toggle[data-active]{background:#0c465a;border-color:#66d9ff9c}
      #count{font-variant-numeric:tabular-nums}
      dialog{width:min(362px,calc(100vw - 32px));max-height:calc(100dvh - 36px);
        background:#111c28;color:#f0f6fa;border:1px solid #ffffff24;box-shadow:0 22px 76px #0009;
        font:inherit;text-align:left;border-radius:18px;padding:22px;margin:auto;overflow:auto}
      dialog::backdrop{background:#02060bad}
      header,form{display:flex;align-items:center;gap:10px}
      header{justify-content:space-between;margin-bottom:14px}
      h2{font-size:20px;line-height:1.2;margin:0;font-weight:650}
      #close{padding:0;font:24px/1 system-ui;width:32px;height:32px;border-radius:50%}
      p{color:#c1ceda;margin:0 0 17px}#note{margin:14px 0 0;color:#ffe098}
      #create,#leave{width:100%}
      #create{background:#48ccf9;color:#072330}
      #leave{color:#ffd4d4;background:#502d36}
      #pin{flex:1;min-width:0;background:#0b131c;border:1px solid #45566a;
        letter-spacing:.09em;font:18px/1.2 ui-monospace,monospace}
      #pin::placeholder{font:14px system-ui;letter-spacing:normal;color:#96a9ba}
      label{display:block;margin:19px 0 9px;padding-top:16px;border-top:1px solid #ffffff26}
      #code{display:block;color:#7ddfff;font:600 36px/1.4 ui-monospace,monospace;letter-spacing:.15em}
      #members{font-weight:600;margin:10px 0 5px}
      @media (max-width:650px){#label{display:none}#toggle{padding:0 9px;gap:4px}}
    </style>
    <button id="toggle" title="LAN Sync" aria-label="LAN Sync" aria-haspopup="dialog">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
        <rect x="2" y="3" width="15" height="11" rx="2.2"/><path d="M7 17v1a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-.4"/>
        <path fill="currentColor" stroke="none" d="M8 5.5v6L13 8.5z"/>
      </svg>
      <span id="label">LAN Sync</span><span id="count" hidden></span>
    </button>
    <dialog id="panel" aria-labelledby="title">
      <header><h2 id="title">LAN Sync</h2><button id="close" aria-label="Close">×</button></header>
      <div id="choose">
        <p>Open the same video on each screen. Creating a room pauses yours here.</p>
        <button id="create">Create room</button>
        <label for="pin">Join a room</label>
        <form><input id="pin" inputmode="numeric" autocomplete="off" placeholder="6-digit code"
          maxlength="6" pattern="[0-9]{6}" required><button id="join" type="submit">Join</button></form>
      </div>
      <div id="active" hidden>
        <span>Room code</span><output id="code"></output>
        <div id="members" aria-live="polite"></div>
        <p id="hint"></p>
        <button id="leave">Leave room</button>
      </div>
      <p id="note" role="status" hidden></p>
    </dialog>`;

  const panel = el('panel');
  const syncButton = 'button[aria-controls="app-sync-play-menu"]';
  const clock = () => performance.now();
  let video, pair, connecting, binding, loading = false;
  const native = () => !!document.querySelector(
    '#sync-play-active-subheader,' + syncButton + ' .MuiBadge-colorPrimary:not(.MuiBadge-invisible)'
  );
  function note(text = '') {
    el('note').textContent = text;
    el('note').hidden = !text;
  }
  function show() {
    if (!panel.open && host.isConnected) panel.showModal();
  }
  function render() {
    el('choose').hidden = !!pair;
    el('active').hidden = !pair;
    el('create').disabled = el('join').disabled = !!connecting;
    el('count').hidden = !pair;
    el('toggle').toggleAttribute('data-active', !!pair);
    el('code').textContent = pair?.room || '';
    if (!pair) return;
    el('count').textContent = pair.offline ? '…' : pair.waiting ? 'Buffering' : '· ' + pair.count;
    el('members').textContent = pair.count + ' of ' + pair.capacity + ' connected';
    if (pair.waiting) {
      el('hint').textContent = 'Waiting for ' + pair.waiting +
        (pair.waiting === 1 ? ' player' : ' players') + ' to buffer. Playback will resume together.';
      return;
    }
    el('hint').textContent = pair.count > 1
      ? 'Everyone here can play, pause and seek. Volume and subtitles stay separate.'
      : 'On the other screen, open LAN Sync and enter this code.';
  }

  async function post(body, auth, ctl = new AbortController()) {
    const timer = setTimeout(() => ctl.abort(), 5800);
    try {
      const headers = {'Content-Type': 'application/json'};
      if (auth) headers.Authorization = auth;
      const r = await fetch(auth ? '/lan-sync/enter' : '/lan-sync/room', {
        method: 'POST', credentials: 'omit', redirect: 'error', cache: 'no-store',
        referrerPolicy: 'no-referrer', headers, body: JSON.stringify(body),
        signal: ctl.signal, keepalive: body.op === 'leave'
      });
      if (r.status === 401 || r.status === 403) throw roomError('Sign in to Jellyfin and try again.');
      if (!r.ok && r.status >= 500) throw new Error();
      const result = await r.json();
      if (!r.ok) throw roomError(result.error || 'Unable to join this room.');
      return result;
    } finally {
      clearTimeout(timer);
    }
  }
  const roomError = message => Object.assign(new Error(message), {roomError: true});
  const notifyLeave = p => post({room:p.room, peer:p.peer, op:'leave'}).catch(() => {});
  function leave(message = '') {
    const p = pair;
    pair = connecting = null;
    if (p) {
      clearTimeout(p.timer);
      clearInterval(p.watchdog);
      clearTimeout(p.retry);
      endCorrection(p);
      p.pollController?.abort();
      notifyLeave(p);
    }
    render();
    note(message);
    if (message) show();
    else panel.close();
  }

  // Move toward the room clock without making another HLS seek. Touch only
  // the media element, never Jellyfin's saved speed or the other player's rate.
  function endCorrection(p) {
    clearTimeout(p.rateTimer);
    if (p.tempRate && video?.playbackRate === p.tempRate) video.playbackRate = 1;
    p.tempRate = null;
  }
  function correct(p, delta) {
    const speed = 1 + Math.sign(delta) * .065;
    clearTimeout(p.rateTimer);
    p.tempRate = speed;
    video.playbackRate = speed;
    p.rateTimer = setTimeout(() => endCorrection(p), Math.min(1480, Math.abs(delta) / .065 * 1000));
  }


  function setPlaying(p, playing) {
    const v = video;
    if (v.paused !== playing || (playing && p.blocked)) return;
    p.transition = playing ? 'play' : 'pause';
    p.until = clock() + 3000;
    if (!playing) v.pause();
    else v.play().catch(error => {
      if (pair !== p || error.name === 'AbortError' || p.transition !== 'play') return;
      p.blocked = true;
      p.transition = null;
      note('Press Play in Jellyfin to let this browser start the video.');
      show();
    });
  }

  function move(p, target) {
    // Retain ownership until seeked, even on a slow or restarted HLS stream.
    p.seekTarget = target;
    p.cooldown = clock() + 3000;
    video.currentTime = target;
  }

  function reportReady(p) {
    const v = video;
    if (!p || p !== pair || !p.waiting || !p.needsReady || p.readySeq === p.seq ||
        p.sending || p.pending || loading || v.seeking || v.readyState < 3 ||
        Math.abs(v.currentTime - p.target) > .4) return;
    const seq = p.readySeq = p.seq;
    post({op:'ready', room:p.room, peer:p.peer, seq}).then(r => {
      if (pair === p && seq === p.seq) apply(p, r, 0);
    }).catch(err => {
      if (pair !== p || seq !== p.seq) return;
      p.readySeq = null;
      fail(p, err);
    });
  }

  function apply(p, r, lag) {
    const v = video;
    if (pair !== p || !v || p.pending || p.sending || r.seq < p.seq) return;
    if (native()) { leave(); return; }
    const changed = r.seq !== p.seq;
    if (p.offline || changed || p.count !== r.count || p.waiting !== r.waiting) {
      if (p.offline || p.timedOut) note();
      p.offline = false;
      p.count = r.count;
      p.waiting = r.waiting || 0;
      p.timedOut = r.timedOut;
      render();
      if (r.timedOut && changed) {
        note('Buffering took too long. Close this panel and press Play to try again.');
        show();
      }
    }
    if (loading || !v.readyState || !Number.isFinite(v.duration)) return;
    p.seq = r.seq;
    p.wantsPlay = r.playing || !!r.waiting;
    const target = Math.min(v.duration, r.pos + (r.playing ? lag : 0));
    const drift = Math.abs(v.currentTime - target);
    if (changed) {
      p.lastProgress = clock();
      p.lastTime = v.currentTime;
      p.retried = false;
      p.target = target;
    }
    if (r.waiting) {
      p.needsReady = r.needsReady;
      endCorrection(p);
      setPlaying(p, false);
      // A newer target must interrupt an older, unfinished seek.
      if (changed && drift > .075) move(p, target);
      reportReady(p);
      return;
    }
    if (v.seeking && !changed) return;
    if (!changed && r.playing && !v.paused && v.readyState >= 3 && drift > .075 && drift <= .65) {
      correct(p, target - v.currentTime);
    } else {
      endCorrection(p);
    }
    if (drift > (r.playing ? (changed ? .18 : .65) : .075) &&
        (changed || !r.playing || (v.readyState >= 3 && clock() > p.cooldown))) {
      move(p, target);
    }
    setPlaying(p, r.playing);
  }

  function monitor(p) {
    if (p !== pair || p.sending || p.pending || p.offline || loading || p.blocked || native()) return;
    const v = video;
    const now = clock();
    if (p.waiting) {
      reportReady(p);
      // A stalled media pipeline can miss canplay. Retry the same target once,
      // without issuing another room seek or advancing the room clock.
      if (p.needsReady && p.readySeq !== p.seq && !p.retried &&
          now - p.lastProgress > 6500 && v.readyState > 0) {
        p.retried = true;
        move(p, p.target);
      }
      return;
    }
    if (!p.wantsPlay || v.paused || v.ended) return;
    if (Math.abs(v.currentTime - p.lastTime) > .025) {
      p.lastTime = v.currentTime;
      p.lastProgress = now;
    } else if (now - p.lastProgress > (v.readyState < 3 ? 650 : 2200)) {
      // Let short network hiccups pass. For sustained stalls, freeze the group
      // where the room clock is now, then prepare everyone at that point.
      p.lastProgress = now;
      queue(p, {op:'buffer', seq:p.seq});
    }
  }
  function fail(p, error) {
    if (pair !== p) return;
    endCorrection(p);
    if (error.roomError) { leave(error.message); return; }
    if (!p.offline) {
      p.offline = true;
      render();
      note('Reconnecting to the room. Playback may drift.');
    }
  }
  async function poll(p) {
    if (p !== pair || p.polling) return;
    clearTimeout(p.timer);
    p.polling = true;
    const start = clock();
    const serial = p.serial;
    p.pollController = new AbortController();
    try {
      const r = await post({op:'poll', room:p.room, peer:p.peer, seq:p.seq, count:p.count, waiting:p.waiting}, null, p.pollController);
      // A long poll carries the position at response time, not at request time.
      if (serial === p.serial) apply(p, r, clock() - start < 180 ? (clock() - start) / 2000 : 0);
    } catch (error) { fail(p, error); }
    finally {
      p.pollController = null;
      p.polling = false;
      if (p === pair) p.timer = setTimeout(() => poll(p), p.offline ? 1700 : 55);
    }
  }

  function queue(p, command) {
    endCorrection(p);
    p.serial++;
    p.pending = command;
    sendCommand(p);
  }
  async function sendCommand(p) {
    if (p !== pair || p.sending || !p.pending) return;
    clearTimeout(p.retry);
    const command = p.pending;
    p.pending = null;
    p.sending = true;
    const start = clock();
    try {
      const r = await post({room:p.room, peer:p.peer, ...command});
      p.sending = false;
      if (pair === p && !p.pending) apply(p, r, Math.min((clock() - start) / 2000, .25));
    } catch (error) {
      fail(p, error);
      if (pair === p && !p.pending) p.pending = command;
    } finally {
      p.sending = false;
      if (p === pair && p.pending) p.retry = setTimeout(() => sendCommand(p), p.offline ? 1700 : 0);
    }
  }
  function localCommand(e) {
    const p = pair;
    if (!p || e.target !== video || native() || loading || video.ended ||
        !Number.isFinite(video.duration) || !Number.isFinite(video.currentTime)) return;
    const seeking = e.type === 'seeking';
    if (seeking) {
      if (p.seekTarget != null && Math.abs(video.currentTime - p.seekTarget) < 1) return;
      p.seekTarget = null;
    } else if (e.type === p.transition && clock() < p.until) {
      p.transition = null;
      return;
    }
    if (p.blocked) { p.blocked = false; note(); }
    // Publish immediately, even with HAVE_METADATA during buffering. Temporary
    // pauses during preparation must not turn a rapid second seek into a pause.
    const playing = seeking ? (!video.paused || p.wantsPlay) : e.type === 'play';
    p.wantsPlay = playing;
    queue(p, {op:seeking ? 'seek' : 'set', pos:video.currentTime, playing});
  }
  async function currentItem() {
    const api = window.ApiClient;
    if (!api?.getCurrentUserId() || !api.accessToken() ||
        new URL(api.serverAddress()).origin !== location.origin) {
      throw roomError('Sign in on this Jellyfin site first.');
    }
    const device = api.deviceId();
    const user = api.getCurrentUserId();
    const sessions = await api.getSessions({DeviceId:device});
    const session = sessions.find(s => s.DeviceId === device && s.UserId === user && s.NowPlayingItem);
    const item = session?.NowPlayingItem;
    if (!item?.Id || !Number.isFinite(video?.duration) ||
        (item.RunTimeTicks && Math.abs(item.RunTimeTicks / 1e7 - video.duration) > 4)) {
      throw roomError('Wait for this video to start, then try again.');
    }
    return item.Id.replaceAll('-', '').toLowerCase();
  }

  async function connect(op) {
    if (connecting || pair || !video) return;
    if (native()) { note('Leave SyncPlay before using LAN Sync.'); show(); return; }
    if (video.playbackRate !== 1) { note('Set playback speed to 1× to use LAN Sync.'); return; }
    const v = video;
    const ticket = connecting = {};
    render();
    note();
    try {
      const item = await currentItem();
      if (ticket !== connecting || v !== video || native()) return;
      const token = window.ApiClient.accessToken();
      // Only the nginx auth subrequest sees this header. The room server never does.
      const r = await post({op, item, sync:true, room:el('pin').value, pos:v.currentTime, duration:v.duration},
        'MediaBrowser Token="' + token + '"');
      if (ticket !== connecting || v !== video || native()) {
        notifyLeave(r);
        return;
      }
      const p = pair = {room:r.room, peer:r.peer, count:r.count, capacity:r.capacity,
        duration:v.duration, item, seq:-1, serial:0, cooldown:0};
      p.watchdog = setInterval(() => monitor(p), 300);
      el('pin').value = '';
      if (op === 'join') panel.close();
      apply(p, r, 0);
      poll(p);
    } catch (error) {
      if (ticket === connecting) note(error.roomError ? error.message : 'Could not reach the room. Try again.');
    } finally {
      if (ticket === connecting) connecting = null;
      render();
    }
  }

  el('toggle').onclick = () => {
    if (!pair) note();
    show();
  };
  el('create').onclick = () => connect('create');
  el('leave').onclick = () => leave();
  el('close').onclick = () => panel.close();
  root.querySelector('form').onsubmit = e => { e.preventDefault(); connect('join'); };
  for (const type of ['click','dblclick','keydown','keyup','keypress','pointerdown']) {
    root.addEventListener(type, event => event.stopPropagation());
  }
  panel.addEventListener('close', () => {
    if (connecting) connecting = null;
    render();
  });
  // Keep native SyncPlay untouched outside a room. Within one, explain how to switch.
  document.addEventListener('click', event => {
    if (!(pair || connecting) || !event.target.closest?.(syncButton)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    note('Leave LAN Sync before joining a SyncPlay group.');
    show();
  }, true);
  async function checkReload(v) {
    const p = pair;
    if (!p || v !== video) return;
    loading = true;
    try {
      const item = await currentItem();
      if (pair === p && (item !== p.item || Math.abs(v.duration - p.duration) > 2)) leave();
      else if (pair === p) { p.seq = -1; poll(p); }
    } catch {
      if (p === pair) leave('The stream changed. Join again with the room code.');
    } finally {
      if (video === v) loading = false;
    }
  }
  function detach() {
    if (video) {
      leave();
      binding.abort();
      video = null;
      loading = false;
    }
    host.remove();
  }
  function scan() {
    const button = document.querySelector('.skinHeader.osdHeader ' + syncButton);
    const v = document.querySelector('.videoPlayerContainer video');
    if (!button || !v || v.ended) { detach(); return; }
    if (v !== video) {
      detach();
      if (!Number.isFinite(v.duration) || v.duration <= 0) return;
      video = v;
      binding = new AbortController();
      const opts = {signal:binding.signal};
      for (const type of ['play','pause','seeking']) v.addEventListener(type, localCommand, opts);
      v.addEventListener('seeked', () => {
        if (!pair) return;
        if (!v.seeking) pair.seekTarget = null;
        reportReady(pair);
      }, opts);
      v.addEventListener('canplay', () => reportReady(pair), opts);
      v.addEventListener('emptied', () => { loading = !!pair; }, opts);
      v.addEventListener('loadedmetadata', () => checkReload(v), opts);
      v.addEventListener('ratechange', () => {
        if (pair && v.playbackRate !== 1 && v.playbackRate !== pair.tempRate) {
          leave('You left the room because playback speed changed.');
        }
      }, opts);
      v.addEventListener('ended', detach, opts);
    }
    if (host.nextElementSibling !== button) button.before(host);
    if (native()) {
      if (pair || connecting || panel.open) leave();
      host.hidden = true;
    } else if (host.hidden) host.hidden = false;
    if (pair && Number.isFinite(v.duration) && Math.abs(pair.duration - v.duration) > 2) leave();
  }
  let queued = false;
  function schedule() {
    if (queued || (!video && !location.hash.startsWith('#/video') && !document.querySelector('.videoPlayerContainer video'))) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; scan(); });
  }
  new MutationObserver(schedule).observe(document.documentElement,
    {childList:true, subtree:true, attributes:true, attributeFilter:['class']});
  for (const type of ['loadedmetadata','durationchange','fullscreenchange','playing']) {
    document.addEventListener(type, schedule, true);
  }
  function resume() { if (pair && !document.hidden) poll(pair); }
  document.addEventListener('visibilitychange', resume);
  window.addEventListener('online', resume);
  window.addEventListener('pageshow', resume);
  window.addEventListener('pagehide', event => { if (!event.persisted) detach(); });
  scan();
})();
