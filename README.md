# EA: Autonomous AI Trading Agent บน MetaTrader 5

โครงตามเอกสาร *Autonomous AI Trading Agent System* (v1.0) ครอบคลุม **Sprint 1 (Core MCP & Local Execution)**, **Sprint 2 (Risk Engine และการเตรียมข้อมูลให้ AI)** และ **แดชบอร์ด Streamlit ของ Sprint 4**

![แดชบอร์ด](docs/dashboard.png)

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
| `cli.py` | คำสั่งสำหรับผู้ดูแลระบบ: ตรวจสถานะ ดูสเปก ทดสอบสัญญาณ เปิด/ปิด Kill Switch และ `monitor` ที่ส่ง snapshot ให้แดชบอร์ด |
| `dashboard/` | แดชบอร์ด Streamlit อ่านจาก journal อย่างเดียว ไม่แตะ MT5 (รายละเอียดด้านล่าง) |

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

## ติดตั้งแบบง่าย: ไฟล์เดียว `EA-Setup.cmd` (แนะนำ)

1. ติดตั้ง **MetaTrader 5** แล้วล็อกอินบัญชีเดโม (เปิด MT5 อย่างน้อยหนึ่งครั้ง)
2. ดาวน์โหลด `EA-Setup.cmd` ไว้บน Desktop โดยเปิด PowerShell แล้ววางบรรทัดนี้:
   ```powershell
   irm https://raw.githubusercontent.com/66050275-pun/EA/main/EA-Setup.cmd -OutFile "$HOME\Desktop\EA-Setup.cmd"
   ```
3. **ดับเบิลคลิก `EA-Setup.cmd`** แล้วรอจนเสร็จ ตัวติดตั้งจะทำให้ทั้งหมด:
   - ติดตั้ง Python 3.12 ถ้ายังไม่มี
   - ดาวน์โหลดโค้ดไปไว้ที่ `C:\EA` และติดตั้งแพ็กเกจ
   - สร้าง `config\settings.toml`
   - คัดลอกและ**คอมไพล์** Service ปฏิทินให้ MT5
   - ถามรหัส maxplus API key (พิมพ์แล้วไม่แสดงบนจอ)
   - สร้างไอคอนบน Desktop และตั้งให้ MT5, worker และแดชบอร์ด**เปิดเองทุกครั้งที่ล็อกอิน**
4. ทำครั้งแรกครั้งเดียวใน MT5 (ตัวติดตั้งจะบอกตอนจบ):
   - คลิกขวา Services → Refresh → คลิกขวา `EA_CalendarExport` → Add Service → Start
   - เปิดกราฟ M5 ของทุกสัญลักษณ์ใน watchlist หนึ่งครั้ง
   - เปิด Allow algorithmic trading
5. ดับเบิลคลิก **EA Check** บน Desktop เพื่อตรวจระบบทั้งหมด

**ไอคอนบน Desktop**

| ไอคอน | ทำอะไร |
|---|---|
| **EA Control** | หน้าต่างปุ่ม **▶ Start / ■ Stop** พร้อมไฟสถานะ MT5 / Worker / แดชบอร์ด และผลรอบ AI ล่าสุด |
| **EA Dashboard** | เปิดแดชบอร์ดในเบราว์เซอร์ (http://127.0.0.1:8501) |
| **EA Check** | ตรวจบัญชี, ปฏิทินข่าว และ AI |
| **EA Update** | อัปเดตเป็นเวอร์ชันล่าสุด (config, key และข้อมูลไม่ถูกแตะ) |

**■ Stop กับ Kill switch ต่างกันอย่างไร:**
- **■ Stop:** หยุด worker และแดชบอร์ด รวมถึงการจัดการไม้ก่อนข่าว และไม่เปิดเองหลังรีบูต จนกว่าจะกด Start (MT5 ยังเปิดอยู่)
- **Kill switch ในแดชบอร์ด:** หยุดแค่การเปิดไม้ใหม่ ส่วนการจัดการไม้ก่อนข่าวยังทำงาน

**บน VPS:** ทุกอย่างที่ตั้งให้เปิดเองตอนล็อกอิน จะทำงานก็ต่อเมื่อ Windows ล็อกอินอยู่ ให้ตั้งให้ล็อกอินเองหลังรีบูตด้วยโปรแกรม **Autologon** ของ Microsoft Sysinternals ซึ่งเก็บรหัสผ่านแบบเข้ารหัส
- log อยู่ที่ `C:\EA\data\logs\`
- ถ้าจะถอนการตั้งค่า ให้รัน `C:\EA\installer\install.ps1 -Uninstall` จะลบไอคอนและการเปิดเองตอนล็อกอิน แต่เก็บโฟลเดอร์และข้อมูลไว้

## ติดตั้งเอง (สำหรับนักพัฒนา)

1. ติดตั้ง **MT5** แล้วล็อกอิน **บัญชีเดโม** จากนั้นเปิด *Tools → Options → Expert Advisors → Allow algorithmic trading* และกดปุ่ม **Algo Trading** บนแถบเครื่องมือ
2. ติดตั้ง Python 3.11 ขึ้นไป **แบบ 64-bit** (แนะนำ 3.12) และ Git (`winget install Git.Git`) แล้วรันใน PowerShell:
   ```powershell
   cd C:\
   git clone -b main https://github.com/66050275-pun/EA.git
   cd C:\EA
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install --upgrade pip
   .venv\Scripts\python.exe -m pip install -e ".[mt5,dashboard,ai]"
   copy config\settings.example.toml config\settings.toml
   ```
   - **ต้องรันในโฟลเดอร์ `C:\EA` เสมอ:** PowerShell แบบ Administrator เริ่มที่ `C:\WINDOWS\system32` ถ้ารันที่นั่นจะขึ้น error "does not appear to be a Python project"
   - **การใช้คำสั่ง `ea-cli`:** ใช้แบบเต็ม `.venv\Scripts\ea-cli.exe ...` หรือ activate ก่อนด้วย `.venv\Scripts\Activate.ps1` (ทุกครั้งที่เปิด PowerShell ใหม่) แล้วจึงพิมพ์ `ea-cli ...`
     - ถ้าขึ้น "running scripts is disabled" ให้รัน `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` ครั้งเดียว
     - ถ้าขึ้น "ea-cli is not recognized" แปลว่ายังไม่ได้ activate หรือการติดตั้งยังไม่สำเร็จ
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

## แดชบอร์ด (Streamlit)

```
ea-cli monitor (ทุก 30 วิ) ──► journal.sqlite3 ◄── ea-dashboard (Streamlit, 127.0.0.1:8501)
MCP / worker ── บันทึกการตัดสินใจ ──┘                       │
                                         Cloudflare Tunnel + Access ──► มือถือ/คอมของคุณ
```

แดชบอร์ด **อ่านจาก SQLite journal อย่างเดียว** ไม่ได้ต่อ MT5 เอง จึงไม่ทำให้ระบบเทรดช้าหรือค้าง (แยก process ตามเอกสาร หัวข้อ 5)

| ส่วน | แสดงอะไร |
|---|---|
| แถบสถานะ | บัญชีเดโมหรือจริง, Dry run, Kill switch, ความสดของ heartbeat (เตือนถ้าไม่มี snapshot ใหม่เกิน 2 นาที) |
| การ์ดตัวเลข | Equity (+P&L วันนี้), Balance, P&L % เทียบเพดานขาดทุนรายวัน, Portfolio heat เทียบ 3%, จำนวนโพซิชัน พร้อมสถานะ 🟢🟡🔴 |
| Equity curve | Equity และ Balance เลือกช่วง 1D / 7D / 30D / ทั้งหมด ชี้เมาส์ดูค่าได้ และดูเป็นตารางได้ |
| Net currency exposure | กราฟแท่งสองทาง Long/Short ต่อสกุลเงิน พร้อมเส้นเพดาน ±2% |
| แท็บโพซิชัน | Ticket, Lot, SL/TP, P&L, % ความเสี่ยง และเตือนโพซิชันที่ไม่มี SL |
| แท็บการตัดสินใจของ AI | กรองตามสถานะ/สัญลักษณ์, สถิติอนุมัติ/ปฏิเสธ, กราฟด่านที่ปฏิเสธบ่อย, ติ๊กแถวเพื่อดูเหตุผลของ AI และตัวเลขที่ใช้ตัดสิน |
| แท็บควบคุม | ปุ่ม **Kill switch** (ต้องติ๊กยืนยัน) และตารางค่าเพดานความเสี่ยง **ไม่มีปุ่มปลด**: ต้องปลดที่ VPS ด้วย `ea-cli kill off` |

รีเฟรชอัตโนมัติทุก 15 วินาที รองรับทั้งธีมสว่างและมืด

### รัน

```powershell
pip install -e ".[mt5,dashboard]"
ea-cli monitor --interval 30          # หน้าต่างที่ 1: ส่ง snapshot (ต้องมี MT5)
ea-dashboard                          # หน้าต่างที่ 2: เปิด http://127.0.0.1:8501
```

ลองดูหน้าตาโดยไม่ต้องมี MT5 (ข้อมูลสมมติ):

```bash
python examples/seed_demo_journal.py data/demo.sqlite3
echo 'journal_path = "data/demo.sqlite3"' > data/demo.toml
ea-dashboard --config data/demo.toml
```

### เวอร์ชันสาธิตบน Streamlit Community Cloud (streamlit.app)

`streamlit_app.py` ที่ root ของ repo เปิดแดชบอร์ดใน **โหมดสาธิต (ข้อมูลสมมติ)** และใช้แค่ `requirements.txt` (ไม่ต้องมี MT5 หรือ MCP)

1. เข้า https://share.streamlit.io แล้วล็อกอินด้วย GitHub
2. กด **Create app** → **Deploy a public app from GitHub**
3. เลือก Repository `66050275-pun/EA`, Branch `main`, Main file path `streamlit_app.py`
4. (ไม่บังคับ) ตั้ง App URL เช่น `ea-dashboard` แล้วกด **Deploy**

> repo นี้เป็น public ทุกคนที่มีลิงก์จะเปิดดูได้ จึงล็อกให้บน Cloud แสดงได้แค่ข้อมูลสมมติ **ห้ามนำข้อมูลบัญชีจริงขึ้น Streamlit Cloud จาก repo นี้**
> นอกจากนี้ Streamlit Cloud ไม่สามารถอ่านไฟล์ journal บน VPS ได้อยู่แล้ว ถ้าต้องการดูข้อมูลจริงจากเว็บ ให้ใช้ Cloudflare Tunnel ด้านล่าง หรือส่งข้อมูลขึ้นฐานข้อมูลออนไลน์ที่มีระบบล็อกอิน

### เปิดดูจากมือถือแบบปลอดภัย (Cloudflare Tunnel + Access)

`ea-dashboard` ฟังที่ `127.0.0.1` เท่านั้น **อย่าเปิดพอร์ต 8501 สู่อินเทอร์เน็ต** ให้ใช้ Tunnel:

1. ติดตั้ง `cloudflared` บน VPS แล้วรัน `cloudflared tunnel login` และ `cloudflared tunnel create ea-dashboard`
2. ผูกโดเมนย่อย เช่น `ea.example.com` → `http://127.0.0.1:8501`
3. **สำคัญ:** ใน Cloudflare Zero Trust → Access → Applications ให้สร้าง Self-hosted app ครอบโดเมนนั้น แล้วอนุญาตเฉพาะอีเมลของคุณ (One-time PIN) เพราะหน้านี้มีปุ่ม Kill switch ถ้าไม่ตั้ง Access ใครมีลิงก์ก็กดได้

## ปฏิทินข่าวเศรษฐกิจ (ตัวกรองข่าว)

ออกแบบตาม `docs/superpowers/specs/2026-12-01-news-calendar-design.md`

| ส่วน | ทำอะไร |
|---|---|
| แหล่งข่าว | **MT5 เป็นหลัก** (Service `mql5/EA_CalendarExport.mq5` เขียน JSON ทุก 60 วิ) และ **ForexFactory เป็นตัวสำรอง** เมื่อไฟล์ MT5 เก่ากว่า 10 นาที เสีย หรือว่าง |
| ด่าน `NEWS_BLACKOUT` | ห้ามเปิดไม้ใหม่ 30 นาทีก่อนถึง 30 นาทีหลังข่าว High ของสกุลเงินที่เกี่ยวข้อง (ข่าว USD บล็อก EURUSD, GBPUSD, XAUUSD และ US30 เมื่อตั้ง override) |
| ด่าน `CALENDAR_UNAVAILABLE` | ถ้าใช้ไม่ได้ทั้งสองแหล่ง ระบบจะหยุดเปิดไม้ใหม่ (`calendar_unavailable_policy = "block"`) |
| จัดการไม้ก่อนข่าว 10 นาที | ทำเฉพาะไม้ของ EA: ไม้ที่ SL อยู่ที่ BE แล้วไม่แตะ, ไม้กำไร (เกิน stops level + spread) เลื่อน SL ไป BE, ไม้ที่ยังไม่กำไรปิดทิ้ง (`pre_news_losing_action = "keep"` เพื่อปล่อยไว้) ทำครั้งเดียวต่อไม้ต่อข่าว ลองใหม่ได้สูงสุด 3 ครั้ง และตอน dry run จะบันทึกอย่างเดียว |
| ข้อมูลให้ AI | ต่อท้าย market snapshot: ช่วงห้ามตอนนี้, ข่าวใน 4 ชม. ข้างหน้า, ข่าวที่เพิ่งออกเทียบค่าคาด ("above/below forecast" ไม่ใช้ beat/miss) และข่าวที่ไม่มีเวลาแน่นอน (แจ้งเฉยๆ ไม่ห้ามเทรด) |

### ติดตั้งบน VPS

1. **คัดลอกไฟล์เข้าโฟลเดอร์ข้อมูลของ MT5:** MT5 แสดงเฉพาะโปรแกรมที่อยู่ในโฟลเดอร์ของมันเอง
   - ใน MT5 เลือก **File → Open Data Folder** แล้วเข้าไปที่ `MQL5\Services`
   - คัดลอก `C:\EA\mql5\EA_CalendarExport.mq5` มาวางที่นั่น
2. **คอมไพล์:** เปิด **MetaEditor** (กด F4 ใน MT5) → ใน Navigator ของ MetaEditor เปิด **Services** → ดับเบิลคลิก `EA_CalendarExport.mq5` → **Compile** (F7) แท็บ Errors ต้องขึ้น 0 errors
3. **เปิด Service:** ใน MT5 กด Ctrl+N เพื่อเปิด **Navigator** → คลิกขวา **Services** → **Refresh** → คลิกขวา `EA_CalendarExport` → **Add Service** → OK → คลิกขวารายการที่เพิ่งเพิ่ม → **Start**
   - แท็บ Journal (Ctrl+T) ต้องขึ้น `EA_CalendarExport started`
4. รอประมาณ 1 นาที แล้วรัน:
   ```powershell
   ea-cli calendar
   ```
   ต้องเห็น `"status": "ok_mt5"`, ข่าวใน `next_24h` **หลายรายการ** (วันทำการปกติมีหลายสิบข่าว ถ้ามีแค่ 1–2 รายการแปลว่า Service ทำงานไม่ถูก) และ `legs` ของแต่ละสัญลักษณ์
   **ให้เช็กว่า XAUUSD และ BTCUSD มี `["USD", -1]`** โบรกเกอร์บางรายตั้ง base เป็น USD ระบบจะเดาจากชื่อสัญลักษณ์ให้เอง (XAU/XAG/BTC/ETH ฯลฯ) ส่วนดัชนีอย่าง US30 ให้เพิ่มเองใน `[risk.exposure_overrides]`
5. ให้ `ea-cli monitor` รันค้างไว้ เพราะตัวจัดการไม้ก่อนข่าวทำงานในลูปนี้ (ทุก 30 วิ)

ถ้าเห็น `"status": "fallback_forexfactory"` แปลว่า Service ใน MT5 ไม่ทำงาน ระบบใช้ข้อมูลสำรองอยู่ ซึ่งไม่มีค่าจริงของข่าว
ถ้าเห็น `"unavailable"` แปลว่าไม่มีข้อมูลข่าวเลย และระบบจะไม่เปิดไม้ใหม่จนกว่าจะแก้

ค่าตั้งทั้งหมดอยู่ในหัวข้อ `[news]` ของ `config/settings.toml` (ดูตัวอย่างและคำอธิบายใน `config/settings.example.toml`)

## ตัวรัน AI อัตโนมัติ (`ea-cli worker`)

ออกแบบตาม `docs/superpowers/specs/2026-12-02-ai-worker-design.md` ระบบจะถาม Claude ผ่าน relay ของ **maxplus** ทุกชั่วโมงที่นาที :01 ในคำขอเดียวรวมทุกสัญลักษณ์ที่เทรดได้ แล้วส่งทุกสัญญาณเข้า Risk Engine ตัวเดิม AI กำหนด lot เองไม่ได้ และตอน dry run ระบบจะไม่ส่งออเดอร์จริง

### ติดตั้งบน VPS

```powershell
pip install -e ".[mt5,dashboard,ai]"
$k = Read-Host "maxplus API key" -AsSecureString   # วาง key ตรงนี้ (ไม่แสดงบนจอ ไม่ถูกบันทึกในประวัติคำสั่ง)
setx MAXPLUS_API_KEY ([System.Net.NetworkCredential]::new("", $k).Password) | Out-Null
# ปิดแล้วเปิดหน้าต่าง PowerShell ใหม่ ให้ค่าใหม่มีผล
ea-cli ai-check                        # ทดสอบ relay ก่อน (ไม่ต้องเปิด MT5)
ea-cli worker                          # รันแทน ea-cli monitor
```

- **อย่าพิมพ์ key ตรงๆ ในบรรทัดคำสั่ง** (เช่น `setx MAXPLUS_API_KEY "ccsk-..."`) เพราะ PowerShell จะเก็บบรรทัดนั้นเป็นข้อความธรรมดาในไฟล์ประวัติคำสั่ง ให้ใช้ `Read-Host` ตามตัวอย่างข้างบน หรือตั้งผ่าน System Properties → Environment Variables
- **key อยู่ใน environment variable `MAXPLUS_API_KEY` เท่านั้น:** ห้ามใส่ใน `config/settings.toml` (ระบบจะไม่ยอมโหลด config ที่มี key แปลกปลอม), ห้าม commit ขึ้น GitHub และห้ามใส่ใน Streamlit
- **`ea-cli ai-check`:** แสดงรายชื่อโมเดลของ relay และยิงคำขอเล็กหนึ่งครั้ง ถ้า relay ไม่รองรับฟีเจอร์ไหน จะบอกให้ตั้ง `... = false` ใน `[ai]` ถ้าขึ้นว่า "rejected the API key" แปลว่า key ผิด
- **รัน `ea-cli worker` หรือ `ea-cli monitor` อย่างใดอย่างหนึ่ง ห้ามรันพร้อมกัน:** `worker` ทำงานของ `monitor` ครบอยู่แล้ว ได้แก่ ตัวจัดการไม้ก่อนข่าวและส่งข้อมูลให้แดชบอร์ด

### เมื่อไรที่ระบบไม่เรียก AI (ไม่เสียเงิน)

- วันเสาร์-อาทิตย์ (UTC) เว้นแต่ตั้ง `trade_weekends = true`
- Kill switch เปิดอยู่ หรือขาดทุนวันนี้ถึงเพดาน
- พอร์ตเต็ม (จำนวนไม้หรือ heat) หรือมีไม้ที่ไม่มี SL
- ไม่มีสัญลักษณ์ที่เทรดได้: ติดช่วงห้ามข่าว, ไม่มีปฏิทิน, ถือไม้ครบทุกตัวแล้ว, ตลาดปิด (ราคาไม่ขยับเกิน 10 นาที) หรือ**ประวัติกราฟใน MT5 เก่า** (ยังไม่เคยเปิดกราฟ M5 ของสัญลักษณ์นั้น ให้เปิดกราฟ M5 ทุกตัวใน watchlist สักครั้ง; `ea-cli snapshot` จะขึ้นบรรทัด `warning: chart history is stale`)

ถ้าเพิ่งเปิด `worker` ใกล้นาที :01 รอบแรกอาจถูกข้ามด้วยเหตุผล "market closed" เพราะระบบยังไม่ทันเห็นราคาขยับ รอบถัดไปจะทำงานตามปกติ

### เมื่อเกิดปัญหา

API ล่ม, key ผิด, AI ปฏิเสธ หรือคำตอบไม่ใช่ JSON ที่ถูกต้อง ระบบจะ**ไม่เปิดไม้** บันทึกสาเหตุ แล้วรอชั่วโมงถัดไป ระบบไม่ยิงซ้ำเองเพราะอาจถูกคิดเงินสองครั้ง และตัวจัดการไม้ก่อนข่าวกับข้อมูลแดชบอร์ดยังทำงานตามปกติ

แดชบอร์ดแสดง badge **AI: HH:MM ✓ / ✗** (ชี้เมาส์เพื่อดูเหตุผล) หรือ **AI: ไม่มี key / ปิดอยู่ / ไม่ทำงาน** (ไม่มีรอบ AI เกิน 2 ชม.) และแท็บ "การตัดสินใจของ AI" มีการ์ด token ที่ใช้เดือนนี้

### ค่าตั้ง `[ai]` ที่ปรับบ่อย

| ค่า | ค่าเริ่มต้น | ความหมาย |
|---|---|---|
| `model` | `claude-opus-5-5` | เปลี่ยนเป็น `claude-sonnet-5-5` (ราคาครึ่งหนึ่ง) หรือ `claude-haiku-5-5` (ถูกมาก) ได้ ต้องเป็นชื่อที่ `ai-check` แสดงว่ามีใน relay |
| `effort` | `medium` | `low` / `medium` / `high` / `xhigh` / `max` ยิ่งสูงยิ่งคิดลึกและใช้ token มากขึ้น |
| `structured_output`, `refusal_fallback`, `prompt_cache` | `true` | ปิดตามที่ `ai-check` แนะนำ |
| `trade_weekends` | `false` | เปิดเพื่อให้ BTCUSD เทรดวันหยุดได้ |

## รันเทสต์

```bash
pip install -e ".[dev]"
pytest
```

เทสต์ทั้งหมดรันได้บน Linux/Mac โดยไม่ต้องมี MT5 เพราะใช้ `tests/fakes.py` (โบรกเกอร์จำลอง) และ stub ของโมดูล MetaTrader5 ส่วนเทสต์แดชบอร์ดใช้ `streamlit.testing` (ข้ามอัตโนมัติถ้าไม่ได้ติดตั้ง Streamlit)

## งานต่อไป

- **Breaking news worker:** ใช้ AI ประเมินข่าวด่วนที่ผ่านตัวกรอง แล้วห้ามเปิดไม้ชั่วคราว (คุยแนวทางกันแล้ว ยังไม่ได้ออกแบบละเอียด)
- **ทดสอบบน VPS จริง:** `ea-cli ai-check` แล้วรัน `ea-cli worker` บนบัญชีเดโมอย่างน้อย 2–3 เดือน และกระทบยอดสถานะกับโบรกเกอร์ตอนเริ่มระบบ
- **Sprint 4 (ต่อ):** ตั้ง Cloudflare Tunnel + Access บน VPS จริง

## ข้อควรรู้

- ระบบนี้คุมความเสี่ยงได้ แต่ **ยังไม่ได้พิสูจน์ว่าทำกำไร** และ backtest การตัดสินใจของ LLM ให้เชื่อถือได้ยาก ควรรันบนเดโมอย่างน้อย 2–3 เดือน แล้ววัดผลจาก journal เทียบกับกฎง่ายๆ เป็นฐาน
- เวลาใน MT5 เป็น **เวลาเซิร์ฟเวอร์โบรกเกอร์** ส่วน Equity ต้นวันใน journal ใช้วันตาม UTC
