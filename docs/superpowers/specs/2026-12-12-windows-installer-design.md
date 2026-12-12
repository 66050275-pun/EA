# ออกแบบ: ตัวติดตั้งไฟล์เดียวสำหรับ Windows / VPS

สถานะ: รอผู้ใช้อนุมัติ · 2026-12-12 (งานขนาดเล็ก: เอกสารแบบสั้น)

## เจตนา
การติดตั้งตอนนี้มีหลายขั้นและพลาดง่าย: รันผิดโฟลเดอร์, ลืม activate venv, ไฟล์ MQL5 ไม่ได้อยู่ในโฟลเดอร์ของ MT5, ตั้ง key ไม่ปลอดภัย
ผู้ใช้ต้องการ "ไฟล์เดียว ดับเบิลคลิกแล้วจบ" แบบตัวติดตั้ง exe เพื่อติดตั้งบน VPS และให้ระบบกลับมาทำงานเองหลังรีบูต

## แนวทาง
| แนวทาง | สรุป |
|---|---|
| **A. `EA-Setup.cmd` + `installer/install.ps1` (ผู้ใช้เลือก)** | ดับเบิลคลิกไฟล์เดียว อ่านได้ว่าทำอะไร ไม่โดนหน้าจอเตือนของ exe ที่ไม่มีลายเซ็น |
| B. exe จาก Inno Setup | เหมือน A แต่ห่อเป็น exe จะโดน SmartScreen เพราะไม่มี code signing |
| C. PyInstaller รวมทุกอย่าง | ไฟล์ใหญ่ Streamlit มีปัญหาเวลาห่อ อัปเดตยาก |

## การออกแบบ (A)

**ไฟล์**
- `EA-Setup.cmd` ที่ root ของ repo เป็นไฟล์เดียวที่ผู้ใช้ดาวน์โหลดแล้วดับเบิลคลิก
  - ดาวน์โหลด `installer/install.ps1` ล่าสุดจาก branch `main` แล้วรันด้วย `powershell -NoProfile -ExecutionPolicy Bypass`
  - ถ้าวางไว้ข้าง `install.ps1` อยู่แล้ว (มาจาก ZIP) จะใช้ไฟล์ในเครื่องแทนการดาวน์โหลด
- `installer/install.ps1` ทำงานทั้งหมด รันซ้ำได้: ครั้งแรกคือติดตั้ง ครั้งต่อไปคืออัปเดต
- `installer/ea-control.ps1 -Action start|stop|status` ตรรกะของปุ่ม Start/Stop (สั่งจากบรรทัดคำสั่งได้ และทดสอบได้):
  - **start:** เปิดใช้ task "EA Worker" และ "EA Dashboard" แล้วสั่งเริ่มทันที
  - **stop:** ปิดใช้ task ทั้งสอง (จึงไม่เปิดเองหลังรีบูต) แล้วหยุดโปรเซส run-loop ทั้งต้นไม้ ด้วย PID ที่ run-loop บันทึกไว้ใน `data\run\<mode>.pid` และใช้ `taskkill /T /F`
  - **status:** แสดง MT5, worker และ dashboard ว่าทำงานหรือไม่ พร้อมผลรอบ AI ล่าสุด (อ่านจาก journal ผ่าน `ea-cli`)
  - **MT5 ไม่ถูกปิด** เพราะไม้ที่เปิดอยู่มี SL ที่โบรกเกอร์
- `installer/ea-panel.ps1` หน้าต่าง WinForms "EA Control" มีไฟสถานะ MT5/Worker/Dashboard (รีเฟรชทุก 5 วิ) และปุ่ม ▶ Start, ■ Stop, เปิดแดชบอร์ด, ตรวจระบบ ซึ่งเรียก `ea-control.ps1`
  - ปุ่ม Stop ถามยืนยัน ถ้ามีไม้เปิดอยู่ ให้เตือนว่าการจัดการไม้ก่อนข่าวจะหยุดด้วย และแนะนำ Kill switch ถ้าแค่อยากหยุดเปิดไม้ใหม่
- `installer/run-loop.ps1 -Mode worker|dashboard` ใช้รันโปรแกรมให้ทำงานตลอด ถ้าโปรแกรมจบหรือพัง จะรอ 60 วิแล้วเริ่มใหม่ (เช่น MT5 ยังไม่เปิดตอนเพิ่งล็อกอิน) และบันทึกลง `data\logs\<mode>-YYYYMMDD.log`

**ขั้นตอนของ install.ps1** (พิมพ์สถานะทีละขั้นเป็นภาษาไทยแบบ ✓ / ⚠ / ✗)
1. **Python:** ถ้ามี Python 3.11–3.13 แบบ 64-bit อยู่แล้ว (`py -3.12`, `py -3.11`, `python`) ใช้ตัวนั้น ถ้าไม่มี ติดตั้ง 3.12 ผ่าน `winget` (scope user) ถ้าไม่มี winget (Windows Server มักไม่มี) ให้ดาวน์โหลดตัวติดตั้งทางการจาก python.org แบบ quiet, per-user และ PrependPath
2. **โค้ด: ไม่ใช้ Git** ดาวน์โหลด ZIP ของ branch `main` จาก GitHub แล้วแตกไฟล์ทับ `C:\EA` (ตั้งได้ด้วย `-InstallDir`)
   - **ห้ามทับ:** `config\settings.toml`, `data\`, `.venv\`
   - เหตุผลที่ไม่ใช้ Git: VPS มักไม่มี และผู้ใช้ไม่ต้องรู้คำสั่ง Git
3. **venv และแพ็กเกจ:** สร้าง `.venv` ถ้ายังไม่มี แล้วรัน `pip install -e ".[mt5,dashboard,ai]"` ผ่าน `.venv\Scripts\python.exe` โดยตรง จึงไม่ต้อง activate
4. **Config:** คัดลอก `settings.example.toml` เป็น `settings.toml` ถ้ายังไม่มี ถ้ามีแล้วจะไม่แตะ
5. **MT5:** หาโฟลเดอร์ข้อมูลทุกตัวใน `%APPDATA%\MetaQuotes\Terminal\*` ที่มี `MQL5\Services` แล้วทำทีละตัว:
   - คัดลอก `EA_CalendarExport.mq5` ไปไว้ใน `MQL5\Services`
   - อ่านที่อยู่ติดตั้งจาก `origin.txt` แล้วคอมไพล์ด้วย `MetaEditor64.exe /compile:"..." /log:"..."`
   - ตรวจว่ามีไฟล์ `.ex5` และ log ขึ้น `0 errors`
   - ถ้าไม่เจอ MT5: เตือนให้เปิด MT5 หนึ่งครั้งแล้วรันตัวติดตั้งใหม่
6. **API key:**
   - ถ้ามี `MAXPLUS_API_KEY` อยู่แล้ว ถามว่าจะเปลี่ยนไหม (ค่าเริ่มต้น: ไม่เปลี่ยน)
   - ถ้ายังไม่มี ถามแบบ `Read-Host -AsSecureString` (กด Enter เพื่อข้าม)
   - บันทึกด้วย `[Environment]::SetEnvironmentVariable(..., 'User')` ไม่ใช้ setx และไม่พิมพ์ค่าออกมา
7. **ไอคอนบน Desktop:**
   - **EA Control:** หน้าต่างปุ่ม Start/Stop (ผู้ใช้ขอเพิ่ม)
   - **EA Dashboard:** เปิดเบราว์เซอร์ที่ 127.0.0.1:8501
   - **EA ตรวจระบบ:** รัน `status`, `calendar`, `ai-check` แล้วรอให้กดปุ่ม
8. **เปิดเองตอนล็อกอิน (Task Scheduler ของผู้ใช้ปัจจุบัน ไม่ต้องใช้สิทธิ์ admin):**
   - "EA MT5": เปิด `terminal64.exe` ที่หาเจอ
   - "EA Worker": หน่วง 90 วิ แล้วรัน run-loop worker แบบย่อหน้าต่าง
   - "EA Dashboard": หน่วง 90 วิ แล้วรัน run-loop dashboard แบบย่อหน้าต่าง
   - ถ้ามี task ชื่อเดิมอยู่แล้ว ลงทะเบียนทับ
9. **สรุปท้าย:** บอกสิ่งที่ยังต้องทำเอง:
   - (ก) ใน MT5 คลิกขวา Services → Add Service → Start
   - (ข) เปิดกราฟ M5 ของทุกสัญลักษณ์ใน watchlist ครั้งแรก
   - (ค) บน VPS ต้องให้ Windows ล็อกอินเองหลังรีบูต แนะนำ Sysinternals **Autologon** ซึ่งเก็บรหัสแบบเข้ารหัส ไม่ใช่การแก้ registry ที่เก็บรหัสเป็นข้อความธรรมดา
   - ถ้าไม่ล็อกอิน ทั้ง MT5 และ task ที่เปิดตอนล็อกอินจะไม่ทำงาน

**ตัวเลือกเพิ่ม:** `install.ps1 -Uninstall` ลบ task และไอคอน แต่ไม่ลบโฟลเดอร์และ config

## ไม่ใช่เป้าหมาย
- exe ที่มีลายเซ็น, การแจ้งเตือนทาง Telegram (รอบถัดไป), การตั้ง Autologon ให้อัตโนมัติ และการกด Add Service ใน MT5 แทนผู้ใช้ (MT5 ไม่มีคำสั่งให้สั่งจากภายนอก)

## ข้อจำกัดการทดสอบ
- ผู้สร้างใช้ Linux จึงตรวจ syntax ของ PowerShell ด้วย `pwsh` และ PSScriptAnalyzer
- ทดสอบตัวติดตั้งจริงบน GitHub Actions `windows-latest` ด้วย `-NonInteractive` (ข้าม key และไม่มี MT5) เพื่อยืนยันขั้น Python, ZIP, venv, pip, config, ไอคอน, task และการติดตั้งซ้ำโดยไม่ทับ config
- ถ้า push ไฟล์ workflow ไม่ได้เพราะสิทธิ์ ให้บอกผู้ใช้
- ส่วนที่เกี่ยวกับ MT5 และ MetaEditor ต้องลองบน VPS ของผู้ใช้

## คำขอเพิ่มจากผู้ใช้
- ปุ่ม Start/Stop: ใช้หน้าต่าง "EA Control" + `ea-control.ps1`
- Stop ปิดการเปิดเองตอนล็อกอินด้วย (การตัดสินใจของผู้เขียน เพื่อให้หยุดแล้วหยุดจริงแม้รีบูต)

## การตัดสินใจของผู้เขียน
- ใช้ ZIP แทน Git
- worker และแดชบอร์ดเปิดเองตอนล็อกอินทั้งคู่ แดชบอร์ดเปิดได้เฉพาะ 127.0.0.1
- ใช้ run-loop (เริ่มใหม่ทุก 60 วิ) แทนตัวเลือก restart ของ Task Scheduler เพราะจับกรณีโปรแกรมจบได้ครบกว่า และเห็น log
- ชื่อไฟล์เป็นภาษาอังกฤษ (`EA-Setup.cmd`) เพื่อกันปัญหา encoding ของ cmd
- เปิด MT5 เองตอนล็อกอินด้วย เพราะ worker ต้องใช้ MT5
