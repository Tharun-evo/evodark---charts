"""Rule-based reading of headlines: tag, sentiment chip (positive / negative / neutral) and a one-line,
beginner-friendly "what this can mean". Also the sector -> news queries / drivers map used for the
"Sector & market" tab. Plain keyword and phrase rules only: no AI / LLM calls anywhere (owner rule).

Everything here is documented for owners in docs/NEWS_IMPACT.md; keep the two in sync.
"""
import re

DISCLAIMER = "Rule-based reading of the headline, not a prediction."

# ------------------------------------------------------------------ tags (one per headline, first match wins)
TAGS = ["results", "dividend", "bonus", "split", "order", "deal", "rating", "regulatory", "other"]
_TAG_RULES = [
    ("bonus", r"\bbonus\b"),
    ("split", r"\bstock split|\bsplit\b|sub-?division|face value split"),
    ("dividend", r"\bdividend|\brecord date\b|\bbuy-?back\b"),
    ("results", r"\bresults?\b|\bq[1-4](\s*fy)?\s*'?\d{0,4}\b|\bquarter(ly)?\b|\bearnings\b|net profit|\bprofit\b|\brevenue\b|\bebitda\b|\bpat\b|"
                r"financial result|\bh[12] ?fy|\bmargins?\b"),
    ("order", r"\border(s)?\b.{0,25}\b(win|wins|won|worth|from|received|bags?|secures?|book)|\bbags?\b.{0,40}\border|"
              r"\bcontract\b.{0,25}\b(win|wins|won|worth|awarded|bags?|secures?)|letter of (award|intent)|\bloa\b|\bbagging\b"),
    ("deal", r"acqui|\bmerger|amalgamat|\bstake\b|joint venture|\bjv\b|demerger|takeover|slump sale|divest|"
             r"block deal|bulk deal|open offer|\bqip\b|preferential (issue|allotment)|rights issue|fund ?rais"),
    ("rating", r"\bcredit rating|\brating\b|\bcrisil\b|\bicra\b|care ratings|india ratings|\bbrickwork|target price|"
               r"\bupgrade|\bdowngrade|\binitiates? coverage|\b(buy|sell|hold|neutral|overweight|underweight) rating|"
               r"\bbrokerage|\b(says|recommends) (buy|sell)"),
    ("regulatory", r"\bsebi\b|show[- ]cause|penalt|\bfined?\b|\brbi\b|\bnclt\b|\bcci\b|\bcourt\b|tribunal|investigation|"
                   r"\bprobe\b|\bed\b raid|income tax|\bgst\b (notice|demand)|tax demand|\bnotice\b|\border passed|"
                   r"action\(s\) taken|litigation|\bdispute|\bregulat"),
]
_TAG_RX = [(t, re.compile(rx, re.I)) for t, rx in _TAG_RULES]


def tag(text):
    low = text or ""
    for t, rx in _TAG_RX:
        if rx.search(low):
            return t
    return "other"


# ------------------------------------------------------------------ sentiment rules (first match wins)
UP = r"(rises?|rose|up|jumps?|jumped|surges?|surged|soars?|soared|gains?|gained|climbs?|climbed|higher|rall(y|ies|ied)|" \
     r"spikes?|spiked|hikes?|hiked|grows?|grew|increases?|increased|doubles?|doubled|beats?|record high|strong|widens?|expands?|improves?|improved|strengthens?|strengthened|firms?|firmed|high|highs)"
DOWN = r"(falls?|fell|down|drops?|dropped|slides?|slid|slumps?|slumped|plunges?|plunged|declines?|declined|lower|" \
       r"tumbles?|tumbled|crash(es|ed)?|sinks?|sank|dips?|dipped|weak|weaker|shrinks?|shrank|contracts?|eases?|eased|cuts?|misses?|missed|narrows?|slips?|slipped|weakens?|weakened|low|lows)"

_UPX, _DNX = re.compile(r"\b" + UP + r"\b", re.I), re.compile(r"\b" + DOWN + r"\b", re.I)

# (regex, sentiment, meaning). Order matters: specific risks first, then generic tone words.
RULES = [
    (r"\bfraud|\bforensic|\bdefault(ed|s)?\b|\binsolvency|\bbankrupt|\bnclt\b.{0,30}(admit|insolvency)", "negative",
     "Fraud, default or insolvency news is a serious risk sign; stocks often fall sharply on it."),
    (r"\bpledge(d)?\b.{0,40}\b(rise|rises|rose|increase|increased|higher|create|created|invok)|\binvocation of pledge|pledge invoked", "negative",
     "Promoter pledge rose or was invoked: a risk sign that can weigh on the price."),
    (r"\bpledge\b.{0,40}\b(release|released|reduce|reduced|lower|revoked|cut)|\brelease of pledge|revocation of pledge", "positive",
     "Promoter pledge reduced or released: lowers the risk of forced selling, usually seen as a good sign."),
    (r"\b(raid|search(es)?)\b.{0,30}\b(ed|income tax|i-?t|cbi)\b|\b(ed|income tax|cbi)\b.{0,20}\b(raid|search)", "negative",
     "Raid or search by investigators: uncertainty until the outcome is known; often negative short term."),
    (r"penalt|\bfined?\b|show[- ]cause|\btax demand|\bgst\b.{0,15}(notice|demand)|\bdemand notice|\bban(s|ned)?\b", "negative",
     "Penalty, notice or ban from an authority: usually a small cost, but repeated or large ones hurt sentiment."),
    (r"\bresign(s|ed|ation)?\b|\bsteps? down\b|\bquits?\b|\bexit(s)?\b.{0,20}\b(ceo|cfo|md|director|chairman)", "negative",
     "A senior person resigned: markets dislike surprise exits of top management, especially the CEO or CFO."),
    (r"\bdowngrade[sd]?\b|\bcut(s)? (the )?target|\btarget (price )?cut|\b(sell|underweight|reduce) rating|\brating\b.{0,30}\b(lowered|cut|negative)|outlook (to )?negative", "negative",
     "Rating or broker downgrade: analysts see less upside or more risk; can pressure the price."),
    (r"\bupgrade[sd]?\b|\braise[sd]? (the )?target|\btarget (price )?(raised|hiked)|\b(buy|overweight|outperform|accumulate) rating|"
     r"\b(initiates?|starts?) coverage\b.{0,30}\b(buy|overweight|outperform)|outlook (to )?positive|\brating\b.{0,30}\b(reaffirmed|upgraded|raised)", "positive",
     "Rating or broker upgrade: analysts see more upside or lower risk; often supports the price."),
    (r"\bmiss(es|ed)? (street |analyst |)(estimates|expectations)|below (estimates|expectations)|\bdisappoint", "negative",
     "Results missed expectations: profit or revenue came in below what analysts expected; stocks often fall."),
    (r"\bbeat(s)? (street |analyst |)(estimates|expectations)|above (estimates|expectations)|\btops? (estimates|expectations)", "positive",
     "Results beat expectations: numbers came in above what analysts expected; stocks often react positively."),
    (r"\b(net )?loss(es)? (widen|widens|widened)|\bswings? to (a )?(net )?loss|\bposts? (a )?(net )?loss|\breports? (a )?(net )?loss", "negative",
     "The company reported or widened a loss: weaker earnings, usually negative for the price."),
    (r"\b(net )?loss (narrows?|narrowed)|\bturns? (to )?profit|\bswings? to (a )?(net )?profit|\breturns? to profit", "positive",
     "Losses are shrinking or the company turned profitable: an improving business, usually positive."),
    (r"\b(profit|pat|revenue|sales|ebitda|income|earnings|margin)s?\b.{0,30}\b(" + UP + "|" + DOWN + r")\b", "dir",
     ("Profit or revenue grew: stronger numbers; the reaction depends on growth versus what was expected.",
      "Profit or revenue fell: weaker numbers; how much versus expectations decides the price reaction.")),
    (r"\border\b.{0,30}\b(cancel|cancelled|terminated|lost)", "negative",
     "An order was cancelled or lost: less future revenue than expected."),
    (r"\border(s)?\b.{0,25}\b(win|wins|won|worth|received|bags?|secures?|bagged|secured)|\bbags?\b.{0,40}\border|"
     r"\bcontract\b.{0,25}\b(win|wins|won|worth|awarded|bags?|secures?)|letter of (award|intent)|\bloa\b", "positive",
     "Order win: more future revenue; stocks often react positively, but the size of the order versus the company's revenue matters."),
    (r"\bbonus\b", "positive",
     "Bonus shares: free extra shares in a fixed ratio; the price adjusts down on the ex-date, your total value stays the same. Often read as confidence."),
    (r"\bstock split|\bsplit\b|sub-?division", "neutral",
     "Stock split: each share is divided into more shares at a lower price; your total value does not change, but the stock gets cheaper per share."),
    (r"\bbuy-?back\b", "positive",
     "Buyback: the company buys its own shares back, which returns cash to shareholders and is often read as confidence."),
    (r"\bdividend", "positive",
     "Dividend: cash paid to shareholders; the price usually drops by about the dividend on the ex-date."),
    (r"\brights issue|\bqip\b|preferential (issue|allotment)|\bfund ?rais|\bfpo\b", "neutral",
     "Fund raising: brings in fresh money but may dilute existing holders; the use of the money matters."),
    (r"\bblock deal|\bbulk deal", "neutral",
     "Block or bulk deal: a large holder bought or sold; who was on each side matters more than the deal itself."),
    (r"\bpromoter(s)?\b.{0,30}\b(buy|buys|bought|raise|raises|raised|increase|increases|hike|hikes)\b.{0,35}\b(stake|shares|holding|holdings)", "positive",
     "Promoters bought more shares: insiders putting in their own money is usually read as confidence."),
    (r"\bpromoter(s)?\b.{0,30}\b(sell|sells|sold|offload|offloads|trim|trims|cut|cuts|reduce|reduces)\b", "negative",
     "Promoters sold shares: insiders reducing their holding can weigh on sentiment."),
    (r"\bacqui(re|res|red|sition)|\bmerger|amalgamat|joint venture|\bjv\b|takeover", "neutral",
     "Acquisition, merger or JV: can add growth but also cost and integration risk; the price paid matters."),
    (r"\bdemerger|\bdivest|slump sale|\bsells? (its )?(stake|unit|business)", "neutral",
     "Demerger or sale of a business: can unlock value; check what is being separated and at what price."),
    (r"\b(approval|approves?|approved|nod|clearance|licen[cs]e granted|eir|usfda (nod|approval))\b", "positive",
     "An approval or clearance came through: removes a hurdle and can open new business."),
    (r"\b(warning letter|import alert|form 483|observations?)\b", "negative",
     "Regulator flagged issues (e.g. US FDA observations): can delay approvals or sales from that plant."),
    (r"\bsebi\b|\bcourt\b|tribunal|\bprobe\b|investigation|litigation|\bdispute", "neutral",
     "Legal or regulatory matter: the impact depends on the amount and the final outcome."),
    (r"\b(record high|all-time high|52-week high|hits? high|multi-year high)\b", "positive",
     "The stock hit a new high: strong momentum, but expectations are also higher now."),
    (r"\b(52-week low|hits? low|multi-year low|all-time low)\b", "negative",
     "The stock hit a new low: weak momentum; check whether the business news explains it."),
    (r"\b(shares?|stock)\b.{0,25}\b(jumps?|jumped|surges?|surged|soars?|soared|rall(y|ies|ied)|climbs?|climbed|gains?|gained|rises?|rose)\b", "positive",
     "The stock moved up on this news: the market liked it, but a sharp move can also reverse."),
    (r"\b(shares?|stock)\b.{0,25}\b(falls?|fell|drops?|dropped|slides?|slid|slumps?|slumped|plunges?|plunged|tumbles?|tumbled|sinks?|sank|crash(es|ed)?)\b", "negative",
     "The stock moved down on this news: the market disliked it; check whether the reason is lasting."),
    (r"\bexpansion|\bcapex\b|new plant|commissions?|commissioned|capacity (addition|expansion)|\blaunch(es|ed)?\b", "positive",
     "Expansion or launch: builds future capacity or revenue, though it costs money up front."),
    (r"\bboard meeting\b|\boutcome of board", "neutral",
     "Board meeting notice or outcome: read the filing for what was decided (results, dividend, fund raising)."),
    (r"\bappoint(s|ed|ment)?\b", "neutral",
     "Management appointment: usually neutral; a strong new leader can be read positively."),
]
_RULES = [(re.compile(rx, re.I), s, m) for rx, s, m in RULES]

_TAG_DEFAULT = {
    "results": "Results update: compare profit and revenue with last year and with expectations.",
    "dividend": "Dividend-related update: check the amount and the record / ex-date.",
    "order": "Order-book update: the size versus yearly revenue decides how much it matters.",
    "deal": "Deal or stake change: the price paid and the strategic fit matter.",
    "rating": "Rating or analyst view: one opinion; the market may already price it in.",
    "regulatory": "Regulatory or legal update: the impact depends on the amounts and the final outcome.",
    "bonus": "Bonus issue update: free extra shares in a fixed ratio; total value stays the same.",
    "split": "Stock split update: more shares at a lower price each; total value stays the same.",
    "other": "General company update: usually no direct effect on the price.",
}

_PCT = re.compile(r"(-?\d+(?:\.\d+)?)\s*%")


def read(text, tg=None):
    """(sentiment, meaning) for a headline. sentiment is 'positive' | 'negative' | 'neutral'."""
    text = text or ""
    tg = tg or tag(text)
    for rx, s, m in _RULES:
        mt = rx.search(text)
        if mt:
            if s == "dir":                                     # metric + move word: the first move word decides
                u, d = _UPX.search(text, mt.start()), _DNX.search(text, mt.start())
                up = bool(u) and (not d or u.start() <= d.start())
                s, m = ("positive", m[0]) if up else ("negative", m[1])
            if tg == "results" and s in ("positive", "negative"):
                pm = _PCT.search(text[mt.start():] or text)
                if pm:
                    m = m.rstrip(".") + f" (headline figure: {pm.group(1)}%)."
            return s, m
    return "neutral", _TAG_DEFAULT.get(tg, _TAG_DEFAULT["other"])


def annotate(item):
    """Fill tag / sentiment / meaning on a news dict that has a title."""
    t = item.get("title") or ""
    item["tag"] = item.get("tag") or tag(t)
    item["sentiment"], item["meaning"] = read(t, item["tag"])
    return item


# ------------------------------------------------------------------ sectors
# Each sector: how to recognise it from NSE's macro / sector / industry / basic industry fields, which Google News
# queries to run for it (India edition, last 7 days), and drivers: a topic regex plus what an up-move, down-move
# or any mention usually means for a company in that sector. Effects are written as "<topic>: <why>, usually <x>."

CRUDE = r"\bcrude|\boil price|\bbrent\b|\bopec"
RUPEE = r"\brupee\b|\binr\b"
RATES = r"\brepo\b|\brbi\b.{0,40}\b(rate|policy|mpc)|\brate (cut|hike)|\bmonetary policy|\binterest rates?"
FII = r"\bfii|\bfpi|foreign (portfolio )?investors?"


def _d(name, rx, up=None, down=None, any_=None):
    return {"name": name, "rx": rx, "up": up, "down": down, "any": any_}


MARKET_DRIVERS = [
    _d("Foreign investors", r"\bforeign (fund |portfolio )?outflows?|\bfii outflows?|\bfpi outflows?", any_=("negative", "Foreign money flowing out: selling pressure on Indian stocks, usually negative.")),
    _d("Foreign investors", r"\bforeign (fund |portfolio )?inflows?|\bfii inflows?|\bfpi inflows?", any_=("positive", "Foreign money flowing in: buying support for Indian stocks, usually positive.")),
    _d("Interest rates", r"\brate cut|\bcuts? (the )?(repo|rates?)", any_=("positive", "Rate cut: cheaper borrowing supports demand and valuations, usually positive for stocks.")),
    _d("Interest rates", r"\brate hike|\bhikes? (the )?(repo|rates?)", any_=("negative", "Rate hike: costlier borrowing weighs on demand and valuations, usually negative for stocks.")),
    _d("Foreign investors", r"(" + FII + r").{0,40}\b(sell|sells|sold|selling|outflows?|pull out|pulls out|dump|exit)|\b(outflows?|selling)\b.{0,30}(" + FII + ")",
       any_=("negative", "Foreign investors selling: money flowing out of Indian stocks, usually a drag on large caps.")),
    _d("Foreign investors", r"(" + FII + r").{0,40}\b(buy|buys|bought|buying|inflows?|pour|invest)|\b(inflows?|buying)\b.{0,30}(" + FII + ")",
       any_=("positive", "Foreign investors buying: more money flowing into Indian stocks, usually supportive.")),
    _d("Market", r"\bnifty\b|\bsensex\b", up=("positive", "Broad market up: most stocks move with the index on such days."),
       down=("negative", "Broad market down: most stocks move with the index on such days.")),
    _d("Inflation", r"\binflation|\bcpi\b|\bwpi\b", up=("negative", "Inflation up: raises the chance of higher rates and squeezes costs, usually negative."),
       down=("positive", "Inflation down: room for lower rates, usually positive for stocks.")),
]

SECTORS = [
    {"id": "banks", "label": "Banks", "match": r"\bbank", "queries": ["Indian banking sector", "RBI policy banks"],
     "drivers": [_d("Interest rates", r"\brate cut|\bcuts? (the )?(repo|rates?)", any_=("neutral", "Rate cut: boosts loan demand but can squeeze lending margins for banks; mixed.")),
                 _d("Interest rates", r"\brate hike|\bhikes? (the )?(repo|rates?)", any_=("neutral", "Rate hike: can lift lending margins but slows loan demand; mixed for banks.")),
                 _d("Bad loans", r"\bnpa|bad loans?|asset quality|slippage", up=("negative", "Bad loans rising: more provisions, lower bank profits, usually negative."),
                    down=("positive", "Bad loans falling: better asset quality, usually positive for banks.")),
                 _d("Credit growth", r"credit growth|loan growth|deposit growth", up=("positive", "Loan growth up: banks earn more interest, usually positive."),
                    down=("negative", "Loan growth slowing: less interest income ahead, usually negative.")),
                 _d("Liquidity", r"\bcrr\b|\bliquidity", any_=("neutral", "Banking liquidity change: affects how cheaply banks raise money; read the direction."))]},
    {"id": "nbfc", "label": "Finance companies", "match": r"financial services|finance|nbfc|insurance|capital markets|asset management|housing finance",
     "queries": ["NBFC sector India", "RBI policy NBFC"],
     "drivers": [_d("Interest rates", r"\brate cut|\bcuts? (the )?(repo|rates?)", any_=("positive", "Rate cut: cheaper funding for lenders, usually positive for finance companies.")),
                 _d("Interest rates", r"\brate hike|\bhikes? (the )?(repo|rates?)", any_=("negative", "Rate hike: costlier funding for lenders, usually negative for finance companies.")),
                 _d("RBI rules", r"\brbi\b.{0,40}\b(norms|rules|curbs|risk weight|tighten)", any_=("negative", "Tighter RBI rules for lenders: slower growth or more capital needed, usually negative."))]},
    {"id": "it", "label": "IT services", "match": r"information technology|it - software|software|it enabled",
     "queries": ["Indian IT services sector", "IT services US demand"],
     "drivers": [_d("Rupee", RUPEE, up=("negative", "Rupee stronger: IT companies earn in dollars, so fewer rupees per dollar, usually negative."),
                    down=("positive", "Rupee weaker: IT companies earn in dollars, so more rupees per dollar, usually positive.")),
                 _d("US demand", r"\bus (economy|recession|demand|tech spending|banks?)|\brecession|\bclient spending|\bdeal wins?", up=("positive", "US / client demand up: more IT spending, usually positive."),
                    down=("negative", "US / client demand down: IT budgets get cut, usually negative.")),
                 _d("Visa rules", r"\bh-?1b|\bvisa", any_=("negative", "US visa curbs: higher costs to staff US projects, usually negative for IT exporters.")),
                 _d("AI", r"\b(ai|artificial intelligence|genai)\b", any_=("neutral", "AI shift: new deal opportunities but pressure on older services; mixed."))]},
    {"id": "pharma", "label": "Pharma & healthcare", "match": r"pharma|healthcare|hospital|biotech|drug",
     "queries": ["Indian pharma sector", "USFDA India pharma"],
     "drivers": [_d("US FDA", r"\busfda|\bus fda|\bfda\b", any_=("neutral", "US FDA action: approvals help, warning letters or import alerts hurt; check which.")),
                 _d("Rupee", RUPEE, up=("negative", "Rupee stronger: export earnings worth fewer rupees, usually negative for pharma exporters."),
                    down=("positive", "Rupee weaker: export earnings worth more rupees, usually positive for pharma exporters.")),
                 _d("US tariffs", r"\btariff", any_=("negative", "US tariffs on medicines: can cut export margins, usually negative.")),
                 _d("Drug prices", r"price control|\bnppa\b|drug pric", any_=("negative", "Drug price controls: caps on what companies can charge, usually negative."))]},
    {"id": "oil_marketing", "label": "Oil & gas", "match": r"oil|gas|petroleum|refiner|energy|consumable fuels",
     "queries": ["crude oil price India", "Indian oil and gas sector"],
     "drivers": [_d("Crude oil", CRUDE, up=("neutral", "Crude oil up: helps oil producers, raises costs for refiners and fuel retailers; refining margins decide the net effect."),
                    down=("neutral", "Crude oil down: hurts oil producers, eases costs for refiners and fuel retailers; refining margins decide the net effect.")),
                 _d("Refining margins", r"refining margin|\bgrm|crack spread", up=("positive", "Refining margins up: refiners earn more per barrel, usually positive."),
                    down=("negative", "Refining margins down: refiners earn less per barrel, usually negative.")),
                 _d("Rupee", RUPEE, down=("neutral", "Rupee weaker: imported crude costs more in rupees, while fuel exports earn more; mixed for refiners."),
                    up=("neutral", "Rupee stronger: imported crude gets cheaper in rupees, fuel exports earn less; mixed for refiners.")),
                 _d("Windfall tax", r"windfall tax|excise duty", any_=("neutral", "Fuel tax change: a cut helps producers, a hike hurts; check the direction."))]},
    {"id": "paints", "label": "Paints", "match": r"\bpaint", "queries": ["paint industry India", "crude oil price India"],
     "drivers": [_d("Crude oil", CRUDE, up=("negative", "Crude oil up: higher input cost for paint makers, usually negative."),
                    down=("positive", "Crude oil down: cheaper raw materials for paint makers, usually positive.")),
                 _d("Competition", r"\bbirla opus|\bcompetition|price war", any_=("negative", "More competition: pressure on prices and margins, usually negative."))]},
    {"id": "aviation", "label": "Airlines", "match": r"airline|aviation|airport",
     "queries": ["Indian aviation sector", "jet fuel ATF price India"],
     "drivers": [_d("Fuel", CRUDE + r"|\batf\b|jet fuel", up=("negative", "Crude / jet fuel up: fuel is an airline's biggest cost, usually negative."),
                    down=("positive", "Crude / jet fuel down: lower fuel bills for airlines, usually positive.")),
                 _d("Rupee", RUPEE, up=("positive", "Rupee stronger: lease and fuel bills in dollars get cheaper, usually positive for airlines."),
                    down=("negative", "Rupee weaker: dollar costs rise for airlines, usually negative.")),
                 _d("Air traffic", r"air traffic|passenger traffic|footfall", up=("positive", "Air traffic up: fuller planes, usually positive."), down=("negative", "Air traffic down: emptier planes, usually negative."))]},
    {"id": "auto", "label": "Autos", "match": r"automobile|auto components|passenger cars|two wheelers|tractors|commercial vehicles|tyres",
     "queries": ["Indian auto sector sales", "auto industry India"],
     "drivers": [_d("Sales", r"\bsales\b|\bdispatches|\bregistrations|\bvolumes", up=("positive", "Vehicle sales up: more demand, usually positive for auto makers."),
                    down=("negative", "Vehicle sales down: weaker demand, usually negative for auto makers.")),
                 _d("Raw materials", r"\bsteel price|\bcommodity (price|cost)|\brubber", up=("negative", "Input costs up: squeezes auto margins, usually negative."),
                    down=("positive", "Input costs down: wider auto margins, usually positive.")),
                 _d("EV policy", r"\bev\b|electric vehicle", any_=("neutral", "EV policy news: helps EV players, can hurt pure petrol / diesel makers; mixed.")),
                 _d("GST", r"\bgst\b", down=("positive", "GST cut on vehicles: cheaper cars and bikes, usually positive."), up=("negative", "GST hike on vehicles: costlier vehicles, usually negative."))]},
    {"id": "fmcg", "label": "FMCG", "match": r"fast moving consumer|fmcg|food|beverages|personal care|tobacco|cigarettes",
     "queries": ["FMCG sector India", "rural demand India"],
     "drivers": [_d("Rural demand", r"rural demand|\bmonsoon|\brural", up=("positive", "Rural demand / monsoon up: more spending on daily goods, usually positive."),
                    down=("negative", "Rural demand / monsoon weak: slower volumes, usually negative.")),
                 _d("Inflation", r"\binflation|\bpalm oil|\braw material", up=("negative", "Input costs up: squeezes FMCG margins, usually negative."),
                    down=("positive", "Input costs down: wider FMCG margins, usually positive.")),
                 _d("Tax", r"\bgst\b|excise|\btax on (cigarettes|tobacco)|\bcess\b", up=("negative", "Higher tax on products: price hikes can cut volumes, usually negative."),
                    down=("positive", "Lower tax on products: cheaper goods, usually positive."))]},
    {"id": "metals", "label": "Metals & mining", "match": r"metals|mining|steel|aluminium|copper|zinc|iron",
     "queries": ["steel prices India", "metal stocks China demand"],
     "drivers": [_d("Metal prices", r"\b(steel|aluminium|copper|zinc|metal|iron ore) prices?", up=("positive", "Metal prices up: higher realisations for producers, usually positive."),
                    down=("negative", "Metal prices down: lower realisations for producers, usually negative.")),
                 _d("China", r"\bchina", any_=("neutral", "China news: China drives global metal demand and supply; read the direction.")),
                 _d("Duties", r"safeguard duty|anti-?dumping|import duty", any_=("positive", "Import duty on cheap metal: protects Indian producers, usually positive."))]},
    {"id": "cement", "label": "Cement & building", "match": r"cement|construction materials",
     "queries": ["cement prices India", "cement sector India"],
     "drivers": [_d("Cement prices", r"cement prices?", up=("positive", "Cement prices up: better realisations, usually positive."), down=("negative", "Cement prices down: weaker realisations, usually negative.")),
                 _d("Fuel", r"\bpet ?coke|\bcoal price|" + CRUDE, up=("negative", "Fuel costs up: cement kilns burn coal / petcoke, usually negative."),
                    down=("positive", "Fuel costs down: cheaper kiln fuel, usually positive.")),
                 _d("Infra spending", r"infrastructure|\bcapex\b|\bhousing", up=("positive", "More infra / housing spending: more cement demand, usually positive."))]},
    {"id": "realty", "label": "Real estate", "match": r"realty|real estate|residential|commercial projects",
     "queries": ["Indian real estate sector", "home loan rates India"],
     "drivers": [_d("Interest rates", r"\brate cut|\bcuts? (the )?(repo|rates?)|home loan rates? (cut|lower)", any_=("positive", "Lower rates: cheaper home loans, usually positive for developers.")),
                 _d("Interest rates", r"\brate hike|\bhikes? (the )?(repo|rates?)|home loan rates? (hike|higher)", any_=("negative", "Higher rates: costlier home loans, usually negative for developers.")),
                 _d("Sales", r"housing sales|home sales|\bpre-?sales|\bbookings", up=("positive", "Housing sales up: more bookings, usually positive."), down=("negative", "Housing sales down: fewer bookings, usually negative."))]},
    {"id": "power", "label": "Power & utilities", "match": r"power|utilities|electricity|renewable",
     "queries": ["power demand India", "Indian power sector"],
     "drivers": [_d("Power demand", r"power demand|electricity demand|peak demand", up=("positive", "Power demand up: more units sold, usually positive."), down=("negative", "Power demand down: fewer units sold, usually negative.")),
                 _d("Coal", r"\bcoal", up=("negative", "Coal costs up: higher fuel bills for thermal generators, usually negative."), down=("positive", "Coal costs down: cheaper fuel for thermal generators, usually positive.")),
                 _d("Renewables", r"renewable|\bsolar|\bwind\b", any_=("neutral", "Renewable energy news: policy and tariffs decide who gains."))]},
    {"id": "telecom", "label": "Telecom", "match": r"telecom",
     "queries": ["Indian telecom sector tariffs"],
     "drivers": [_d("Tariffs", r"\btariff", up=("positive", "Mobile tariffs up: more revenue per user, usually positive for telecom operators."), down=("negative", "Mobile tariffs down: price war, usually negative.")),
                 _d("Spectrum / AGR", r"\bspectrum|\bagr\b", any_=("neutral", "Spectrum or AGR dues news: large cash costs or relief; read which."))]},
    {"id": "capital_goods", "label": "Capital goods & infra", "match": r"capital goods|industrial|engineering|construction|defence|electrical equipment|aerospace",
     "queries": ["India infrastructure spending order book", "Indian capital goods sector"],
     "drivers": [_d("Govt capex", r"\bcapex\b|infrastructure spending|budget allocation|\bdefence (budget|orders?)", up=("positive", "Government capex up: more orders for engineering and infra firms, usually positive."),
                    down=("negative", "Government capex cut: fewer orders ahead, usually negative.")),
                 _d("Order inflow", r"order inflow|order book|\border(s)? worth", any_=("positive", "Sector order inflow news: more work in the pipeline, usually positive."))]},
    {"id": "chemicals", "label": "Chemicals", "match": r"chemical|fertili[sz]er|agro",
     "queries": ["Indian chemical sector", "China chemical prices"],
     "drivers": [_d("China", r"\bchina|dumping", any_=("negative", "Cheap Chinese supply: pressure on prices for Indian chemical makers, usually negative.")),
                 _d("Crude oil", CRUDE, up=("negative", "Crude oil up: higher feedstock cost for many chemicals, usually negative."), down=("positive", "Crude oil down: cheaper feedstock, usually positive."))]},
    {"id": "consumer", "label": "Consumer", "match": r"consumer|retail|textile|apparel|jewel|hotel|leisure|media|entertainment",
     "queries": ["Indian consumer demand", "retail sales India"],
     "drivers": [_d("Demand", r"consumer demand|\bfestive|\bspending|\burban demand", up=("positive", "Consumer spending up: more sales, usually positive."), down=("negative", "Consumer spending down: weaker sales, usually negative.")),
                 _d("Gold", r"\bgold price", up=("neutral", "Gold price up: higher ticket sizes for jewellers but can slow volumes; mixed."), down=("neutral", "Gold price down: lifts volumes, lowers ticket sizes; mixed."))]},
]
for _s in SECTORS:
    _s["_rx"] = re.compile(_s["match"], re.I)
    for _x in _s["drivers"]:
        _x["_rx"] = re.compile(_x["rx"], re.I)
for _x in MARKET_DRIVERS:
    _x["_rx"] = re.compile(_x["rx"], re.I)
GENERAL = {"id": "market", "label": "Indian market", "queries": ["Indian stock market today"], "drivers": []}


def sector_for(fields):
    """Pick a sector from NSE's macro / sector / industry / basic industry strings (most specific first)."""
    order = [fields.get("basic_industry"), fields.get("industry"), fields.get("sector"), fields.get("macro")]
    for text in [t for t in order if t]:
        for s in SECTORS:
            if s["_rx"].search(text):
                return s
    return GENERAL


def _direction(text, mt):
    """'up' | 'down' | None: the move word nearest to the driver match ("lower crude", "crude oil surges")."""
    best = None
    for way, rx in (("up", _UPX), ("down", _DNX)):
        for m in rx.finditer(text):
            dist = mt.start() - m.end() if m.end() <= mt.start() else m.start() - mt.end() if m.start() >= mt.end() else 0
            if dist <= 45 and (best is None or dist < best[0]):
                best = (dist, way)
    return best[1] if best else None


def sector_effect(title, sector, symbol):
    """(sentiment, effect line 'How it can affect SYMBOL') for a sector / market headline."""
    for drv in list(sector.get("drivers") or []) + MARKET_DRIVERS:
        mt = drv["_rx"].search(title or "")
        if not mt:
            continue
        way = _direction(title, mt)
        pick = drv.get(way) if way else None
        pick = pick or drv.get("any")
        if pick:
            return pick[0], pick[1]
    s, _ = read(title)
    return "neutral" if s == "neutral" else s, f"General {sector['label']} news; its effect on {symbol} depends on the details."
