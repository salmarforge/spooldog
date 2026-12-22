"""The Ask button: which agents can take a request, and passing one on."""
import time

import settings
from config import NotFound, ValidationError
from store import QUEUE_STORE

ASK = {"seen": {}}      # agent id -> when its helper last checked in


def touch_ask_heartbeat(agent):
    """A helper that holds an agent's token and may answer the Ask button says it is running."""
    if agent is not None and settings.may(agent, "ask"):
        ASK["seen"][agent["id"]] = time.time()


def ask_agents():
    """Agents that can take a request from the Ask button, with whether their helper is running now."""
    now = time.time()
    return [{"id": a["id"], "name": a.get("name", "Agent"), "alive": now - ASK["seen"].get(a["id"], 0) < 120}
            for a in settings.agents() if settings.may(a, "ask")]


def _ask_hint():
    a = ask_agents()
    return f" Use Ask {a[0]['name']}." if a else ""


def q_ask(qid, body):
    text = str(body.get("text", "")).strip()[:2000]
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        item = next((x for x in q["items"] if x["id"] == qid), None)
        if item is None:
            raise NotFound("That is not there any more. Reload the page.")
        if body.get("cancel"):
            if (item.get("ask") or {}).get("state") == "waiting":
                item.pop("ask")
                QUEUE_STORE.save(q)
            return item
        if item.get("status") == "printed":
            raise ValidationError("This one is already printed. Queue it again first.")
        if (item.get("ask") or {}).get("state") in ("waiting", "working"):
            return item
        text = text or item.get("note", "").strip()
        live = [a for a in ask_agents() if a["alive"]]
        to = next((a for a in live if a["id"] == body.get("agent")), None) or (live[0] if live and not body.get("agent") else None)
        if to is None:
            raise ValidationError("The helper isn't running right now, so there is nobody to pick this up. Try again in a minute.")
        if not text:
            raise ValidationError(f"Type what you want {to['name']} to do with it.")
        item["ask"] = {"state": "waiting", "text": text, "t": time.strftime("%Y-%m-%d %H:%M"), "msg": "",
                       "agent": to["id"], "name": to["name"]}
        item.setdefault("log", []).append({"t": item["ask"]["t"], "note": f"Asked {to['name']}: " + text[:300]})
        QUEUE_STORE.save(q)
        return item
