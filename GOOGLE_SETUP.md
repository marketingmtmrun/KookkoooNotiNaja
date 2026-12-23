# เชื่อม Google Calendar + Drive + Sheets กับเบ๊จม (คู่มือมือใหม่)

ทำ **หลังจากบอทตอบใน LINE ได้แล้ว** ใช้เวลาประมาณ 20 นาที
Google เป็นส่วนเสริม: ถ้ายังไม่เชื่อม เบ๊จมยังเตือน/โน้ต/เช็กลิสต์ได้ตามปกติ แต่ลงปฏิทินและเก็บไฟล์ใน Drive ไม่ได้

**ก่อนเริ่ม**
- ใช้บัญชี Google **บัญชีเดียว** ตลอด คือบัญชีที่ใช้ปฏิทินกับ Drive ที่ต้องการให้เบ๊จมใช้
- เปิดหน้าต่าง **Incognito** (Ctrl+Shift+N) แล้วล็อกอินแค่บัญชีนั้น จะไม่เจอ error 500 จากการล็อกอินหลายบัญชี
- รอบนี้ **ไม่ต้องใช้ Python บนคอม ไม่ต้องรันสคริปต์** ทุกอย่างทำผ่านเว็บและแชทไลน์
- ต้องตั้ง `BASE_URL` ใน Railway เป็นที่อยู่ https ของบอทก่อน

---

## ขั้น 1 สร้างโปรเจกต์
1. เปิด console.cloud.google.com
2. กดชื่อโปรเจกต์ด้านบน > **New Project** ตั้งชื่อ เช่น `bejom` > **Create**
3. เช็กว่ามุมซ้ายบนเลือกโปรเจกต์นี้อยู่

## ขั้น 2 เปิด API 3 ตัว
ช่องค้นหาด้านบน พิมพ์ `Google Calendar API` > **Enable**
แล้วค้นหา `Google Drive API` > **Enable**
แล้วค้นหา `Google Sheets API` > **Enable** (ใช้ลงรายรับรายจ่ายในชีต ถ้าไม่เปิด บอทจะตอบว่า "ยังไม่ได้เปิด Google Sheets API")

## ขั้น 3 กรอกหน้า Branding (ต้องครบ ไม่งั้นกด Publish ไม่ได้)
1. เปิด console.cloud.google.com/auth/branding (ครั้งแรกกด **Get started** แล้วเลือก Audience = **External**)
2. กรอก:
   - **App name:** `bejom`
   - **User support email:** อีเมลของคุณ
   - **Application home page** และ **Application privacy policy link:** ลิงก์ Google Doc นโยบายความเป็นส่วนตัว (ดูวิธีทำด้านล่าง ใช้ลิงก์เดียวกันทั้งสองช่องได้)
   - **Developer contact information:** อีเมลของคุณ
3. กด **Save**

**ทำหน้านโยบายความเป็นส่วนตัว:** เปิด docs.new วางข้อความนี้ (แก้อีเมล):

```
Bejom - Privacy Policy

Bejom is a private personal assistant used only by its owner and the people the owner invites. Each user can connect their own Google Calendar to create and read events, their own Google Drive to store and retrieve only the files that the app itself creates (drive.file scope), and, only when the user links one, write income and expense rows into that user's own Google Sheets spreadsheet.

Data is used only to provide these features for that user. Each user's data is kept separate and is not shared with other users. It is not sold, shared with third parties, or used for advertising. Users can disconnect at any time from the bot or at myaccount.google.com/permissions.

Contact: your-email@gmail.com
```
กด **Share** > General access เป็น **Anyone with the link** (Viewer) > **Copy link**

## ขั้น 4 เผยแพร่แอป (สำคัญ)
เปิด console.cloud.google.com/auth/audience > **Publish app** > **Confirm** สถานะต้องเป็น **In production**
ถ้าปล่อยเป็น Testing ตัวเชื่อมจะหมดอายุทุก 7 วัน และบอทจะเลิกเห็นปฏิทินกลางคัน

## ขั้น 5 สร้างรหัสเชื่อมต่อ (ชนิด Web application)
1. เปิด console.cloud.google.com/auth/clients > **+ Create client**
2. **Application type = Web application** (รอบนี้ต้องเป็น Web ไม่ใช่ Desktop)
3. ช่อง **Authorized redirect URIs** กด **+ Add URI** แล้วใส่ที่อยู่บอทตามด้วย `/g/callback` เป๊ะๆ เช่น
   ```
   https://kookkooonotinaja-production.up.railway.app/g/callback
   ```
   (ต้องตรงกับ `BASE_URL` ทุกตัวอักษร ไม่มี `/` ท้าย ต้องเป็น https)
4. กด **Create** จะเห็น **Client ID** และ **Client secret** (ดาวน์โหลด JSON เก็บไว้ได้ แต่ **ห้ามอัปโหลดขึ้น GitHub**)

## ขั้น 6 ใส่ค่าใน Railway
Railway > service ของบอท > **Variables** ใส่/แก้ 3 ตัว (ใส่เฉพาะค่า ไม่มีเครื่องหมายคำพูด ไม่มี `export`):

| ชื่อ | ค่า |
|---|---|
| `GOOGLE_CLIENT_ID` | Client ID จากขั้น 5 |
| `GOOGLE_CLIENT_SECRET` | Client secret จากขั้น 5 |
| `APP_SECRET` | ข้อความสุ่มยาวๆ ที่คุณตั้งเอง (30 ตัวอักษรขึ้นไป) ใช้เข้ารหัส token Google ของทุกคน **ตั้งแล้วอย่าเปลี่ยนอีก** |

ถ้ามี `GOOGLE_REFRESH_TOKEN` เก่าอยู่ ลบทิ้งได้ (ไม่ต้องใช้แล้ว) แล้วกดปุ่มม่วง **Deploy**
ทั้งหมดเป็นความลับ ห้ามส่งในแชทหรือโพสต์ที่ไหน

## ขั้น 7 เชื่อมบัญชี Google (ทำคนละครั้ง ใครอยากใช้ปฏิทิน/Drive ของตัวเอง)
1. ในแชทเบ๊จม พิมพ์ `/google`
2. กดลิงก์ที่บอทส่งมา (ใช้ได้ 15 นาที ครั้งเดียว) เลือกบัญชี Google ของตัวเอง
3. ถ้ามีหน้า "Google hasn't verified this app" กด **Advanced** > **Go to ... (unsafe)** แล้วติ๊กอนุญาต **ให้ครบทุกช่อง** (ปฏิทิน ไฟล์ Drive และสเปรดชีต)
4. เห็นหน้า ✅ แล้วกลับไปที่ไลน์ บอทจะส่งข้อความ "เชื่อม Google สำเร็จ"
- ไม่ต้องการแล้ว พิมพ์ `/google off` (ถอนสิทธิ์ที่ฝั่ง Google ได้อีกทางที่ myaccount.google.com/permissions)
- เพื่อนที่ถูกเชิญก็พิมพ์ `/google` เชื่อมบัญชีของตัวเองได้เหมือนกัน ปฏิทิน/Drive ของแต่ละคนแยกกัน

## ขั้น 7.5 ผูกชีตรายรับรายจ่าย (ไม่บังคับ)
1. เชื่อม Google ด้วย `/google` ให้เรียบร้อย (ต้องติ๊กสิทธิ์สเปรดชีตด้วย ใครเชื่อมไว้ก่อนอัปเดตให้พิมพ์ `/google` เชื่อมใหม่หนึ่งครั้ง)
2. ใช้บัญชี Google เดียวกันนี้เปิดชีตแม่แบบ "รายรับ-รายจ่าย" (ต้องเป็นเจ้าของหรือมีสิทธิ์แก้ไข) แล้วกด Share คัดลอกลิงก์
3. ในแชทเบ๊จม พิมพ์ `/sheet ลิงก์ชีต` (หรือส่งลิงก์ชีตอย่างเดียวก็ได้)
4. บอทตอบสรุปปีของชีต หมวด และวิธีการจ่ายที่อ่านได้ แล้วต่อจากนี้ทุกรายการที่บันทึกจะลงแท็บเดือนนั้นให้
- ชีตต้องเป็นแม่แบบที่มีแท็บ "ตั้งค่า" (ปีอยู่ช่อง B3) และแท็บชื่อเดือน กรอกข้อมูลที่แถว 7-206 รายการเกินจากปีของชีต (เช่นชีตปี 2027 แต่บันทึกวันที่ปี 2026) จะเก็บในบอทอย่างเดียว
- ลงชีตพลาด (เน็ตหลุด ฯลฯ) รายการไม่หาย พิมพ์ `/sheet sync` เพื่อลงย้อนหลัง · เลิกลงชีตพิมพ์ `/sheet off`
- บอทใส่ "เบ๊จม #เลข" ไว้ที่ช่องหมายเหตุเพื่อให้ลบ/แก้ถูกแถว ไม่ต้องลบข้อความนี้ และบอทไม่แตะคอลัมน์ "คงเหลือ" ที่เป็นสูตร

## ขั้น 8 ทดสอบ
ในแชทบอท: พิมพ์ "สถานะ" ต้องเห็นว่าเชื่อม Google แล้ว
ลอง "นัดประชุมพรุ่งนี้บ่ายสอง" แล้วดูในปฏิทิน ส่งรูปหนึ่งรูป แล้วดูโฟลเดอร์ "เบ๊จม-คลังไฟล์" ใน Drive

---

## แก้ปัญหาที่เจอบ่อย
| อาการ | สาเหตุ | วิธีแก้ |
|---|---|---|
| `redirect_uri_mismatch` | Redirect URI ในขั้น 5 ไม่ตรงกับ `BASE_URL` + `/g/callback` หรือ client เป็นชนิด Desktop | แก้ URI ให้ตรงเป๊ะ (ไม่มี `/` ท้าย) หรือสร้าง client ใหม่เป็น **Web application** รอ 1-5 นาทีหลังบันทึก |
| `access_denied` / "ยังไม่ผ่านกระบวนการยืนยันตัวตน" | แอปยังเป็น Testing | **Publish app** (ขั้น 4) หรือเพิ่มอีเมลใน Test users |
| ปุ่ม Publish app กดไม่ได้ | Branding ไม่ครบ | กรอก home page + privacy policy link (ขั้น 3) |
| บอทตอบ "ระบบยังไม่พร้อมให้เชื่อม Google" | ยังไม่ได้ตั้ง `GOOGLE_CLIENT_ID/SECRET` หรือ `BASE_URL` ไม่ใช่ https | ตรวจตัวแปรใน Railway แล้ว Deploy |
| หน้าเว็บขึ้น "ลิงก์หมดอายุหรือถูกใช้ไปแล้ว" | ลิงก์ใช้ได้ 15 นาที ครั้งเดียว | พิมพ์ `/google` ขอลิงก์ใหม่ |
| หน้าเว็บขึ้น "ต้องติ๊กอนุญาตให้ครบทุกข้อ" | ติ๊กสิทธิ์ไม่ครบ | พิมพ์ `/google` แล้วติ๊กทุกช่องตอน Google ถาม |
| Google ขึ้น 500 | ล็อกอินหลายบัญชี | ใช้ Incognito บัญชีเดียว แล้วลองใหม่ |
| "Google ไม่ได้ให้สิทธิ์ถาวรมา" | เคยให้สิทธิ์ไว้แล้ว | ลบสิทธิ์ของแอปที่ myaccount.google.com/permissions แล้วพิมพ์ `/google` ใหม่ |
| ปฏิทินใช้ได้ 7 วันแล้วหยุด | ยังเป็น Testing | Publish app (ขั้น 4) แล้วทุกคนพิมพ์ `/google` เชื่อมใหม่ |
| `/sheet` ตอบ "ยังไม่ได้เปิด Google Sheets API" | ยังไม่ได้ Enable Sheets API ในโปรเจกต์ | ขั้น 2 แล้วรอ 1-2 นาที |
| `/sheet` ตอบ "สิทธิ์ Google ... ยังไม่รวม Google Sheets" | เชื่อม Google ไว้ก่อนเพิ่มสิทธิ์สเปรดชีต | พิมพ์ `/google` เชื่อมใหม่ แล้วติ๊กให้ครบ |
| `/sheet` ตอบ "ไม่เจอชีต" หรือ "ไม่มีสิทธิ์แก้ไข" | บัญชี Google ที่เชื่อมกับบอทไม่ใช่เจ้าของ/ผู้แก้ไขชีต | แชร์ชีตให้บัญชีนั้นเป็น Editor หรือเชื่อมบอทด้วยบัญชีเจ้าของชีต |
| ทุกคนต้องเชื่อม Google ใหม่หลังอัปเดต | เปลี่ยน `APP_SECRET` | ใส่ค่าเดิมกลับ หรือให้ทุกคนพิมพ์ `/google` ใหม่ |

บอทใช้สิทธิ์ `drive.file` คือเห็นเฉพาะโฟลเดอร์/ไฟล์ที่บอทสร้างเอง ไม่แตะไฟล์อื่นใน Drive ของคุณ
สิทธิ์สเปรดชีต (`spreadsheets`) กว้างกว่านั้น: ในทางเทคนิคเข้าถึงสเปรดชีตทุกไฟล์ของบัญชีได้ แต่โค้ดบอทอ่าน/เขียนเฉพาะชีตที่คุณสั่ง `/sheet` ผูกไว้เท่านั้น
