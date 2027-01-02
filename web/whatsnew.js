// What's new: the window that opens once after an update (app.js openWhatsNew). One entry per release, newest
// first, written for the person using Basis: what each new thing does in a sentence or two, and where to find it.
//
// An item: title, text, and one way in:
//   href   a page to open ('/briefing'), with label for the button
//   card   a card in Data and settings to scroll to (its title), with label
//   on     a switch (a model flag such as 'bitcoin_on'): off, the button goes to `card` to turn it on; on, to `href`
//   act    'notify' turns on desktop notifications from the window itself
//   site   an outside page, shown as a second, quieter link
//   need   only for some: 'sells_options', 'margin' (a margin account), 'us' (country United States), 'notify'
//          (the browser can show notifications), 'desktop' (the program, not a server copy), 'servermode' (Windows)
// small: one-line changes listed at the bottom, no buttons.
export const NOTES = {
  '1.0.11': {
    from: '1.0.10',
    groups: [
      {
        title: 'New',
        items: [
          { title: 'ChatGPT, Google and Grok in Customize', href: '/customize', label: 'Pick one',
            text: 'The chat that changes Basis for you now works with Codex on your ChatGPT account, Antigravity on your Google account and Grok Build, next to Claude Code. Sign in to the one you already use.' },
        ],
      },
    ],
    small: ['The setup has a Sign in button for each of them, so there is no terminal to open once it is installed.'],
  },
  '1.0.10': {
    from: '1.0.9',
    groups: [],
    small: [
      'Fixed what a stock was worth after a split when Basis had no market price for it and used your own trades instead. A 10-for-1 split could make the holding look ten times too big in your totals and charts.',
    ],
  },
  '1.0.9': {
    from: '1.0.8',
    groups: [
      {
        title: 'A simpler Basis',
        items: [
          { title: 'Experimental features moved out', href: '/settings?view=upgrade', label: 'See Basis Premium',
            text: 'This update simplifies Basis and takes out its experimental features: the Crystal Ball, the war chest, Option trades, Congress trades, wheel trades, when to roll, getting shares back, the weekly premium goal, What to sell first and the dip ranking. They are in Basis Premium now, which is still being worked on and isn\u2019t for sale yet. What you saved for them stays on your computer.' },
          { title: 'A menu that stays', card: 'Pages in the menu', label: 'Choose your pages',
            text: 'One entry for each subject on the left, and the pages that belong together as tabs across the top. On a phone the ones you use most are at the bottom.' },
        ],
      },
      {
        title: 'New',
        items: [
          { title: 'Stock finder', href: '/finder', label: 'Find a stock',
            text: 'Every company on a US exchange worth $100 million or more, about 4,500. Pick the kinds of companies you know, sort them, and compare up to four side by side.' },
          { title: 'Buyability', href: '/doom', label: 'See it on Doom',
            text: 'How far the S&P 500 is under its high, 0 to 100, beside the Doom score. It is for extra money only, never borrowed money.' },
          { title: 'Your Bitcoin wallet', card: 'Upload a statement', label: 'Upload it',
            text: 'Upload a Sparrow wallet CSV to include its coins in your stack and net worth. Basis keeps the file on the computer running Basis.' },
        ],
      },
    ],
    small: [
      'Fidelity accounts no longer show their cash twice.',
      'A stock split counts once, and old prices follow a split or a dividend, so past values and the VOO and QQQM lines are right.',
      'The Margin page counts the cash in the account.',
      'Contracts show up the day you trade them.',
      'Doom and Euphoria scores use only what was known at the time, so some past eras changed.',
    ],
  },
  '1.0.8': {
    from: '1.0.7',
    groups: [
      {
        title: 'Switch on what you use',
        items: [
          { title: 'Bitcoin tab', on: 'bitcoin_on', card: 'Bitcoin tab', href: '/bitcoin', label: 'Check out the Bitcoin tab',
            text: 'Every sat you hold, as coins, in spot funds like IBIT and through companies like Strategy, with your stack over time and covered calls on the bitcoin you hold in shares.' },
          { title: 'Features, in one place', card: 'Selling options', label: 'Check out Features',
            text: 'Data and settings opens with every switch together: Selling options, Margin, Overnight estimates, the Bitcoin tab and Basis Advising reads.' },
          { title: 'Pages in the menu', card: 'Pages in the menu', label: 'Choose your pages',
            text: 'Untick pages you don\u2019t use to take them out of the menu.' },
        ],
      },
      {
        title: 'On your phone',
        items: [
          { title: 'Basis on your phone', card: 'Basis on your phone', label: 'Set it up', need: 'desktop',
            text: 'Set up a private Tailscale address and add Basis to your Home Screen. Check which devices your Tailscale rules allow.' },
          { title: 'Basis Server Mode', card: 'Basis Server Mode', label: 'Check out Server Mode', need: 'servermode',
            text: 'Keeps this computer awake and Basis running for your phone, and tells your phone when the computer shuts down, sleeps or gets unplugged, and when Basis is back.' },
          { title: 'Basis for home servers', card: 'Basis on your phone', label: 'Check it out', need: 'desktop',
            site: ['github.com/Connor-03/Basis', 'https://github.com/Connor-03/Basis#basis-for-home-servers'],
            text: 'The Linux installer keeps Basis running on your home server. You can also set up phone access.' },
        ],
      },
    ],
    small: [
      'Spot Bitcoin and Ether funds like IBIT are estimated overnight from their 4 PM close moved by the coin since, not from a thin after-hours trade. Home and Positions read estimates every minute.',
      'Income leads with dividends; dividends, option premium and margin interest together follow under All income.',
      'Crypto Fear & Greed from CoinMarketCap beside alternative.me\u2019s, in the Doom and Euphoria scores.',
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
            text: 'Any stock, fund or coin, graded A to F against VOO and M2, with its doom-era value, its euphoria target, and what company insiders have traded in it.' },
          { title: 'Taxes', href: '/tax', label: 'Check out your taxes', need: 'us',
            text: 'This year’s federal and state tax on your investing, worked out live from your brokers, and every move that would lower it: losses to take before the year ends, gains at 0%, retirement account room. An estimate, not tax advice.' },
        ],
      },
      {
        title: 'Options',
        items: [
          { title: 'Puts you can afford', href: '/options', label: 'Check out this week’s menu', need: 'sells_options',
            text: 'Every put on the menu is sized to what one account can secure. Contracts nobody bids on are left out, and a wide spread counts the bid, not the middle.' },
        ],
      },
      {
        title: 'Margin and money',
        items: [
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
    ],
  },
};
