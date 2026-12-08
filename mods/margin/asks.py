"""How a margin comment is worded for an agent, and read back.

The driver hands a backend each comment as data (an ask, see backend.py).
These functions turn it into plain text any chat agent understands, and
turn that text back into a comment for the pane's history. A backend may
word asks its own way; Claude and Codex both use these.
"""
import re
import shlex


def short(s, n=90):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n - 1] + "…"


def question_title(questions):
    """A title for a question request: `Question(Pick a colour)`, from each
    question's short header, else the first question itself."""
    qs = [q for q in questions or [] if isinstance(q, dict)]
    heads = [q.get("header") for q in qs if q.get("header")]
    what = ", ".join(heads) if heads else (qs[0].get("question", "") if qs else "")
    word = "Questions" if len(qs) > 1 else "Question"
    return f"{word}({short(what, 60)})" if what.strip() else word


def system_prompt(doc, script):
    """What the agent is told about the document and its margin."""
    run, d = f"python3 {shlex.quote(script)}", shlex.quote(doc)     # paths with spaces stay one argument
    return "\n".join([
        f"You are paired with a Markdown document the person has open in Herdr's margin view: {doc}",
        "They read it rendered and comment on passages they select. A comment reaches you as:",
        '[margin <doc> <id> · line <n>] on "<selected passage>": <their comment>',
        "or, for a comment on an image or a point in it: [margin <doc> <id> · line <n>] on image <path> (<w>×<h>) at <x>% from the left, "
        "<y>% from the top: <their comment>. Look at the image itself.",
        "A comment or reply may end with lines like [attached image: <path> (<w>×<h>)]: pictures the person pasted with it. "
        "Look at each one.",
        "A reply in a thread reaches you as: [margin <doc> <id> · line <n>] reply: <their reply>. A comment may run over several lines. "
        "In a comment or reply, lines starting with \"> \" quote the part of the thread they answer.",
        "Re-read the document first (they may have edited it), then do what the comment asks: answer it, or change the document. "
        "Change it with your Edit tool, never sed or another shell command: Margin follows Edit to show each thread what changed.",
        "Several comments may come in one message, after a line [margin batch · <n> comments]: the person wrote them together. "
        "Read them all before you change anything, so your edits agree. Answer each one in its own thread with "
        f"{run} reply {d} <id> \"your answer\" (one to three sentences), then end with a one-line summary.",
        "Messages without that header come from the person typing to you directly.",
        "Your final message in the turn is shown to them in the margin next to the passage, so end with a short answer addressed to them: "
        "one to three sentences on what you changed or what you think. Light Markdown is fine. "
        "They read the document rendered, so name passages by their words, not by line numbers or thread ids.",
        f'To start a thread of your own on a passage: {run} comment {d} "exact passage" "your note".',
        f"{run} list {d} shows the open threads; reply {d} <id> \"text\" and resolve {d} <id> [\"last word\"] answer or close one. "
        "Leave the thread you are answering open: your final message answers it and the person resolves it.",
    ])


def render(ask):
    """A margin ask (backend.py documents its fields) as the message the agent
    reads. The bracketed header line tells it which document and
    thread; the person's text follows whole, newlines and all. Quotes in
    the passage are escaped, so unrender() reads it back exactly."""
    at = f"[margin {ask.get('doc', '')} {ask.get('id', '')} · line {ask.get('line', 1)}]"
    text = str(ask.get("text", "")).strip()
    text += attached(ask.get("images"))
    if ask.get("kind") == "reply":
        return f"{at} reply: {text}"
    img = ask.get("image")
    if img:
        size = f" ({img['w']}×{img['h']})" if img.get("w") else ""
        pt = img.get("point")
        where = f" at {round(pt['x'] * 100)}% from the left, {round(pt['y'] * 100)}% from the top" if pt else ""
        return f"{at} on image {img.get('path', '')}{size}{where}: {text}"
    quote = short(ask.get("quote", ""), 400).replace("\\", "\\\\").replace('"', '\\"')
    return f'{at} on "{quote}": {text}'


BATCH = re.compile(r"\[margin batch · (\d+) comments?\]\n")


def wording(msg):
    """The text a backend sends for MSG (backend.py's send): what the person
    typed, one ask, or a batch of asks as one message."""
    if msg.get("asks"):
        return render_batch(msg["asks"])
    return render(msg["ask"]) if msg.get("ask") else msg.get("text", "")


def render_batch(asks):
    """Several asks the person sent together, as one message: a header
    line, then each ask as render() words it, a blank line apart."""
    n = len(asks)
    return f"[margin batch · {n} comment{'s' if n != 1 else ''}]\n" + "\n\n".join(render(a) for a in asks)


def attached(images):
    """The pictures the person attached, one line each, after their words."""
    out = ""
    for im in images or []:
        size = f" ({im['w']}×{im['h']})" if im.get("w") else ""
        out += f"\n[attached image: {im.get('path', '')}{size}]"
    return out


ATTACHED = re.compile(r"\n\[attached image: (.+?)(?: \(\d+×\d+\))?\]$")


def detach(text):
    """Text and the attached image paths render() put after it."""
    images = []
    while (m := ATTACHED.search(text)):
        images.insert(0, m.group(1))
        text = text[:m.start()]
    return text, images


# The document's name and an image's path may hold spaces.
HEADER = re.compile(r'\[margin .+? (\S+) · line \d+\] (?:on "((?:[^"\\]|\\.)*)"|(reply)|on image (.+?)'
                    r'(?: \(\d+×\d+\))?(?: at \d+% from the left, \d+% from the top)?): (.*)$', re.S)


def unrender_all(text):
    """unrender(), for a message that may be a batch: one event per comment."""
    m = BATCH.match(text)
    if not m:
        return [unrender(text)]
    parts = re.split(r"\n\n(?=\[margin )", text[m.end():])
    return [unrender(p) for p in parts]


def unrender(text):
    """A message the person sent, read back from the record; a margin
    comment (render's wording) is shown as one."""
    m = HEADER.match(text)
    if m:
        cid, quote, reply, img, body = m.groups()
        quote = quote and re.sub(r"\\(.)", r"\1", quote)
        body, images = detach(body)
        out = {"kind": "user", "text": body, "head": "reply" if reply else "comment", "comment": cid, "quote": quote or img}
        if images:
            out["images"] = images
        return out
    return {"kind": "user", "text": text}
