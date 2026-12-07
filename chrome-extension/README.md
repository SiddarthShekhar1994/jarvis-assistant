# Jarvis Chrome extension (template)

A small Manifest V3 extension that links your own Chrome to the Jarvis assistant on this PC. It talks only to Jarvis, on
`127.0.0.1`. This folder is the template: it holds no secret. Jarvis copies it into a working copy and adds `pair.js`
there (the pairing secret and the ports), so never load this folder itself into Chrome.

Part 1 of the build: the link and the pairing only. The extension answers `ping` and `reload`; the commands for tabs
(`open`, `close`, `run`, `picture`, `seal`, `unseal`) answer `not_yet` until the next parts. Any other command answers
`unknown_op`. It never runs code Jarvis sends it. Its permissions leave out `debugger`, `cookies`, `history` and
`bookmarks`.

## Adding it (once)

Jarvis's working copy is in `%LOCALAPPDATA%\briefing-reader\chrome-extension` (made when Jarvis starts).

1. Open Chrome.
2. In the address bar, type `chrome://extensions` and press Enter.
3. At the top right, turn on **Developer mode**.
4. Click **Load unpacked** (top left).
5. In the folder picker, paste `%LOCALAPPDATA%\briefing-reader\chrome-extension` into the address box, press Enter, then
   click **Select Folder**.
6. A card named **Jarvis** appears. Leave it switched on.
7. Click the puzzle-piece icon at the right of the address bar, then the pin next to **Jarvis**. Its icon turns green
   when connected to Jarvis.
8. In Jarvis, Settings shows "Chrome: connected".

Chrome may show a "Disable developer mode extensions" bubble at start-up. Click the X (not Disable). Updates need no
step: Jarvis reloads the extension itself.

## The protocol (version 1)

JSON text frames over a websocket to `ws://127.0.0.1:<port>`, the first free port of 47613-47617.

1. On connect, Jarvis sends `{"t":"challenge","v":1,"nonce":"<64 hex>"}`.
2. The extension answers within 5 s `{"t":"hello","mac":"<hex HMAC-SHA256(secret_bytes, nonce_ascii)>","ext":"<manifest
   version>","scripts":"<hash or empty>"}`. The secret never crosses the socket.
3. Jarvis answers `{"t":"ok"}` or closes with code 4401 (wrong answer, or none in time), 4403 (wrong origin), 4409
   (it already has a client) or 4429 (locked out: three wrong answers in a minute close the door for a minute).
4. After that: requests `{"t":"req","id":<int>,"op":"<op>",...}` from Jarvis, answers
   `{"t":"res","id":<int>,"ok":true|false,"kind":"<word>",...}`, and `{"t":"ping"}` / `{"t":"pong"}` either way.

Jarvis accepts a connection only if its `Origin` is exactly `chrome-extension://<the id>`; the id is fixed by the public
`key` in `manifest.json`. While Jarvis is off, the extension tries again after 1 s, doubling to 30 s, and Chrome's own
events (a tab switch, a click on the icon) wake it if Chrome put it to sleep.
