# ออกแบบ: ตัวรัน AI อัตโนมัติรายชั่วโมง (AI Worker) ผ่าน maxplus

สถานะ: รอผู้ใช้อนุมัติ · 2026-12-02

## 1. เจตนาและเหตุผล

ตามเอกสาร proposal เดิม ระบบต้องเป็น **autonomous**: ทุกชั่วโมง AI วิเคราะห์ตลาดและเสนอไม้เอง โดยไม่ต้องมีคนสั่งผ่าน MCP
ตอนนี้มีทุกชิ้นแล้ว ยกเว้น "ตัวเรียก AI + ตัวตั้งเวลา" ได้แก่ prompt, schema สัญญาณ, ตัว parse, Risk Engine, ปฏิทินข่าว, ตัวจัดการไม้ก่อนข่าว และ monitor
ผู้ใช้มี API ผ่าน **maxplus** (relay ของ Claude) ที่ `https://api.maxplus-ai.cc/claude-native` ซึ่งรองรับรูปแบบ Anthropic Messages (`/v1/messages`, `/v1/models`) และส่ง key ผ่าน `x-api-key: ccsk-...`

ผู้ใช้เลือก **แนวทาง A**: ทุกชั่วโมงส่งคำขอเดียวที่รวมทุกสัญลักษณ์ที่เทรดได้

## 2. เป้าหมาย / ไม่ใช่เป้าหมาย / ผลลัพธ์ที่ถือว่าล้มเหลว

**เป้าหมาย**
1. คำสั่ง `ea-cli worker` เป็น process เดียวที่รันบน VPS ตลอด 24 ชม.
   - ทำงานแทน `ea-cli monitor` ทั้งหมด: ทุก 30 วิ รัน NewsGuard และส่ง snapshot ให้แดชบอร์ด
   - **รอบ AI รายชั่วโมง** เพิ่มเข้ามา
2. รอบ AI: สร้างข้อมูล → เรียก Claude ครั้งเดียว → ตรวจ JSON → ส่งทุกสัญญาณผ่าน `TradingService.submit_signal` (Risk Engine เดิม และ dry_run เดิม)
3. **ไม่เรียก AI เลย (ไม่เสียเงิน)** เมื่อไม่มีทางได้ไม้ใหม่ (ดู §5.3)
4. **ล้มเหลวอย่างปลอดภัย:** API ล่ม, timeout, key ผิด, AI ปฏิเสธ หรือ JSON เสีย → ไม่มีไม้ใหม่ บันทึกสาเหตุ และรอบถัดไปลองใหม่ตามปกติ ส่วน NewsGuard และ snapshot ทำงานต่อ
5. บันทึกทุกรอบลง journal: เวลา, โมเดล, token ที่ใช้, request id, ผล, สัญญาณที่ได้ แดชบอร์ดแสดงสถานะรอบ AI ล่าสุดและ token สะสม
6. คำสั่ง `ea-cli ai-check` สำหรับทดสอบบน VPS:
   - ดึงรายชื่อโมเดลจาก `/v1/models`
   - ส่งคำขอเล็ก 1 ครั้งเพื่อยืนยัน key, โมเดล, การบังคับ JSON และ refusal fallback ผ่าน relay
   - **ไม่ส่งสัญญาณเข้า Risk Engine**

**ไม่ใช่เป้าหมาย**
- Breaking news worker (เฟสถัดไป)
- ให้ AI เรียกเครื่องมือเอง (แนวทาง C) หรือส่งแยกทีละสัญลักษณ์ (แนวทาง B)
- รอบพิเศษนอกตารางหลังข่าว เพราะรอบต้นชั่วโมงตรงกับเวลาปลดช่วงห้ามของข่าว :30 อยู่แล้ว
- เก็บ key ในเครื่อง cloud, GitHub, config หรือ Streamlit
- คำนวณค่าเงินจริง: เก็บเฉพาะจำนวน token เพราะราคาของ pool maxplus ไม่เปิดให้โปรแกรมอ่าน

**ผลลัพธ์ที่ถือว่าล้มเหลว แม้ระบบจะทำงาน**
- AI เปิดไม้ได้โดยข้าม Risk Engine หรือกำหนด lot เอง
- เรียก AI ทั้งที่ไม่มีทางได้ไม้ (เสียเงินฟรี) หรือเรียกซ้ำหลายครั้งในชั่วโมงเดียว เช่น หลังรีสตาร์ท
- API ล้มแล้วทำให้ NewsGuard หรือ heartbeat หยุด
- key รั่วลง log, journal หรือแดชบอร์ด
- worker ตายเงียบโดยไม่มีใครรู้ (แดชบอร์ดต้องแสดงว่ารอบ AI ล่าสุดเกิน 2 ชม.)

## 3. ข้อจำกัด

- ใช้ **Anthropic Python SDK** (`anthropic` ≥ 2.16) ตั้ง `base_url` ห้ามใช้ OpenAI shim หรือ `requests` ดิบ
- key มาจาก environment variable **`MAXPLUS_API_KEY`** เท่านั้น (ชื่อตั้งได้ใน config `[ai] api_key_env`) ถ้าไม่มี key ให้ worker ทำงานต่อโดยไม่มีรอบ AI และเตือนครั้งเดียว
- relay อาจไม่รองรับบางฟีเจอร์ ทุกฟีเจอร์เสริมต้องปิดได้ใน config: structured outputs (`output_config.format`), refusal fallback (beta `server-side-fallback-2026-07-01`, `fallbacks: "default"`) และ prompt caching
- SDK 2.16: `fallbacks` มีเฉพาะ `client.beta.messages.create` ส่วน `output_config` มีทั้งสองแบบ
- `claude-opus-5-5`: thinking เปิดตลอด (ห้ามส่ง `{type:"disabled"}`), effort ค่าเริ่มต้นของโมเดลคือ `medium` (ตั้งให้ชัดใน config), ไม่มี assistant prefill และต้องเช็ก `stop_reason == "refusal"` ก่อนอ่านเนื้อหา
- เทสต์รันบน Linux โดยไม่มี MT5 และไม่ยิง API จริง: ใช้ client ปลอมที่ inject เข้าไป
- Python ≥ 3.11 และใช้รูปแบบโค้ดเดิม (service, journal, cli, dataclass config)

## 4. แนวทางที่พิจารณา

| แนวทาง | ข้อดี | ข้อเสีย |
|---|---|---|
| **A. คำขอเดียวต่อชั่วโมง ทุกสัญลักษณ์ (ผู้ใช้เลือก)** | ถูกที่สุด, AI เห็นทั้งพอร์ต, คาดเดาได้, ใช้ของเดิม | ความละเอียดต่อสัญลักษณ์อาจลดลงเมื่อ watchlist ยาว |
| B. แยกทีละสัญลักษณ์ | โฟกัสต่อกราฟ | แพงขึ้นราว 5 เท่า, ไม่เห็นภาพพอร์ต |
| C. เอเจนต์เรียกเครื่องมือเอง | ยืดหยุ่น | แพง, คาดเดายาก, relay อาจไม่รองรับ tool use |
| ~~Managed Agents~~ | – | ตัดทิ้ง: ต้องใช้ API ของ Anthropic ตรง ไม่ผ่าน relay |

โมเดล: `claude-opus-5-5` (ค่าเริ่มต้นที่แนะนำ) ตั้งได้ใน config ผู้ใช้เห็นตารางราคา Sonnet/Haiku แล้ว

## 5. การออกแบบ

### 5.1 Config ใหม่ `[ai]`

```toml
[ai]
enabled = true
base_url = "https://api.maxplus-ai.cc/claude-native"
api_key_env = "MAXPLUS_API_KEY"
model = "claude-opus-5-5"
effort = "medium"                 # low | medium | high | xhigh | max
max_tokens = 16000
timeout_seconds = 300
max_retries = 0                   # ไม่ยิงซ้ำเอง: ยิงซ้ำหลัง timeout อาจโดนคิดเงินสองครั้ง พลาดรอบนี้ก็รอชั่วโมงหน้า
structured_output = true          # output_config.format = SIGNAL_JSON_SCHEMA; ปิดถ้า relay ไม่รองรับ
refusal_fallback = true           # beta server-side fallback; ปิดถ้า relay ไม่รองรับ
prompt_cache = true               # cache_control ที่ system prompt
minute_offset = 1                 # รันที่นาที :01 ให้แท่ง M5 ของ :55 ปิดและ snapshot อัปเดต
market_stale_minutes = 10         # tick ไม่ขยับเกินนี้ = ตลาดปิด (สุดสัปดาห์ วันหยุด ช่วงพักของทองคำ)
trade_weekends = false            # ผู้ใช้เลือก: เทรดเฉพาะจันทร์-ศุกร์ (UTC) ทุกสัญลักษณ์ รวม BTCUSD
```

ค่า `effort` ต้องอยู่ในชุดที่อนุญาต ถ้าไม่ใช่ให้ raise `ValueError` เหมือน `[news]` เพื่อกันพิมพ์ผิดแล้วระบบทำงานแบบหลวมๆ

### 5.2 ตัวเรียก Claude: `ea/llm/client.py`

- Interface `LLMClient.complete(system: str, user: str) -> LLMResult`
- `LLMResult` ประกอบด้วย:
  - `text: str`
  - `stop_reason: str | None`
  - `model: str`: โมเดลที่ตอบจริง (อาจเป็นโมเดลสำรองจาก fallback)
  - `request_id: str | None`
  - `usage`: `input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`
  - `refused: bool`, `fallback_used: bool`
- `AnthropicLLM(cfg: AIConfig, api_key: str, client=None)` สร้าง `anthropic.Anthropic(base_url=..., api_key=..., timeout=..., max_retries=...)`
  - `system` เป็น text block เดียว มี `cache_control: {"type":"ephemeral"}` เมื่อ `prompt_cache`
  - `output_config = {"effort": cfg.effort}` และเพิ่ม `"format": {"type":"json_schema","schema": <strict schema>}` เมื่อ `structured_output`
    - **ห้ามส่ง `SIGNAL_JSON_SCHEMA` ตรงๆ** เพราะ structured outputs จะตอบ 400: ต้องมี `additionalProperties: false` ทุก object และไม่รองรับ `minimum`/`maximum`
    - ให้ทำ strict copy แยก (`STRICT_SIGNAL_SCHEMA`) ส่วนการตรวจ 1–10 ยังอยู่ใน `parse_signals` ตามเดิม
  - ไม่ส่ง `thinking` (opus-5-5 เปิดเองแบบ adaptive)
  - `refusal_fallback = true` → `client.beta.messages.create(..., betas=["server-side-fallback-2026-07-01"], fallbacks="default")` ถ้าไม่ใช่ → `client.messages.create(...)`
  - อ่านเฉพาะ block `type == "text"` แล้วต่อกัน ข้าม thinking block
    - **ถ้ามี block `type == "fallback"`:** อ่านเฉพาะ text **หลัง fallback block สุดท้าย** เพราะก่อนหน้านั้นเป็นคำตอบครึ่งเดียวของโมเดลที่ปฏิเสธ
    - `fallback_used` ดูจาก entry `type == "fallback_message"` ใน `usage.iterations`
- ข้อผิดพลาดของ SDK (เช่น `APIConnectionError`, `RateLimitError`, `APIStatusError`, `AuthenticationError`) **ไม่จับใน client** แต่ส่งต่อให้ worker จับ
- **ห้าม log key** และข้อความ error ต้องไม่มี header

### 5.3 รอบ AI: `ea/worker.py` → `AIWorker.run_cycle(now) -> CycleResult`

ลำดับ (ข้ามก่อนเรียก AI ทุกกรณีที่เป็นไปได้ เพื่อไม่ให้เสียเงิน):
1. ถ้า `ai.enabled = false` หรือไม่มี key → ไม่เขียนแถวลง journal ทุกชั่วโมง (กันขยะ) อัปเดตเฉพาะ `ai_cycle_latest` ให้แดชบอร์ดแสดง badge `AI: ปิดอยู่` (เทา) หรือ `AI: ไม่มี key` (ส้ม)
2. ถ้า Kill switch เปิด → `SKIPPED: kill switch`
2.5 ถ้า `trade_weekends = false` และวันนี้เป็นเสาร์หรืออาทิตย์ (UTC) → `SKIPPED: weekend`
   - ช่วงตลาด FX เปิดเย็นวันอาทิตย์ (ราว 21:00–22:00 UTC) ก็ข้ามด้วย จนถึงวันจันทร์ 00:00 UTC (07:00 เวลาไทย) ถือว่าเลี่ยงช่วงเปิดตลาดที่สภาพคล่องต่ำ
3. ถ้า daily loss ถึงเพดาน → `SKIPPED: daily loss` (เช็กจาก `account_status()` เทียบ `max_daily_loss_pct`)
4. ถ้าเปิดไม้ครบ `max_open_positions` แล้ว หรือ heat + `risk_per_trade_pct` > `max_portfolio_heat_pct` → `SKIPPED: portfolio full`
5. ถ้ามีโพซิชันที่ไม่มี SL → `SKIPPED: position without SL` เพราะ engine จะปฏิเสธทุกไม้อยู่แล้ว
6. `symbols = service.tradeable_symbols()` แล้วตัดออกต่อ:
   - สัญลักษณ์ที่ `trade_allowed = false`
   - สัญลักษณ์ที่มีโพซิชันอยู่แล้ว เมื่อ `one_position_per_symbol = true`
   - **สัญลักษณ์ที่ตลาดปิด:** tick ล่าสุดเก่ากว่า `market_stale_minutes` (สุดสัปดาห์ วันหยุด ช่วงพักของทองคำ)

   ถ้าเหลือว่าง → `SKIPPED: no tradeable symbols` และใส่เหตุผลหลักในข้อความ (เช่น "market closed", "news blackout", "calendar unavailable")
7. สร้าง prompt:
   - `system = SYSTEM_PROMPT` (คงที่ cache ได้)
   - `user = build_user_prompt([market_snapshot(symbols)], portfolio_summary())` โดย `market_snapshot` ต่อท้ายปฏิทินข่าวอยู่แล้ว
8. เรียก `llm.complete()` **ใน background thread** (ดู §5.5) ถ้ามี exception ของ SDK หรือ timeout → `FAILED: <ชนิด error>`
9. ถ้า `refused` → `FAILED: refusal`
10. `parse_signals(text)`:
   - ถ้าไม่มีสัญญาณที่ถูกต้องเลยและมี error → `FAILED: invalid output`
   - **ทิ้งสัญญาณของสัญลักษณ์ที่ไม่อยู่ใน `symbols`** (บันทึกเป็น error ของรอบ)
   - ถ้ามีสัญญาณซ้ำสัญลักษณ์เดียวกัน ใช้ตัวแรก
11. ส่ง BUY/SELL ทุกตัวเข้า `service.submit_signal()` ตามลำดับ ส่วน HOLD ก็ส่งด้วยเพื่อให้ journal บันทึกเหตุผล (engine คืน HOLD)
    สัญญาณที่สองอาจโดนปฏิเสธเพราะสัญญาณแรกทำให้ heat เต็ม ซึ่งถูกต้อง เพราะ Risk Engine เป็นตัวตัดสิน
12. `OK: n signals, k approved`

### 5.4 กันเรียกซ้ำในชั่วโมงเดียว (รวมหลังรีสตาร์ท)

- ใช้ journal kv `ai_cycle_last_hour` = `"YYYY-MM-DDTHH"` (UTC)
- `run_cycle` จะทำงานเฉพาะเมื่อ `now.minute >= minute_offset` และชั่วโมงนั้นยังไม่ได้รัน
- บันทึกค่านี้ **ก่อน**เรียก AI เพื่อไม่ให้ exception ทำให้ยิงซ้ำ
- รอบที่ `SKIPPED` ก็นับว่ารันแล้วในชั่วโมงนั้น เพื่อไม่ให้วนเช็กทุก 30 วิ
- ถ้า worker ตายแล้วเริ่มใหม่ในชั่วโมงเดิมหลัง :01 จะรันได้ถ้าชั่วโมงนั้นยังไม่ถูกบันทึก แต่ไม่รันย้อนหลังของชั่วโมงก่อน

### 5.5 Worker loop: `ea-cli worker [--interval 30]`

- ทุกรอบ (30 วิ) ทำตามลำดับ แต่ละขั้นมี try ของตัวเอง ขั้นหนึ่งล้มต้องไม่ทำให้ขั้นอื่นหยุด:
  1. `run_news_guard()`
  2. `ai_worker.tick(now)`
  3. `publish_status()`
- **การเรียก Claude ห้าม block ลูป 30 วิ** เพราะ Opus อาจใช้ 1–3 นาที ถ้า block จะทำให้ heartbeat ค้าง และช่วง 10 นาทีก่อนข่าวอาจหลุดไปทั้งช่วง
  - `tick()` บน main thread: ถึงเวลาตาม §5.4 → ทำขั้น 1–7 (อ่าน MT5 และสร้าง prompt) แล้วส่ง `llm.complete` ไปรันใน **background thread** (ทีละงานเดียว)
  - `tick()` รอบถัดๆ ไป: ถ้างานเสร็จแล้ว ทำขั้น 9–12 **บน main thread** (`submit_signal` ใช้ MT5 ซึ่งห้ามเรียกจากสอง thread)
  - ถ้ายังมีงานค้าง ไม่เริ่มงานใหม่
  - **ตรวจราคาก่อนส่งสัญญาณ:** ราคาที่ AI เห็นอาจผ่านมาหลายนาทีแล้ว แต่ด่าน `STALE_ENTRY` (entry ต้องห่างราคาจริงไม่เกิน 0.5 ATR) และราคาจริงตอนส่ง จะจัดการให้เอง
- `ea-cli monitor` เดิมยังอยู่ ใช้เมื่อไม่ต้องการ AI
- **ห้ามรัน `worker` กับ `monitor` พร้อมกัน** (README เตือน) ตัวกันซ้ำ §5.4 ช่วยกันรอบ AI ซ้ำได้อยู่แล้ว

### 5.6 บันทึก

- แต่ละรอบเขียน `journal.log_decision`:
  - signal = `{"action": "AI_CYCLE", "symbol": "", "model": ..., "symbols": [...], "rationale": <สรุปสั้น>}`
  - decision = `{"status": "OK" | "SKIPPED" | "FAILED", "symbol": "", "rejections": [], "metrics": {usage..., "request_id", "stop_reason", "fallback_used", "signals": n, "approved": k, "errors": [...]}}`
- kv `ai_cycle_latest` = สรุปรอบล่าสุด (เวลา, สถานะ, เหตุผล, โมเดล, usage) สำหรับแดชบอร์ด
- kv `ai_tokens_month:YYYY-MM` = ผลรวม input/output/cache tokens ของเดือนนั้น
- **ไม่บันทึก prompt หรือคำตอบเต็มทุกครั้ง** เพราะ journal จะบวม ทุกสัญญาณมี rationale อยู่แล้วผ่าน `submit_signal` แต่ถ้ารอบ `FAILED: invalid output` ให้เก็บข้อความตอบ 2,000 ตัวอักษรแรกไว้ใน metrics เพื่อหาสาเหตุ

### 5.7 แดชบอร์ด

- Badge ส่วนหัว:
  - `AI: hh:mm ✓` (เขียว, OK หรือ SKIPPED)
  - `AI: hh:mm ✗` (แดง, FAILED) ชี้แล้วแสดงเหตุผล (`help`)
  - `AI: ไม่ทำงาน` (เทา) เมื่อไม่มีรอบเกิน 2 ชม. หรือไม่เคยรัน
- แท็บ "การตัดสินใจของ AI":
  - แถว `AI_CYCLE` แสดงในตารางเดิม
  - เพิ่มการ์ด "token เดือนนี้" (input / output / cache read) และ "โมเดล"
- โหมดสาธิตมีข้อมูลรอบ AI สมมติ

### 5.8 `ea-cli ai-check`

1. ตรวจว่ามี key ใน env หรือไม่ ถ้าไม่มีให้บอกชื่อ env ที่ต้องตั้ง
2. `client.models.list()` พิมพ์รายชื่อโมเดล และบอกว่าโมเดลใน config อยู่ในรายชื่อไหม
3. เรียก `complete()` ด้วย system สั้นๆ ให้ตอบ `{"signals":[{"symbol":"TEST","action":"HOLD","confidence":1,"rationale":"ping"}]}` แล้วพิมพ์ stop_reason, model, usage และผล parse
4. ถ้าข้อ 3 ล้ม ให้ลองใหม่โดยปิดทีละฟีเจอร์ (`refusal_fallback` → `structured_output` → `prompt_cache`) แล้วรายงานว่าควรปิดตัวไหนใน config
   **ไม่แก้ config เอง**

### 5.9 การทดสอบ

- `FakeLLM` คืน `LLMResult` ตามที่กำหนด หรือ raise exception ของ SDK
- ทดสอบทุกเงื่อนไขข้ามใน §5.3 และยืนยันว่าไม่เรียก LLM ในกรณีเหล่านั้น
- กรณีปกติ: สัญญาณถูกส่งเข้า Risk Engine, ผลอนุมัติและปฏิเสธถูกบันทึก, dry_run ไม่ส่งออเดอร์
- กรณีผิดพลาด: exception ของ SDK, refusal, JSON เสีย, สัญญาณนอกรายการ, สัญญาณซ้ำ
- กันซ้ำในชั่วโมงเดียว รวมกรณี Journal ใหม่บนไฟล์เดิม (จำลองการรีสตาร์ท)
- `AnthropicLLM` ใช้ client ปลอมที่บันทึก kwargs เพื่อยืนยัน:
  - base_url, model, `output_config` (effort และ format), cache_control
  - เส้นทาง beta พร้อม `betas` และ `fallbacks` เมื่อเปิด fallback
  - การรวม text block และการข้าม thinking block
- Worker loop: ขั้นหนึ่งล้ม ขั้นอื่นยังทำงาน
- แดชบอร์ด: badge AI และการ์ด token ใน AppTest (ข้อมูลจริงและโหมดสาธิต)
- config: ค่า effort ผิดต้อง raise

## 6. สิ่งที่เหลือให้ผู้สร้างตัดสินใจ

- โครงไฟล์ย่อยและชื่อคลาสภายใน ยกเว้นชื่อที่กำหนดไว้แล้ว
- ข้อความสรุปสั้นใน rationale ของ `AI_CYCLE`
- หน้าตาการ์ด token ในแดชบอร์ด ให้ใช้รูปแบบเดียวกับการ์ดเดิม

## 7. คำตอบจากผู้ใช้หลังการตรวจ

- **BTCUSD วันหยุด:** เทรดเฉพาะจันทร์-ศุกร์ทุกสัญลักษณ์ (`trade_weekends = false`) และเปิดวันหยุดได้ใน config

## 7.1 การตัดสินใจของผู้เขียนหลังการตรวจ (ตรวจได้)

- เรียก Claude ใน background thread แต่อ่าน MT5 และส่งสัญญาณบน main thread (§5.5) เพื่อให้ NewsGuard และ heartbeat ไม่ค้าง
- `max_retries = 0` และ `timeout = 300` วิ: ไม่ยิงซ้ำเองเพราะอาจโดนคิดเงินสองครั้ง พลาดก็รอชั่วโมงหน้า
- ตลาดปิด = tick เก่ากว่า 10 นาที ให้ตัดสัญลักษณ์นั้นออก ถ้าไม่เหลือเลยก็ข้ามรอบ
- ตัดสัญลักษณ์ที่ถือโพซิชันอยู่แล้วหรือเทรดไม่ได้ออกก่อนสร้าง prompt และข้ามทั้งรอบถ้ามีไม้ไม่มี SL
- AI ปิดอยู่หรือไม่มี key → badge เทาหรือส้ม และไม่เขียนแถวลง journal ทุกชั่วโมง
- ใช้ schema แบบ strict สำหรับ structured outputs และอ่าน text หลัง fallback block สุดท้าย

## 8. การตัดสินใจของผู้เขียน (ร่างแรก)

- ใช้ `claude-opus-5-5` และ effort `medium` เป็นค่าเริ่มต้น (ผู้ใช้รับแนวทาง A กับโมเดลที่แนะนำ)
- เปิด refusal fallback แบบ `"default"` เป็นค่าเริ่มต้น และปิดได้ถ้า relay ไม่รองรับ
- รันที่นาที :01 ของทุกชั่วโมง
- `worker` รวมงานของ `monitor` ไว้ใน process เดียว เพราะต่อ MT5 แค่ครั้งเดียว
- รอบที่ข้ามก็นับว่ารันแล้วในชั่วโมงนั้น
