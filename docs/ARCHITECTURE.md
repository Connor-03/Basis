# How Basis is put together

Python standard library and SQLite, nothing to install. One process serves a single-page app and refreshes market
data in the background.

## Two ways to run (fin/paths.py)

| | Desktop | Server |
|---|---|---|
| Started by | `basis.pyw` (the installed shortcut); on a home server, a systemd user service (`packaging/linux/install.sh`, `FIN_SERVICE=1`) | `server.py`, kept running by cron or a service |
| Chosen when | there is no `config.json` beside `server.py` | there is one (`port`) |
| Listens on | `127.0.0.1` only | `127.0.0.1` only |
| Data, backups, logs | the user's data folder (`%LOCALAPPDATA%\Basis` on Windows) | `data/`, `backups/`, `logs/` in the program folder |
| Updates | from GitHub releases (fin/update.py) | by hand |
| Restart after a code change | `basis.pyw` restarts the server and undoes the change if it fails | `bin-agent-apply.sh` does the same with cron |

The Linux service runs `basis.pyw --no-window` to supervise `server.py`. The launcher keeps working recovery
code in memory. For a failed update, `fin/restore.py` restores the files in the update and the prior update note.
`fin/uploads.py` moves old statements to the data folder and updates their paths in SQLite before removing the
old copies. `fin/maintenance.py` handles installer cleanup.

## Pieces

| File | What it does |
|---|---|
| `basis.pyw` | Desktop launcher: one copy at a time, starts `server.py`, opens the app window (Edge or Chrome in app mode, else a browser tab), restarts on request with rollback, stops when the window closes unless Server Mode is on (`--background` at sign-in), and on Windows passes shutdown, sign-out, sleep and power changes to the server from a hidden window |
| `server.py` | HTTP server and API, the background worker (quotes, history, SnapTrade sync, daily backup), first-run setup, alerts |
| `fin/paths.py` | Folders, mode, version |
| `fin/db.py` | SQLite schema and helpers; settings are JSON values in the `settings` table |
| `fin/snaptrade.py` | SnapTrade client (signed requests), activity normalizing, sync |
| `fin/secret.py` | Encrypts the SnapTrade consumer key with Windows DPAPI |
| `fin/reconcile.py` | Lines share counts up with the broker after an account is first linked |
| `fin/engine.py` | Replays every transaction into FIFO lots, cash, income, option positions |
| `fin/analytics.py` | Builds the model the page shows: positions, accounts, margin estimate, history, returns, grades, M2 comparisons, Glory Days Net Worth, type and sector groups |
| `fin/market.py`, `fin/sync.py` | Yahoo Finance and Nasdaq: quotes, daily history, splits, dividends, profiles, option chains |
| `fin/intraday.py` | Live, 1D and 1W chart series |
| `fin/estimate.py` | Overnight estimates: each holding's model against index futures, Bitcoin and Ether, and its estimated price while stock prices are paused |
| `fin/options.py` | The weekly options menu, and the rules every page shares: calls by account (`allocate`), prices at the bid or ask (`_price_of`), the target pick (`target_pick`) |
| `fin/briefing.py` | Briefing: news from free feeds for the market and each holding, stories matched to holdings, pictures and opening lines from the article pages (kept on disk and served by Basis), significance, clustering and the ranking by significance and holding size |
| `fin/tax.py` | Taxes: the year's gains, options, wash sales, dividends and interest from the accounts, the federal and state return (self-employment, QBI, IRA, investment interest, credits), the safe harbor, and the plan: every move that lowers the bill, priced by working the return again |
| `fin/advice.py` | Basis Advising reads (not financial advice; the page also holds the Analysis report card): the scorecard (the same money in VOO, QQQM and an M2 fund over 12 months, 3 years and all history), each account against VOO, Bitcoin mixes on your own history, and the takes, each with a tone and the numbers behind it |
| `fin/week.py` | Weekly Review: a week's return chained from daily net worth less money in and out, against VOO, QQQM and M2, each holding's part, money in and out, the cushion and loan at both ends, the week's top stories |
| `fin/doom.py` | The Doom score, its cycles, each day's highest and lowest reading |
| `fin/stock.py` | Stock Analysis: any symbol's Yahoo data, its performance against VOO and M2, its eras of doom and euphoria, doom-era value, euphoria target and grades |
| `fin/filings.py` | A company's own SEC filings: every tagged quarterly figure since about 2009 with the day it was filed, for a stock's past P/Es and a bitcoin company's coins and debts; at most four requests a second, and a pause when the SEC asks for one |
| `fin/euphoria.py` | The Euphoria score (the Doom score's mirror), its cycles, and your own highs against it |
| `fin/valuation.py` | Index P/E and CAPE for the Market page, and every P/E as it was first read (`pe_obs`), for the Doom and Euphoria scores |
| `fin/m2.py` | M2 money supply from the Federal Reserve's H.6 release |
| `fin/macro.py` | FOMC meeting dates |
| `fin/moves.py` | The Moves log: decisions and how they played out |
| `fin/imports.py`, `fin/robinhood.py` | CSV uploads (Robinhood activity exports, positions files from any broker) |
| `fin/agent.py` | The Customize chat: runs the AI you picked in the program folder, attachments, snapshots, diffs, undo |
| `fin/helpers.py` | Claude Code, Codex, Antigravity and Grok Build: where each one is, signing in, its limits, how to ask it and read its answer |
| `fin/update.py` | Looks for and installs new versions, and moves between free Basis and Basis Premium |
| `fin/premium.py`, `fin/edition.py` | The Premium code, the signed answer for it, and which Basis this copy is |
| `fin/proc.py` | Starts and stops other programs the same way on Windows and Linux |
| `fin/push.py` | Phone alerts by web push, on the `cryptography` package when it is installed and on `fin/p256.py` otherwise; needs https (a server copy, or a desktop copy's Tailscale address) |
| `fin/p256.py` | P-256 keys, ECDSA (RFC 6979), ECDH, HKDF and AES-128-GCM in plain Python, for push without extra packages |
| `fin/phone.py` | Basis on a phone: finds Tailscale, reads who is signed in and which phones are online, points `tailscale serve` at Basis, and keeps the address the server answers to |
| `fin/servermode.py` | Basis Server Mode on Windows: power settings while plugged in and the update restart policy (behind one administrator prompt, put back when off), start at sign-in |
| `fin/qr.py`, `fin/qrcodegen.py` | QR codes as SVG and terminal blocks; the encoder is Project Nayuki's (MIT), unchanged |
| `web/app.js`, `web/app.css`, `web/index.html` | The page. No framework; every element is built by the `h()` helper |
| `web/menu.js` | The side menu, the tabs across the top and the phone's bottom bar: which pages belong together |
| `web/upgrade.js` | Settings, Upgrade: what Premium has, and the box for a code |
| `web/connect.js` | The list of AI tools with their Sign in buttons (setup step 3 and Customize) |
| `web/recover.html`, `web/recover.js` | A separate small page that can undo a Customize change when the main page is broken |
| `agent/RULES.md` | The rules the Customize chat follows |
| `tools/` | `mock_snaptrade.py` and `demo_data.json` (a made-up portfolio for tests), `mock_tailscale.py` (a stand-in tailscale command), `build_release.py`, `smoke.py` |
| `packaging/windows/` | The Inno Setup script for the installer |
| `packaging/linux/install.sh` | Basis for home servers: installs, runs as a service from boot, sets up Tailscale's https address, prints a QR code; `--uninstall` |

## How data flows

1. `snaptrade.sync` stores each activity as a row in `raw_rows` and the broker's cash balance for the day. Activities
   arrive a day late; balances and positions are live.
2. `engine.Replay` turns the rows into lots, cash and income. Nothing derived is stored: the model is rebuilt from the
   rows whenever data changes.
3. `analytics.build` adds prices and produces one JSON model. The page fetches it from `/api/model`.
4. The worker in `server.py` refreshes quotes (every 30 seconds in market hours), daily history, dividends, the Doom
   score, valuation, M2 and the wealth rank on their own schedules.

The first time an account is linked, `reconcile.setup` compares the replayed share counts with the broker's and
records what the history cannot explain: shares held before the history starts become opening holdings, and shares
missing become transfers out. Each account goes through this once. After that a difference is a trade on its way and
shows in Data and Settings.

## Security

- Requests with an unknown `Host` header are refused, so a web page elsewhere cannot reach the app by rebinding a
  name to `127.0.0.1`.
- POST requests need `X-Requested-With: finance`. When present, `Origin` must match the request host.
- Phone access requires a saved Tailscale address. A direct request must come from loopback, name a local host
  and have no forwarding or Tailscale headers. Other devices can use Customize, commands, updates and restore only
  with permission granted on this computer. The server checks this on reads and writes.
- Do not put a proxy that rewrites the host and strips forwarding headers in front of Basis. Use Tailscale Serve.
- A strict Content-Security-Policy: no inline scripts or styles, and text reaches the page as text, never as HTML.
- The SnapTrade key never goes back to the page. The page sees its last four characters.
- Customize has file rules. Commands can access all files available to the user running Basis.
- An update is checked against its published SHA-256 and against the manifest inside it before any file is written.

## Conventions

- Money the user owns goes through `money()` in `web/app.js`, public prices through `price()`. The hide-amounts
  button depends on it.
- Colors are the variables at the top of `web/app.css`.
- No long dashes in any text. Plain, short copy.
- Text files are opened with `encoding='utf-8'`; other programs are started through `fin/proc.py`.
