# Reconize (Face_Regonize)

## เปิดโปรเจกต์บนเครื่องใหม่

- ระบบลงทะเบียนผู้ร่วมงานและจดจำใบหน้าบน Windows ใช้ React ใน `frontend/` กับ FastAPI ใน `backend/` และใช้ InsightFace (buffalo_l) บน GPU หรือ CPU
- ติดตั้งด้วย `powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1` (ใส่ `-Mode cpu` ถ้าไม่มี NVIDIA) ต้องใช้ Python 3.13 กับ Node 24 LTS รายละเอียดอยู่ใน README หัวข้อ Installation (fresh PC)
- เปิดด้วย `start.bat` ระบบจะรัน backend ที่ `http://127.0.0.1:8000` และหน้าเว็บที่ **`http://localhost:5173`** ถ้าจะรันเอง backend ใช้ `.venv\Scripts\python.exe -m uvicorn app.main:app --no-proxy-headers --host 127.0.0.1 --port 8000` ใน `backend/` ส่วน frontend ใช้ `npm run dev` ใน `frontend/`
- ล็อกอินชื่อ `admin` ถ้าจะเปลี่ยนรหัส ให้รัน `.venv\Scripts\python.exe scripts\set_admin_password.py` ใน `backend/`

## ข้อมูลในเครื่อง

- `.env` อยู่ที่รากโปรเจกต์ (ดูตัวอย่างได้ที่ `.env.example`) ฐานข้อมูลอยู่ที่ `backend/database/app.db` รูปอยู่ที่ `backend/storage/` และวิดีโอทดลองอยู่ที่ `backend/local_video_experiment_storage/` ทั้งหมดเป็นข้อมูลจริงของผู้ร่วมงาน (PDPA) ห้าม commit และห้ามแสดงเนื้อหาในแชตหรือ log
- **Main** คือ `E:\งาน\491\Face_Reconize\Reconize` (5173 → 8000) แก้งานที่นี่ได้เลย แต่ก่อนเขียนทับไฟล์ให้ backup ลง `patch/<YYYY-MM-DD_HHMM>_<เรื่อง>/` ตามโครงโฟลเดอร์เดิม พร้อม `NOTES.md` ที่บอกวิธีกู้คืน
- **Dummy** คือ `E:\งาน\491\Face_Reconize\Reconize_Dummy` (5180 → 8010) ใช้สำหรับทดลอง มีฐานข้อมูลและรูปทดสอบของตัวเอง งานเสี่ยง เช่น migration การลบหรือย้ายไฟล์ และงาน bulk ให้ลองใน Dummy ก่อน หรือทำใน Dummy เมื่อเจ้าของสั่ง
- เจ้าของต้องสั่งเองก่อนเปลี่ยนสิ่งต่อไปนี้: โมเดลหน้า เกณฑ์การจับคู่ ความหมายของ attendance หรือ consent, การลบหรือแก้ข้อมูลจริงใน `app.db` หรือ `storage/`, และการ commit, push, release หรือ deploy

## ตรวจการแก้ไข

- Backend รัน `.venv\Scripts\python.exe -m unittest discover -s tests` ใน `backend/` ส่วน migration อยู่ที่ `backend/app/migrations/` และจะรันเองตอน backend เริ่ม
- Frontend รัน `node --test "tests/*.test.mjs"`, `npm run typecheck` และ `npm run build` ใน `frontend/`

Also read MICE_AI_RULES.md and CODE_MAP.md first.
