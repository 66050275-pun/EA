//+------------------------------------------------------------------+
//| EA_CalendarExport.mq5                                            |
//| MQL5 Service: export the MT5 economic calendar to JSON every 60s |
//| for the Python EA (ea.news.sources.MT5FileCalendar).             |
//|                                                                  |
//| Output: <Terminal Common>\Files\ea_calendar.json                 |
//|   (%APPDATA%\MetaQuotes\Terminal\Common\Files\ea_calendar.json)  |
//|                                                                  |
//| Contract (must match tests/fixtures/mt5_calendar.json):          |
//|   generated_utc    "YYYY-MM-DDTHH:MM:SSZ"                         |
//|   server_offset_sec  int  (TimeTradeServer() - TimeGMT())         |
//|   events[]:                                                      |
//|     id           int     MqlCalendarValue.id                      |
//|     time_utc     "YYYY-MM-DDTHH:MM:SSZ"                           |
//|     date_local   "YYYY-MM-DD" calendar date in server time        |
//|                  (used for untimed events: their time is 00:00    |
//|                  server time, which is the previous day in UTC)   |
//|     currency     "USD" ...  (MqlCalendarCountry.currency)         |
//|     title        string  (MqlCalendarEvent.name)                  |
//|     importance   "low" | "medium" | "high"                        |
//|     time_mode    "datetime" | "date" | "notime" | "tentative"     |
//|     forecast / previous / actual   string like "180K", "3.2%" or null |
//|     impact_type  "positive" | "negative" | null                   |
//|                                                                  |
//| Encoding: UTF-8 (event names follow the terminal language).       |
//| Install: MetaEditor -> open this file -> Compile (F7).            |
//| Terminal: Navigator -> Services -> right click -> Add Service,    |
//| choose EA_CalendarExport, then Start. Check with `ea-cli calendar`.|
//+------------------------------------------------------------------+
#property service
#property copyright "EA"
#property version   "1.00"

input int InpIntervalSec = 60;     // seconds between exports
input int InpDaysBack    = 1;      // include releases from the last N days
input int InpDaysAhead   = 7;      // include events for the next N days

const string OUT_FILE = "ea_calendar.json";
const string TMP_FILE = "ea_calendar.tmp";

//--- "YYYY-MM-DDTHH:MM:SSZ" for a UTC datetime
string IsoUtc(const datetime t)
  {
   MqlDateTime s;
   TimeToStruct(t, s);
   return StringFormat("%04d-%02d-%02dT%02d:%02d:%02dZ", s.year, s.mon, s.day, s.hour, s.min, s.sec);
  }

//--- "YYYY-MM-DD" of a server-time datetime
string DateOnly(const datetime t)
  {
   MqlDateTime s;
   TimeToStruct(t, s);
   return StringFormat("%04d-%02d-%02d", s.year, s.mon, s.day);
  }

//--- JSON string literal: escape \ and ", replace every control char (< 32) with a space
string JsonStr(const string text)
  {
   string out = "";
   const int len = StringLen(text);
   for(int i = 0; i < len; i++)
     {
      const ushort c = StringGetCharacter(text, i);
      if(c == '\\' || c == '"')
         out += "\\" + ShortToString(c);
      else if(c < 32)
         out += " ";
      else
         out += ShortToString(c);
     }
   return "\"" + out + "\"";
  }

string Importance(const ENUM_CALENDAR_EVENT_IMPORTANCE imp)
  {
   switch(imp)
     {
      case CALENDAR_IMPORTANCE_HIGH:     return "high";
      case CALENDAR_IMPORTANCE_MODERATE: return "medium";
      default:                           return "low";
     }
  }

string TimeMode(const ENUM_CALENDAR_EVENT_TIMEMODE mode)
  {
   switch(mode)
     {
      case CALENDAR_TIMEMODE_DATETIME:  return "datetime";
      case CALENDAR_TIMEMODE_DATE:      return "date";
      case CALENDAR_TIMEMODE_NOTIME:    return "notime";
      default:                          return "tentative";
     }
  }

string ImpactType(const ENUM_CALENDAR_EVENT_IMPACT impact)
  {
   if(impact == CALENDAR_IMPACT_POSITIVE)
      return "\"positive\"";
   if(impact == CALENDAR_IMPACT_NEGATIVE)
      return "\"negative\"";
   return "null";
  }

//--- "180K", "3.2%", "-0.10%" ... ; value is already scaled by the Get*Value() methods
string FormatValue(const double value, const MqlCalendarEvent &ev)
  {
   string suffix = "";
   switch(ev.multiplier)
     {
      case CALENDAR_MULTIPLIER_THOUSANDS: suffix = "K"; break;
      case CALENDAR_MULTIPLIER_MILLIONS:  suffix = "M"; break;
      case CALENDAR_MULTIPLIER_BILLIONS:  suffix = "B"; break;
      case CALENDAR_MULTIPLIER_TRILLIONS: suffix = "T"; break;
      default:                            break;
     }
   if(ev.unit == CALENDAR_UNIT_PERCENT)
      suffix += "%";
   return JsonStr(DoubleToString(value, (int)ev.digits) + suffix);
  }

bool ExportOnce()
  {
   const datetime server_now = TimeTradeServer();
   // server time - UTC, seconds; two clock reads can differ by 1 s, so snap to a 15-minute zone step
   const long     offset     = (long)MathRound((double)(server_now - TimeGMT()) / 900.0) * 900;

   MqlCalendarValue values[];
   // CalendarValueHistory returns bool (success), not a count: the count is the array size.
   if(!CalendarValueHistory(values, server_now - InpDaysBack * 86400, server_now + InpDaysAhead * 86400))
     {
      PrintFormat("EA_CalendarExport: CalendarValueHistory failed, error %d", GetLastError());
      return false;
     }
   const int n = ArraySize(values);

   string json = "{\"generated_utc\": " + JsonStr(IsoUtc(TimeGMT())) +
                 ", \"server_offset_sec\": " + IntegerToString(offset) + ",\n \"events\": [";
   bool first = true;
   for(int i = 0; i < n; i++)
     {
      MqlCalendarEvent ev;
      if(!CalendarEventById(values[i].event_id, ev))
         continue;
      if(ev.importance == CALENDAR_IMPORTANCE_NONE)
         continue;
      MqlCalendarCountry country;
      if(!CalendarCountryById(ev.country_id, country))
         continue;

      const string forecast = values[i].HasForecastValue() ? FormatValue(values[i].GetForecastValue(), ev) : "null";
      const string previous = values[i].HasPreviousValue() ? FormatValue(values[i].GetPreviousValue(), ev) : "null";
      const string actual   = values[i].HasActualValue()   ? FormatValue(values[i].GetActualValue(), ev)   : "null";

      json += (first ? "\n  " : ",\n  ");
      first = false;
      json += "{\"id\": " + IntegerToString((long)values[i].id) +
              ", \"time_utc\": " + JsonStr(IsoUtc((datetime)((long)values[i].time - offset))) +
              ", \"date_local\": " + JsonStr(DateOnly(values[i].time)) +
              ", \"currency\": " + JsonStr(country.currency) +
              ", \"title\": " + JsonStr(ev.name) +
              ", \"importance\": " + JsonStr(Importance(ev.importance)) +
              ", \"time_mode\": " + JsonStr(TimeMode(ev.time_mode)) +
              ", \"forecast\": " + forecast +
              ", \"previous\": " + previous +
              ", \"actual\": " + actual +
              ", \"impact_type\": " + ImpactType(values[i].impact_type) + "}";
     }
   json += "\n ]}\n";

   //--- write UTF-8 bytes to a temp file, then rename over the real one (readers never see half a file)
   uchar bytes[];
   const int len = StringToCharArray(json, bytes, 0, WHOLE_ARRAY, CP_UTF8);
   const int h = FileOpen(TMP_FILE, FILE_WRITE | FILE_BIN | FILE_COMMON);
   if(h == INVALID_HANDLE)
     {
      PrintFormat("EA_CalendarExport: cannot open %s, error %d", TMP_FILE, GetLastError());
      return false;
     }
   FileWriteArray(h, bytes, 0, len > 0 ? len - 1 : 0);   // drop the terminating NUL
   FileClose(h);
   if(!FileMove(TMP_FILE, FILE_COMMON, OUT_FILE, FILE_REWRITE | FILE_COMMON))
     {
      PrintFormat("EA_CalendarExport: cannot replace %s, error %d", OUT_FILE, GetLastError());
      return false;
     }
   return true;
  }

void OnStart()
  {
   Print("EA_CalendarExport started");
   while(!IsStopped())
     {
      ExportOnce();
      for(int waited = 0; waited < InpIntervalSec && !IsStopped(); waited++)
         Sleep(1000);
     }
   Print("EA_CalendarExport stopped");
  }
//+------------------------------------------------------------------+
