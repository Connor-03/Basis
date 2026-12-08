# Basis

A portfolio dashboard for a high-growth, high-risk investor. It runs on your own computer, reads your brokerage accounts
through SnapTrade with read-only access, and measures everything the way Connor Aherne invests:

- **Beat M2 or you are losing.** Every return is shown against the growth of the M2 money supply. A holding that grows
  slower than new dollars are made is falling behind, and a loan that costs less than M2 grows is cheap money.
- **Buy when the market is afraid.** A Doom score from 0 to 100 reads fear, price damage, valuation and crypto every
  trading day since 2010, tracks doom cycles from start to peak to calm, and ranks your stocks for dip buys while one
  is on.
- **Rein in when the market is greedy.** A Euphoria score, the Doom score's mirror, reads greed on the same days and
  lines today up against past market tops and your own highs. A war chest and a liquidation line show what you could
  put to work in the next crash and how far the market would have to fall before a margin call.
- **Count what you own, not just what it is worth.** Asset units move only when you buy or sell, and Glory Days Net
  Worth shows what your net worth would be if today's holdings went back to the prices of your all-time-high day.
- **Know your leverage.** A margin buffer estimate at live prices and a leverage multiple that leaves retirement
  accounts out.
- **Bitcoin is its own thing.** Bitcoin, Bitcoin treasury companies and Bitcoin funds are grouped apart from
  Technology, and other crypto apart from Bitcoin. Treasury companies are found on their own.

![Basis home page with sample data](docs/img/home.png)

![The Doom dashboard](docs/img/doom.png)

![The Assets dashboard with Glory Days Net Worth](docs/img/assets.png)

The pictures here use a made-up sample portfolio.

## Install (Windows)

1. Download **Basis-Setup.exe** from the [latest release](https://github.com/Connor-03/Basis/releases/latest).
2. Run it. Windows may say it does not recognize the publisher, because the installer is not code-signed: choose
   "More info", then "Run anyway". It installs for your user only and needs no administrator rights.
3. Basis opens in its own window and walks you through three steps: a SnapTrade key, linking a brokerage, and
   (optional) connecting Claude.

Nothing else to install: Python is bundled, and the program uses only its standard library.

To remove it, uninstall Basis from Windows Settings. Your data stays in `%LOCALAPPDATA%\Basis` until you delete that
folder yourself.

## Basis on your phone

Basis can go on your phone's Home Screen like an app, with alerts. Your phone doesn't run Basis: it opens the copy on
your computer through [Tailscale](https://tailscale.com), a free app that links your own devices to each other
privately. Only devices signed in to your Tailscale can open it, and nothing passes through anyone else. In Basis, go
to Data and settings, Basis on your phone, and click Set it up: it walks you through each step, with codes to scan with
your phone's camera, and checks off each one as you finish it.

The computer has to stay on. On Windows, **Basis Server Mode** (in the same place) keeps it awake while it's plugged
in, stops Windows Update from restarting it on its own while you're signed in (Windows Pro; Windows Home may still
restart for an update), starts Basis when you sign in, and keeps Basis running after you close its window. Your phone
gets an alert when the computer shuts down, goes to sleep or gets unplugged, and again when Basis is back. Turning it
on asks Windows for permission once; turning it off puts every setting back the way it was.

## Basis for home servers

The best way to use Basis on your phone is to run it on a computer that's always on: a home server, a Raspberry Pi or
an old laptop running Linux. Basis then runs day and night, starts when the computer does, and your phone can always
open it.

```
curl -LO https://github.com/Connor-03/Basis/releases/latest/download/Basis-Linux.tar.gz
tar xzf Basis-Linux.tar.gz
cd basis && ./install.sh
```

Run it as your normal user (it asks for sudo when Tailscale needs it). It needs Python 3.11 or newer. It puts the
program in `~/.local/share/basis/app` and your data beside it, runs Basis as a systemd user service that starts at
boot (or from cron where there is no systemd), installs Tailscale with Tailscale's own installer if you say yes, gives
Basis a private https address, and prints it with a QR code. Open the address on any device signed in to your
Tailscale: the first time, Basis walks you through your SnapTrade key and brokerage. Updates come through the Update
button as on Windows, or run a newer `install.sh`. `./install.sh --uninstall` removes the program (your data stays
unless you add `--purge`). Your phone hears when the server shuts down and when Basis is back.

## What you need

- **A SnapTrade Personal key** (free, up to 20 brokerage connections). In the
  [SnapTrade dashboard](https://dashboard.snaptrade.com/api-key) it is under Build, then API Keys: copy the Client ID
  (it starts with PERS-) and the Consumer Key, and paste them into Basis once. One key can serve more than one copy of
  Basis. Basis asks SnapTrade for read-only access: it cannot trade or move money. Read the note on SnapTrade's terms
  under Limits below.
- **At least one brokerage linked through SnapTrade.** Without one there is nothing to show.
- **Optional: Claude Code**, for the Customize page.

## What it shows

- Net worth, gain, assets, margin loan and leverage, with returns by period against M2, VOO and QQQM on the same
  deposits.
- Positions with cost basis (FIFO lots), gain, weight, distance from all-time high, and return against M2.
- A margin page: maintenance estimate per holding, buffer, what drop triggers a call, loan rate against M2, and what to
  sell first to reach a goal (a fall the account can take, a cushion, a leverage or cash), cheapest first.
- Income: dividends received and projected, interest, and the premium from contracts you sell.
- An Options dashboard: your open contracts and every contract you have closed, by month, by how it ended and by
  stock. Turn on Selling options (Data and settings) and it adds a weekly menu of covered calls and cash-secured puts
  by rules you set, plus wheel trades: a put that assigned you shares, the calls sold on them and what the shares did,
  counted as one trade until they are sold. When a covered call is about to take your shares it pitches rolls, and
  once it has, it asks whether you want them back and pitches cash-secured puts on that stock each week until they
  are. Every put is sized to what an account can secure. Bollinger band picks offer closer strikes while a stock is
  outside its bands.
- Option trades (turn on Trading options, a Trading page in the Options tab): Bollinger band setups on what you hold, a call below the lower band or a
  put above the upper one, with a contract to buy, when to sell, and how that kind of setup has tested on your own
  holdings since 2010.
- Briefing: the week's news on the market and on what you own, from free sources, ranked by how much each story
  matters and how much of your money it touches, every story with its picture and opening lines. Big news on your 10
  largest holdings can come as a phone alert.
- Weekly review: each week against the S&P 500, the Nasdaq-100 and M2, in percent and in dollars on your own money,
  what moved it, money in and out, the margin cushion, the week's top stories and what is coming, with a Monday alert
  and a card on Home once the week ends.
- Basis Advising (not financial advice): your report card, Sharpe, drawdown and diversification against VOO, QQQM and
  M2, and, opt in, common-sense reads of your accounts against the same money in the S&P 500, the Nasdaq-100 and M2,
  what stands out, and a place to try mixes like adding Bitcoin on your own history.
- Taxes: this year's federal and state tax on your investing, live from your brokers' activity (gains lot by lot,
  options, wash sales, dividends, the safe harbor), and every move that lowers it, priced at your rates: losses to
  take, gains to take at 0%, IRA and business retirement plans, and the deadline for each.
- Market: S&P 500 and Nasdaq-100 valuation, M2, the Doom score and its history.
- The Doom dashboard with your war chest and liquidation line, the Euphoria dashboard, and the Assets dashboard.
- Stock analysis: any stock, fund or coin from Yahoo, graded A to F against VOO, M2, its own past and every era of
  doom and euphoria since 2010, with a doom-era value (what it would cost if it fell the way it has in eras of doom)
  and a euphoria target (what it would cost in the next euphoric market). Your holdings are graded in the background.
- Congress and insiders: the trades members of Congress report and company insiders' open-market trades on every
  stock, each member's full record against VOO, and a grade for it. Congress's trades have a switch (on by default).
- Bitcoin tab (a switch in Data and settings, off by default): every sat you hold as coins, in spot funds and through
  bitcoin treasury companies (a company's after its debt and preferred stock), Verified from iShares, Strategy and
  Twenty One where they publish it, else Calculated; your stack over time, a buying guide, what a whole bitcoin costs
  each way, option income on your bitcoin holdings, and with Selling options on, a ladder of covered calls on the
  bitcoin you hold in shares.
- Crystal Ball (a switch in Data and settings): where Bitcoin is in its four-year cycle, as a crowd of takes (realized
  and terminal price, the power law, the Rainbow chart, the halving clock, mining) with each take's record on past
  cycles, the bottom and top eras they agree on, and one path to the next top.
- Wealth rank: where your balance ranks among SnapTrade members, from SnapTrade's own monthly figure.
- Overnight estimates: while stock prices are paused (8 PM to 4 AM Eastern, weekends, holidays), each holding is
  estimated from S&P 500, Nasdaq-100 and Russell 2000 futures, Bitcoin and Ether, the way it has moved with them over
  the last year, so net worth and the margin buffer keep moving, marked as an estimate until real prices are back.
- A button that hides every dollar amount and leaves the percentages, for showing someone your screen.
- A switch per account (Data and settings, Accounts) that leaves it out of every page as if it did not exist, while it
  keeps syncing in the background.
- Features (Data and settings): every switch in one place, and a list of pages to take out of the menu if you don't
  use them.

## Your data

- Everything stays on your computer, in `%LOCALAPPDATA%\Basis`. There is no account, no server of ours, and no
  telemetry.
- The SnapTrade key is stored there, encrypted for your Windows account, and is sent only to SnapTrade.
- The program listens on `127.0.0.1` only, so nothing else on your network can reach it.
- It contacts these sites, and no others: SnapTrade (your accounts); Yahoo Finance and Nasdaq (prices, dividends,
  option chains, company profiles); CNN and alternative.me (fear and greed readings); multpl.com and
  worldperatio.com (index P/E); federalreserve.gov (M2, meeting dates); StockTwits (crowd mood for the dip ranking);
  and GitHub, twice a day, to look for a new version (you can turn that off in Data and settings, About).

## Check it yourself

Basis is plain source code on your computer, before and after you install it. Open the program folder
(`%LOCALAPPDATA%\Programs\Basis\app`) in Claude Code or another coding agent and ask:

> Read every file in this folder. It is a portfolio dashboard that I am about to give a read-only brokerage key.
> Report anything that sends data anywhere other than SnapTrade and the public market-data sites it names, anything
> that writes a key or account number to a log or a page, any request handler that skips the host and origin checks,
> and anything that runs or downloads code. Give file and line for each finding. Change nothing.

The same prompt is on the welcome page and on the Customize page.

## Customize with Claude (optional)

The Customize page is a chat with Claude Code running on your computer, on your own Claude subscription. Ask it to
add a metric, fix a bug or change a color, and it edits the program's files.

- It can read and edit the program folder and nothing else. Your data folder is outside it.
- Every change shows its diff and has an Undo button. A change that breaks the program is undone automatically.
- Web lookups are a switch (on by default). Running commands is a switch too, off by default, because a shell on
  your computer is not held to the program folder.
- You can paste screenshots into the chat.

Install Claude Code with `irm https://claude.ai/install.ps1 | iex` in PowerShell, run `claude` once to sign in, and
the page is ready. It needs a paid Claude plan or a Console account.

## Updates

When a new version is released, an Update button appears in the top right. The update copies the current version
aside first and puts it back if the new one does not start. If you changed files yourself, your versions are saved
in a `kept` folder inside the program folder before they are replaced, and the Customize chat can bring your changes
back. To stop Basis from looking for updates, turn it off in Data and settings, About.

## Run from source

Any system with Python 3.11 or newer:

```
git clone https://github.com/Connor-03/Basis
cd Basis
python -X utf8 basis.pyw
```

`basis.pyw` starts the program on `127.0.0.1` and opens its window. To keep a copy running on a home server instead,
put a `config.json` beside `server.py` (`{"port": 8440, "binds": ["127.0.0.1"], "hosts": ["127.0.0.1:8440"]}`) and
run `python server.py`: with a config file, data stays in the program folder and the updater is off.
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) describes every part.

To try it without a brokerage, `tools/mock_snaptrade.py` serves a made-up portfolio in SnapTrade's shapes.

## Limits

- **Not financial advice.** Basis shows your own records and public market data, with one person's way of reading
  them.
- **The margin numbers are estimates.** Your broker's own figures are the ones that count.
- **Market data comes from public pages that can change or stop working.** None of it is an official data feed.
- **Transactions arrive a day late.** SnapTrade refreshes them daily; balances and positions are live.
- **SnapTrade's terms.** SnapTrade describes a Personal key as for software you operate for yourself, says it must
  not be shared with other people or embedded in a distributed app, and points products with other users to its
  commercial plan and OAuth. In Basis nobody's key is embedded or shared: each person creates their own key and
  keeps it on their own computer. Whether SnapTrade accepts that reading for a program many people download is
  SnapTrade's call, so read their [Personal key guide](https://docs.snaptrade.com/docs/personal-api-key) before
  you paste a key.
- **Tested on.** The program is tested automatically on Windows and Linux with a sample portfolio, and has run for
  real against accounts at two large US brokers. Other brokers go through the same SnapTrade calls but are untested.
- The installer is not code-signed.

## License

MIT. See [LICENSE](LICENSE).

Built by Connor Aherne, assisted by Agentic Intelligence. More at [connoraherne.com](https://connoraherne.com).
