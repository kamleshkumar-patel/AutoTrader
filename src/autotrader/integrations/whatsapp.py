"""Meta WhatsApp Cloud API and signed callback helpers."""

import hashlib
import hmac
import json
from typing import Any

import httpx

from autotrader.core.config import Settings
from autotrader.core.models import ProposedOrder


class WhatsAppConfigurationError(ValueError):
    """Required Meta WhatsApp configuration is missing."""


def verify_signature(raw_body: bytes, signature: str | None, app_secret: str) -> bool:
    if not signature or not signature.startswith("sha256="):
        return False
    expected = (
        "sha256=" + hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    )
    return hmac.compare_digest(expected, signature)


def parse_button_decision(payload: dict[str, Any]) -> tuple[str, str, str, str] | None:
    entries = payload.get("entry")
    if not isinstance(entries, list):
        return None
    for entry in entries:
        changes = entry.get("changes", []) if isinstance(entry, dict) else []
        for change in changes:
            value = change.get("value", {}) if isinstance(change, dict) else {}
            messages = value.get("messages", []) if isinstance(value, dict) else []
            for message in messages:
                if not isinstance(message, dict):
                    continue
                interactive = message.get("interactive", {})
                reply = interactive.get("button_reply", {}) if isinstance(interactive, dict) else {}
                button_id = reply.get("id") if isinstance(reply, dict) else None
                sender = message.get("from")
                message_id = message.get("id")
                if not (
                    isinstance(button_id, str)
                    and isinstance(sender, str)
                    and isinstance(message_id, str)
                ):
                    continue
                parts = button_id.split(":")
                if len(parts) == 3 and parts[0] == "approval" and parts[2] in {"approve", "reject"}:
                    return str(parts[1]), str(parts[2]), str(sender), str(message_id)
    return None


def approval_message(order: ProposedOrder, approval_id: str, expires_at: str) -> dict[str, Any]:
    action = order.action.value
    body = (
        f"{action} {order.symbol} ({order.exchange})\n"
        f"Quantity: {order.quantity}\nProduct: CNC\nOrder: LIMIT @ {order.limit_price}\n"
        f"Mode: {order.mode.value}\nExpires: {expires_at}\nRequest: {approval_id}"
    )
    return {
        "type": "template",
        "template": {
            "name": "autotrader_order_approval",
            "language": {"code": "en"},
            "components": [
                {"type": "body", "parameters": [{"type": "text", "text": body}]},
                {
                    "type": "button",
                    "sub_type": "quick_reply",
                    "index": "0",
                    "parameters": [
                        {"type": "payload", "payload": f"approval:{approval_id}:approve"}
                    ],
                },
                {
                    "type": "button",
                    "sub_type": "quick_reply",
                    "index": "1",
                    "parameters": [
                        {"type": "payload", "payload": f"approval:{approval_id}:reject"}
                    ],
                },
            ],
        },
    }


async def send_approval(
    settings: Settings, order: ProposedOrder, approval_id: str, expires_at: str
) -> str:
    token = settings.whatsapp_access_token
    phone_id = settings.whatsapp_phone_number_id
    recipient = settings.whatsapp_approver_phone
    if token is None or not phone_id or not recipient:
        raise WhatsAppConfigurationError(
            "WhatsApp API, sender, or approver configuration is missing"
        )
    if not settings.whatsapp_template_name:
        raise WhatsAppConfigurationError("approved WhatsApp template name is missing")
    template = approval_message(order, approval_id, expires_at)
    template["template"]["name"] = settings.whatsapp_template_name
    template["template"]["language"]["code"] = settings.whatsapp_template_language
    body = {"messaging_product": "whatsapp", "to": recipient, **template}
    version = settings.whatsapp_graph_api_version.strip()
    if not version.startswith("v") or not version[1:].replace(".", "").isdigit():
        raise WhatsAppConfigurationError("WhatsApp Graph API version is invalid")
    url = f"https://graph.facebook.com/{version}/{phone_id}/messages"
    headers = {
        "Authorization": f"Bearer {token.get_secret_value()}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(url, headers=headers, content=json.dumps(body))
    response.raise_for_status()
    data = response.json()
    messages = data.get("messages", [])
    if (
        not messages
        or not isinstance(messages[0], dict)
        or not isinstance(messages[0].get("id"), str)
    ):
        raise RuntimeError("WhatsApp API response did not include a message ID")
    return str(messages[0]["id"])
