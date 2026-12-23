# IdleCrews (คู่มือภาษาไทย)

> **▶ [ลองเล่น Live Interactive Web Demo บนเว็บทันที (ไม่ต้องโหลด!)](https://gadzillachannel.github.io/IdleCrews/)** &nbsp;·&nbsp; **⬇ [ดาวน์โหลดตัวติดตั้ง Windows 1 คลิก / Source ZIP (GitHub Releases)](https://github.com/gadzillachannel/IdleCrews/releases/latest)**
>
> 🇬🇧 **English version:** See **[README.md](README.md)**

เพื่อนร่วมโต๊ะ 3D จิ๋วสำหรับคนใช้ AI Coding และสายรัน Local GPU AI — **ไม่เผา AI Token แม้แต่โทเคนเดียว (0 AI Tokens)**, **~0 MB App VRAM ในโหมด Windows Overlay**, และเปิดเล่นโหมดเดโมบนหน้าจอได้ทันที!

![IdleCrews Studio](docs/assets/hero_demo_dark.png)

## จุดเด่นหลัก
- **0 AI Tokens:** อ่านเฉพาะไฟล์ log บนเครื่องและสถานะ localhost แบบอ่านอย่างเดียว ไม่เรียก LLM ไม่ส่งข้อมูลขึ้นคลาวด์
- **~0 MB App VRAM (โหมด Windows Overlay):** เรนเดอร์ด้วย Canvas 2D แท้ ไม่แย่ง VRAM จากเกมหรือ ComfyUI/Ollama
- **ตรวจจับอัตโนมัติทันที (ไม่ต้องตั้งค่า):** Antigravity IDE *(อ่านไฟล์ transcript + metadata ชื่อห้องและโปรเจกต์บนเครื่องแบบเรียลไทม์ 0 setup)*, **Claude Code**, **OpenAI Codex CLI**, **ComfyUI** (ทั้งแบบ Portable `:8188` และ Desktop `:8000`), **SD WebUI Forge / A1111** (`:7860` — เพิ่ม `--api` ใน `webui-user.bat` เพื่อโชว์ % และ Step จริง!), **Ollama**, **LM Studio**, KoboldCPP และ llama.cpp
- **รองรับภาษาไทยเต็มรูปแบบ:** ทั้งหน้าเมนู, การ์ดเริ่มต้น, ระบบถาดมุมขวาล่าง และกล่องคำพูดน้องๆ (สลับได้ 5 ภาษา: ไทย / English / 日本語 / 中文 / 한국어)
- **พร้อมถ่ายคลิปและสตรีม OBS:** ใช้ URL `http://127.0.0.1:47821/?obs=1&fps=60&lang=th` ใน OBS Browser Source เพื่อได้พื้นหลังโปร่งใส 32-bit 60 FPS แบบไม่มีปุ่มเมนูบังจอ!

---

## วิธีติดตั้งและเริ่มเล่นใน 3 ขั้นตอน

### 1. เลือกวิธีติดตั้งที่สะดวกที่สุด
- **วิธีที่ง่ายที่สุด (Windows 1 คลิก — ไม่ต้องลง Python):** ดาวน์โหลด **`IdleCrews-v*-windows-setup.exe`** (หรือ **`IdleCrews-v*-windows-portable.zip`**) จาก **[หน้า GitHub Releases](https://github.com/gadzillachannel/IdleCrews/releases/latest)** แล้วกดติดตั้งและเปิด **`IdleCrews.exe`** ได้เลย *(ติดตั้งแบบ Per-User ไม่ต้องใช้สิทธิ์ Admin และเพิ่ม `IdleCrews.exe` เข้า User PATH อัตโนมัติ — ใช้งานเชื่อม Grok Build/Cursor และ Auto-Launch กับ Antigravity ได้ครบโดยไม่ต้องลง Python; มีเพียงฮุกเสริมความไว `claude_code_hook.py` ที่ใช้ Python แต่ปกติ Claude Code ถูกตรวจจับอัตโนมัติโดยไม่ต้องลงฮุกอยู่แล้ว)*
- **วิธีที่ง่ายที่สุดบน macOS (โหมด Overlay ลอยบนจอแบบ 0 สิทธิ์ผ่าน Homebrew):**
  ```bash
  brew install gadzillachannel/tap/idlecrews
  idlecrews
  ```
  ได้หน้าต่างลอยโปร่งใสแท้บน macOS + ไอคอน Menu Bar โดย **ไม่เด้งขอสิทธิ์ Screen Recording / Accessibility เลย** (ลากย้าย, ปรับขนาด S/M/L, Click-Through พร้อมการ์ดโฮเวอร์ 3D, Auto-Launch กับ Antigravity, เฉพาะแอป AI, โดดหนีเมาส์เด้งดึ๋งแบบ Bouncy-Ball, คลิกสลับแอป AI — ส่วนโหมดสแกนพิกเซลพื้นที่ว่าง Auto-Park มีเฉพาะบน Windows) *(หมายเหตุ: Homebrew 7.x อาจถามยืนยัน `brew trust` สำหรับ tap ภายนอก; สำหรับเครื่อง Intel `x86_64` ที่ไม่มี bottle `python@3.12` สำเร็จรูป สามารถใช้ไฟล์ `IdleCrews-v*-source.zip` + `Start_Mac.command` ด้านล่างเพื่อเปิดโหมดเบราว์เซอร์/OBS ทันทีโดยไม่ต้องรอคอมไพล์ Python)*
- **วิธีใช้ Source ZIP (ทุก OS — Windows / macOS / Linux):** ดาวน์โหลด `IdleCrews-v*-source.zip` จาก **[หน้า GitHub Releases](https://github.com/gadzillachannel/IdleCrews/releases/latest)** ต้องมี **Python 3.9 ขึ้นไป** ([python.org/downloads](https://www.python.org/downloads/) — บน Windows ติ๊ก `"Add python.exe to PATH"`)

### 2. แตกไฟล์และเปิดใช้งาน (สำหรับ Source ZIP)
> **สำคัญมาก:** ห้ามดับเบิลคลิกไฟล์ `.bat` ข้างในไฟล์ `.zip` โดยตรง! ให้คลิกขวาที่ไฟล์ ZIP แล้วกด **Extract All... (แตกไฟล์ทั้งหมด)** ลงโฟลเดอร์ปกติก่อน

- **Windows 10 / 11 (โหมด Overlay โปร่งใสลอยบนจอ — แนะนำ):**
  1. ดับเบิลคลิก **`Start_Overlay.bat`**
  2. หาก Windows ขึ้นจอสีฟ้า *"Windows protected your PC"* ให้กด **More info → Run anyway** (โค้ดเปิดเผย 100% สามารถตรวจทุกบรรทัดและเทียบค่า `SHA256SUMS.txt` ได้)
  3. เปิดครั้งแรกจะติดตั้งส่วนเสริมในโฟลเดอร์แยกอัตโนมัติ (~15–30 วินาที ครั้งต่อไปเปิดทันที)
- **Windows (โหมดดูผ่านเบราว์เซอร์ ไม่ต้องติดตั้งเสริม):** ดับเบิลคลิก **`Start_Preview.bat`**
- **macOS (ทางเลือกสำรองผ่าน Source ZIP — โหมดเบราว์เซอร์ & OBS):** ดับเบิลคลิก **`Start_Mac.command`** เพื่อเปิดเวที 3D บนเบราว์เซอร์และใช้งานร่วมกับ OBS Browser Source *(กด **`Ctrl+C`** ในหน้าต่าง Terminal เพื่อปิดเซิร์ฟเวอร์; หาก macOS Gatekeeper บล็อกครั้งแรก บน macOS 15 Sequoia+ ไปที่ **System Settings → Privacy & Security → Open Anyway** หรือรันใน Terminal: `xattr -dr com.apple.quarantine . && chmod +x Start_Mac.command && ./Start_Mac.command`)*
- **Linux (โหมดเบราว์เซอร์ & OBS):** รัน `chmod +x Start_Linux.sh && ./Start_Linux.sh` *(กด **`Ctrl+C`** ใน Terminal เพื่อปิดเซิร์ฟเวอร์)*

### 3. ลองเล่นทันที (แม้ยังไม่ได้เปิดแอป AI!)
- เมื่อเปิดขึ้นมาแล้วเห็นการ์ด *"ยังไม่มีเซสชัน AI ที่กำลังทำงาน"*
- กดปุ่ม **`ไทย`** แถวบนสุดของการ์ด แล้วกด **`▶ ลองโหมดเดโม`** เพื่อดูน้องๆ ทำงาน ประชุมกลุ่ม ส่งงาน ค้นเว็บ รัน Local AI และเดินมานั่งพักที่โซนเลานจ์ได้ทันที!
- หรือกด **`🔌 วิธีเชื่อมแอป AI`** → **`⚡ ทดสอบส่งน้องขึ้นเวที`** เพื่อทดสอบส่งตัวละครเข้าเวทีจริงได้ใน 1 คลิก

---

## การควบคุมและเมนูใช้งาน (Windows & macOS Overlay)

| การกระทำ | วิธีทำ |
| --- | --- |
| **หมุนกล้อง 360°** | คลิกซ้ายลากบนเวที |
| **ซูมเข้า / ออก** | หมุนลูกกลิ้งเมาส์ (Scroll) |
| **ย้ายตำแหน่งหน้าต่าง** | ลากปุ่ม `⋮⋮ ย้าย` มุมบนซ้าย หรือ **คลิกขวาลาก / กด Shift+คลิกซ้ายลาก** บนเวที |
| **เปิดเมนูด่วน (Quick Menu)** | **คลิกขวา** บนเวที หรือกดปุ่ม `⚙️ เมนู` |
| **เปลี่ยนชื่อน้องๆ** | ดับเบิลคลิกที่ตัวละคร |
| **กดให้ตัวละครทักทาย / ไปพัก** | คลิกที่ตัวละคร (หากทำงานเสร็จที่ฮับ น้องจะเดินไปนั่งพักที่โซนเลานจ์ พร้อมสลับไปยังแอป AI ที่เกี่ยวข้อง) |
| **ปลดล็อกโหมดคลิกทะลุ (Click-Through)** | บน Windows: คลิกซ้ายที่ไอคอน IdleCrews ในถาดระบบมุมขวาล่างใกล้เวลา (กดลูกศร **`^`** หากซ่อนอยู่) · บน macOS: คลิกไอคอน IdleCrews บน **Menu Bar** ด้านบน แล้วติ๊กเอา **`Click-Through (Ignore Mouse)`** ออก |
| **จับน้องตอนเปิดโหมด `🏀 โดดหนีเมาส์`** | กดปุ่ม **`Shift`** ค้างไว้เพื่อหยุดน้องชั่วคราว |
| **ปิดโปรแกรม** | คลิกขวาบนเวที → กด **`✕ ปิดแอป`** ด้านล่างเมนู (หรือปิดจากไอคอนถาดระบบบน Windows / Menu Bar บน macOS) |

---

## วิธีเชื่อมต่อแอป AI เพิ่มเติม

- **Antigravity / Claude Code / ComfyUI / LM Studio** *(ทดสอบกับโปรแกรมจริงแล้วบน Windows)* และ **Codex CLI / SD Forge / Ollama / KoboldCPP / llama.cpp** *(โหมด beta — ผ่านการทดสอบอัตโนมัติตามสเปก API)*: แค่เปิดใช้งานตามปกติ น้องๆ จะโผล่ขึ้นมาอัตโนมัติ (0 setup!) *(สำหรับ LM Studio ใช้งานแชต GUI ได้ทันทีแม้ไม่ได้เปิด Local Server `:1234` และหากเปิด Server จะแสดงแท่น VRAM โมเดลเพิ่มด้วย; สำหรับ SD WebUI / Forge ให้ใส่ `--api` ใน `webui-user.bat` เพื่อดู `%` และจำนวน Step แบบเรียลไทม์; สำหรับ `llama-server` ให้เปิดธง `--slots` เพื่อจับจังหวะตอนกำลังตอบ)*
- **Grok Build (Cursor เดิม) — กดคลิกเดียวในแอป ไม่ต้องลง Python ก็ใช้ได้บน Windows `.exe`!:**
  - กดปุ่ม **`⚙️ เมนู`** (ใช้ได้ทั้งใน Windows/macOS Overlay คลิกขวา และแถบด้านบนของ Browser Preview) → เปิดสวิตช์ **`⚡ เชื่อม Grok Build (Cursor)`** *(หรือกดในการ์ด `🔌 วิธีเชื่อมแอป AI` / รัน `IdleCrews.exe --install-cursor-hook` บน Windows, `idlecrews --install-cursor-hook` สำหรับ Homebrew/pip, หรือ `python examples/cursor_hook.py --install` จาก Source ZIP — ใช้ไฟล์ `~/.cursor/hooks.json` เดียวกันทั้ง Grok Build และ Cursor)*
- **Claude Code Hook เสริมความไวแบบเรียลไทม์ (ไม่บังคับ — ปกติจับอัตโนมัติอยู่แล้ว):**
  ```bash
  idlecrews --install-claude-hook             # Homebrew / pip
  python examples/claude_code_hook.py --install  # Source ZIP (macOS/Linux ใช้ python3)
  ```
  *(ฮุกทั้งสองตัวเป็นแบบ Fail-Open ระดับ Shell Wrapper: ต่อให้ย้ายหรือลบโฟลเดอร์ IdleCrews หรือลบ/อัปเกรด Python/venv ในอนาคต ก็จะคืนรหัสผ่าน `0` + allow JSON เสมอ ไม่ทำให้ Claude Code หรือ Grok Build / Cursor ค้างหรือพังเด็ดขาด)*
- **Aider / สคริปต์และ Pipeline ภายนอก (Webhook `POST /api/event`):**
  ```bash
  curl -X POST http://127.0.0.1:47821/api/event \
    -H "Content-Type: application/json" \
    -d '{"id":"my-agent-1","name":"Backend Agent","project":"API","activity":"coding","zone":"working","detail":"Refactoring auth","progress_pct":0.5}'
  ```
  ดูตัวอย่างครบชุดได้ที่ [`examples/webhook_examples.ps1`](examples/webhook_examples.ps1) (Windows PowerShell) และ [`examples/webhook_examples.sh`](examples/webhook_examples.sh) (macOS / Linux)

---

## ถ่ายคลิปลง TikTok / YouTube / สตรีมผ่าน OBS

1. เปิด IdleCrews ทิ้งไว้ (**IdleCrews** จาก Start Menu / `IdleCrews.exe`, `Start_Overlay.bat` หรือ `Start_Preview.bat` สำหรับ Source ZIP บน Windows, `idlecrews` หรือ `Start_Mac.command` บน macOS หรือ `./Start_Linux.sh` บน Linux)
2. ใน **OBS Studio** เพิ่ม Source แบบ **Browser**:
   - **URL:** `http://127.0.0.1:47821/?obs=1&fps=60&lang=th&theme=dark` *(ธงเสริมที่เลือกปรับได้: `&theme=light`, `&orbit=0`, `&dim=0`, `&yaw=0`, `&pitch=0.74`, `&zoom=12.8`, `?clean=1`)*
   - **ขนาด 16:9 (YouTube/Twitch):** `1280 × 720`
   - **ขนาด 9:16 (TikTok/Shorts/Reels):** `600 × 900`
3. โหมด `?obs=1` จะซ่อนแถบปุ่มทั้งหมดและเปิดพื้นหลังโปร่งใสแบบ 32-bit RGBA แท้ (ยังคงเงาและแสงโฮโลแกรมสวยครบ!)
4. ระหว่างอัดคลิปหรือสตรีม แนะนำเปิดโหมดความเป็นส่วนตัวไว้ที่ **`🛡️ ปลอดภัย`** (ค่าเริ่มต้น) หรือ **`🕶️ ปกปิด`** เพื่อซ่อนไฟล์ส่วนตัว/รหัสลับอัตโนมัติ

---

## ความเป็นส่วนตัว การแก้ปัญหาเบื้องต้น และการถอนการติดตั้ง

- **ทำงานเฉพาะบนเครื่อง (`127.0.0.1`) เท่านั้น:** ไม่ส่งข้อมูลออกอินเทอร์เน็ต
- **สิทธิ์สแกนพื้นที่ว่างบนจอ (Auto-Park):** ปิดไว้เป็นค่าเริ่มต้น จะทำงานต่อเมื่อคุณกดอนุญาตเองเท่านั้น อ่านภาพย่อขนาดเล็กใน RAM (~5 ms) ไม่เคยเซฟภาพลงเครื่อง และยกเลิกได้ทุกเมื่อผ่าน **`⚙️ เมนู → 🔒 ถอนสิทธิ์สแกน`** หรือถาดระบบ
- **หาหน้าต่าง Overlay ไม่เจอบน Windows:** **คลิกซ้าย** ที่ไอคอน IdleCrews ในถาดระบบมุมขวาล่างใกล้เวลา (กดลูกศร **`^`** หากซ่อนอยู่) เพื่อดึงกลับมาด้านหน้า ปลดล็อก Click-Through และปลดสถานะ `เฉพาะแอป AI` ทันที
- **พอร์ต `47821` ไม่ว่าง / เปลี่ยนโฟลเดอร์เก็บข้อมูล:** โปรแกรมจะสลับหาพอร์ตว่าง `47822–47829` หรือเปิดหน้าต่างที่รันอยู่ให้อัตโนมัติ (หรือกำหนดเองด้วย `--port 47900`) และสามารถย้ายโฟลเดอร์เก็บค่าตั้ง/log ได้ด้วยตัวแปรสภาพแวดล้อม `IDLECREWS_DATA_DIR=/path/to/dir`
- **ลบโปรแกรมแบบสะอาดหมดจด (Windows):**
  - หากติดตั้งผ่าน **`IdleCrews-v*-windows-setup.exe`**: ถอนการติดตั้งได้จาก Windows **Settings → Installed Apps** (ตัวถอนการติดตั้งจะปิดโปรแกรม ลบฮุกเสริม และถามว่าจะลบ `%LOCALAPPDATA%\IdleCrews\` หรือไม่ให้อัตโนมัติ)
  - หากใช้แบบ Portable ZIP หรือ Source ZIP: ดับเบิลคลิก **`Uninstall_Cleanup.bat`** เพื่อปิดโปรแกรม ลบฮุกเสริมทั้งหมด และเลือกล้างข้อมูลใน `%LOCALAPPDATA%\IdleCrews\` จากนั้นลบโฟลเดอร์ IdleCrews ได้เลย
- **รายละเอียดความปลอดภัย & Win32 API:** อ่านเพิ่มเติมได้ใน **[SECURITY.md](SECURITY.md)** และ **[CHANGELOG.md](CHANGELOG.md)**
- **ลบโปรแกรม (macOS / Linux):**
  - หากติดตั้งผ่าน Homebrew (macOS): รัน `idlecrews --uninstall-cleanup && brew uninstall idlecrews` แล้วลบโฟลเดอร์ `~/Library/Application Support/IdleCrews` หากต้องการล้างข้อมูลทั้งหมด
  - หากใช้แบบ Source ZIP (macOS / Linux): รัน `python3 examples/cursor_hook.py --uninstall` / `python3 examples/claude_code_hook.py --uninstall` (หากเคยติดตั้ง) และ `python3 src/idlecrews/sync_titles.py --uninstall-hook` (หากเคยเปิด Auto-Launch) แล้วลบโฟลเดอร์ IdleCrews พร้อมโฟลเดอร์ข้อมูล `~/Library/Application Support/IdleCrews` (macOS) หรือ `~/.local/share/idlecrews` (Linux)

ลิขสิทธิ์โอเพนซอร์ส **GPL-3.0** — Copyright (c) 2026 **Gadzilla Channel**
