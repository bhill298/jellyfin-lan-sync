# Jellyfin LAN Sync

Play, pause and seek together in up to eight Jellyfin Web browsers. Each viewer signs in and streams the video from Jellyfin. The room runs on the local network. Built-in SyncPlay stays available as a separate option.

## Watch together

1. Open the same movie or episode on each screen. Use the same version and 1× speed. Start the video so the player controls appear.
2. On one screen, select **LAN Sync → Create room** beside the SyncPlay icon. The video pauses at your position. Share the six-digit code with the other viewers.
3. On each other screen, open **LAN Sync**, enter the code and choose **Join**. The player moves to the room’s position. If the browser blocks autoplay, press Play.
4. Close the panel with **×**. Check the viewer count beside **LAN Sync**. Anyone in the room can play, pause or seek. Each viewer keeps their own quality, audio and subtitles.
5. Choose **LAN Sync → Leave room** to disconnect. Leave the current group before switching between LAN Sync and SyncPlay.

### Seeking and buffering

When you seek, the other players jump to the new position immediately. **Buffering** appears in the player bar while the room waits for everyone to be ready. If you were playing, playback resumes together. If you were paused, the room stays paused. When you seek several times, the last position wins.

If a player stops making progress during playback, the room pauses to let it catch up. A tab that stops checking in for eight seconds no longer holds up the group. If a connected player still cannot buffer after 30 seconds, the room stays paused. Give it a moment, then press Play to retry. Lower the quality on the slow device if necessary.

Rooms are for one video at a time. Start a new room for the next episode. Stopping the player or closing its tab normally leaves the room. A temporary connection loss triggers a retry. An unreachable browser loses its seat after one hour. Pausing a connected player keeps its seat. Empty rooms close immediately. Active rooms expire after 24 hours. Restarting the room service clears all rooms.

## What runs where

- nginx adds `player.js` to Jellyfin Web’s two HTML entry points. The button follows the player header. The script hides it during native SyncPlay and checks the current item against the local Jellyfin session before connecting.
- Jellyfin handles sign-in, library access, playback, transcoding and progress. At entry, nginx verifies the viewer’s existing sign-in through `/Users/Me`. The room proxy drops the browser’s authorization and cookie headers.
- `rooms.py` listens on `127.0.0.1:17328` and keeps state in memory. Joining checks the item ID and accepts a runtime difference of at most two seconds. Participants use temporary room keys. Treat the code as private. Keep access restricted to trusted networks. A room code grants playback control to the other viewers in that room.

LAN Sync uses the browser player’s clock. It briefly adjusts playback speed by 6.5% to correct small gaps, then returns to 1×. Choosing a different playback speed leaves the room. It cannot make a slow stream buffer faster or correct an inaccurate timestamp from a transcode. Native apps, casting and live TV are outside this add-on’s scope.

## Install on a Pi

Start with a working Jellyfin HTTPS site at the root of its own hostname, an HTTPS upstream, Python 3 and systemd. nginx needs `http_sub_module` and `http_auth_request_module`. Keep LAN and VPN restrictions at server level. The following commands assume a new installation.

Edit the deployment copy of the files before installing.

| File | Value to set |
| --- | --- |
| `site.conf` | Copy `site.conf.example` and enter the browser’s exact HTTPS origin without a trailing slash. |
| `locations.nginx` | Replace both instances of `192.0.2.20:8920` with the Jellyfin upstream. Keep `/Users/Me` on the auth location. |
| `upstream.nginx` | Set the backend certificate name and trusted certificate path to match your existing verified proxy. |

```sh
sudo install -d -m 0755 /opt/jellyfin-lan-sync
sudo install -m 0644 rooms.py player.js site.conf locations.nginx upstream.nginx room.nginx /opt/jellyfin-lan-sync/
sudo install -m 0644 jellyfin-lan-sync.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now jellyfin-lan-sync
sudo systemctl is-active jellyfin-lan-sync
```

Inside the Jellyfin `server` block, place this line before `location /`. Keep the existing proxy for the rest of the site. Check for conflicting exact or higher-priority `/web/` locations.

```nginx
include /opt/jellyfin-lan-sync/locations.nginx;
```

Run `sudo nginx -t && sudo systemctl reload nginx`. Reload the Jellyfin tab. If a cached player lacks the button, hard-refresh the page.

To disable LAN Sync, remove the include and run the nginx test and reload again. Then run `sudo systemctl disable --now jellyfin-lan-sync`. Reload open browser tabs. Jellyfin and Plex need no restart.

## Check an update

Update `rooms.py` and `player.js` together. Restart `jellyfin-lan-sync` and refresh Jellyfin Web on every screen. A tab running the previous script can still join a room, but it cannot report when its player is ready.

Run `python -m unittest discover -s tests` and `node --check player.js`. The optional browser tests use the Python `playwright` package and an installed copy of Chrome. The service itself uses the Python standard library.

This version was tested against Jellyfin Web 12.4. The player toolbar, SyncPlay indicators and `ApiClient` methods can change between releases. After updating Jellyfin, try two browser profiles with different quality settings. Create a room, join it, and seek beyond the buffered section while playing. Both players should begin seeking together and wait for each other. Pause from the second screen and try several quick seeks on the first. Check that LAN Sync leaves the screen with the player controls. Leave the room, start a native SyncPlay group and verify that the LAN button stays hidden.

Adapted from Plex LAN Sync. The two installations use separate services, ports and rooms.
