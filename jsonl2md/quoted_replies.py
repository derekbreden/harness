"""Keep the selection beside the reply, out of the speaker's own search text."""

import json
import re


def claude_midturn(record):
    """Project a human prompt delivered as an attachment into an ordinary turn.

    The rendered reminder also includes the agent's instructions. Many other
    queued commands are peer messages and notifications with the same shape.
    """
    if record.get("type") != "attachment":
        return record
    item = record.get("attachment")
    if (not isinstance(item, dict) or item.get("type") != "queued_command"
            or item.get("commandMode") != "prompt" or item.get("humanTurn") is not True
            or not isinstance(item.get("origin"), dict) or item["origin"].get("kind") != "human"):
        return record
    return {**record, "type": "user", "message": {"role": "user", "content": item.get("prompt")},
            "timestamp": item.get("timestamp") or record.get("timestamp")}


_REQUEST = re.compile(r"^##[ \t]+My request(?: for Codex)?:[ \t]*(?:\r?\n|$)", re.M)
_ATTACHED = re.compile(r"^##[ \t]+(.+?):[ \t]+(?:/|~)", re.M)
_MANIFEST = re.compile(r"\n?#+ Files mentioned by the user:\n.*\Z", re.S)
_QUOTE_BLOCK = re.compile(r"^@\[Quote\] is a \[Text Block\]:\r?\n(.*?)"
                          r"(?=^@\[[^\n]*?\] is |^The user has uploaded |\Z)", re.M | re.S)
_CONTINUATION = re.compile(
    r"^\[Continuing Antigravity Desktop conversation "
    r"([\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}) from [^\n]+\]\n")


def _quote(text):
    return "> " + text.replace("\n", "\n> ")


def _selections(text):
    """Recognize a complete Codex envelope. Leave pasted or broken ones intact."""
    if not text.startswith("# Response annotations:"):
        return None
    payload = text.partition("\n<response-annotations>")[2].lstrip()
    try:
        items, end = json.JSONDecoder().raw_decode(payload)
    except ValueError:
        return None
    rest = payload[end:].lstrip()
    if not rest.startswith("</response-annotations>") or not isinstance(items, list) or not items:
        return None
    for item in items:
        if (not isinstance(item, dict) or not isinstance(item.get("text"), str)
                or not isinstance(item.get("annotation", ""), str)):
            return None
    return items, rest[len("</response-annotations>"):].lstrip()


def codex_request(text):
    """Return (searchable words, optional dialogue with quotes, has file manifest)."""
    selections = _selections(text)
    if text.startswith("# Response annotations:") and not selections:
        return text, None, False
    items, rest = selections or ([], text)
    files = "# Files mentioned by the user:" in rest.partition("## My request:")[0]
    if not items and not files:
        return text, None, False
    req = _REQUEST.search(rest)
    if not req:
        return (text if items else _MANIFEST.sub("", text).strip()), None, False
    header, body = rest[:req.start()], rest[req.end():].strip()
    names = _ATTACHED.findall(header) if files else []
    attachment = f"[Attached: {', '.join(names)}]" if names else ""
    spoken, dialogue = [], []
    for item in items:
        dialogue.append(_quote(item["text"]))
        if item.get("annotation"):
            spoken.append(item["annotation"])
            dialogue.append(item["annotation"])
    tail = [part for part in (attachment, body) if part]
    return ("\n\n".join(spoken + tail),
            "\n\n".join(dialogue + tail) if items else None,
            files)


def antigravity_reply(content, request):
    """Expand only ordered placeholders whose metadata accounts for all of them."""
    if "@[Quote]" not in request:
        return None
    _, end, tail = content.partition("</USER_REQUEST>")
    if not end:
        return None
    meta = re.search(r"<ADDITIONAL_METADATA>(.*?)</ADDITIONAL_METADATA>", tail, re.S)
    if not meta:
        return None
    quotes = [s.rstrip("\r\n") for s in _QUOTE_BLOCK.findall(meta[1])]
    if len(quotes) != request.count("@[Quote]") or not all(quotes):
        return None
    parts = request.split("@[Quote]")
    dialogue = [parts[0].rstrip()]
    for quote, words in zip(quotes, parts[1:]):
        dialogue.extend((_quote(quote), words.strip()))
    return "\n\n".join(part for part in dialogue if part)


def antigravity_request(content, request):
    """A desktop handoff copies earlier dialogue into the next user input."""
    parent = _CONTINUATION.match(request)
    if parent:
        _, boundary, words = request.partition("\n---\n\nDerek's new message:\n\n")
        if boundary and words.strip():
            request = words.strip()
            reply = antigravity_reply(content, request) or request
            return request, f"[Continued from antigravity:{parent[1]}]\n\n{reply}"
    return request, antigravity_reply(content, request)
