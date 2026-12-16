FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 DB_PATH=/data/assistant.db
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
# โฟลเดอร์ /data เก็บฐานข้อมูล: ใช้ -v bejom-data:/data (Docker) หรือผูก Volume ที่ /data (Railway)
# ไม่ใช้คำสั่ง VOLUME ในไฟล์นี้ เพราะ Railway ไม่รองรับ
EXPOSE 8000
# ต้องเป็น worker เดียว: ตัวตั้งเวลาเตือนกับ SQLite อยู่ในโปรเซสเดียวกัน
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
