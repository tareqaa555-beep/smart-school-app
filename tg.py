import json
import logging

import httpx

import config as cfg

log = logging.getLogger("smart.tg")
API = f"https://api.telegram.org/bot{cfg.BOT_TOKEN}"


def esc(s):
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def api(method, data=None, files=None, timeout=60):
    data = data or {}
    if cfg.TG_DRY or not cfg.BOT_TOKEN:
        print("TG_DRY", method, str(data)[:400], "files" if files else "")
        if method in ("sendMessage", "editMessageText", "sendDocument", "sendInvoice"):
            return {"ok": True, "result": {"message_id": 1, "chat": {"id": data.get("chat_id", 0)}}}
        if method == "getMe":
            return {"ok": True, "result": {"id": 1, "username": "school_test_bot"}}
        return {"ok": True, "result": {}}
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            if files:
                r = await c.post(f"{API}/{method}", data=data, files=files)
            else:
                r = await c.post(f"{API}/{method}", json=data)
            j = r.json()
            if not j.get("ok"):
                log.warning("TG %s failed: %s", method, str(j)[:400])
            return j
    except Exception as e:
        log.exception("TG %s error", method)
        return {"ok": False, "description": str(e)}


def _mk(markup):
    if not markup:
        return None
    if isinstance(markup, str):
        return markup
    return json.dumps(markup, ensure_ascii=False)


async def send_message(chat_id, text, reply_markup=None, parse_mode="HTML", preview=False):
    data = {"chat_id": chat_id, "text": (text or "")[:4096], "parse_mode": parse_mode,
            "disable_web_page_preview": not preview}
    m = _mk(reply_markup)
    if m:
        data["reply_markup"] = m
    return await api("sendMessage", data)


async def edit_message(chat_id, message_id, text, reply_markup=None, parse_mode="HTML"):
    data = {"chat_id": chat_id, "message_id": message_id, "text": (text or "")[:4096], "parse_mode": parse_mode,
            "disable_web_page_preview": True}
    m = _mk(reply_markup)
    if m:
        data["reply_markup"] = m
    return await api("editMessageText", data)


async def delete_message(chat_id, message_id):
    return await api("deleteMessage", {"chat_id": chat_id, "message_id": message_id})


async def answer_cb(cb_id, text="", alert=False):
    return await api("answerCallbackQuery", {"callback_query_id": cb_id, "text": text[:200], "show_alert": alert})


async def send_document(chat_id, doc, filename="file.bin", caption="", reply_markup=None,
                        mime="application/octet-stream"):
    data = {"chat_id": chat_id, "caption": caption[:1024], "parse_mode": "HTML"}
    m = _mk(reply_markup)
    if m:
        data["reply_markup"] = m
    if isinstance(doc, (bytes, bytearray)):
        return await api("sendDocument", data, files={"document": (filename, bytes(doc), mime)}, timeout=120)
    return await api("sendDocument", data, files={"document": (filename, open(doc, "rb").read(), mime)}, timeout=120)


async def send_invoice(chat_id, title, description, payload, amount_stars, currency="XTR"):
    """Telegram Stars invoice: provider_token must be empty for XTR."""
    data = {
        "chat_id": chat_id,
        "title": title[:32],
        "description": description[:255],
        "payload": payload,
        "provider_token": "",
        "currency": currency,
        "prices": json.dumps([{"label": title[:32], "amount": int(amount_stars)}], ensure_ascii=False),
    }
    return await api("sendInvoice", data)


async def set_webhook(url, secret):
    return await api("setWebhook", {"url": url, "secret_token": secret,
                                    "allowed_updates": ["message", "callback_query", "pre_checkout_query", "my_chat_member"]})


async def delete_webhook():
    return await api("deleteWebhook", {"drop_pending_updates": False})


async def get_me():
    return await api("getMe")


async def set_commands(cmds):
    return await api("setMyCommands", {"commands": [{"command": k, "description": v} for k, v in cmds]})


async def set_menu_button(chat_id, text, url):
    return await api("setChatMenuButton", {
        "chat_id": chat_id,
        "menu_button": {"type": "web_app", "text": text[:32], "web_app": {"url": url}}})
