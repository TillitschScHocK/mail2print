"""HTML handling for the mail view: sanitising, splitting inline forwards and
scoping the mail's own CSS, so the printout looks like the mail in a mail
client (tables, columns, bold text, colours, embedded images).

The mail HTML is never executed: WeasyPrint has no JavaScript, scripts and
frames are removed here anyway, and network/file access is decided by the
URL fetcher in mailview_pdf.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from html import escape
from html.parser import HTMLParser

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track",
        "wbr"}
# removed together with everything inside
DROP_CONTENT = {"script", "iframe", "frame", "frameset", "object", "applet", "noscript", "template", "title",
                "button", "select", "textarea", "audio", "video", "canvas", "math", "svg"}
# tag removed, content kept
DROP_TAG = {"html", "head", "body", "link", "meta", "base", "form", "input", "embed", "param", "source", "track"}
BLOCK = {"p", "div", "section", "article", "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol",
         "li", "table", "tbody", "thead", "tr", "pre", "hr", "address", "center", "blockquote", "dl", "dt", "dd",
         "br"}
_URL_ATTRS = {"href", "src", "background", "poster", "srcset", "action", "formaction", "xlink:href", "lowsrc"}


def _clean_style(value: str) -> str:
    # position:fixed would repeat on every page and may cover the header block
    value = re.sub(r"position\s*:\s*(fixed|sticky)", "position:static", value, flags=re.IGNORECASE)
    return re.sub(r"(?i)expression\s*\(|behavior\s*:|-moz-binding", "", value)


def _hidden(attrs: dict) -> bool:
    style = (attrs.get("style") or "").replace(" ", "").lower()
    return "display:none" in style or "hidden" in attrs or "mso-hide:all" in style


@dataclass
class Token:
    kind: str          # start | end | data
    tag: str = ""
    raw: str = ""      # sanitised HTML to emit
    text: str = ""     # visible text (data tokens)
    hidden: bool = False


@dataclass
class ParsedHTML:
    tokens: list[Token] = field(default_factory=list)
    styles: list[str] = field(default_factory=list)


class _Tokenizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = ParsedHTML()
        self.drop: list[str] = []
        self.in_style = False
        self.css: list[str] = []

    def _start(self, tag, attrs, selfclosing=False):
        if self.drop:
            if tag == self.drop[-1] and tag not in VOID:
                self.drop.append(tag)
            return
        if tag in DROP_CONTENT:
            if tag not in VOID and not selfclosing:
                self.drop.append(tag)
            return
        if tag == "style":
            self.in_style, self.css = True, []
            return
        if tag in DROP_TAG:
            return
        clean, plain = [], {}
        for name, value in attrs:
            value = value or ""
            if name.startswith("on") or name in ("formaction", "action"):
                continue
            if name in _URL_ATTRS and re.match(r"\s*(javascript|vbscript|file):", value, re.IGNORECASE):
                continue
            if name == "style":
                value = _clean_style(value)
            plain[name] = value
            clean.append(f' {name}="{escape(value, quote=True)}"' if value or name != "hidden" else f" {name}")
        raw = f"<{tag}{''.join(clean)}>"
        self.out.tokens.append(Token("start", tag, raw, hidden=_hidden(plain)))
        if selfclosing and tag not in VOID:
            self.out.tokens.append(Token("end", tag, f"</{tag}>"))

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, selfclosing=True)

    def handle_endtag(self, tag):
        if self.drop:
            if tag == self.drop[-1]:
                self.drop.pop()
            return
        if tag == "style":
            if self.in_style:
                self.out.styles.append("".join(self.css))
            self.in_style = False
            return
        if tag in DROP_TAG or tag in VOID or tag in DROP_CONTENT:
            return
        self.out.tokens.append(Token("end", tag, f"</{tag}>"))

    def handle_data(self, data):
        if self.drop:
            return
        if self.in_style:
            self.css.append(data)
            return
        self.out.tokens.append(Token("data", raw=escape(data, quote=False), text=data))


def parse_html(html: str) -> ParsedHTML:
    p = _Tokenizer()
    try:
        p.feed(html or "")
        p.close()
    except Exception:  # noqa: BLE001 - HTMLParser is lenient; keep what we have
        pass
    if p.in_style and p.css:
        p.out.styles.append("".join(p.css))
    return p.out


def render(tokens: list[Token]) -> str:
    return "".join(t.raw for t in tokens)


def open_stack(tokens: list[Token], upto: int) -> list[Token]:
    """Start tags still open before tokens[upto]."""
    stack: list[Token] = []
    for t in tokens[:upto]:
        if t.kind == "start" and t.tag not in VOID:
            stack.append(t)
        elif t.kind == "end":
            for i in range(len(stack) - 1, -1, -1):
                if stack[i].tag == t.tag:
                    del stack[i:]
                    break
    return stack


@dataclass
class Line:
    text: str
    first: int
    last: int


def lines_of(tokens: list[Token]) -> list[Line]:
    """Visible text lines (one per block / <br>) with the token range they come from."""
    lines: list[Line] = []
    cur, first, last = "", None, None
    hidden: list[bool] = []
    stack: list[str] = []

    def flush():
        nonlocal cur, first, last
        if cur.strip() and first is not None:
            lines.append(Line(re.sub(r"\s+", " ", cur).strip(), first, last))
        cur, first, last = "", None, None

    for i, t in enumerate(tokens):
        if t.kind == "start":
            if t.tag not in VOID:
                stack.append(t.tag)
                hidden.append(t.hidden)
            if t.tag in BLOCK:
                flush()
            elif t.tag in ("td", "th"):
                cur += "  "
        elif t.kind == "end":
            if t.tag in stack:
                idx = len(stack) - 1 - stack[::-1].index(t.tag)
                del stack[idx:]
                del hidden[idx:]
            if t.tag in BLOCK:
                flush()
        elif not any(hidden):
            text = t.text.replace("\xa0", " ")
            if text.strip():
                if first is None:
                    first = i
                last = i
            cur += text
    flush()
    return lines


# ── CSS scoping ──────────────────────────────────────────────────────────────
def _scope_selector(sel: str, scope: str) -> str:
    sel = sel.strip()
    if not sel:
        return ""
    m = re.match(r"^(?:(?:html|:root)\b\s*)?(?:body\b)?", sel, re.IGNORECASE)
    if m and m.group(0).strip():
        rest = sel[m.end():].strip()
        return f"{scope} {rest}".strip() if rest else scope
    return f"{scope} {sel}"


def _strip_background(decls: str) -> str:
    return ";".join(d for d in decls.split(";") if not re.match(r"\s*background", d, re.IGNORECASE))


def scope_css(css: str, scope: str = ".mailbody") -> str:
    """Prefix every selector with `scope` so the mail's styles cannot touch the
    header block. @import, @font-face and @page are dropped."""
    import tinycss2

    def walk(rules) -> list[str]:
        out = []
        for rule in rules:
            if rule.type == "qualified-rule":
                prelude = tinycss2.serialize(rule.prelude)
                scoped = [s for s in (_scope_selector(x, scope) for x in prelude.split(",")) if s]
                decls = _clean_style(tinycss2.serialize(rule.content))
                root = [s for s in scoped if s == scope]
                inner = [s for s in scoped if s != scope]
                if root:
                    # page backgrounds of html/body: not printed (like browsers do), saves toner
                    out.append(f"{', '.join(root)} {{{_strip_background(decls)}}}")
                if inner:
                    out.append(f"{', '.join(inner)} {{{decls}}}")
            elif rule.type == "at-rule" and rule.lower_at_keyword in ("media", "supports") and rule.content:
                inner = walk(tinycss2.parse_stylesheet(tinycss2.serialize(rule.content), skip_whitespace=True,
                                                       skip_comments=True))
                out.append(f"@{rule.at_keyword} {tinycss2.serialize(rule.prelude).strip()} {{{' '.join(inner)}}}")
        return out

    try:
        rules = tinycss2.parse_stylesheet(css or "", skip_whitespace=True, skip_comments=True)
        return "\n".join(walk(rules))
    except Exception:  # noqa: BLE001 - broken CSS: drop it, the mail still prints
        return ""


def referenced_cids(html: str) -> set[str]:
    return {c.strip().lower() for c in re.findall(r"cid:([^\"'\s>)]+)", html or "", flags=re.IGNORECASE)}
