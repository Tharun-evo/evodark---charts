# News & events on the chart: sources, tags, sentiment rules, sector map

Code: `server/events.py` (fetch + parse), `server/news_impact.py` (tags, sentiment lexicon, sector map),
`web/js/app/events-overlay.js` + `events-math.js` (chart row, badge, popover). Route: `GET /api/events?key=…`.
Tests: `tests/py/test_events.py`, `tests/js/events.test.mjs`. Keep this file in sync with `news_impact.py`.

**Owner rules:** fetched only when a chart opens a symbol (no timers); nothing is invented (every item has its
source and link; a failed source is listed as "Unavailable"); no AI / LLM calls. Every reading is labelled
"Rule-based reading of the headline, not a prediction."

## Sources and limits

| Data | Source | Cache | Limits |
|---|---|---|---|
| Company filings (as news) | NSE `/api/corporate-announcements` (last 365 days) | 5 min | Routine paperwork (trading window, newspaper ads, ESOP allotments, compliance certificates…) is dropped. Title = NSE subject + first 220 chars of the filing summary. |
| Dividend / bonus / split / rights / buyback / demerger | NSE `/api/corporates-corporateActions` | 6 h | Ex-dates as NSE lists them: the last ~20 actions (e.g. RELIANCE back to 2011, INFY back to 2018, so its 2014-15 bonuses are missing). Upcoming ones appear only after the company announces them. |
| Results dates / board meetings | NSE `/api/corporate-board-meetings` | 6 h | Last ~20 meetings; a future results date shows once the board-meeting intimation is filed (usually 1-2 weeks ahead). |
| Headlines | Google News RSS, India edition, last 30 days, filtered to titles that name the company | 5 min | Links go through news.google.com. Publisher times are as Google reports them. |
| Headlines | Yahoo Finance search for `SYMBOL.NS` | 5 min | Very thin for Indian stocks (often empty); only items Yahoo links to `SYMBOL.NS/.BO` are kept. |
| Sector & market headlines | Google News RSS, last 7 days: the sector's queries + "RBI FII Nifty market" | 5 min per sector | General news, not about the stock itself. |
| Sector of the stock | NSE quote API (via `research.py`): basic industry → industry → sector → macro | 6 h | Unknown industries fall back to "Indian market". |

Indices, F&O contracts, BSE-only and global symbols return empty lists.

## Tags (one per headline, first match wins)

`bonus`, `split`, `dividend` (also record date, buyback), `results`, `order`, `deal` (M&A, stake, JV, block /
bulk deals, QIP, rights, preferential issue, fund raising), `rating` (credit ratings, broker targets, upgrades,
downgrades), `regulatory` (SEBI, RBI, courts, NCLT, penalties, notices, probes), `other`.

## Sentiment rules (first match wins)

Negative: fraud / default / insolvency · promoter pledge rose or invoked · ED / tax raid · penalty, notice, ban ·
resignation of CEO / CFO / director · downgrade or target cut · results missed estimates · loss widened / posted ·
profit or revenue fell (the first move word after the metric decides) · order cancelled · promoters sold ·
regulator observations / warning letter · stock fell / hit a low.

Positive: pledge released · upgrade or target raised · results beat · loss narrowed / turned profitable · profit or
revenue grew · order win / letter of award · bonus · buyback · dividend · promoters bought · approval / clearance ·
stock rose / hit a high · expansion / launch.

Neutral: split · fund raising · block / bulk deal · acquisition / merger / JV · demerger / divestment · legal
matter without an outcome · board meeting notice · appointment · anything unmatched.

For results headlines with a percentage, the "What this can mean" line quotes the headline figure.

## Sector map (sector → news queries → drivers)

Each driver has a topic pattern and what an up-move, a down-move or any mention usually means for the sector.
The direction is the move word nearest the topic ("lower crude", "crude surges"). Market-wide drivers apply to
every stock after the sector's own: foreign inflows / outflows, FII buying / selling, RBI rate cut / hike,
Nifty / Sensex up / down, inflation up / down.

| Sector | NSE industry pattern | Queries | Drivers |
|---|---|---|---|
| Banks | `\bbank` | Indian banking sector; RBI policy banks | Interest rates (mixed), bad loans, credit growth, liquidity |
| Finance companies | financial services, finance, NBFC, insurance, AMC… | NBFC sector India; RBI policy NBFC | Interest rates, RBI rules |
| IT services | information technology, IT - software, software | Indian IT services sector; IT services US demand | Rupee (weaker = positive), US demand, visa rules, AI |
| Pharma & healthcare | pharma, healthcare, hospital, biotech | Indian pharma sector; USFDA India pharma | US FDA, rupee, US tariffs, drug price control |
| Oil & gas | oil, gas, petroleum, refiner, energy | crude oil price India; Indian oil and gas sector | Crude (mixed for refiners), refining margins, rupee, windfall tax |
| Paints | paint | paint industry India; crude oil price India | Crude up = negative (input cost), competition |
| Airlines | airline, aviation, airport | Indian aviation sector; jet fuel ATF price India | Crude / ATF up = negative, rupee, air traffic |
| Autos | automobile, auto components, cars, two wheelers, tyres | Indian auto sector sales; auto industry India | Sales, raw materials, EV policy, GST |
| FMCG | FMCG, food, beverages, personal care, tobacco | FMCG sector India; rural demand India | Rural demand / monsoon, input inflation, product taxes |
| Metals & mining | metals, mining, steel, aluminium, copper | steel prices India; metal stocks China demand | Metal prices, China, import duties |
| Cement & building | cement, construction materials | cement prices India; cement sector India | Cement prices, fuel (coal / petcoke), infra spending |
| Real estate | realty, real estate | Indian real estate sector; home loan rates India | Interest rates, housing sales |
| Power & utilities | power, utilities, electricity, renewable | power demand India; Indian power sector | Power demand, coal, renewables |
| Telecom | telecom | Indian telecom sector tariffs | Tariffs, spectrum / AGR |
| Capital goods & infra | capital goods, industrial, engineering, construction, defence | India infrastructure spending order book; Indian capital goods sector | Government capex, order inflow |
| Chemicals | chemical, fertiliser, agro | Indian chemical sector; China chemical prices | China dumping, crude |
| Consumer | consumer, retail, textile, jewellery, hotel, media | Indian consumer demand; retail sales India | Consumer spending, gold price |
| Indian market (fallback) | anything else | Indian stock market today | Market-wide drivers only |

To add a sector or driver: edit `SECTORS` in `server/news_impact.py`, add a row here, and add a case to
`test_sector_effects` in `tests/py/test_events.py`.
