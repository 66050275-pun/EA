# ออกแบบ: ตัวกรองข่าวเศรษฐกิจ (Economic Calendar) สำหรับ EA บน MT5

สถานะ: อนุมัติแล้ว · 2026-12-01 (ผู้ใช้ปรับเวลาจัดการไม้ก่อนข่าวเป็น 10 นาที)

## 1. เจตนาและเหตุผล

ผู้ใช้ต้องการให้ระบบเทรด "รู้" ข่าวที่ขยับตลาดจริง และใช้ข่าวนั้นตอนตัดสินใจออกไม้
ข่าวที่สำคัญคือ **ข่าวเศรษฐกิจตามปฏิทิน** (NFP, CPI, ดอกเบี้ย ฯลฯ) และ breaking news ที่นานๆ เกิดครั้ง
ข่าวทั่วไปรายชั่วโมงถือว่าไม่มีประโยชน์ จึงไม่ทำ

ผู้ใช้เลือก **แนวทาง B**:
- ช่วงข่าวแรง **ห้ามเปิดไม้ใหม่**
- AI ตัวเทรด **เห็นข่าวประกอบการวิเคราะห์**: ข่าวที่กำลังจะมา และข่าวที่เพิ่งออก (ค่าจริงเทียบค่าคาด)
- AI ห้ามเข้าไม้ระหว่างช่วงห้าม

เอกสารนี้ครอบคลุม **เฟส 1: ปฏิทินข่าวเศรษฐกิจ** เท่านั้น
breaking news (เฟส 2) ต้องใช้ LLM ผ่าน Custom Endpoint ของผู้ใช้ (`maxplus-ai.cc`) ซึ่งยังไม่มีรายละเอียด API จึงแยกไว้

## 2. เป้าหมาย / ไม่ใช่เป้าหมาย / ผลลัพธ์ที่ถือว่าล้มเหลว

**เป้าหมาย**
1. ดึงปฏิทินข่าวเศรษฐกิจจาก 2 แหล่ง: **A = ปฏิทินในตัว MT5 (หลัก)** และ **B = feed JSON ของ ForexFactory (สำรอง)**
2. ด่านใหม่ใน Risk Engine ชื่อ `NEWS_BLACKOUT`: ห้ามเปิดไม้ใหม่ของสัญลักษณ์ที่โดนข่าว High ในช่วง [เวลาข่าว − 30 นาที, เวลาข่าว + 30 นาที]
3. **ตัวจัดการไม้ก่อนข่าว**: 10 นาทีก่อนข่าว High ทำกับไม้ของ EA เองที่โดนข่าวดังนี้
   - ไม้ที่ "กำไรแล้ว" → เลื่อน SL ไปที่จุดคุ้มทุน (BE)
   - ไม้ที่ "ยังไม่กำไร" → ทำตาม config `pre_news_losing_action`: `close` (ค่าเริ่มต้น) หรือ `keep`
4. ส่งข้อมูลข่าวให้ AI ตัวเทรด โดยต่อท้าย `market_snapshot` และ prompt `hourly_review`
5. แสดงในแดชบอร์ด: ข่าวที่กำลังจะมา, ช่วงห้ามที่มีผลตอนนี้, สถานะแหล่งข้อมูล และบันทึกการเลื่อน BE / ปิดไม้
6. ทุกค่าเวลาและระดับข่าวตั้งได้ใน `config/settings.toml`

**ไม่ใช่เป้าหมาย (ของเฟสนี้)**
- Breaking news และการเรียก LLM ทุกแบบ (เฟส 2)
- ตัวรัน AI ตัวเทรดอัตโนมัติรายชั่วโมง และการปลุก AI รอบพิเศษหลังข่าว (เป็นงาน Sprint 3 หลังได้ API) เฟสนี้ทำแค่ "ข้อมูลพร้อมใช้" ให้รอบเหล่านั้น
- เทรดตามข่าวทันทีที่ตัวเลขออก (ผู้ใช้ไม่เลือกแนวทาง C)
- จัดการไม้ที่ผู้ใช้เปิดเองด้วยมือ (magic number ไม่ตรง)

**ผลลัพธ์ที่ถือว่าล้มเหลว แม้ระบบจะทำงาน**
- ให้ AI เป็นผู้ตัดสินว่าอยู่ช่วงห้ามหรือไม่ (ต้องเป็นโค้ด Python ที่ทำงานก่อนเรียก AI เสมอ)
- เปิดไม้ใหม่ได้ระหว่างช่วงห้าม เพราะข้อมูลปฏิทินหายหรือเก่า แล้วไม่มีใครรู้
- ตัวเลขข่าวที่ส่งให้ AI ผิดจากแหล่งจริง
- เวลาข่าวคลาดเพราะเขตเวลา (เวลาเซิร์ฟเวอร์โบรกเกอร์, เวลาฝั่งสหรัฐ, UTC)
- แตะไม้ที่ไม่ใช่ของ EA

## 3. ข้อจำกัด

- แพ็กเกจ Python `MetaTrader5` **ไม่มี API ปฏิทินข่าว** ต้องใช้โค้ด MQL5 (`CalendarValueHistory`, `CalendarEventById`, `CalendarCountryById`) ที่รันใน Terminal แล้วเขียนไฟล์ออกมา
- ไม่มี MT5 ในสภาพแวดล้อมพัฒนา (Linux) โค้ด MQL5 จึงคอมไพล์หรือทดสอบที่นี่ไม่ได้ ฝั่ง Python ต้องทดสอบด้วยไฟล์ตัวอย่าง
- ForexFactory feed (`https://nfs.faireconomy.media/ff_calendar_thisweek.json`) เป็น **feed ไม่เป็นทางการ**
  - ให้เฉพาะสัปดาห์ปัจจุบัน
  - ฟิลด์ที่มีคือ `title`, `country` (เป็นรหัสสกุลเงิน เช่น `USD`), `date` (ISO มี offset), `impact` (`High`/`Medium`/`Low`/`Holiday`), `forecast`, `previous`
  - **ไม่มีค่าจริง (actual)**
  - มี rate limit ต้องดึงไม่ถี่ (cache อย่างน้อย 1 ชั่วโมง)
- เวลาใน MQL5 calendar เป็น **เวลาเซิร์ฟเวอร์เทรด** ต้องแปลงเป็น UTC ฝั่ง MQL5 ก่อนเขียนไฟล์ โดยใช้ `TimeTradeServer() - TimeGMT()`
- โค้ดเดิมใช้ระบบ "legs" (`ea.risk.exposure.exposure_legs`) จับคู่สัญลักษณ์กับสกุลเงินอยู่แล้ว ต้องใช้ตัวเดียวกัน เพื่อให้ข่าว USD กระทบ EURUSD/GBPUSD/XAUUSD/BTCUSD และ US30 (ผ่าน override)
- ระบบมี journal (SQLite, WAL) และแดชบอร์ดอ่าน journal อย่างเดียว ต้องคงหลักนี้ไว้ แดชบอร์ดห้ามต่อ MT5 หรือเว็บข่าวเอง
- Python ≥ 3.11 และห้ามเพิ่ม dependency หนัก (ใช้ `urllib` ของ stdlib ดึง feed)

## 4. แนวทางที่พิจารณา

| แนวทาง | ข้อดี | ข้อเสีย |
|---|---|---|
| **A. ปฏิทิน MT5 ผ่านสคริปต์ MQL5** | ฟรี, ข้อมูลจาก MetaQuotes, มีค่าจริง/ค่าคาด/ระดับความสำคัญ, นาฬิกาเดียวกับเซิร์ฟเวอร์เทรด | ต้องคอมไพล์ MQL5 และเปิดทิ้งไว้ใน Terminal, ทดสอบที่นี่ไม่ได้ |
| **B. ForexFactory feed** | Python ล้วน ทดสอบได้ทันที | ไม่เป็นทางการ อาจหายหรือเปลี่ยน, ไม่มีค่าจริง, มี rate limit |
| C. API แบบเสียเงิน | เสถียร | มีค่ารายเดือน และ key เพิ่ม |
| ~~ให้ AI อ่านหน้าเว็บ~~ | – | ตัดทิ้ง: เสีย token, ตัวเลขอาจผิด หรือ AI แต่งตัวเลขเอง |

**ผู้ใช้เลือก: ทำทั้ง A และ B** โดย A เป็นแหล่งหลัก และ B เป็นตัวสำรอง

## 5. การออกแบบ

### 5.1 รูปแบบข้อมูลกลาง

```python
@dataclass(frozen=True)
class CalendarEvent:
    uid: str            # คีย์ไม่ซ้ำ: f"{source}:{id}" (A ใช้ value id ของ MT5; B ใช้ hash ของ title+currency+time)
    source: str         # "mt5" | "forexfactory"
    time_utc: datetime  # tz-aware UTC
    currency: str       # "USD", "EUR", ...
    title: str
    impact: str         # "high" | "medium" | "low" | "holiday"
    forecast: str | None
    previous: str | None
    actual: str | None  # B เป็น None เสมอ
    time_known: bool    # False = ข่าวไม่มีเวลาแน่นอน (MT5 time_mode TENTATIVE/DATE/NOTIME, FF "Tentative"/"All Day")
    effect: str | None  # จาก MT5 impact_type หลังค่าจริงออก: "positive" | "negative" (ต่อสกุลเงิน) ; B เป็น None
```

ค่าตัวเลขเก็บเป็น **ข้อความตามที่แหล่งให้มา** (เช่น `"3.2%"`, `"215K"`) ไม่แปลงเป็นตัวเลข เพื่อไม่ให้ตีความผิด
ถ้าแปลงเป็นตัวเลขได้ทั้งค่าจริงและค่าคาด ให้คำนวณ "ส่วนต่าง" แสดงเพิ่ม (เป็นงานของ builder)

**คำที่ใช้บรรยายผล (การตัดสินของผู้เขียน):** ใช้คำกลางเท่านั้น คือ "สูงกว่าค่าคาด" / "ต่ำกว่าค่าคาด" / "ตรงค่าคาด"
ห้ามใช้ beat/miss เพราะบางตัวชี้วัดค่ายิ่งสูงยิ่งแย่ต่อสกุลเงิน เช่น อัตราว่างงาน
ถ้าแหล่ง A ให้ `effect` มา ให้ต่อท้ายว่า "(MT5: ดีต่อ USD)" หรือ "(MT5: แย่ต่อ USD)" ส่วนแหล่ง B ไม่มีค่าจริงจึงไม่มีป้ายนี้

### 5.2 แหล่ง A: MT5 (หลัก)

- ไฟล์ `mql5/EA_CalendarExport.mq5` ใน repo เป็น **MQL5 Service** (`#property service`) ทำงานโดยไม่ต้องผูกกับกราฟ
- ทุก 60 วินาที ดึงข่าวช่วง [ตอนนี้ − 24 ชม., ตอนนี้ + 7 วัน] ทุกประเทศ ทุกระดับ ยกเว้น `CALENDAR_IMPORTANCE_NONE`
- เขียนไฟล์ JSON แบบ **atomic** (เขียนไฟล์ชั่วคราวแล้ว rename) ไปที่โฟลเดอร์ Common: `%APPDATA%\MetaQuotes\Terminal\Common\Files\ea_calendar.json` (ใช้ `FILE_COMMON`)
- รูปแบบไฟล์:
  ```json
  {"generated_utc": "2026-12-04T12:01:00Z", "server_offset_sec": 7200,
   "events": [{"id": 123, "time_utc": "...Z", "currency": "USD", "title": "Nonfarm Payrolls",
               "importance": "high", "time_mode": "datetime", "forecast": "180K", "previous": "150K",
               "actual": null, "impact_type": null}]}
  ```
- `time_mode` เป็น `datetime` | `date` | `notime` | `tentative` (จาก `MqlCalendarEvent.time_mode`) และ `impact_type` เป็น `positive` | `negative` | null (จาก `MqlCalendarValue.impact_type`)
- ฝั่ง Python: `MT5FileCalendar(path)` อ่านไฟล์ **ทุก 60 วินาทีเมื่อถูกเรียก** ถือว่า "สด" ถ้า `generated_utc` ไม่เก่ากว่า `mt5_stale_after_minutes` (ค่าเริ่มต้น 10)
  **และ** มีข่าวอย่างน้อย 1 รายการในช่วง 7 วันข้างหน้า (กันไฟล์ที่สดแต่ว่างเปล่า เช่น เขียนตอน Terminal หลุดการเชื่อมต่อ)
- offset เวลาเซิร์ฟเวอร์ใช้ค่าปัจจุบัน ข่าวที่อยู่หลังวันเปลี่ยนเวลา (DST) ของโบรกเกอร์อาจคลาด 1 ชม.ชั่วคราว แต่ไฟล์ถูกเขียนใหม่ทุก 60 วิ จึงถูกต้องเมื่อใกล้ข่าวซึ่งเป็นช่วงที่สำคัญ (การตัดสินของผู้สร้าง ยอมรับได้)
- ตั้ง path ใน config `[news] mt5_calendar_path` ได้ ค่าเริ่มต้นคือ path Common บน Windows

### 5.3 แหล่ง B: ForexFactory (สำรอง)

- `ForexFactoryCalendar(url, cache_path)` ดึงด้วย `urllib` (timeout 10 วิ)
- cache ลงไฟล์ JSON ใน `data/` ไม่ดึงซ้ำถ้า cache อายุน้อยกว่า `ff_refresh_minutes` (ค่าเริ่มต้น 60)
- ถ้าดึงไม่ได้ ให้ใช้ cache เดิมถ้ายังเป็นสัปดาห์เดียวกัน
- แปลง `impact` เป็นตัวพิมพ์เล็ก และแปลง `date` ที่มี offset เป็น UTC
- ข่าวที่มีเวลาเป็น "Tentative" / "All Day" หรือเวลาเที่ยงคืนพอดีตามเวลาฝั่ง feed ให้ถือว่า `time_known = False` (เที่ยงคืนพอดีของข่าว High แทบไม่มีจริง และมักเป็นค่าแทนของข่าวที่ไม่มีเวลา)

### 5.4 การรวมแหล่ง: `CalendarService`

- **ใช้ A ถ้า A สด** ใช้ B เมื่อ A ไม่สดหรือไม่มีไฟล์
- ไม่รวมสองแหล่งเข้าด้วยกัน เพราะชื่อข่าวไม่ตรงกัน และรวมแล้วจะเกิดข่าวซ้ำ
- คืนค่า `CalendarSnapshot(events, source_used, status)` โดย `status` เป็นหนึ่งใน `"ok_mt5" | "fallback_forexfactory" | "unavailable"`
- **เมื่อไม่มีแหล่งใดใช้ได้ (`unavailable`)**: ทำตาม config `calendar_unavailable_policy`
  - `block` (ค่าเริ่มต้น): ปฏิเสธไม้ใหม่ทุกไม้ด้วยด่าน `CALENDAR_UNAVAILABLE`
  - `allow`: ยอมให้เปิดไม้ได้ แต่แดชบอร์ดเตือน
  - เหตุผลของค่าเริ่มต้น: ห้ามเปิดไม้ระหว่างข่าวโดยไม่มีใครรู้ (ข้อล้มเหลวใน §2)

### 5.5 ด่าน `NEWS_BLACKOUT` ใน Risk Engine

- `PortfolioContext` รับฟิลด์ใหม่ `news_blackouts: Mapping[str, BlackoutInfo]` (key = ชื่อสกุลเงินหรือ leg) และ `calendar_status`
- ช่วงห้ามของข่าว High แต่ละข่าว**ที่มีเวลาแน่นอน** = [t − `blackout_before_min`, t + `blackout_after_min`] (ค่าเริ่มต้น 30/30)
- ข่าวที่ไม่มีเวลาแน่นอน (`time_known = False`): ทำตาม config `untimed_event_policy`
  - `inform` (**ค่าเริ่มต้น ผู้ใช้เลือก**): ไม่สร้างช่วงห้าม และ NewsGuard ไม่แตะไม้ แต่แสดงใน AI context ("today, time unknown: JPY High BoJ Policy Rate") และในแดชบอร์ด
  - `block_day`: ห้ามเปิดไม้ใหม่ของสกุลเงินนั้นตลอดวัน (UTC) ของข่าว
- ระดับข่าวที่ทำให้เกิดช่วงห้ามตั้งได้ใน `blackout_impacts` (ค่าเริ่มต้น `["high"]`)
- ไม้ใหม่บน symbol S ถูกปฏิเสธ ถ้า leg ใดของ S (จาก `exposure_legs`) อยู่ในช่วงห้าม
  - ข้อความระบุชื่อข่าวและเวลาที่ปลดล็อก เช่น `NEWS_BLACKOUT: USD Nonfarm Payrolls 19:30 · เปิดได้หลัง 20:00`
- ตรวจก่อนด่านอื่นของสัญญาณ (หลัง kill switch และ daily loss) เพื่อให้เหตุผลการปฏิเสธชัด
- Engine ยังเป็น pure function: service คำนวณช่วงห้ามแล้วส่งเข้ามา
- **ประหยัดค่า AI:** เพิ่มเมธอด `TradingService.tradeable_symbols(now)` คืนรายชื่อสัญลักษณ์ที่ไม่ติดช่วงห้าม ให้ตัวรัน AI ในอนาคตใช้ข้ามการเรียก LLM ได้

### 5.6 ตัวจัดการไม้ก่อนข่าว (`NewsGuard`)

- เรียกจากลูป `ea-cli monitor` ทุกรอบ (ทุก 30 วินาที) เพราะเป็น process เดียวที่ต่อ MT5 และทำงานต่อเนื่องในตอนนี้
  - Sprint 3 จะย้ายไปอยู่ใน worker
- สำหรับข่าวระดับใน `blackout_impacts` **ที่มีเวลาแน่นอน** และ `t − pre_news_action_min ≤ now < t` (ค่าเริ่มต้น 10 นาที ตามที่ผู้ใช้กำหนด) ให้วนดูไม้ที่ **magic ตรงกับ EA** และ leg ตรงสกุลเงินข่าว
  - **ไม้ที่ SL อยู่ที่ BE หรือดีกว่าอยู่แล้ว → ไม่แตะเลย** ไม่ว่ากำไรหรือไม่ (ความเสี่ยงเป็น 0 แล้ว ตามที่ตกลงกันว่า "ไม้ที่ถึงจุดคุ้มทุนแล้วปล่อยวิ่งต่อ")
  - **ตัดสินว่า "กำไรแล้ว":** ราคาปิดปัจจุบัน (BUY ดู Bid, SELL ดู Ask) ห่างจากราคาเปิดไปทางกำไร **มากกว่า** `(stops_level × point) + spread` → เลื่อน SL ไปที่ราคาเปิด (BE) ผ่าน `gateway.modify_position`
  - **ไม้ที่ไม่ผ่านเงื่อนไข "กำไรแล้ว":** ถ้า `pre_news_losing_action = "close"` ให้ `gateway.close_position` ถ้าเป็น `"keep"` ไม่ทำอะไร
- **ทำแค่ครั้งเดียวต่อ (ไม้, ข่าว):** บันทึก `(ticket, event uid)` ที่ทำแล้วใน journal (ตาราง kv หรือตารางใหม่) เพื่อไม่ทำซ้ำทุก 30 วินาที และไม่ทำซ้ำหลังรีสตาร์ท
- ถ้าโบรกเกอร์ปฏิเสธคำสั่ง ให้บันทึกข้อผิดพลาด และลองใหม่ในรอบถัดไปได้สูงสุด 3 ครั้ง
- `dry_run = true` → **ไม่ส่งคำสั่งจริง** แต่บันทึกว่า "จะทำ" (ให้เห็นในแดชบอร์ด)
- ทุกการกระทำบันทึกลง `decisions` ของ journal ด้วย `action` = `PRE_NEWS_BE` / `PRE_NEWS_CLOSE` / `PRE_NEWS_KEEP` และ `status` = `DONE` / `DRY_RUN` / `FAILED` พร้อมชื่อข่าวและ ticket

### 5.7 ข้อมูลข่าวสำหรับ AI

ต่อท้าย `market_snapshot` (และ prompt `hourly_review` ใน MCP) ด้วยส่วน:

```
## Economic calendar (source: mt5, times Asia/Bangkok)
blackout now: USD until 20:00 (Nonfarm Payrolls 19:30)
upcoming 4h: 19:30 USD High Nonfarm Payrolls f=180K p=150K | 21:00 USD Medium ISM Services f=52.1 p=51.8
released 2h: 19:30 USD High Nonfarm Payrolls a=250K f=180K (beat) | ...
```

- แสดงเฉพาะสกุลเงินที่เป็น leg ของ watchlist และระดับ `context_impacts` (ค่าเริ่มต้น `["high", "medium"]`)
- ข้อความ beat/miss/inline ทำเมื่อแปลงตัวเลขได้เท่านั้น ถ้าแปลงไม่ได้ให้แสดงตัวเลขดิบ
- เพิ่มกฎใน prompt: "อย่าเสนอ BUY/SELL สำหรับสัญลักษณ์ที่อยู่ใน blackout" (กันซ้ำกับด่านในโค้ด แต่ด่านในโค้ดเป็นตัวตัดสินจริง)

### 5.8 แดชบอร์ด

- **แถบสถานะ:** badge แหล่งปฏิทิน (`ปฏิทิน: MT5` เขียว / `ปฏิทิน: สำรอง FF` ส้ม / `ไม่มีปฏิทิน` แดง) และ badge `ช่วงห้าม: USD ถึง 20:00` เมื่อมีช่วงห้าม
- **แท็บใหม่ "ข่าว":** ตารางข่าว 48 ชม. ข้างหน้าและ 12 ชม. ที่ผ่านมา (เวลา, สกุลเงิน, ระดับ, ชื่อ, ค่าคาด, ค่าก่อน, ค่าจริง) กรองตามระดับได้ ข่าวที่อยู่ในช่วงห้ามถูกไฮไลต์
- แท็บ "การตัดสินใจของ AI" แสดงการกระทำ `PRE_NEWS_*` ร่วมด้วย
- ข้อมูลมาจาก journal เท่านั้น: `publish_status()` ใส่ `calendar_status` และช่วงห้ามลงใน snapshot (เล็ก)
  ส่วนรายการข่าวเต็มเก็บแยกเป็นค่าล่าสุดค่าเดียวใน journal (เช่น kv key `calendar_latest`) เพื่อไม่ให้ snapshot ทุก 30 วิที่เก็บ 90 วันบวมเกินไป และกรองเฉพาะสกุลเงินที่เป็น leg ของ watchlist
- โหมดสาธิต (streamlit.app) ต้องมีข่าวสมมติด้วย

### 5.9 Config ใหม่

```toml
[news]
enabled = true
mt5_calendar_path = ""            # ว่าง = path Common ค่าเริ่มต้นบน Windows
mt5_stale_after_minutes = 10
forexfactory_url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
forexfactory_enabled = true
ff_refresh_minutes = 60
calendar_unavailable_policy = "block"   # block | allow
blackout_impacts = ["high"]
blackout_before_min = 30
blackout_after_min = 30
pre_news_action_min = 10
pre_news_losing_action = "close"        # close | keep
untimed_event_policy = "inform"         # inform | block_day
context_impacts = ["high", "medium"]
context_ahead_hours = 4
context_released_hours = 2
```

`enabled = false` → ปิดทั้งระบบข่าว (ไม่มีด่านข่าว ไม่มีตัวจัดการไม้) ใช้ตอนทดสอบหรือเมื่อต้องการปิดชั่วคราว

### 5.10 การทดสอบ

- ไฟล์ตัวอย่าง JSON ของทั้ง A และ B ใน `tests/fixtures/`
- **การแปลงข้อมูล:** offset เขตเวลา, impact, ค่า null
- **การเลือกแหล่ง:** A สด / A เก่า → B / ทั้งคู่ไม่มี → `block` หรือ `allow`
- **ช่วงห้าม:** ขอบเวลาเข้าและออกพอดี, ข่าว USD บล็อก XAUUSD และ US30 (override), ข่าว JPY ไม่บล็อก EURUSD
- **`NewsGuard` ด้วย FakeGateway:**
  - ไม้กำไร → BE
  - ไม้กำไรน้อยกว่าเกณฑ์ → ถือว่าไม่กำไร
  - ไม้ขาดทุน → close หรือ keep ตาม config
  - ไม้ magic อื่น → ไม่แตะ
  - ทำซ้ำไม่ได้, dry_run ไม่ส่งคำสั่ง, คำสั่งล้มเหลว → ลองซ้ำไม่เกิน 3 ครั้ง
- **ส่วนต่อท้าย snapshot และแดชบอร์ด:** ใช้ AppTest ตรวจว่าแสดงแท็บข่าวและ badge
- ไฟล์ MQL5 ทดสอบอัตโนมัติไม่ได้ ต้องมีขั้นตอนทดสอบมือใน README: คอมไพล์ → เปิด Service → ตรวจไฟล์ JSON ด้วย `ea-cli calendar`

### 5.11 คำสั่ง CLI

- `ea-cli calendar`: แสดงแหล่งที่ใช้, สถานะ, ข่าว 24 ชม. ข้างหน้า, ช่วงห้ามตอนนี้ **และ legs ของแต่ละสัญลักษณ์ใน watchlist** ใช้ตรวจระบบหลังติดตั้ง
  (ต้องเช็กว่าโบรกเกอร์รายงาน XAUUSD/BTCUSD ให้ base เป็น XAU/BTC จริง ไม่อย่างนั้นข่าว USD อาจไม่บล็อกสัญลักษณ์เหล่านี้ แก้ได้ด้วย `exposure_overrides`)

## 6. สิ่งที่เหลือให้ผู้สร้างตัดสินใจ

- โครงไฟล์และชื่อโมดูลภายใน (เสนอ `src/ea/news/`)
- รายละเอียดการแปลงตัวเลข ("215K", "3.2%", "-0.1%") สำหรับ beat/miss
- จะเก็บ "ทำแล้ว" ของ NewsGuard ในตาราง kv หรือสร้างตารางใหม่
- หน้าตาแท็บข่าว ให้ใช้รูปแบบเดียวกับแท็บอื่นที่มีอยู่
- โค้ด MQL5: วิธี map `CalendarCountryById` → currency และการจัดการ value ที่ยังไม่มีค่าจริง

## 7. คำตอบจากผู้ใช้หลังการตรวจ

1. **ข่าว High ที่ไม่มีเวลาแน่นอน** → ไม่ห้ามเทรด แต่แจ้ง AI และแดชบอร์ด (`untimed_event_policy = "inform"`) และมีตัวเลือก `block_day` ใน config

## 8. การตัดสินใจของผู้เขียนและผู้สร้าง (ตรวจได้)

- ใช้คำกลาง "สูงกว่า/ต่ำกว่าค่าคาด" แทน beat/miss และใช้ป้าย "ดี/แย่ต่อสกุลเงิน" เฉพาะเมื่อ MT5 ให้มา (§5.1)
- ไม้ที่ SL อยู่ที่ BE หรือดีกว่าแล้ว ไม่ถูกปิดหรือแก้ก่อนข่าว (§5.6)
- ไฟล์ MT5 ที่สดแต่ว่างเปล่าถือว่าใช้ไม่ได้ (§5.2)
- ยอมรับความคลาดเคลื่อนช่วง DST ชั่วคราว เพราะไฟล์อัปเดตทุก 60 วิ (§5.2)
- รายการข่าวเต็มเก็บเป็นค่าล่าสุดค่าเดียว ไม่ใส่ใน snapshot ทุกรอบ (§5.8)
- ตัวจัดการไม้ก่อนข่าวใช้ระดับข่าวตาม `blackout_impacts` ไม่ fix ไว้ที่ High (§5.6)
