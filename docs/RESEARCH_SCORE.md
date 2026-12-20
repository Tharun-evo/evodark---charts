# Research report: data and scoring rules

The research view under the watchlist (and the "Full report" window) is built by `server/research.py`
(`GET /api/research?key=NSE:<token>`). It is **rule-based model output from public data, not investment advice**;
the app shows that sentence on every report. No AI / LLM is used anywhere.

## Sources and limits

| What | Source | Notes / limits |
|---|---|---|
| Sector, industry, business type, PE, sector PE, market value, 52-week range, listing date, index membership | NSE `GetQuoteApi?functionName=getSymbolData` | Needs NSE's home-page cookie and a browser User-Agent. Unofficial endpoint; may change without notice. |
| Last 5 quarterly results as filed, shareholding pattern (5 quarters), dividends, board meetings | NSE `top-corp-info` | NSE shows standalone results here, 5 most recent filings only. Units (lakh / crore) are checked: net profit ÷ EPS must match NSE's issued share count. |
| Business description, ratios (ROE, ROA, margins, debt, cash, cash flow), analyst targets | Yahoo Finance `quoteSummary` (cookie + crumb) | Consolidated, last 12 months. Yahoo's data for Indian companies is sometimes late or odd; we show it as given and name the source. |
| 4 years of annual revenue, profit, cash flow, debt, equity, EBIT, EPS | Yahoo Finance `fundamentals-timeseries` | Used for 3-year growth, ROE average, ROCE, interest cover. |
| Monthly prices (6 years) | Yahoo Finance chart | Only for the stock's own PE history. |
| Peers | NSE index CSVs (industry), Yahoo `v7/quote` (market value, 1-year change), NSE quote (PE, business type) | Up to 80 same-industry names are checked; the 8 closest in size get an NSE lookup; up to 6 shown. |
| Technicals and pivots | Angel One daily candles (existing history provider) | 52-week range is taken from NSE (adjusted for splits/bonuses); a warning shows if the candles disagree by >25%. |

Not available from these free sources (and therefore never shown or guessed): pledged promoter shares, bank bad loans
(NPA) and capital adequacy, segment-wise revenue numbers, export share. "What it does not do" lines appear only when a
source states the fact (NSE industry classification, debt = 0, promoter holding = 0 %, no dividend in NSE's
corporate-actions list).

Every value a source did not give is `None` on the server and "—" in the app. Each section prints "As of <time> ·
Source: …". Reports are cached in server memory for **at most 10 minutes per stock**; nothing runs in the background.

## Company type

`bank` (NSE/Yahoo industry mentions a bank), `lender` (NBFC, housing finance, microfinance, credit services),
`insurer`, else `company`. Banks, lenders and insurers skip debt-to-equity, ROCE, free cash flow and interest cover
(borrowing is their raw material) and use return on assets and book-value growth instead.

## Sub-scores (each 0–100)

Each sub-score adds points from its parts. A part with no data is dropped and the rest is rescaled
(`points earned ÷ maximum of the parts we have × 100`). If less than half of a sub-score's points have data, the
sub-score is "not enough data" and is left out of the overall score.

`band` = first threshold the value reaches (higher is better); `≤` lists = first limit the value stays under (lower is better).

### Business quality (weight 15)
- Company: ROE 3-yr average ≥20 → 40, ≥15 → 30, ≥10 → 20, ≥5 → 10 · operating margin ≥20 → 30, ≥12 → 22, ≥6 → 12, >0 → 5 ·
  free cash flow positive in k of the last n years → 30 × k/n.
- Bank / lender / insurer: ROE 3-yr average ≥18 → 40, ≥14 → 30, ≥10 → 20, ≥6 → 10 · ROA ≥1.8 → 30, ≥1.2 → 22, ≥0.8 → 12, >0 → 5 ·
  profitable in k of the last n years → 30 × k/n.

### Growth (weight 15)
- Revenue 3-yr growth per year: ≥20 → 35, ≥12 → 28, ≥8 → 20, ≥4 → 12, ≥0 → 5.
- Profit 3-yr growth per year: same steps, 35.
- Latest quarter vs a year ago, revenue and profit (Yahoo): ≥15 → 15, ≥5 → 10, ≥0 → 5 (each).

### Profitability (weight 15)
- Net margin: company ≥20 → 35, ≥12 → 28, ≥8 → 20, ≥4 → 12, >0 → 5; financials ≥25 → 35, ≥15 → 28, ≥10 → 20, ≥5 → 12, >0 → 5.
- ROE (last 12 months): ≥20 → 35, ≥15 → 28, ≥10 → 18, ≥5 → 8.
- Company: ROCE (EBIT ÷ (total assets − current liabilities)) ≥20 → 30, ≥15 → 22, ≥10 → 14, ≥5 → 6.
  Financials: ROA ≥1.8 → 30, ≥1.2 → 22, ≥0.8 → 12, >0 → 5.

### Financial strength (weight 15)
- Company: debt ÷ equity ≤0.1 → 40, ≤0.5 → 30, ≤1 → 20, ≤2 → 10 · interest cover (EBIT ÷ interest) ≥10 → 30, ≥5 → 22, ≥3 → 15,
  ≥1.5 → 7 (full 30 when debt ÷ equity ≤ 0.05) · current ratio ≥1.5 → 30, ≥1.2 → 22, ≥1 → 12.
- Financials: ROA ≥1.5 → 40, ≥1 → 30, ≥0.6 → 18, >0 → 6 · book value growth per year ≥15 → 30, ≥10 → 22, ≥5 → 12, ≥0 → 4 ·
  loss-making quarters in the last 5: none → 30, one → 10, more → 0.

### Valuation (weight 15)
- PE ÷ NSE sector PE ≤0.7 → 40, ≤0.9 → 32, ≤1.1 → 24, ≤1.4 → 12, above → 4; loss-making (PE ≤ 0) → 0.
- Company: PEG (PE ÷ 3-yr profit growth) ≤1 → 30, ≤1.5 → 22, ≤2 → 14, ≤3 → 6, above → 0; profit shrinking → 0.
  Financials: price ÷ book ≤1 → 30, ≤2 → 22, ≤3 → 14, ≤5 → 6.
- Fair-value middle vs price ≥ +20 % → 30, ≥ +10 % → 22, ≥ 0 → 12, below → 0.

### Momentum / price trend (weight 15)
Price above the 20-day EMA → 15, above the 50-day → 15, above the 200-day → 25 · RSI(14) 50–70 → 20, 40–50 or 70–80 → 10 ·
position in the 52-week range ≥70 % → 15, ≥40 % → 8 · MACD(12,26,9) histogram above zero → 10.

### Ownership (weight 10)
- Promoter holding ≥50 → 35, ≥35 → 28, ≥25 → 18, else 8. No promoter group at all (widely held) → 25 and the change part → 30.
- Promoter change over the last year (NSE shareholding): ≥ −0.5 points → 30, ≥ −2 → 15, worse → 0.
- Institutions (Yahoo `heldPercentInstitutions`): ≥30 → 35, ≥15 → 25, ≥5 → 12, else 5.

## Overall score, label, model view

- Overall = weighted average of the sub-scores that have data (weights above), shown only when those weights add up to at least 50.
- Label: ≥75 **Strong**, ≥60 **Good**, ≥45 **Average**, else **Weak**.
- Fair value range from the methods that have data:
  1. EPS (last 12 months, = price ÷ NSE PE) × NSE sector PE.
  2. EPS × the stock's own median PE at its last (up to 5) financial-year ends (March close ÷ that year's diluted EPS,
     Yahoo). Used only when at least 3 years exist and today's price ÷ latest annual EPS is within 0.5–2× of NSE's PE
     (guards against unadjusted splits or bonuses).
  3. Analyst consensus mean target (Yahoo), only with 3 or more analysts.
  Range = lowest to highest method (±10 % around a single method); middle = median of the methods.
- Model view: **Buy** if overall ≥ 60 and the fair-value middle is ≥ 10 % above the price; **Avoid** if overall < 45 or the
  middle is ≥ 20 % below the price; else **Hold**. Without a fair value: Buy ≥ 70, Avoid < 45, else Hold.

## Technicals

EMA 20/50/200, RSI(14) (Wilder), MACD(12,26,9), ATR(14) "typical daily move" — same maths as `server/ta.py`.
Support / resistance: swing highs and lows (higher / lower than 5 bars either side) of the last 250 days, merged when within
1.5 %, nearest 3 on each side. Volume trend: 20-day average ÷ 50-day average (>1.2 rising, <0.8 falling).
Pivots from the last completed day (today's bar is skipped while the session is open), ISO week and calendar month:

- Classic: P = (H+L+C)/3, R1 = 2P−L, S1 = 2P−H, R2 = P+(H−L), S2 = P−(H−L), R3 = H+2(P−L), S3 = L−2(H−P).
- Fibonacci: P ± 0.382, 0.618, 1.000 × (H−L).
- Camarilla: C ± (H−L) × 1.1/12, /6, /4, /2 (R1–R4 / S1–S4).

Tests: `tests/py/test_research.py` (formulas, thresholds, and full reports from recorded RELIANCE and HDFCBANK data).
