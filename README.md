# Basis

Basis brings your brokerage accounts into one portfolio on your own computer. It connects through SnapTrade
with read-only access. The dashboard starts with net worth, positions, projected income, total gain and activity.

## Using the dashboard

- Open a number to see the underlying positions, income, performance or activity. Select **Details** below the
  chart for the balance breakdown. Toggle comparison lines using the chart legend.
- Switch between **Holdings**, **Cash flow**, **Assets & risk** and **Market** below the chart.
- The menu on the left has one entry for each subject, and the pages that belong together are tabs across the top.
  On a phone the ones you use most sit at the bottom, and **Menu** opens the rest. Ctrl+K (Command+K on a Mac) goes
  to the symbol search.
- Choose **Edit** next to Portfolio overview to change your four shortcuts, opening panel, chart range and
  comparison benchmark. These choices stay in the current browser. Choose **Data and Settings → Features**
  for optional tools such as margin, selling options and Bitcoin.

## Install (Windows)

1. Download **Basis-Setup.exe** from the [latest release](https://github.com/Connor-03/Basis/releases/latest).
2. Run it. Windows may say it does not recognize the publisher, because the installer is not code-signed: choose
   "More info", then "Run anyway". It installs for your user only and needs no administrator rights.
3. Basis opens in its own window and walks you through three steps: a SnapTrade key, linking a brokerage, and
   (optional) signing in to an AI for the Customize page.

Nothing else to install: Python is bundled, and the program uses only its standard library.

To remove it, uninstall Basis from Windows Settings. If Server Mode is on, allow Windows to restore your previous
settings. If Windows refuses the change, the uninstall stops so you can try again. Your records stay in
`%LOCALAPPDATA%\Basis` until you delete that folder yourself.

## Basis on your phone

Basis listens on this computer only. To use it from another device, the owner must turn on phone access on this
computer. Open **Data and Settings**, choose **Settings**, then **Basis on your phone** and **Set it up**.
The Linux installer also offers this choice. The private address uses [Tailscale](https://tailscale.com) to reach
Basis. The program still listens on `127.0.0.1`. Keep the computer awake and leave Basis running.

Check who can reach the address in Tailscale. Everyone with access can see and edit portfolio data. Basis has no
separate sign-in. Use a private Tailscale network and limit access to devices you trust.

**Basis refuses commands, program changes, updates, Customize and restore from another device by default.**
The owner can allow these on the computer running Basis. Under **Basis on your phone**, turn on **Allow program changes from other devices**. This applies to every device with access. Commands can reach files your user account
can read or change. Turn the switch off again to refuse new requests. Phone setup, this permission, Server Mode
and quitting Basis stay on this computer.

Choose **Stop using a phone** to revoke access. If Tailscale cannot remove the address, Basis still refuses phone
requests. Use **Retry removing the old address** once Tailscale is available again.

On Windows, **Basis Server Mode** keeps the computer awake while plugged in, starts Basis at sign-in and keeps it
running when you close the window. It asks Windows Update to avoid automatic restarts while you are signed in.
Windows may still restart. Windows asks for permission to change or restore settings. If a change fails, use
**Restore settings**. With alerts on, your phone can receive updates when the computer sleeps, shuts down,
loses power or comes back.

## Basis for home servers

You can run Basis on a Linux computer that stays on, such as a home server or a Raspberry Pi.
Download the latest Linux release and run the installer as your normal user.

```
curl -LO https://github.com/Connor-03/Basis/releases/latest/download/Basis-Linux.tar.gz
tar xzf Basis-Linux.tar.gz
cd basis && ./install.sh
```

You need Python 3.11 or newer. The installer puts Basis in `~/.local/share/basis/app` and your data beside it.
It starts Basis with a systemd user service or a cron job at boot. Without either one, use the `start.sh` file
in `~/.local/share/basis` after a reboot.

Phone setup is optional. Answer yes to set up Tailscale and get a QR code. Setup may ask for sudo. Skipping that
step leaves any earlier phone setup unchanged. Follow the sign-in link on the device you are using. To change
phone permissions, open `http://127.0.0.1:8440` on the computer running Basis.

For an older Linux installation, run the new installer once to enable safe restarts and rollback. After that you
can use **Update** on the computer, or on another device with permission. A reinstall saves the previous program
in the backups folder. Run `./install.sh --uninstall` to remove the program and keep your data. Adding `--purge`
also deletes your data and backups.

## What you need

- **A SnapTrade Personal key** (free, up to 20 brokerage connections). In the
  [SnapTrade dashboard](https://dashboard.snaptrade.com/api-key) it is under Build, then API Keys: copy the Client ID
  (it starts with PERS-) and the Consumer Key, and paste them into Basis once. One key can serve more than one copy of
  Basis. Basis asks SnapTrade for read-only access: it cannot trade or move money. Read the note on SnapTrade's terms
  under Limits below.
- **At least one brokerage linked through SnapTrade.** Without one there is nothing to show.
- **Optional: Claude Code, Codex, Antigravity or Grok Build**, for the Customize page.

## What it shows

- Net worth, gain, assets, margin loan and leverage, with returns by period against M2, VOO and QQQM on the same
  deposits.
- Positions with cost basis (FIFO lots), gain, weight, distance from all-time high, and return against M2.
- A margin page: maintenance estimate per holding, buffer, what drop triggers a call, and the loan rate against M2.
- Income: dividends received and projected, interest, and the premium from contracts you sell.
- An Options dashboard: your open contracts and every contract you have closed, by month, by how it ended and by
  stock. Turn on Selling options (Data and Settings) and it adds a weekly menu of covered calls and cash-secured puts
  by rules you set. Every put is sized to what an account can secure.
- Briefing: the week's news on the market and on what you own, from free sources, ranked by how much each story
  matters and how much of your money it touches, every story with its picture and opening lines. Big news on your 10
  largest holdings can come as a phone alert.
- Weekly Review: each week against the S&P 500, the Nasdaq-100 and M2, in percent and in dollars on your own money,
  what moved it, money in and out, the margin cushion, the week's top stories and what is coming, with a Monday alert
  and a card on Home once the week ends.
- Basis Advising (not financial advice): your report card, Sharpe, drawdown and diversification against VOO, QQQM and
  M2, and, opt in, common-sense reads of your accounts against the same money in the S&P 500, the Nasdaq-100 and M2,
  what stands out, and a place to try mixes like adding Bitcoin on your own history.
- Taxes: this year's federal and state tax on your investing, live from your brokers' activity (gains lot by lot,
  options, wash sales, dividends, the safe harbor), and every move that lowers it, priced at your rates: losses to
  take, gains to take at 0%, IRA and business retirement plans, and the deadline for each.
- Market: S&P 500 and Nasdaq-100 valuation, M2, the Doom score and its history.
- The Doom Dashboard, the Euphoria Dashboard, and the Assets Dashboard.
- Stock Analysis: any stock, fund or coin graded A to F against VOO, M2, its own past and every era of doom and euphoria
  since 2010, with a doom-era value (what it would cost if it fell the way it has in eras of doom) and a euphoria
  target (what it would cost in the next euphoric market). Your holdings are graded in the background.
- Insiders: a company's own insiders' open-market trades on every stock, and a grade for them.
- Bitcoin tab (a switch in Data and Settings, off by default): every sat you hold as coins, in spot funds and through
  bitcoin treasury companies (a company's after its debt and preferred stock), Verified from iShares, Strategy and
  Twenty One where they publish it, else Calculated; your stack over time, what a whole bitcoin costs
  each way, option income on your bitcoin holdings, and with Selling options on, a ladder of covered calls on the
  bitcoin you hold in shares.
- Wealth rank: where your balance ranks among SnapTrade members, from SnapTrade's own monthly figure.
- Overnight estimates: while stock prices are paused (8 PM to 4 AM Eastern, weekends, holidays), each holding is
  estimated from S&P 500, Nasdaq-100 and Russell 2000 futures, Bitcoin and Ether, the way it has moved with them over
  the last year, so net worth and the margin buffer keep moving, marked as an estimate until real prices are back.
- A button that hides every dollar amount and leaves the percentages, for showing someone your screen.
- A switch per account (Data and Settings, Accounts) that leaves it out of every page as if it did not exist, while it
  keeps syncing in the background.
- Use **Data and Settings → Dashboard** to choose the pages in the menu. Feature switches and alert preferences
  are separate from page visibility.

## Your data

- Basis stores your portfolio on your computer. On Windows the folder is `%LOCALAPPDATA%\Basis`. On Linux the
  default is `~/.local/share/basis`. There is no Basis account or telemetry.
- Valid statement files go in `data/uploads`. Basis moves older statements there from the program folder and
  updates their file references. Undoing an import keeps the original file.
- The SnapTrade key is saved locally and sent to SnapTrade. Windows protects it with your Windows account.
- Phone access and permission to change the program are separate. Both start off. See [Basis on your phone](#basis-on-your-phone).
- It reads public sites and sends them no account details, only the symbols and pages it asks for:
  - Your accounts: SnapTrade.
  - Prices, dividends, option chains, company profiles: Yahoo Finance and Nasdaq. Company filings and insider trades:
    sec.gov.
  - Fear and greed: CNN, alternative.me and CoinMarketCap. Index P/E: multpl.com and worldperatio.com. M2 and meeting
    dates: federalreserve.gov. GDP: fred.stlouisfed.org and bea.gov. Which stocks are in an index: Wikipedia.
  - Bitcoin: Coin Metrics, CoinGecko, strategy.com, ishares.com and twentyonecapital.com.
  - News: Google News, Yahoo, Nasdaq, Seeking Alpha, CNBC, MarketWatch and Investing.com, then each story's own site for
    its picture and opening lines, and parqet.com for company logos.
  - A new version: GitHub, twice a day. You can turn that off in Data and Settings, About.
  - Basis Premium, only after you enter a code: finance.connoraherne.com. It gets a SHA-256 of the code, never the code.
- Only if you use them: phone alerts go through your browser's own push service, encrypted, and Customize talks to
  the AI you picked.

## Check it yourself

Basis is plain source code on your computer, before and after you install it. Open the program folder
(`%LOCALAPPDATA%\Programs\Basis\app`) in Claude Code or another coding agent and ask:

> Read every file in this folder. It is a portfolio dashboard that I am about to give a read-only brokerage key.
> Report anything that sends data anywhere other than SnapTrade and the public market-data sites it names, anything
> that writes a key or account number to a log or a page, any request handler that skips the host and origin checks,
> and anything that runs or downloads code. Give file and line for each finding. Change nothing.

The same prompt is on the welcome page and on the Customize page.

## Customize with an AI (optional)

The Customize page is a chat with Claude Code, Codex, Antigravity or Grok Build running on your computer, on your own account with
them. Ask it to
add a metric, fix a bug or change a color, and it edits the program's files.

- Customize can read and edit program files. Its file rules exclude the data folder. The Commands switch gives it
  the same access as your user account, including access to your data.
- Every change shows its diff and has an Undo button. A change that breaks the program is undone automatically.
- Web lookups are a switch (on by default). Running commands is a switch too, off by default, because a shell on
  your computer is not held to the program folder.
- You can paste screenshots into the chat.

Step 3 of the setup and the Customize page list all four, with how to install each one and a Sign in button that opens its maker's
own page. Basis never sees your password. Claude Code needs a paid Claude plan or a Console account, Codex a ChatGPT account (Plus or
higher), Antigravity any Google account, Grok Build an X or Grok account.

With Commands off, each one is kept out of the data, backup and log folders in its own way: Claude Code, Antigravity and Grok have no
shell and are refused those folders, and Codex runs in its own sandbox, which Basis tries on a dummy file first. That sandbox can still
read other files on some Windows computers. Antigravity can search the web through Google even with Web off.

## Updates

When a new version is released, an Update button appears in the top right. The update copies the current version
aside first and puts it back if the new one does not start. If you changed files yourself, your versions are saved
in a `kept` folder inside the program folder before they are replaced, and the Customize chat can bring your changes
back. To stop Basis from looking for updates, turn it off in Data and Settings, About.

## Basis Premium

This repository is free Basis, and it stays free. Basis Premium is the same program with the experimental tools added, and it
is still being worked on. It isn't for sale yet and its code isn't here. Data and Settings, Upgrade shows what it has and
takes a code if you were given one. Your data stays where it is either way, and you can go back to free Basis from the
same page.

## Run from source

Any system with Python 3.11 or newer:

```
git clone https://github.com/Connor-03/Basis
cd Basis
python -X utf8 basis.pyw
```

`basis.pyw` starts the program on `127.0.0.1` and opens its window. For a source server, run `python server.py`
with a `config.json` beside it containing `{"port": 8440}`. Data stays in the program folder in this mode and
updates are manual. Older configurations keep their port and data. Basis ignores `binds`, `hosts` and `phone_url`.
Use phone setup on the computer to allow access through Tailscale.

Run the offline release checks with `python -B -m unittest discover -s tools -p "test_public*.py"`.
To build a release, use a Git checkout. Only tracked program files are included. Without Git the builder needs
the file list in a shipped `MANIFEST.json`. It stops if neither list is available.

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

Basis uses the [MIT license](LICENSE). IBM Plex Sans and IBM Plex Mono use the
[SIL Open Font License 1.1](web/fonts/OFL.txt).

Built by Connor Aherne, assisted by Agentic Intelligence. More at [connoraherne.com](https://connoraherne.com).
