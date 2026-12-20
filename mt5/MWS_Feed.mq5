//+------------------------------------------------------------------+
//| MWS_Feed: streams live prices and history from this MetaTrader 5 |
//| terminal to MWS Charts (http://127.0.0.1:8860).                  |
//| READ-ONLY: it never places, changes or closes a trade (there is  |
//| no OrderSend / CTrade / position call anywhere in this file).    |
//| Attach to ANY one chart. Algo Trading is not needed.             |
//| Writes MQL5/Files/mws/ticks.json every 100 ms (10 times a second)|
//| symbols.json every 60 s, and answers history requests           |
//| (mws/req_*.txt -> mws/hist_*.csv).                               |
//| Adds gold, silver and the major/minor forex pairs to Market      |
//| Watch, whatever suffix the broker uses (XAUUSD, XAUUSD.m, ...).  |
//+------------------------------------------------------------------+
#property copyright "MWS Charts"
#property version   "1.10"
#property strict

input string Symbols    = "";   // comma list; blank = every symbol in Market Watch (+ Required)
input string Required   = "XAUUSD,XAGUSD,EURUSD,GBPUSD,USDJPY,AUDUSD,USDCAD,USDCHF,NZDUSD,EURJPY,GBPJPY,EURGBP,EURCHF,EURAUD,EURCAD,EURNZD,GBPCHF,GBPAUD,GBPCAD,GBPNZD,AUDJPY,AUDNZD,AUDCAD,AUDCHF,CADJPY,CHFJPY,NZDJPY,NZDCAD,NZDCHF,CADCHF"; // always added to Market Watch
input int    IntervalMs = 100;  // write interval (100 ms = 10 updates per second)

string syms[];      // broker symbol names (with suffix)
string canon[];     // canonical names (XAUUSD) or "" when not one of Required
datetime lastSymWrite = 0;

// Broker name for a canonical symbol: exact name, else the shortest name that starts with it and adds a
// short suffix (".m", "m", ".pro", "_i", "+", "#"...), else a prefix form ("m.XAUUSD"). "" when not offered.
string ResolveSymbol(string base)
{
   bool custom;
   if(SymbolExist(base, custom)) return base;
   string best = ""; int total = SymbolsTotal(false);
   for(int i = 0; i < total; i++)
   {
      string n = SymbolName(i, false);
      int bl = StringLen(base), nl = StringLen(n);
      if(nl <= bl || nl > bl + 5) continue;
      if(StringSubstr(n, 0, bl) == base || StringSubstr(n, nl - bl) == base)
         if(best == "" || nl < StringLen(best)) best = n;
   }
   return best;
}

void Add(string s, string c)
{
   for(int i = 0; i < ArraySize(syms); i++) if(syms[i] == s) { if(c != "") canon[i] = c; return; }
   int k = ArraySize(syms); ArrayResize(syms, k + 1); ArrayResize(canon, k + 1); syms[k] = s; canon[k] = c;
}

void LoadSymbols()
{
   ArrayResize(syms, 0); ArrayResize(canon, 0);
   string parts[]; int n = StringSplit(Required, ',', parts);
   for(int i = 0; i < n; i++)
   {
      string b = parts[i]; StringTrimLeft(b); StringTrimRight(b); if(b == "") continue;
      string s = ResolveSymbol(b);
      if(s != "" && SymbolSelect(s, true)) Add(s, b);
   }
   if(StringLen(Symbols) > 0)
   {
      n = StringSplit(Symbols, ',', parts);
      for(int i = 0; i < n; i++) { string s = parts[i]; StringTrimLeft(s); StringTrimRight(s); if(s != "" && SymbolSelect(s, true)) Add(s, ""); }
   }
   else
   {
      n = SymbolsTotal(true);
      for(int i = 0; i < n; i++) Add(SymbolName(i, true), "");
   }
}

string Esc(string s) { StringReplace(s, "\\", "\\\\"); StringReplace(s, "\"", "\\\""); return s; }

void WriteSymbols()
{
   int h = FileOpen("mws\\symbols.tmp", FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE) return;
   FileWriteString(h, "{\"server\":\"" + Esc(AccountInfoString(ACCOUNT_SERVER)) + "\",\"company\":\"" + Esc(AccountInfoString(ACCOUNT_COMPANY)) +
                   "\",\"demo\":" + (AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO ? "true" : "false") + ",\"version\":\"1.10\",\"symbols\":[");
   for(int i = 0; i < ArraySize(syms); i++)
   {
      string s = syms[i];
      FileWriteString(h, (i ? "," : "") + "{\"s\":\"" + Esc(s) + "\",\"c\":\"" + Esc(canon[i]) + "\",\"d\":\"" + Esc(SymbolInfoString(s, SYMBOL_DESCRIPTION)) + "\",\"p\":\"" + Esc(SymbolInfoString(s, SYMBOL_PATH)) +
                     "\",\"dg\":" + IntegerToString(SymbolInfoInteger(s, SYMBOL_DIGITS)) + ",\"pt\":" + DoubleToString(SymbolInfoDouble(s, SYMBOL_POINT), 10) +
                     ",\"cs\":" + DoubleToString(SymbolInfoDouble(s, SYMBOL_TRADE_CONTRACT_SIZE), 2) + ",\"vs\":" + DoubleToString(SymbolInfoDouble(s, SYMBOL_VOLUME_STEP), 4) + "}");
   }
   FileWriteString(h, "]}");
   FileClose(h);
   FileMove("mws\\symbols.tmp", 0, "mws\\symbols.json", FILE_REWRITE);
   lastSymWrite = TimeLocal();
}

double dO[], dH[], dL[], dPC[]; long dV[]; datetime dayAt = 0;

// Day open/high/low/previous close. Only read when the D1 series is already synchronized: in an expert a series
// call on unsynchronized data waits for the server, which would freeze the feed (e.g. while MT5 is not logged in).
void RefreshDay()
{
   int n = ArraySize(syms);
   ArrayResize(dO, n); ArrayResize(dH, n); ArrayResize(dL, n); ArrayResize(dPC, n); ArrayResize(dV, n);
   for(int i = 0; i < n; i++)
   {
      dO[i] = 0; dH[i] = 0; dL[i] = 0; dPC[i] = 0; dV[i] = 0;
      if(!SeriesInfoInteger(syms[i], PERIOD_D1, SERIES_SYNCHRONIZED)) continue;
      MqlRates r[]; ArraySetAsSeries(r, true);
      if(CopyRates(syms[i], PERIOD_D1, 0, 2, r) < 2) continue;
      dO[i] = r[0].open; dH[i] = r[0].high; dL[i] = r[0].low; dPC[i] = r[1].close; dV[i] = (long)r[0].tick_volume;
   }
   dayAt = TimeLocal();
}

void WriteTicks()
{
   if(TimeLocal() - dayAt >= 2 || ArraySize(dO) != ArraySize(syms)) RefreshDay();
   int h = FileOpen("mws\\ticks.tmp", FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE) return;
   long off = (long)(TimeTradeServer() - TimeGMT());
   bool conn = (bool)TerminalInfoInteger(TERMINAL_CONNECTED);
   FileWriteString(h, "{\"gmt\":" + IntegerToString((long)TimeGMT()) + ",\"off\":" + IntegerToString(off) + ",\"connected\":" + (conn ? "true" : "false") + ",\"t\":[");
   bool first = true;
   for(int i = 0; i < ArraySize(syms); i++)
   {
      MqlTick tk; string s = syms[i];
      if(!SymbolInfoTick(s, tk) || tk.bid <= 0) continue;
      int dg = (int)SymbolInfoInteger(s, SYMBOL_DIGITS);
      double hi = MathMax(dH[i], tk.bid), lo = dL[i] > 0 ? MathMin(dL[i], tk.bid) : tk.bid;
      FileWriteString(h, (first ? "" : ",") + "{\"s\":\"" + Esc(s) + "\",\"b\":" + DoubleToString(tk.bid, dg) + ",\"a\":" + DoubleToString(tk.ask, dg) +
                     ",\"l\":" + DoubleToString(tk.last, dg) + ",\"ms\":" + IntegerToString(tk.time_msc) +
                     ",\"o\":" + DoubleToString(dO[i] > 0 ? dO[i] : tk.bid, dg) + ",\"h\":" + DoubleToString(hi, dg) + ",\"lo\":" + DoubleToString(lo, dg) +
                     ",\"pc\":" + DoubleToString(dPC[i], dg) + ",\"v\":" + IntegerToString(dV[i]) + "}");
      first = false;
   }
   FileWriteString(h, "]}");
   FileClose(h);
   FileMove("mws\\ticks.tmp", 0, "mws\\ticks.json", FILE_REWRITE);
}

ENUM_TIMEFRAMES TfFrom(string tf)
{
   if(tf == "M1") return PERIOD_M1; if(tf == "M2") return PERIOD_M2; if(tf == "M3") return PERIOD_M3; if(tf == "M5") return PERIOD_M5;
   if(tf == "M10") return PERIOD_M10; if(tf == "M15") return PERIOD_M15; if(tf == "M20") return PERIOD_M20; if(tf == "M30") return PERIOD_M30;
   if(tf == "H1") return PERIOD_H1; if(tf == "H2") return PERIOD_H2; if(tf == "H3") return PERIOD_H3; if(tf == "H4") return PERIOD_H4;
   if(tf == "H6") return PERIOD_H6; if(tf == "H8") return PERIOD_H8; if(tf == "H12") return PERIOD_H12; if(tf == "D1") return PERIOD_D1;
   if(tf == "W1") return PERIOD_W1; if(tf == "MN1") return PERIOD_MN1;
   return PERIOD_M1;
}

void AnswerRequests()
{
   string name; long hf = FileFindFirst("mws\\req_*.txt", name);
   if(hf == INVALID_HANDLE) return;
   do
   {
      string id = StringSubstr(name, 4, StringLen(name) - 8);
      int h = FileOpen("mws\\" + name, FILE_READ | FILE_TXT | FILE_ANSI);
      string line = h != INVALID_HANDLE ? FileReadString(h) : ""; if(h != INVALID_HANDLE) FileClose(h);
      FileDelete("mws\\" + name);
      string p[]; if(StringSplit(line, ',', p) < 3) continue;
      string s = p[0]; ENUM_TIMEFRAMES tf = TfFrom(p[1]); int cnt = (int)StringToInteger(p[2]);
      SymbolSelect(s, true);
      MqlRates r[]; ArraySetAsSeries(r, false);
      int got = CopyRates(s, tf, 0, cnt, r);
      int o = FileOpen("mws\\hist_" + id + ".tmp", FILE_WRITE | FILE_TXT | FILE_ANSI);
      if(o == INVALID_HANDLE) continue;
      int dg = (int)SymbolInfoInteger(s, SYMBOL_DIGITS);
      FileWriteString(o, "off," + IntegerToString((long)(TimeTradeServer() - TimeGMT())) + ",got," + IntegerToString(got) + "\n");
      for(int i = 0; i < got; i++)
         FileWriteString(o, IntegerToString((long)r[i].time) + "," + DoubleToString(r[i].open, dg) + "," + DoubleToString(r[i].high, dg) + "," + DoubleToString(r[i].low, dg) + "," + DoubleToString(r[i].close, dg) + "," + IntegerToString(r[i].tick_volume) + "\n");
      FileClose(o);
      FileMove("mws\\hist_" + id + ".tmp", 0, "mws\\hist_" + id + ".csv", FILE_REWRITE);
   }
   while(FileFindNext(hf, name));
   FileFindClose(hf);
}

int OnInit()
{
   FolderCreate("mws");
   LoadSymbols();
   WriteSymbols();
   EventSetMillisecondTimer(MathMax(50, IntervalMs));
   Print("MWS_Feed started: ", ArraySize(syms), " symbols, every ", IntervalMs, " ms (read-only, never trades)");
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason) { EventKillTimer(); }
void OnTick() {}

void OnTimer()
{
   WriteTicks();
   AnswerRequests();
   if(TimeLocal() - lastSymWrite >= 60) { LoadSymbols(); WriteSymbols(); RefreshDay(); }
}
