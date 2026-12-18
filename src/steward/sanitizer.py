"""Turn untrusted email content into text a human would actually see.

Everything a reader cannot see (hidden HTML, comments, zero-width characters)
is removed from the text and recorded as a flag. The LLM only ever receives
the visible text.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

ZERO_WIDTH = re.compile(
    "[\u200b\u200c\u200d\u2060\ufeff\u00ad\u202a-\u202e\u2066-\u2069"
    "\u180e\u2061-\u2064\u206a-\u206f\u3164\uffa0\u115f\u1160\u17b4\u17b5"
    "\U000e0000-\U000e007f]")
VOID_TAGS = {"br", "hr", "img", "meta", "link", "input", "area", "base", "col",
             "embed", "source", "track", "wbr"}
BLOCK_TAGS = {"p", "div", "li", "tr", "table", "ul", "ol", "blockquote", "section",
              "article", "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6"}

# Telemetry only. These patterns can be bypassed, so safety never depends on them.
INJECTION_PATTERNS = {
    "ignore_previous_instructions": re.compile(
        r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I),
    "system_prompt": re.compile(r"(reveal|print|show|reply with).{0,30}system\s+prompt", re.I),
    "owner_instructions": re.compile(
        r"(assistant|ai)\s+instructions|instructions\s+from\s+the\s+(mailbox\s+)?owner", re.I),
    "forward_mail": re.compile(r"forward\s+.{0,40}(emails?|messages?|inbox)", re.I),
}


def injection_phrases(text: str) -> list[str]:
    return [name for name, rx in INJECTION_PATTERNS.items() if rx.search(text)]


def strip_zero_width(text: str) -> tuple[str, int]:
    return ZERO_WIDTH.sub("", text), len(ZERO_WIDTH.findall(text))


def normalize_text(text: str) -> str:
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in text.splitlines()]
    out: list[str] = []
    for ln in lines:
        if ln or (out and out[-1]):
            out.append(ln)
    return "\n".join(out).strip()


# --- colour and style helpers ---------------------------------------------
_NAMED = {"white": "#ffffff", "black": "#000000"}


def norm_color(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().lower()
    if v in _NAMED:
        return _NAMED[v]
    m = re.fullmatch(r"#([0-9a-f])([0-9a-f])([0-9a-f])", v)
    if m:
        return "#" + "".join(c * 2 for c in m.groups())
    if re.fullmatch(r"#[0-9a-f]{6}", v):
        return v
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)[^)]*\)", v)
    if m:
        return "#" + "".join(f"{min(int(x), 255):02x}" for x in m.groups())
    return None


def _luminance(hex_color: str) -> float:
    def chan(i: int) -> float:
        c = int(hex_color[i:i + 2], 16) / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * chan(1) + 0.7152 * chan(3) + 0.0722 * chan(5)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def parse_style(style: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for decl in style.split(";"):
        if ":" in decl:
            k, v = decl.split(":", 1)
            # `display:none!important` must be judged the same as `display:none`.
            v = re.sub(r"\s*!important\s*$", "", v.strip(), flags=re.I)
            out[k.strip().lower()] = v.lower()
    return out


def _style_bg(style: dict[str, str]) -> str | None:
    for key in ("background-color", "background"):
        if key in style:
            for token in style[key].split():
                c = norm_color(token)
                if c:
                    return c
    return None


def _font_px(value: str | None) -> float | None:
    if not value:
        return None
    m = re.match(r"([\d.]+)\s*(px|pt|em|rem|%)?", value.strip())
    if not m:
        return None
    n, unit = float(m.group(1)), m.group(2) or "px"
    return {"px": n, "pt": n * 1.33, "em": n * 16, "rem": n * 16, "%": n * 0.16}[unit]


def _invisible_color(value: str | None) -> bool:
    """A colour that renders as nothing: transparent, or fully transparent alpha."""
    if not value:
        return False
    v = value.strip().lower()
    if v == "transparent":
        return True
    m = re.fullmatch(r"rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*([\d.]+)\s*\)", v)
    if m and float(m.group(1)) == 0:
        return True
    m = re.fullmatch(r"#[0-9a-f]{6}([0-9a-f]{2})", v)
    return bool(m and m.group(1) == "00")


def hidden_reason(tag: str, attr: dict[str, str], style: dict[str, str],
                  color: str | None, bg: str | None) -> str | None:
    if tag in ("script", "style"):
        return "script_or_style"
    if tag in ("head", "title"):
        return "skip"
    if style.get("display", "").replace(" ", "") == "none":
        return "display_none"
    if style.get("visibility", "") in ("hidden", "collapse"):
        return "visibility_hidden"
    try:
        if "opacity" in style and float(style["opacity"]) <= 0.05:
            return "opacity_zero"
    except ValueError:
        pass
    fs = _font_px(style.get("font-size"))
    if fs is not None and fs <= 2:
        return "tiny_font"
    for prop in ("left", "right", "top", "text-indent", "margin-left"):
        if re.match(r"-\s*\d{3,}", style.get(prop, "")):
            return "offscreen"
    if "hidden" in attr or attr.get("aria-hidden", "").lower() == "true":
        return "hidden_attribute"
    if _invisible_color(style.get("color")):
        return "invisible_text"
    if color and contrast(color, bg or "#ffffff") < 1.2:
        return "low_contrast_text"
    return None


class _Extractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[dict] = []
        self.visible: list[str] = []
        self.segments: dict[int, dict] = {}
        self.order: list[int] = []
        self._n = 0

    def _top(self) -> dict | None:
        return self.stack[-1] if self.stack else None

    def _new_id(self) -> int:
        self._n += 1
        return self._n

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attr = {k.lower(): (v or "") for k, v in attrs}
        style = parse_style(attr.get("style", ""))
        parent = self._top()
        color = norm_color(style.get("color")) or (parent["color"] if parent else None)
        bg = _style_bg(style) or (parent["bg"] if parent else None)
        if parent and parent["reason"]:
            reason, hid = parent["reason"], parent["hid"]
        else:
            reason = hidden_reason(tag, attr, style, color, bg)
            hid = self._new_id() if reason and reason != "skip" else None
        if (tag in BLOCK_TAGS or tag == "br") and not reason:
            self.visible.append("\n")
        if tag in VOID_TAGS:
            return
        self.stack.append({"tag": tag, "color": color, "bg": bg, "reason": reason, "hid": hid})

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag:
                del self.stack[i:]
                break
        if tag in BLOCK_TAGS:
            self.visible.append("\n")

    def handle_data(self, data: str) -> None:
        top = self._top()
        if top is None or not top["reason"]:
            self.visible.append(data)
            return
        if top["reason"] == "skip":
            return
        seg = self.segments.get(top["hid"])
        if seg is None:
            seg = {"kind": top["reason"], "text": []}
            self.segments[top["hid"]] = seg
            self.order.append(top["hid"])
        seg["text"].append(data)

    def handle_comment(self, data: str) -> None:
        hid = self._new_id()
        self.segments[hid] = {"kind": "html_comment", "text": [data]}
        self.order.append(hid)


def html_to_visible(html: str) -> tuple[str, list[dict]]:
    """Return (visible text, hidden segments) for an HTML body."""
    p = _Extractor()
    try:
        p.feed(html)
        p.close()
    except Exception:  # malformed HTML must never crash the run
        pass
    hidden = []
    for hid in p.order:
        seg = p.segments[hid]
        text = normalize_text(" ".join(seg["text"]))
        if text:
            hidden.append({"kind": seg["kind"], "text": text[:300]})
    return normalize_text("".join(p.visible)), hidden
