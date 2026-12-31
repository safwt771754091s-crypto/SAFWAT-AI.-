# التشغيل المحلي على الهاتف والكمبيوتر

## Android عبر Termux (دون Docker أو PostgreSQL)

هذا المسار يحفظ قاعدة البيانات والملفات في مساحة Termux المحلية على الهاتف. لا يرسل الملفات إلى خادم خارجي.

1. ثبّت Termux من F-Droid، وافتحه ونفّذ:

```bash
pkg update && pkg upgrade -y
pkg install python git -y
termux-setup-storage
git clone https://github.com/safwt771754091s-crypto/SAFWAT-AI.-.git
cd SAFWAT-AI.-
python -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
mkdir -p "$HOME/storage/shared/SAFWAT-AI/files" "$HOME/SAFWAT-AI/data"
```

2. أنشئ إعدادات محلية آمنة. لا تضع كلمة مرورك داخل المستودع:

```bash
export DATABASE_URL="sqlite:///$HOME/SAFWAT-AI/data/safwat.db"
export LOCAL_FILES_DIR="$HOME/storage/shared/SAFWAT-AI/files"
export AUTH_USERNAME="owner"
export APP_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
read -s -p "ضع كلمة مرور SAFWAT AI: " SAFWAT_PASSWORD
echo
export AUTH_PASSWORD_HASH="$(SAFWAT_PASSWORD="$SAFWAT_PASSWORD" python -c 'import os,hashlib,secrets; p=os.environ["SAFWAT_PASSWORD"].encode(); s=secrets.token_bytes(16); print("pbkdf2_sha256$310000$"+s.hex()+"$"+hashlib.pbkdf2_hmac("sha256",p,s,310000).hex())')"
unset SAFWAT_PASSWORD
```

3. شغّل المنصة:

```bash
uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

4. افتح في متصفح الهاتف: http://127.0.0.1:8000

توجد قاعدة البيانات في `$HOME/SAFWAT-AI/data/safwat.db` والملفات في `$HOME/storage/shared/SAFWAT-AI/files`. انسخ المجلدين احتياطياً بانتظام. أوقف الخدمة بـ Ctrl+C.

## التشغيل باستخدام Docker Compose

يتطلب Docker Engine وDocker Compose v2. انسخ `.env.example` إلى `.env`، واضبط كلمات مرور قوية وسرّاً خاصاً، ثم شغّل:

```bash
docker compose up --build -d
```

في وضع Docker تُحفظ الملفات في مجلد المشروع `./data/files` وتُحفظ قاعدة البيانات في volume مستقل. تحقق من `http://localhost:8000/health` و`/health/ready`.

## الاختبارات

```bash
python -m pip install -r backend/requirements.txt
python -m pytest
```

SQLite هو المسار المناسب للتشغيل المحلي على Android. PostgreSQL + pgvector يبقى خيار تشغيل الخادم أو Linux عند الانتقال إلى ذاكرة المتجهات. ملف SQL الأولي يُنفذ فقط عند إنشاء volume PostgreSQL لأول مرة؛ أي تغييرات لاحقة تحتاج migrations صريحة.

## حماية البيانات

لا ترفع ملف `.env` أو أسرار المصادقة إلى Git. لا تستخدم `docker compose down -v` لأنه يحذف volume قاعدة البيانات. ملفات الهاتف محلية في مسار Termux/التخزين المشترك، واحرص على نسخة احتياطية مشفرة.
