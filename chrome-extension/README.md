# Jarvis Chrome extension (template)

A small Manifest V3 extension that links your own Chrome to the Jarvis assistant on this PC. It talks only to Jarvis, on
`127.0.0.1`. This folder is the template: it holds no secret. Jarvis copies it into a working copy and adds `pair.js`
there (the pairing secret and the ports), so never load this folder itself into Chrome.

Part 3 of the build: the link and the pairing, reading pages, and filling them in. The extension answers `ping` and
`reload`, and it opens, reads and pictures pages in a window of its own (`open`, `run`, `picture`, `close`), and it works
the tabs it opened: `new_tab`, `switch_tab`, `close_tab`, `act`, `seal`, `unseal` and `press`. Any other command answers
`unknown_op`. It never runs code Jarvis sends it: `run` names one of the three reading functions in `scripts.js` (`read`,
`results`, `scroll`), `act`, `seal` and `press` name one of the seven page-filling ones (`drive_controls`, `drive_type`,
`drive_choose`, `drive_click`, `drive_form`, `drive_scroll`, `drive_press`), which Jarvis generates into the working copy
(like `pair.js`, the template has none), and it passes their arguments as data. Its permissions leave out `debugger`,
`cookies`, `history` and `bookmarks`; `declarativeNetRequest` is for the seal below, `storage` keeps the list of its own tabs
while Chrome puts the worker to sleep, and `alarms` wakes it every minute to connect again.

## What it touches

The first `open` makes one normal window that is not brought to the front, with its tab in a blue tab group named
"Jarvis". Jarvis names its own tabs by number; the extension keeps the map of numbers to the tabs it opened and answers
`not_ours` for anything else. It calls `chrome.tabs.query` only with that window's id and never reads a tab it did not
open. If you close one of its tabs, or drag it out of the group, it is forgotten. `open` refuses anything that is not a
public https address (the rule of Jarvis's `actions.web_link_problem`), also after a redirect. A download that starts
within 5 s of a Jarvis navigation is cancelled and erased. `close` closes its tabs, and its window when no tab of yours is
in it.

| command | arguments | answer |
|---|---|---|
| `open` | `tab`, `url`, `timeout_ms` | `ok`, `kind`, `final_url`, `status`, `still_loading`; `site_refused` (401, 403, 429), `load_failed`, `timeout`, `not_public` |
| `run` | `tab`, `name`, `args` | `ok`, `kind`, `value` (the script's text); `unknown_script`, `no_page`, `not_ours` |
| `picture` | `tab`, `max_width`, `max_bytes` | `ok`, `kind`, `image` (base64 JPEG), `width`, `height`; `blank` (a minimized window), `too_large` |
| `close` | none | `ok` (also drops the network rules of every tab it closes) |
| `new_tab` | `tab` | `ok` (a blank tab in the Jarvis window and group, registered under that number) |
| `switch_tab` | `tab` | `ok`; `not_ours` |
| `close_tab` | `tab` | `ok` (the tab's network rules go first) |
| `act` | `tab`, `name`, `args`, `settle_ms`, `timeout_ms` | `ok`, `kind`, `value`, `navigated`, `final_url`; `not_sealed` (typing or choosing in a tab whose network is not cut), `use_press` (`drive_press` is never run by `act`), `unknown_script`, `bad_args`, `no_page`, `timeout`, `not_public` (the new page is not public https: the tab is sent to a blank page) |
| `seal` | `tab` | `ok`, `kind` is `sealed` only once the rule is in; `seal_failed`, `not_ours` |
| `unseal` | `tab` | `ok` |
| `press` | `tab`, `name` (`drive_press` only), `args`, `hosts`, `settle_ms`, `timeout_ms` | as `act`; `bad_args` (no host, or more than 4, or one that is not a plain public host name), `seal_failed` (the allow rule could not be made: nothing was pressed) |

## The seal (filling in pages)

Jarvis fills a page in only after the owner's rules: the first time it types or chooses in a Jarvis tab, it sends `seal`.
The extension adds a `chrome.declarativeNetRequest` **session rule** that blocks every request that tab makes (every
resource type the browser lists: the page's own navigation, frames, scripts, images, `fetch`/XHR, websockets ...), and
answers `sealed` only when the rule is really there (it reads the rules back). Jarvis types nothing until it has that
answer, and `act` refuses `drive_type` and `drive_choose` itself (`not_sealed`) in a tab that is not sealed.

The rules are made in one place and always for one tab (`condition.tabIds` is that tab alone); their ids come from the tab
id (block `4 * id + 1`, allow `4 * id + 2`), so each can be removed exactly. `press` is Jarvis's step after the owner's click
on its Send card, and the only way `drive_press` runs: in a sealed tab it first adds an **allow** rule (priority above the
block, `requestDomains` the card's hosts, at most 4) for that tab, runs the script and waits for the page that follows
(`settle_ms`, or until the new page has loaded, within `timeout_ms`). A new page came: both rules are removed. None came:
the allow rule is removed and the block stays. Closing the tab (`close_tab`, `close`, the owner closing it) removes its rules;
when the worker starts it removes every allow rule, and every rule whose tab is no longer one of its own.

The page scripts that type and choose also refuse, in the page, a password or file field, an `autocomplete` of `cc-*`,
`one-time-code` or `current-password` / `new-password`; and Jarvis itself never types a card number, an IBAN, an ID number
or a secret, and never fills in a payment page.

**Known gap.** A connection that the page opened before the seal (a websocket, a streaming request) is not cut by a rule: it
keeps going. That is why Jarvis, in Chrome, types only the owner's own words: a value from his mail, files, calendar or the
conversation is never typed into a Chrome tab (Jarvis's own sealed window is used for those, as before).

The hello's `scripts` is the hash of `scripts.js`. If it is not the one Jarvis expects, Jarvis answers `ok` and then
`{"t":"req","op":"reload"}` (it has already rewritten the working copy), and the extension restarts on the new scripts.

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
