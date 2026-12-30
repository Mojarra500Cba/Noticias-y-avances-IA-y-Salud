from __future__ import annotations

from pydantic import BaseModel

from app.editorial_store import InMemoryEditorialStore


class TelegramChat(BaseModel):
    id: int


class TelegramMessage(BaseModel):
    chat: TelegramChat
    text: str = ""


class TelegramUpdate(BaseModel):
    message: TelegramMessage | None = None


def handle_telegram_command(
    update: TelegramUpdate,
    *,
    store: InMemoryEditorialStore,
    allowed_chat_id: str,
) -> dict[str, object]:
    """Process authenticated mobile kill-switch commands (/kill, /status, /resume)."""
    if not update.message:
        return {"ok": True, "reply": "ignored_no_message"}

    sender_id = str(update.message.chat.id)
    if allowed_chat_id and sender_id != allowed_chat_id:
        return {"ok": False, "reply": "unauthorized_chat_id"}

    cmd = update.message.text.strip().split()[0].lower() if update.message.text.strip() else ""
    if cmd in {"/kill", "/stop"}:
        store.set_kill_switch(True, actor=f"telegram:{sender_id}", source="telegram_bot")
        return {
            "ok": True,
            "kill_switch": True,
            "reply": "KILL SWITCH ACTIVADO. Publicación detenida.",
        }
    if cmd == "/status":
        p = store.policy
        return {
            "ok": True,
            "kill_switch": p.global_auto_publish_kill_switch,
            "tech_auto_publish": p.tech_auto_publish_enabled,
            "medical_auto_publish": p.medical_auto_publish_enabled,
            "reply": (
                f"kill_switch={p.global_auto_publish_kill_switch}, "
                f"tech_auto={p.tech_auto_publish_enabled}, "
                f"medical_auto={p.medical_auto_publish_enabled}"
            ),
        }
    if cmd == "/resume":
        store.set_kill_switch(False, actor=f"telegram:{sender_id}", source="telegram_bot")
        return {
            "ok": True,
            "kill_switch": False,
            "reply": "KILL SWITCH desactivado. Se mantienen los flags independientes Tech/Med.",
        }
    return {"ok": True, "reply": "Comandos válidos: /kill, /status, /resume"}
