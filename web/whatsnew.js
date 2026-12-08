// What's new: the window that opens once after an update (app.js openWhatsNew). One entry per release, newest
// first, written for the person using Basis: what each new thing does in a sentence or two, and where to find it.
//
// An item: title, text, and one way in:
//   href   a page to open ('/briefing'), with label for the button
//   card   a card in Data and settings to scroll to (its title), with label
//   on     a switch (a model flag such as 'crystal_on'): off, the button goes to `card` to turn it on; on, to `href`
//   act    'notify' turns on desktop notifications from the window itself
//   site   an outside page, shown as a second, quieter link
//   need   only for some: 'sells_options', 'margin' (a margin account), 'us' (country United States), 'notify'
//          (the browser can show notifications), 'desktop' (the program, not a server copy), 'servermode' (Windows)
// small: one-line changes listed at the bottom, no buttons.
export const NOTES = {
  '1.0.8': {
    from: '1.0.7',
    groups: [
      {
        title: 'Switch on what you use',
        items: [
          { title: 'Bitcoin tab', on: 'bitcoin_on', card: 'Bitcoin tab', href: '/bitcoin', label: 'Check out the Bitcoin tab',
            text: 'Every sat you hold, as coins, in spot funds like IBIT and through companies like Strategy, with your stack over time, a buying guide, the Crystal Ball\u2019s next top in your sats and covered calls on the bitcoin you hold in shares.' },
          { title: 'Features, in one place', card: 'Selling options', label: 'Check out Features',
            text: 'Data and settings opens with every switch together: Selling options, Trading options, Margin, Overnight estimates, the Bitcoin tab, the Crystal Ball, Congress trades and Basis Advising reads.' },
          { title: 'Pages in the menu', card: 'Pages in the menu', label: 'Choose your pages',
            text: 'Untick pages you don\u2019t use to take them out of the menu. Congress trades has a switch of its own now too.' },
        ],
      },
      {
        title: 'On your phone',
        items: [
          { title: 'Basis on your phone', card: 'Basis on your phone', label: 'Set it up', need: 'desktop',
            text: 'Put Basis on your phone’s Home Screen like an app, with alerts. Basis walks you through it one step at a time, with codes to scan, using Tailscale, a free app that links your own devices privately.' },
          { title: 'Basis Server Mode', card: 'Basis Server Mode', label: 'Check out Server Mode', need: 'servermode',
            text: 'Keeps this computer awake and Basis running for your phone, and tells your phone when the computer shuts down, sleeps or gets unplugged, and when Basis is back.' },
          { title: 'Basis for home servers', card: 'Basis on your phone', label: 'Check it out', need: 'desktop',
            site: ['github.com/Connor-03/Basis', 'https://github.com/Connor-03/Basis#basis-for-home-servers'],
            text: 'A download for a Linux computer that’s always on, like a home server or a Raspberry Pi: one command installs it, runs it day and night and gives your phone its address.' },
        ],
      },
      {
        title: 'Covered calls',
        items: [
          { title: 'Time decay tracker', href: '/options', label: 'Check out your open contracts', need: 'sells_options',
            text: 'Under every option you sold, how much of its time value has paid out so far, worked out from the share price every 5 minutes since your sale. Click it for its time value from the sale to expiry.' },
          { title: 'When to roll', href: '/options', label: 'Check out the Options page', need: 'sells_options',
            text: 'A covered call in the money shows when rolling it pays the most: once most of its time value has paid out, while the later call still has all of its own. Thinly traded contracts get a wider window, with time to get filled.' },
          { title: 'Your roll price', href: '/options', label: 'Check out the Options page', need: 'sells_options',
            text: 'Every roll comes with the price to name in your broker’s roll order: Credit or Debit, where to start, and how far to walk it if it doesn’t fill.' },
          { title: 'Where to roll', href: '/options', label: 'Check out the Options page', need: 'sells_options',
            text: 'Every expiry up to four months out, with what each roll pays a week. Basis picks the nearest that meets your weekly target, and goes further out when next week doesn’t.' },
          { title: 'Roll alerts', card: 'Notifications', label: 'Choose your alerts', need: 'sells_options',
            text: 'An alert when a covered call in the money reaches its roll window, with the price to name.' },
          { title: 'A weekly premium goal', href: '/options', label: 'Check out your goal', need: 'sells_options',
            text: 'Sell at least as much premium each week as your margin loan costs. The Options and Income pages show the week so far, what the calls still due would add, and the last 13 weeks against it.' },
          { title: 'Orders for the open', href: '/options', label: 'Check out tonight\u2019s orders', need: 'sells_options',
            text: 'Limit orders to place the night before, so your calls sell at the open while you sleep: priced from the opening price Basis expects and each contract\u2019s own volatility, with a record of how they did each morning. An alert sends them at the hour you pick.' },
          { title: 'Your call rhythm', href: '/options', label: 'Check out what\u2019s due', need: 'sells_options',
            text: 'Each holding sells calls on its own expiry calendar: Friday weeklies on Monday, daily expiries each morning. Calls due today lists the strikes, and an alert at 9:45 each trading morning says what\u2019s due.' },
        ],
      },
    ],
    small: [
      'Spot Bitcoin and Ether funds like IBIT are estimated overnight from their 4 PM close moved by the coin since, not from a thin after-hours trade. Home and Positions read estimates every minute.',
      'Income leads with dividends; dividends, option premium and margin interest together follow under All income.',
      'Crypto Fear & Greed from CoinMarketCap beside alternative.me\u2019s, in the Doom and Euphoria scores and on the Crystal Ball.',
      'Crystal Ball: scroll to zoom, drag to pan through all of Bitcoin\u2019s history, a live price from Coinbase, and true lows and highs from its hourly candles.',
      'Crystal Ball: the bottom call (the window it locked against the low since), its reading as six tiles, overlay switches with each line labeled on the chart, and a log or linear price axis.',
      'Crystal Ball: a 200-week average chart, every weekly close since 2014 against it, with how rare today’s reading is. The 50 and 100-week averages are new layers.',
      'Option trades moved into the Options tab, as its Trading page, so the sidebar has one entry for options.',
      'Saying you’ll keep the shares under a covered call is remembered, and carries to the call you roll into.',
      'The Margin page no longer shows a stray “null”, and says your loan comes from your broker.',
    ],
  },
  '1.0.7': {
    from: '1.0.6',
    groups: [
      {
        title: 'New pages',
        items: [
          { title: 'Briefing', href: '/briefing', label: 'Check out the Briefing',
            text: 'The week’s news on the market and on what you own, ranked by how much it matters and how much of your money it touches. Pulled every few hours from free sources.' },
          { title: 'Weekly review', href: '/week', label: 'Check out last week',
            text: 'Every week in dollars against the S&P 500, the Nasdaq-100 and a hypothetical M2 fund: what the same money would have made elsewhere, the holdings that helped and hurt, and your margin cushion from start to end. Home shows it once when a week ends.' },
          { title: 'Basis Advising', href: '/advice', label: 'Check out Basis Advising',
            text: 'Analysis is now Basis Advising: your report card and your returns against VOO, QQQM and M2. Turn on its reads for common-sense takes on your own accounts and a place to try other mixes on your own history, like adding Bitcoin.' },
          { title: 'Stock analysis', href: '/stock', label: 'Look one up',
            text: 'Any stock, fund or coin, graded A to F against VOO and M2, with its doom-era value, its euphoria target, and what members of Congress and company insiders have traded in it.' },
          { title: 'Taxes', href: '/tax', label: 'Check out your taxes', need: 'us',
            text: 'This year’s federal and state tax on your investing, worked out live from your brokers, and every move that would lower it: losses to take before the year ends, gains at 0%, retirement account room. An estimate, not tax advice.' },
          { title: 'Crystal Ball', on: 'crystal_on', href: '/crystal', card: 'Crystal Ball', label: 'Check out the Crystal Ball',
            site: ['bitcoin.connoraherne.com/crystal-ball', 'https://bitcoin.connoraherne.com/crystal-ball/'],
            text: 'For anyone following Bitcoin: where it is in its four-year cycle, where models put this cycle’s bottom and the next top, and how each model did on past cycles.' },
        ],
      },
      {
        title: 'Options',
        items: [
          { title: 'Getting shares back', href: '/options', label: 'Check out the Options page', need: 'sells_options',
            text: 'When a covered call takes your shares, Basis asks whether you want them back and pitches puts to get them. In a call’s last two days in the money, it offers rolls to keep them.' },
          { title: 'Puts you can afford', href: '/options', label: 'Check out this week’s menu', need: 'sells_options',
            text: 'Every put on the menu is sized to what one account can secure. Contracts nobody bids on are left out, and a wide spread counts the bid, not the middle.' },
          { title: 'Bollinger band picks', href: '/options', label: 'Check out the menu', need: 'sells_options',
            text: 'A closer covered call when a stock runs above its upper band, and a closer put when one on your list falls below its lower band while still above its 200-day average.' },
          { title: 'Option trades', on: 'trades_options', href: '/trade', card: 'Trading options', label: 'Check out Option trades',
            text: 'If you buy calls and puts to trade: Bollinger band setups on what you hold, a call after a fall below the lower band and a put after a jump above the upper one, with how each kind has tested on your own stocks.' },
        ],
      },
      {
        title: 'Margin and money',
        items: [
          { title: 'What to sell first', href: '/risk', label: 'Check out the Margin page', need: 'margin',
            text: 'Pick a goal, like a fall your account can take before a margin call, and Basis lists the sales that reach it, weakest-graded holdings first.' },
          { title: 'Margin, only if you use it', card: 'Margin', label: 'Check your margin setting',
            text: 'Basis turns margin on when your brokerage says an account uses it, then lists what it still needs from you, like your interest rate. Switched off, the loan, leverage, buffer and margin call math leave every page.' },
          { title: 'Your broker’s margin rates', card: 'Margin rates per stock', label: 'Paste yours', need: 'margin',
            text: 'Paste the positions table from your broker’s margin screen and Basis uses each stock’s own maintenance rate (25% for most, up to 100%), not one rate for all.' },
          { title: 'Overnight estimates', href: '/', label: 'Check out Home',
            text: 'While stock prices are paused, every holding is estimated from futures, Bitcoin and Ether, so your net worth keeps moving overnight and on weekends, marked Estimate.' },
          { title: 'Other currencies and countries', card: 'Country', label: 'Check your country',
            text: 'Cash, trades and stocks in Canadian dollars, or any currency, count in US dollars at each day’s rate. Basis reads your country from your brokerage; outside the US, the US tax pages step aside.' },
        ],
      },
      {
        title: 'Alerts',
        items: [
          { title: 'Notifications on this computer', act: 'notify', need: 'notify', card: 'Notifications', label: 'Turn on notifications',
            text: 'Basis can show its alerts as notifications while it is open: last week’s review, big news on your largest holdings, a thin margin cushion. The bell at the top turns them on and off.' },
          { title: 'News alerts', card: 'Notifications', label: 'Choose your alerts',
            text: 'Real news on one of your 10 largest holdings, three a day at most: earnings, guidance, a deal, a lawsuit, a rating change, a big move. It opens that stock’s stories in the Briefing.' },
        ],
      },
    ],
    small: [
      'Click any column heading to sort a table by it.',
      'A calmer sidebar: Briefing beside Market, the weekly review at the bottom.',
      'Phone alerts reach iPhones again.',
      'The report card says the date its yearly figures start from.',
      'Congress: you follow Nancy Pelosi and 12 more members with some of the highest returns, until you pick your own.',
      'If Capitol Trades goes down, Congress trades keep coming in from the House and Senate filings themselves.',
    ],
  },
};
