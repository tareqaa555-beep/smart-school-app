import json
import logging
import os

import httpx

import db

log = logging.getLogger("smart.ai")
DEFAULT_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite")


def api_key():
    return os.environ.get("GEMINI_API_KEY") or db.setting("GEMINI_API_KEY", "") or ""


def enabled():
    return bool(api_key())


async def ask(prompt, system="", json_mode=False, max_tokens=2000):
    key = api_key()
    if not key:
        return None
    model = os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.6},
    }
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    urls = [f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"]
    for url in urls:
        try:
            async with httpx.AsyncClient(timeout=60) as c:
                r = await c.post(url, json=body)
                if r.status_code != 200:
                    log.warning("gemini %s: %s", r.status_code, r.text[:300])
                    continue
                j = r.json()
                parts = j.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                txt = "".join(p.get("text", "") for p in parts).strip()
                if txt:
                    return txt
        except Exception as e:
            log.warning("gemini error: %s", e)
    return None


SYSTEM_ARABIC = ("أنت المساعد الذكي في تطبيق «المدرسة الذكية» من Creative Media. أجب بالعربية اليمنية المبسطة، "
                 "بدقة واختصار، ولا تخترع أي أرقام أو بيانات غير موجودة في السياق المعطى. إن لم تتوفر معلومة قل ذلك.")


async def generate_questions(subject, topic, template, count=5):
    tpl_desc = {
        "mcq": 'أسئلة اختيار من متعدد. كل عنصر: {"q":"السؤال","o":["خيار1","خيار2","خيار3","خيار4"],"a":رقم_الخيار_من_0}',
        "tf": 'صح أم خطأ. كل عنصر: {"q":"العبارة","a":true أو false}',
        "fill": 'أكمل الفراغ. كل عنصر: {"q":"الجملة فيها ___","a":"الإجابة"}',
        "match": 'مطابقة. كل عنصر: {"l":"العنصر","r":"المطابق"} — أعط 5 أزواج',
        "memory": 'بطاقات ذاكرة. كل عنصر: {"l":"سؤال/مفهوم","r":"مطابق"} — أعط 5 أزواج',
        "wheel": 'عجلة الحظ. كل عنصر: {"q":"السؤال","a":"الإجابة"}',
    }.get(template or "mcq")
    prompt = (f"ولّد {count} عناصر لمادة {subject} حول موضوع: {topic}.\nالصيغة المطلوبة: {tpl_desc}\n"
              f'أعد JSON فقط بالشكل: {{"items":[ ... ]}}')
    txt = await ask(prompt, SYSTEM_ARABIC, json_mode=True)
    if not txt:
        return None
    try:
        j = json.loads(txt)
        items = j.get("items") or []
        return items if isinstance(items, list) else None
    except Exception:
        return None


async def tutor(question, context="", role="student"):
    system = SYSTEM_ARABIC
    if role == "parent":
        system += " أنت تجيب ولي أمر عن ابنه بناءً على بياناته المرفقة فقط."
    elif role == "teacher":
        system += " أنت مساعد المعلم: خطط دروس، أسئلة، ملخصات."
    elif role == "manager":
        system += " أنت مستشار المدير: تقارير إدارية وصياغة إعلانات."
    prompt = (f"بيانات المدرسة:\n{context}\n\nسؤال المستخدم: {question}" if context else question)
    return await ask(prompt, system, max_tokens=1800)
