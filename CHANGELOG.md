# Changes

## 1.0.8

- **Basis on your phone.** Put Basis on your phone's Home Screen like an app, with alerts. Your phone opens the Basis on your computer through Tailscale, a free app that links your own devices privately, at a secure address only your devices can open. Data and settings, Basis on your phone, walks you through it one step at a time: Tailscale on the computer, Tailscale on the phone (codes to scan for the App Store and Google Play), the address, opening it on the phone and adding it to the Home Screen (with a code to scan), and alerts. Each step checks itself off as you finish it.
- **Basis Server Mode.** On Windows, keeps the computer awake while it's plugged in, stops Windows Update from restarting it on its own while you're signed in, starts Basis when you sign in and keeps it running after you close its window. Turning it on asks Windows for permission once, and turning it off puts every setting back. Your phone gets an alert when the computer shuts down, goes to sleep or gets unplugged, and again when Basis is back.
- **Basis for home servers.** A new download for a Linux computer that's always on (a home server, a Raspberry Pi, an old laptop): `install.sh` installs Basis, runs it as a service from boot, sets up Tailscale and the address, and prints a code to scan with your phone. The best way to use Basis on a phone.
- **Phone alerts with nothing extra to install.** The encryption web push needs now comes with Basis in plain Python, so the Windows program and home servers can send phone alerts.
- **Time decay tracker.** Under every option you sold on the Options page, a bar shows how much of its time value has paid out so far. Basis follows the share price every 5 minutes from your sale and adds up what the passing time took off, so a stock that ran toward the strike (which adds time value the sale never had) doesn't hide what you've already earned. Click the bar for the contract's time value from your sale to expiry, and the rest of the way if the price holds. Time only counts while the market is open, so weekends don't show decay that never happens.
- **When to roll.** A covered call in the money shows when rolling it pays the most. At the same strike a roll pays the later call's time value minus this one's, and this one's falls faster as expiry nears, so the credit grows until the two fall at the same pace. Basis projects both at today's price, shades the roll window and says what a 5% move either way would do to the credit. How easily the two contracts trade sets the window: when their bid/ask spreads are wide or few are open, it opens sooner and ends earlier (as early as the day before expiry), so there's time to work the order. With a dividend going ex before expiry, the window ends the day before.
- **Your roll price.** Every roll comes with the price to name in your broker's roll order: Credit or Debit, a starting limit between the middle and the natural price (further toward natural the thinner the market), and how far to walk it if it doesn't fill.
- **Where to roll.** Every expiry up to four months out, at the same strike and at the highest strike any later call pays a credit for, with what each pays a week as a share of the strike. The pick is the nearest expiry that meets the low end of your weekly target; when next week doesn't, Basis says so and goes further out, and when nothing does it says letting the shares go may be the better trade.
- **Roll alerts.** An alert (phone or computer) when a covered call in the money reaches its roll window, with the price to name. Switch it off with the other alerts.
- **A weekly premium goal.** With a margin loan, the Options page sets a goal for each week: sell at least as much option premium as the loan costs, the larger of what today's loan costs a week at its rate and the average week of your last three months of interest charges (or an amount you set). It shows the week so far (what selling calls and puts brought in, less buying any back, so a call sold in the morning that expired that afternoon counts), what the calls still due this week would add at today's prices, and the last 13 weeks against the goal. The Income page tracks it too.
- **Your call rhythm.** Every holding with 100 shares or more gets a rhythm from its own expiry calendar: Friday weeklies sell on Monday; a fund with calls every weekday sells each morning for that afternoon; a stock with Monday, Wednesday and Friday expiries sells Monday for that afternoon, Tuesday for Wednesday and Thursday for Friday. Calls due today lists each one with the highest strike that pays your weekly target and its share of the goal, at under a 30% chance of being called, and a check marks each day you sold one.
- **Calls due, each morning.** An alert at 9:45 (Eastern) on trading days lists the calls due on your rhythm with their strikes and prices, and where the week stands against the goal. The Monday menu alert carries the week's goal too.
- **Income, dividends first.** The Income page leads with dividends: what the next 12 months and the next 30 days pay, dividend growth, the months ahead, what came in, coming payments and each holding. Dividends, option premium and margin interest together follow under All income, with the premium goal.
- The weekly review counts option premium as sales less buy-backs, so calls opened and closed inside the week count.
- **Crystal Ball: the 200-week average.** A new chart lines up every weekly close since May 2014 against Bitcoin's 200-week average, shades the weeks under it and marks the deepest, and the reading says how rare today is: how many weekly closes were lower, when, and where today ranks. The 50, 100 and 200-week averages are now worked out from weekly closes the way most charts draw them, and the 50 and 100-week averages are new layers on the cycle chart.
- Keeping your shares is remembered: on the Options page, clicking Keep the shares when it was already picked used to clear the answer, so Basis asked again. And once you roll a call you said to keep, the call you rolled into keeps the answer.
- Option trades moved into the Options tab as its Trading page (Selling and Trading along the top), so the sidebar has one entry for options. Its old address still opens it.
- The Margin page no longer shows a stray "null" under Recalibrate, and says the loan comes from your broker through SnapTrade instead of naming Robinhood.

## 1.0.7

- **Overnight estimates.** While stock prices are paused (8 PM to 4 AM ET, weekends, holidays), every holding is estimated from S&P 500, Nasdaq-100 and Russell 2000 futures, Bitcoin and Ether, based on how it has moved with them over the past year. Bitcoin treasury companies follow Bitcoin, Ether treasuries follow Ether.
- **It all keeps moving.** Net worth, the margin buffer, Positions and the Live chart use the estimate, marked Estimate or Partial estimate until real prices are back. Switch it off in Data and settings.
- **Stock analysis.** Look up any stock, fund or coin and Basis pulls everything Yahoo has on it, then grades it A to F the Basis way: return against VOO and M2, forward P/E, growth for the price, value against its own past, and price against its doom-era value and euphoria target, worked out from every era of doom and euphoria since 2010. Your holdings and Doom watch list are graded in the background. It's in the sidebar, and the search box opens it for anything you don't hold.
- **Congress and insiders.** Every trade members of Congress report (Capitol Trades) and every open-market trade a company's own insiders make (SEC Form 4, via Yahoo), on each stock's analysis: who bought and sold, at what price, and how it has done since against VOO. Click a member for all their trades. Follow the ones you trust and their buys count double in a new Congress and insiders grade. The Doom dashboard says when Congress or insiders are buying a dip.
- **Congress, straight from the filings.** If Capitol Trades stops answering, Basis reads the reports themselves from the House Clerk and the Senate's disclosure site instead, so new trades keep coming in. Reports filed on paper are scanned images and are skipped. Once Capitol Trades is back, its copy of each report takes over.
- **More members followed.** Until you pick your own, you follow Nancy Pelosi and 12 more members of Congress with some of the highest returns in Unusual Whales' 2024 and 2025 Congress trading reports, so their buys count double in the Congress and insiders grade. Unfollow any of them on their page.
- **Crystal Ball.** For anyone following Bitcoin (switch it on in Data and settings): where Bitcoin is in its four-year cycle, from the last peak to the next, the same page as bitcoin.connoraherne.com/crystal-ball. Realized and terminal price, the power law, the Rainbow chart, the halving clock, mining and more each take a guess at the bottom and the next top; the chart shows the eras they agree on and one path to the top, and each guess shows how it did on past cycles.
- **Getting shares back.** With Selling options on, when a covered call takes your shares Basis asks once (a pop-up, and a phone alert if you have them on) whether you want them back. Say yes and each week's menu pitches cash-secured puts on that stock, at or under the price the shares went for, until one is assigned and they're back. Each stock can be set to any strike (back in no matter what) or a ceiling you pick. The Options page tracks each one: the premium collected while you wait, how many shares are back, the round trip once it's done, and a record of past ones.
- **Keep your shares: rolls.** In a covered call's last two days in the money, Basis asks whether you want to keep the shares. Keep them and it pitches rolls priced from the live chain: up and out for a credit, the same strike later, or over today's price. Let them go and it won't ask about getting them back.
- **Wash sale warnings.** Shares called away at a loss start a 30-day window; the buy-back plan says when getting them back would make it a wash sale and offers a put that expires after the window. Every wash sale term has a (?) that explains it.
- **Puts you can afford.** Every put the menu pitches is sized to one account: its cash (after cash already holding open puts) in a cash account or IRA, or its margin buffer over your margin alert line in a margin account, never past the buying power your broker reports.
- **Option prices you can actually get.** A contract nobody bids on is left out of the menu instead of priced from a runaway implied volatility, a wide spread counts the bid instead of the middle, and with the market closed estimates use the volatility near the money. Every row shows its expiry date.
- **Taxes.** A new page with this year's federal and state tax on your investing, worked out live from your brokers' activity: short and long-term gains lot by lot, options (index options 60/40), wash sales across accounts, qualified and ordinary dividends, interest, the $3,000 loss limit and carryover, the 0/15/20% rates, the 3.8% NIIT, New Jersey or Alabama (or a flat rate for any state), and the safe harbor for estimated payments. Add your wages, business profit and what you've paid and it becomes your whole bill, with self-employment tax, the QBI deduction, IRA and SEP or solo 401(k) contributions, margin interest as investment interest (with the Form 4952 election when it helps), charity without itemizing from 2026, the foreign tax credit and the Saver's Credit. Ways to pay less prices every move by working the return again with it done: losses to take in the order to take them, with a running total that shows where this year's savings stop (coins first, since the wash sale rule doesn't cover them, and holdings whose wash sales are holding back a loss); long-term gains that fit in the 0% band, to sell and buy straight back; gains about to turn long-term; a traditional IRA, the Saver's Credit and a business retirement plan, each with its deadline; IRA money over the limit; what selling options in taxable accounts cost against a Roth; index options in place of ETF options; trader tax status; and the January estimate.
- **Briefing.** A new page with the week's news on the market and on what you own, pulled every three hours from free sources with no keys (Yahoo Finance, Google News, Nasdaq and Seeking Alpha for each holding; CNBC, the Wall Street Journal, MarketWatch, Investing.com, Nasdaq and Google News for the market). The market's biggest story sits on top, with a second and third only when they come close, and the same story is never there twice. Below it, the latest on your positions, ranked by what happened (earnings, guidance, deals, lawsuits, upgrades and downgrades, big moves, not lists, opinion pieces, fund filings or law-firm ads) and by how much of your money the stock is, so on an even match your bigger holding wins. Every story has its picture, its opening lines and the outlets that also ran it, and opens the article itself. The S&P 500, Nasdaq, Dow, Russell 2000, VIX, 10-year yield, oil and Bitcoin sit across the top.
- **What to sell first.** On the Margin page: pick a goal (a fall the account can take before a margin call, a cushion, a leverage, or cash to raise) and Basis lists the sales that reach it, the weakest-graded holdings first, then the ones that cost the least tax for each dollar of cushion they free. Each sale shows the shares and lots, what it brings in, the cushion it frees, its tax this year and where the goal stands after it; the last one is only as many shares as the goal needs. Shares under covered calls are left out.
- **Weekly review.** A new page for each week: your return against the S&P 500, the Nasdaq-100 and M2 (money put in or taken out isn't counted as a gain), day by day, the holdings that helped and hurt, option premium, dividends and margin interest, the cushion and loan from start to end, the week's top stories and what is coming. On Monday at 9:45 (Eastern) a phone alert sums up the week just ended, with the options menu in the same message.
- **Same money, somewhere else.** The weekly review now shows dollars beside every percent: what your money at the start (and anything you put in) would have made all in the S&P 500, all in the Nasdaq-100, or in a hypothetical M2 fund, and how far ahead or behind you are. M2 is shown for what it is: what your dollars needed to make just to keep their share of all dollars, with your real gain (or shortfall) after it.
- **Last week, once.** The weekly review moved to the bottom of the sidebar. When a week ends, Home shows a small card with how it went until you open the review or dismiss it.
- **Basis Advising.** Analysis is now Basis Advising: the report card, your returns and risk against VOO, QQQM and M2, and what you hold, with a not-financial-advice note at the bottom. Turn on its reads in Data and settings for common-sense takes on your own accounts: the same money in the S&P 500, the Nasdaq-100 and a hypothetical M2 fund over 12 months, 3 years and all your history; each account against the S&P 500; and what stands out (trailing the index, losing ground to M2, leverage against past crashes, one big bet, weak grades, idle cash, margin interest). Try a different mix moves part of your portfolio into Bitcoin, the S&P 500, the Nasdaq-100 or cash and replays your own history.
- **A calmer sidebar.** Briefing sits next to Market, and the weekly review with Activity at the bottom.
- **News alerts.** An alert (phone or computer) when real news (earnings, guidance, a deal, a lawsuit, a rating change, a big move) lands on one of your 10 largest holdings, three a day at most. It opens the Briefing at that stock's stories, and the holding sheet and stock analysis now show the same ranked stories. While alerts are on, the Briefing pulls every hour on weekdays.
- **Option trades.** Turn on Trading options (Data and settings, separate from Selling options) for a new page of Bollinger band setups on what you hold: a call when a stock or fund falls below its lower band, a put when one jumps above its upper band, telling a stretch after a run apart from a breakout out of a quiet stretch. Each setup shows its chart with the bands, a contract to buy from the live chain, when to sell (at the middle band or after 10 trading days), what it would be worth either way, and how that kind of setup has done on your own holdings since 2010, worked out again each week. Setups whose kind made money in testing come first, and can send a phone alert near the close.
- **Bollinger band picks.** With Selling options on, the weekly menu adds a closer covered call (about 0.40 delta) when a stock is above its upper band, and a closer cash-secured put when a stock on your list is below its lower band and over its 200-day average, each with how often that sale was assigned in testing against other weeks.
- **What's new.** After each update a window lists what changed, each with a button straight to it. Data and settings, About, opens it again.
- **Notifications on your computer.** The bell at the top (or Data and settings, Notifications) shows Basis's alerts as notifications while it's open: the weekly review, big news, a thin margin cushion and the rest.
- **Other currencies and countries.** Cash, trades and stocks in Canadian dollars, or any currency, count in US dollars at each day's rate. Basis reads your country from your brokerage (or pick it in Data and settings); outside the US the Taxes page and the tax column step aside, and in Canada the wash sale line is the superficial loss rule.
- **Margin, only if you use it.** A Margin switch in Data and settings, on by itself when your brokerage says an account uses margin (or it owes a loan). On, it lists what Basis reads from the broker and what it still needs: which accounts borrow, the interest rate, each stock's maintenance rate, the alert line. Off, the loan, leverage, margin buffer, liquidation line, Margin page and margin alerts leave every page.
- **Your broker's margin rates.** Paste the positions table from your broker's margin screen into Data and settings and Basis uses each stock's own maintenance rate. Rates entered with a total now calibrate only the holdings still without one.
- **Phone alerts on iPhone.** Apple turned away every alert Basis sent; they now go through.
- **Sort any table.** Click a column heading to sort by it, highest first. Click again for lowest first, and once more to put it back. Every table, the Customize chat's included.

## 1.0.6

- **Liquidation line.** On the Doom dashboard: how far the S&P 500 would have to fall before a margin call, and before the loan passes everything you hold, against every big crash since 1987.
- **War chest.** Also on the Doom dashboard: cash plus the margin room you could safely use in a crash, and how fast it shrinks as prices fall. It leads the page when no doom cycle is on.
- **Euphoria dashboard.** The Doom score's mirror: how hard greed is pushing prices up, today against past market tops and your own highs, and what came after. It's in the sidebar under Doom.
- **Wealth rank.** A Home card with where your balance ranks among SnapTrade members, from SnapTrade's own figure. SnapTrade updates it once a month.

## 1.0.5

- **Options dashboard.** The Options page is one dashboard now: open contracts, this week's menu, and every contract you've closed by month, by how it ended and by stock (that part moved over from Analysis).
- **Wheel trades.** Your broker counts an assigned put's premium as profit, even when the shares it hands you are worth less. Wheel trades follow those shares to the end: the put, the calls you sold on them, dividends, and what the shares did until they're sold or called away.
- **Selling options switch.** Data and settings, Settings, Selling options. Off by default. Turn it on if you sell covered calls or cash-secured puts to get the weekly menu, wheel trades, and your premium in the income projection.
- **Option income is premium only.** Income counts what selling contracts brought in. Contracts you buy and sell again are trading, like stock sales, and live in the Options record.
- **Settings, in order.** Data and settings goes settings first, then accounts, then your data, with buttons up top to jump around. Brokerage syncs no longer flood the uploads list, and long lists show a few rows until you open them.
- **Phone guide.** Only shows on a copy you run on a home server, now with steps for iPhone and Android.

## 1.0.4

- **Account switches.** Turn any account off in Data and settings, Accounts, and Basis acts like it isn't there. It keeps syncing in the background, so turning it back on brings it straight back.
- **Update pop-up.** New versions now pop up in the top right. Close it with the X and it stays gone until the next one.
- **How it works, on every section.** Hover or tap the ? next to a section title for the method behind the numbers, including when the Doom dashboard says to buy.
- **Glory Days Net Worth.** The new name for Glory Days Worth. It always measured net worth; now the name says so.
- **Prices paused.** Yahoo's stock prices run 4 AM to 8 PM Eastern on weekdays. Outside that window the top bar and the Live chart say so, because overnight trading (like Robinhood's 24 Hour Market) can still move your broker's balance.

## 1.0.3

- History for a brokerage linked just before the first sync: SnapTrade lists the holdings at once but gathers the
  history over a few minutes. The first sync now waits for it (or you can go on without waiting), and an account
  SnapTrade is still loading is read again every few minutes until it is done, with a note on the home page meanwhile.
- Share counts the history does not explain become holdings from before the history starts, at the broker's cost,
  instead of appearing as bought on the day Basis was installed. A trade made just before that, whose row SnapTrade
  delivers a day later, is taken back off once its row arrives.
- Sectors, dividends and all-time highs are read during the first sync, not hours later, and a new holding gets its
  price history, sector and dividends as soon as it appears.
- Holdings that only the broker's share count knows about get their price history in charts and correlations.
- Copies set up with 1.0.1 or 1.0.2 read every account's history once more after this update and match share counts
  again on the whole history.
- Faster: the model builds about a quarter faster, pages never wait for the rebuild after new prices, a loading screen
  shows while Basis opens, and "Updating" shows in the top bar whenever something takes a moment.

## 1.0.2

- Fixed the first sync stopping with "bad parameter or other API misuse": two SnapTrade syncs could write at once.
  Only one runs at a time now, each account's history is saved in one step (much faster on Windows), and the
  background sync waits until the first one is done.
- An earlier first sync cut short could leave out an account's older history. Each copy reads every account's
  history once more after this update; if that fills a gap, the account's share counts are matched again.
- The welcome page shows progress while it downloads price history, and its SnapTrade steps point to Build, then
  API Keys in the SnapTrade dashboard.

## 1.0.1

- The credit in Data and settings links to connoraherne.com.

## 1.0.0

First public version.

- The desktop program for Windows: installer, its own window, a welcome page that sets up SnapTrade.
- Everything measured against M2, the Doom score and Doom dashboard, the Assets dashboard with Glory Days Worth,
  leverage, the margin estimate, the weekly options menu, hide-amounts.
- Bitcoin and crypto holdings grouped apart from Technology, with treasury companies found on their own.
- The Customize chat (optional): Claude Code edits the program for you, with diffs, undo and a safe restart.
- Updates from GitHub releases, with a switch to turn checking off.
