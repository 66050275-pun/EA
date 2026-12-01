# EA: Autonomous AI Trading Agent บน MetaTrader 5

โครงตามเอกสาร *Autonomous AI Trading Agent System* (v1.0) ครอบคลุม **Sprint 1 (Core MCP & Local Execution)** และ **Sprint 2 (Risk Engine และการเตรียมข้อมูลให้ AI)**

หลักการ: **AI คิด แต่ Python เป็นคนตัดสินและกดส่งออเดอร์**
AI เสนอได้แค่ทิศทาง จุด Entry / SL / TP และความมั่นใจ ส่วนขนาด Lot และการอนุมัติเป็นของ Risk Engine แบบ deterministic ทั้งหมด
ใน MCP **ไม่มีเครื่องมือไหนรับค่า Lot** และ **ไม่มีเครื่องมือปลด Kill Switch** (ปลดได้จาก CLI โดยคนเท่านั้น)

```
 AI client (Claude Desktop / LLM API)
        │  MCP tools: อ่านข้อมูล + เสนอสัญญาณ
        ▼
 mcp_server.py ──► service.py ──► risk/engine.py  (ตัดสิน + คำนวณ Lot)
                        │                 ▲
                        ▼                 │ ข้อมูลพอร์ต/ราคา
                   journal.py      gateway/mt5.py ──► MT5 Terminal (IPC)
                   (SQLite)
```

## สิ่งที่ทำแล้ว

| โมดูล | หน้าที่ |
|---|---|
| `gateway/base.py` | Interface `BrokerGateway` ใช้ตัวเดียวกันทุกโบรกเกอร์ (เพิ่ม cTrader/IBKR ภายหลังได้โดยไม่แตะ Risk Engine) |
| `gateway/mt5.py` | เชื่อม MT5 ผ่านแพ็กเกจ `MetaTrader5` ทางการ ได้แก่ ราคา แท่งเทียน (เฉพาะแท่งที่ปิดแล้ว) สเปกสัญญา ส่ง/แก้/ปิดออเดอร์ และเลือก filling mode อัตโนมัติ |
| `risk/sizing.py` | Fixed 1% Risk ปัด Lot **ลง** ตาม `volume_step` ถ้า Lot ขั้นต่ำเสี่ยงเกินงบจะปฏิเสธ |
| `risk/engine.py` | ด่านตรวจทั้งหมด (ดูตารางด้านล่าง) |
| `risk/exposure.py` | Net Currency Exposure ตามตัวอย่างในเอกสาร (EURUSD + XAUUSD → บล็อก Long GBPUSD) |
| `risk/correlation.py` | Correlation matrix จากผลตอบแทน H1 ที่จัดเวลาให้ตรงกัน |
| `llm/condense.py` | ย่อกราฟ M5 เป็นข้อความสั้น ได้แก่ ATR, EMA20/50, Swing High/Low และแท่งล่าสุด (ประมาณ 2 KB ต่อสินทรัพย์) |
| `llm/schema.py` | ตรวจรูปแบบ JSON ที่ AI ตอบ ถ้าผิดรูปแบบจะทิ้ง ไม่เดา |
| `llm/prompts.py` | System prompt สำหรับเรียก API ตรง และสำหรับใช้ผ่าน MCP |
| `journal.py` | SQLite เก็บ Kill Switch (คงอยู่หลังรีสตาร์ท), Equity ต้นวัน และทุกการตัดสินใจ (ใช้ประเมินผล forward test) |
| `mcp_server.py` | MCP server (MCP Python SDK v2 ซึ่ง FastMCP เปลี่ยนชื่อเป็น `MCPServer`) |
| `cli.py` | คำสั่งสำหรับผู้ดูแลระบบ: ตรวจสถานะ ดูสเปก ทดสอบสัญญาณ เปิด/ปิด Kill Switch |

### ด่านตรวจของ Risk Engine

| ด่าน | ค่าเริ่มต้น |
|---|---|
| Kill Switch | ถ้าเปิดอยู่ บล็อกทุกอย่าง |
| Max Daily Loss | ขาดทุน 3% จาก Equity ต้นวัน → เปิด Kill Switch อัตโนมัติ ต้องปลดด้วยมือ |
| โพซิชันที่ไม่มี SL | บล็อกการเปิดออเดอร์ใหม่ทั้งหมด (ความเสี่ยงไม่มีเพดาน) |
| ทิศของ SL/TP | ตรวจกับราคาจริง (Ask/Bid) ไม่ใช่ราคาที่ AI บอก |
| R:R | ≥ 1.5 |
| Confidence | ≥ 6 จาก 10 |
| Entry ของ AI ห่างราคาจริง | ≤ 0.5 ATR (กันราคาเก่าหรือราคาที่ AI แต่งขึ้น) |
| ระยะ SL | 0.5–6 ATR และไม่ต่ำกว่า stops level ของโบรกเกอร์ |
| Spread | ≤ 20% ของระยะ SL |
| Portfolio Heat | ≤ 3% (โพซิชันที่เลื่อน SL ถึงจุดคุ้มทุนแล้วนับเป็น 0%) |
| Net Currency Exposure | ≤ ±2% ต่อสกุลเงิน |
| Correlation | ความเสี่ยงรวมของคู่ที่ correlation ≥ 0.8 ในทิศเดียวกัน ≤ 2% |
| จำนวนโพซิชัน | ≤ 3 และไม่เปิดซ้ำสัญลักษณ์เดิม |

### จุดที่ปรับจากเอกสารต้นฉบับ

1. **สูตร Lot เพิ่ม `tick_size`:** `loss_per_lot = (|Entry−SL| / tick_size) × tick_value` ถ้าใช้สูตรในเอกสารตรงๆ XAUUSD จะออก Lot ใหญ่เกิน **100 เท่า** (มี test ยืนยันใน `tests/test_sizing.py`) บน MT5 ระบบจะใช้ `order_calc_profit()` ซึ่งแปลงสกุลเงินให้อัตโนมัติ
2. **ฐานคำนวณความเสี่ยง** ใช้ค่าที่ต่ำกว่าระหว่าง Balance กับ Equity เพื่อความปลอดภัยเวลาพอร์ตติดลบ
3. **Exposure และ Correlation คำนวณจาก "เงินที่เสี่ยงจริง"** เหมือน Heat โพซิชันที่ SL อยู่ที่จุดคุ้มทุนแล้วจึงไม่นับ
4. **ราคาเข้าใช้ราคาตลาดจริง** แล้วคำนวณ R:R ใหม่ ราคา Entry ที่ AI ให้มาใช้ตรวจความสมเหตุสมผลเท่านั้น

## ติดตั้ง (Windows / Windows Server)

1. ติดตั้ง **MT5** แล้วล็อกอิน **บัญชีเดโม** จากนั้นเปิด *Tools → Options → Expert Advisors → Allow algorithmic trading* และกดปุ่ม **Algo Trading** บนแถบเครื่องมือ
2. ติดตั้ง Python 3.11 ขึ้นไป แล้วรัน:
   ```powershell
   cd EA
   python -m venv .venv
   .venv\Scripts\activate
   pip install -e ".[mt5,dev]"
   copy config\settings.example.toml config\settings.toml
   ```
3. แก้ `config/settings.toml` ให้ `watchlist` ใช้ **ชื่อสัญลักษณ์ตามโบรกเกอร์** (บางโบรกเกอร์มีคำต่อท้าย เช่น `EURUSDm`) และแนะนำให้ตั้ง `journal_path` เป็น path เต็ม
4. (ไม่บังคับ) ตั้ง environment variable `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` ถ้าไม่ตั้ง ระบบจะใช้บัญชีที่ล็อกอินอยู่ใน Terminal ทั้งนี้ **อย่าใส่รหัสผ่านในไฟล์ config**

## ทดสอบ Sprint 1 บนบัญชีเดโม

```powershell
ea-cli status                        # บัญชี, Kill Switch, Heat
ea-cli spec EURUSD XAUUSD            # ดู tick_size / tick_value / stops_level จริงของโบรกเกอร์
ea-cli snapshot EURUSD               # ข้อความที่ AI จะเห็น
ea-cli submit examples\signal.json   # ส่งสัญญาณผ่าน Risk Engine
ea-cli decisions                     # ดูบันทึกการตัดสินใจ
ea-cli kill on "หยุดก่อน" / ea-cli kill off
```

`dry_run = true` เป็นค่าเริ่มต้น ระบบจะตัดสินและบันทึกเท่านั้น ไม่ส่งออเดอร์ ถ้าจะทดสอบส่งออเดอร์จริงบนเดโม ให้เปลี่ยนเป็น `false`
ส่วน `allow_live = false` เป็นด่านที่สอง: ถ้าบัญชีไม่ใช่เดโม gateway จะปฏิเสธการเปิดออเดอร์ทุกกรณี

> ราคาใน `examples/signal.json` เป็นตัวอย่าง ต้องแก้ให้ใกล้ราคาปัจจุบันก่อน ไม่อย่างนั้นจะโดนปฏิเสธด้วย `STALE_ENTRY` ซึ่งเป็นพฤติกรรมที่ตั้งใจไว้

## ต่อกับ Claude Desktop (MCP)

ใส่ใน `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ea-mt5": {
      "command": "C:\\path\\to\\EA\\.venv\\Scripts\\ea-mcp.exe",
      "args": ["--config", "C:\\path\\to\\EA\\config\\settings.toml"]
    }
  }
}
```

จากนั้นเลือก prompt **hourly_review** ซึ่งจะแนบข้อมูลตลาดและพอร์ตล่าสุดไปให้ AI วิเคราะห์ และให้ AI เรียก `submit_trade_signal` เอง

## รันเทสต์

```bash
pip install -e ".[dev]"
pytest
```

เทสต์ทั้งหมดรันได้บน Linux/Mac โดยไม่ต้องมี MT5 เพราะใช้ `tests/fakes.py` (โบรกเกอร์จำลอง) และ stub ของโมดูล MetaTrader5

## งานต่อไป

- **Sprint 2 (ต่อ):** เลือกผู้ให้บริการ LLM แล้วเขียนตัวเรียก API ให้ตอบตาม `SIGNAL_JSON_SCHEMA`, ตัวกรองช่วงข่าวแรงและช่วง rollover
- **Sprint 3:** Worker ทำงานเบื้องหลังตลอด 24/7: รอบ AI ทุกชั่วโมง และรอบ deterministic ทุก 1 นาที (เลื่อน SL ไปจุดคุ้มทุน, ตรวจ Daily Loss, heartbeat แจ้งเตือนเมื่อ worker หยุด) รวมถึงกระทบยอดสถานะกับโบรกเกอร์ตอนเริ่มระบบ
- **Sprint 4:** Dashboard ด้วย Streamlit (อ่านจาก `journal.sqlite3`) และ Cloudflare Tunnel **ต้องเปิด Cloudflare Access (ล็อกอิน)** ก่อนเปิดใช้ปุ่ม Kill Switch

## ข้อควรรู้

- ระบบนี้คุมความเสี่ยงได้ แต่ **ยังไม่ได้พิสูจน์ว่าทำกำไร** และ backtest การตัดสินใจของ LLM ให้เชื่อถือได้ยาก ควรรันบนเดโมอย่างน้อย 2–3 เดือน แล้ววัดผลจาก journal เทียบกับกฎง่ายๆ เป็นฐาน
- เวลาใน MT5 เป็น **เวลาเซิร์ฟเวอร์โบรกเกอร์** ส่วน Equity ต้นวันใน journal ใช้วันตาม UTC
