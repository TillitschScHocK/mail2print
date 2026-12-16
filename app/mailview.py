"""Print the mail itself ("mail view") instead of only its attachments.

Triggered when the subject contains MAILVIEW_KEYWORD and the sender is listed
explicitly in ALLOWED_SENDERS. The usual case is a mail the user *forwards*
to the print address, so the printout shows the original mail (its sender,
recipients, date, subject and text), not the forwarding mail. Supported:

* forwarded as attachment (message/rfc822)
* forwarded inline by Gmail, Outlook, Thunderbird, Apple Mail, ... (German,
  English, Spanish, French markers)
* no forward at all: the mail itself is printed

Text the user wrote above the forwarded part is kept as a short note.
Nothing in here may raise on malformed input.
"""
from __future__ import annotations

import email.utils
import re
from dataclasses import dataclass, field
from datetime import datetime
from email.message import Message
from html import unescape
from html.parser import HTMLParser

from app import mailview_html as mh
from app.mime_parse import decode_mime_words


# ── keyword ──────────────────────────────────────────────────────────────────
def _keyword_re(keyword: str) -> re.Pattern | None:
    keyword = (keyword or "").strip()
    if not keyword:
        return None
    # whole word, case-insensitive; works for "#mail", "[druck]", "MAILDRUCK"
    return re.compile(r"(?<![\w#])" + re.escape(keyword) + r"(?!\w)", re.IGNORECASE)


def has_keyword(subject: str, keyword: str) -> bool:
    rx = _keyword_re(keyword)
    return bool(rx and rx.search(subject or ""))


_FWD_PREFIX_RE = re.compile(r"^\s*((fwd?|wg|wtr|tr|rv|enc|fw|weitergeleitet|aw|re|sv|vs)\s*(\[\d+\])?\s*:\s*)+",
                            re.IGNORECASE)


def clean_subject(subject: str, keyword: str = "") -> str:
    """Subject without the trigger keyword and without Fwd:/WG:/... prefixes."""
    s = subject or ""
    rx = _keyword_re(keyword)
    if rx:
        s = rx.sub(" ", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" -:|")
    s = _FWD_PREFIX_RE.sub("", s).strip()
    return s


# ── HTML → text ──────────────────────────────────────────────────────────────
class _TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "section", "article", "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6",
             "ul", "ol", "table", "tr", "pre", "hr", "address", "center"}
    SKIP = {"style", "script", "head", "title", "noscript", "template", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.quote = 0
        self.pre = 0
        self.href: list[str | None] = []
        self.link_text: list[str] = []

    def _nl(self, n: int = 1):
        self.out.append("\n" * n)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP:
            self.skip += 1
            return
        # hidden preheaders and the like
        style = (a.get("style") or "").replace(" ", "").lower()
        if "display:none" in style and tag not in ("br", "img"):
            self.skip += 1
            self._hidden_tag = tag
            return
        if tag == "br":
            self._nl()
        elif tag == "li":
            self._nl()
            self.out.append("• ")
        elif tag in ("td", "th"):
            self.out.append("  ")
        elif tag == "blockquote":
            self._nl(2)
            self.quote += 1
            self.out.append("\x00QS\x00")
        elif tag == "pre":
            self._nl()
            self.pre += 1
        elif tag in self.BLOCK:
            self._nl(2 if tag in ("p", "h1", "h2", "h3", "table", "ul", "ol") else 1)
        if tag == "a":
            self.href.append(a.get("href"))
            self.link_text.append("")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip and getattr(self, "_hidden_tag", None) == tag:
            self.skip = max(0, self.skip - 1)
            return
        if tag == "blockquote":
            self.quote = max(0, self.quote - 1)
            self.out.append("\x00QE\x00")
            self._nl(2)
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)
            self._nl()
        elif tag in self.BLOCK:  # </li> needs nothing: the next <li> starts a new line
            self._nl(2 if tag in ("p", "h1", "h2", "h3", "table", "ul", "ol") else 1)
        elif tag == "a" and self.href:
            href, text = self.href.pop(), self.link_text.pop().strip()
            # keep a bare URL only when the visible text is not already the URL
            if href and href.startswith(("http://", "https://")) and text and href not in text \
                    and text.lower().startswith(("http", "www.")):
                self.out.append(f" ({href})")

    def handle_data(self, data):
        if self.skip:
            return
        if not self.pre:
            data = re.sub(r"\s+", " ", data)
        if self.link_text:
            self.link_text[-1] += data
        self.out.append(data)

    def text(self) -> str:
        raw = "".join(self.out)
        # resolve blockquote markers into "> " prefixed lines
        lines, depth = [], 0
        for chunk in re.split(r"(\x00Q[SE]\x00)", raw):
            if chunk == "\x00QS\x00":
                depth += 1
                continue
            if chunk == "\x00QE\x00":
                depth = max(0, depth - 1)
                continue
            if depth:
                chunk = "\n".join(("> " * depth + ln) if ln.strip() else ln for ln in chunk.split("\n"))
            lines.append(chunk)
        return "".join(lines)


def html_to_text(html: str) -> str:
    p = _TextExtractor()
    try:
        p.feed(html or "")
        p.close()
    except Exception:  # noqa: BLE001 - HTMLParser is lenient, but never fail
        return normalize_text(re.sub(r"<[^>]+>", " ", unescape(html or "")))
    return normalize_text(p.text())


def normalize_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ").replace("​", "")
    lines = []
    for ln in text.split("\n"):
        ln = ln.rstrip()
        # placeholders of embedded images ("[image: logo.png]", "[cid:...]")
        if re.fullmatch(r"\s*(>\s*)*\[(image|bild|cid|grafik)[^\]]*\]\s*", ln, re.IGNORECASE):
            continue
        # Outlook plain text: "Website<https://very/long/tracking/url>" -> "Website"
        ln = re.sub(r"(?<=\S)<(https?|mailto):[^>\s]+>", "", ln)
        lines.append(re.sub(r"[ \t]{2,}", " ", ln) if not ln.startswith("    ") else ln)
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip("\n ")


# ── body extraction ──────────────────────────────────────────────────────────
def _decode_part(part: Message) -> str:
    try:
        payload = part.get_payload(decode=True) or b""
    except Exception:  # noqa: BLE001
        return ""
    for cs in (part.get_content_charset(), "utf-8", "latin-1"):
        if not cs:
            continue
        try:
            return payload.decode(cs, errors="replace")
        except LookupError:
            continue
    return payload.decode("utf-8", errors="replace")


def _walk_own(msg: Message):
    """Like msg.walk(), but does not descend into attached messages."""
    yield msg
    if msg.get_content_type() == "message/rfc822":
        return
    if msg.is_multipart():
        for sub in msg.get_payload() or []:
            if isinstance(sub, Message):
                yield from _walk_own(sub)


def body_parts(msg: Message) -> tuple[str, str]:
    """(plain text, HTML) of a message's own body, not of attached messages."""
    plain, html = [], []
    for part in _walk_own(msg):
        if part.is_multipart():
            continue
        if (part.get("Content-Disposition") or "").lower().startswith("attachment"):
            continue
        if part.get_content_type() == "text/plain":
            plain.append(_decode_part(part))
        elif part.get_content_type() == "text/html":
            html.append(_decode_part(part))
    return normalize_text("\n\n".join(plain)), "\n".join(html)


def body_text(msg: Message) -> str:
    """Readable text of a message: text/plain preferred, HTML converted otherwise."""
    plain, html = [], []
    for part in _walk_own(msg):
        if part.is_multipart():
            continue
        disp = (part.get("Content-Disposition") or "").lower()
        if disp.startswith("attachment"):
            continue
        ctype = part.get_content_type()
        if ctype == "text/plain":
            plain.append(_decode_part(part))
        elif ctype == "text/html":
            html.append(_decode_part(part))
    text_plain = normalize_text("\n\n".join(plain))
    text_html = html_to_text("\n".join(html)) if html else ""
    # Some clients send a useless text part ("Please view in HTML") next to the HTML
    if text_plain and (not text_html or len(text_plain) >= 0.4 * len(text_html)):
        return text_plain
    return text_html or text_plain


def attached_message(msg: Message) -> Message | None:
    for part in msg.walk():
        if part is msg:
            continue
        if part.get_content_type() == "message/rfc822":
            payload = part.get_payload()
            if isinstance(payload, list) and payload and isinstance(payload[0], Message):
                return payload[0]
    return None


# ── inline forward parsing ───────────────────────────────────────────────────
_MARKER_RE = re.compile(
    r"^[ \t>]*(?:"
    r"-{2,}\s*(?:forwarded message|weitergeleitete nachricht|original message|urspr(?:ü|ue)ngliche nachricht|"
    r"mensaje reenviado|mensaje original|message transf(?:é|e)r(?:é|e)|message d'origine)\s*-{2,}"
    r"|(?:begin forwarded message|anfang der weitergeleiteten (?:nachricht|e-mail)|"
    r"inicio del mensaje reenviado|d(?:é|e)but du message r(?:é|e)exp(?:é|e)di(?:é|e))\s*:"
    r"|_{10,}"
    r")[ \t]*$", re.IGNORECASE | re.MULTILINE)

_HEADER_KEYS = {
    "from": "from", "von": "from", "de": "from", "absender": "from",
    "to": "to", "an": "to", "para": "to", "à": "to", "empfänger": "to",
    "cc": "cc", "kopie": "cc", "copie à": "cc",
    "date": "date", "datum": "date", "sent": "date", "gesendet": "date", "enviado": "date",
    "fecha": "date", "envoyé": "date", "envoyé le": "date",
    "subject": "subject", "betreff": "subject", "asunto": "subject", "objet": "subject",
    "reply-to": "reply_to", "antwort an": "reply_to",
}
_HEADER_LINE_RE = re.compile(r"^[ \t>]*\*?([A-Za-zÀ-ÿ][\w\- àéü]{0,14}?)\*?\s*:\s?(.*)$")


def _parse_header_block(lines: list[str]) -> tuple[dict, int]:
    """Parse "Key: value" lines (Gmail/Outlook/Thunderbird) from the start of
    `lines`. Returns (headers, number of consumed lines)."""
    headers: dict[str, str] = {}
    i, last = 0, None
    # allow blank lines before the block
    while i < len(lines) and not lines[i].strip(" >\t"):
        i += 1
    while i < len(lines):
        ln = lines[i]
        if not ln.strip(" >\t"):
            break
        m = _HEADER_LINE_RE.match(ln)
        key = _HEADER_KEYS.get(m.group(1).strip().lower()) if m else None
        if key:
            headers[key] = m.group(2).strip()
            last = key
        elif last and ln[:1] in (" ", "\t") and headers:
            headers[last] += " " + ln.strip()  # continuation line
        elif last and last in ("to", "cc") and headers[last].endswith(","):
            headers[last] += " " + ln.strip(" >\t")
        else:
            break
        i += 1
    # Thunderbird HTML forward puts value on the next line of a table: tolerate empty values
    return headers, i


def _find_outlook_block(lines: list[str]) -> int | None:
    """Outlook forwards have no marker line, just a header block."""
    for i, ln in enumerate(lines):
        m = _HEADER_LINE_RE.match(ln)
        if not m or _HEADER_KEYS.get(m.group(1).strip().lower()) != "from":
            continue
        window = " ".join(lines[i:i + 7]).lower()
        if re.search(r"(sent|gesendet|date|datum|enviado|fecha|envoyé)\s*:", window) and \
                re.search(r"(subject|betreff|asunto|objet)\s*:", window):
            return i
    return None


def split_inline_forward(text: str) -> tuple[str, dict, str] | None:
    """Returns (note above the forward, original headers, original body) or None."""
    lines = text.split("\n")
    candidates = []
    m = _MARKER_RE.search(text)
    if m:
        start = text[:m.start()].count("\n") + 1  # line after the marker
        candidates.append((start, start - 1))
    ob = _find_outlook_block(lines)
    if ob is not None:
        candidates.append((ob, ob))
    for start, note_end in sorted(candidates):  # noqa: B007 - note_end is used after the loop
        headers, used = _parse_header_block(lines[start:])
        if "from" in headers or "subject" in headers:
            break
    else:
        return None
    body_lines = lines[start + used:]
    # strip one level of "> " quoting if the whole forwarded part is quoted
    if body_lines and all(ln.startswith(">") or not ln.strip() for ln in body_lines):
        body_lines = [re.sub(r"^> ?", "", ln) for ln in body_lines]
    note = "\n".join(lines[:note_end])
    return strip_signature(note), headers, normalize_text("\n".join(body_lines))


def strip_signature(text: str) -> str:
    """Note of the forwarder without its signature ("-- " delimiter)."""
    text = re.split(r"(?m)^-- ?$", text or "", maxsplit=1)[0]
    return normalize_text(text)


def split_html_forward(html: str) -> tuple[str, dict, str, list[str]] | None:
    """Inline forward in HTML: (note text, original headers, original body HTML,
    the mail's <style> blocks) or None. The body keeps its tables and layout."""
    parsed = mh.parse_html(html)
    lines = mh.lines_of(parsed.tokens)
    texts = [ln.text for ln in lines]
    candidates = []
    for i, t in enumerate(texts):
        if _MARKER_RE.fullmatch(t):
            candidates.append((i + 1, i))
            break
    ob = _find_outlook_block(texts)
    if ob is not None:
        candidates.append((ob, ob))
    for start, note_end in sorted(candidates):  # noqa: B007 - used after the loop
        headers, used = _parse_header_block(texts[start:])
        if ("from" in headers or "subject" in headers) and used:
            break
    else:
        return None
    toks = parsed.tokens
    note_cut = lines[note_end].first if note_end < len(lines) else len(toks)
    note = strip_signature(html_to_text(mh.render(toks[:note_cut])))
    cut = lines[start + used - 1].last + 1
    # skip what closes the header block and the empty lines after it
    while cut < len(toks) and (toks[cut].kind == "end" or (toks[cut].kind == "start" and toks[cut].tag == "br")
                               or (toks[cut].kind == "data" and not toks[cut].text.strip())):
        cut += 1
    # reopen the elements the original sits in (not quote boxes: no grey indent for the whole mail)
    prefix = mh.render([t for t in mh.open_stack(toks, cut) if t.tag not in ("blockquote",)])
    return note, headers, prefix + mh.render(toks[cut:]), parsed.styles


def collect_images(msg: Message) -> dict[str, tuple[bytes, str]]:
    """Images with a Content-ID (shown inline by cid: references in the HTML)."""
    images = {}
    for part in msg.walk():
        cid = (part.get("Content-ID") or "").strip().strip("<>").lower()
        if cid and part.get_content_maintype() == "image":
            try:
                images[cid] = (part.get_payload(decode=True) or b"", part.get_content_type())
            except Exception:  # noqa: BLE001
                continue
    return images


def _usable_html(html: str, plain: str) -> bool:
    """Use the HTML unless it is (almost) empty while the text part is not."""
    if not html.strip():
        return False
    text = html_to_text(html)
    return bool(text.strip()) or not plain.strip() or bool(mh.referenced_cids(html))


# ── result ───────────────────────────────────────────────────────────────────
@dataclass
class MailView:
    subject: str
    sender: str
    to: str
    cc: str = ""
    date: str = ""              # display text
    body: str = ""
    note: str = ""              # what the forwarder wrote above the forward
    forwarded_by: str = ""      # forwarder (display name + address)
    forwarded: bool = False
    attachments: list[dict] = field(default_factory=list)   # {name, size}
    attachments_printed: bool = False
    body_html: str = ""         # sanitised HTML of the original (preferred over `body`)
    styles: list[str] = field(default_factory=list)          # the mail's own CSS (scoped when rendering)
    images: dict = field(default_factory=dict)               # cid -> (bytes, content type)

    @property
    def used_cids(self) -> set[str]:
        return mh.referenced_cids(self.body_html)


def _addr_list(value: str) -> str:
    """Normalise "Name <a@b>, c@d" lists for display."""
    value = decode_mime_words(value or "")
    if not value:
        return ""
    # Gmail inline forward: "Max Mustermann <max@x.de>" or "Max <mailto:max@x.de>"
    value = re.sub(r"mailto:", "", value, flags=re.IGNORECASE)
    # Outlook inline forward wraps addresses in [ ]: "Max Mustermann [mailto:max@x.de]"
    value = re.sub(r"\[([^\]\s]+@[^\]\s]+)\]", r"<\1>", value)
    out = []
    for name, addr in email.utils.getaddresses([value]):
        name = name.strip().strip('"').strip()
        if addr and "@" in addr:
            out.append(f"{name} <{addr}>" if name and name.lower() != addr.lower() else addr)
        elif name:
            out.append(name)
    return ", ".join(out) or value.strip()


MONTHS = {
    "de": ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
           "November", "Dezember"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"],
    "es": ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
           "noviembre", "diciembre"],
}
WEEKDAYS = {
    "de": ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"],
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "es": ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"],
}


def format_date(dt: datetime, lang: str) -> str:
    lang = lang if lang in MONTHS else "de"
    wd, mon = WEEKDAYS[lang][dt.weekday()], MONTHS[lang][dt.month - 1]
    if lang == "de":
        return f"{wd}, {dt.day}. {mon} {dt.year}, {dt:%H:%M} Uhr"
    if lang == "es":
        return f"{wd}, {dt.day} de {mon} de {dt.year}, {dt:%H:%M}"
    return f"{wd}, {mon} {dt.day}, {dt.year}, {dt:%H:%M}"


def display_date(value: str, lang: str) -> str:
    value = decode_mime_words(value or "").strip()
    if not value:
        return ""
    try:
        dt = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        dt = None
    if dt is None:
        return value  # inline forwards: keep what the client wrote ("Mo., 14. Dez. 2026 um 09:15 ...")
    if dt.tzinfo is not None:
        dt = dt.astimezone()  # local time of the container (TZ), like "printed at"
    return format_date(dt, lang)


def build_view(msg: Message, attachments, keyword: str, lang: str = "de",
               attachments_printed: bool = False) -> MailView:
    """`attachments` are mime_parse.Attachment objects of the incoming mail."""
    outer_from = _addr_list(msg.get("From", ""))
    inner = attached_message(msg)
    if inner is not None:
        plain, html = body_parts(inner)
        note = strip_signature(body_text(msg))
        view = MailView(subject=clean_subject(decode_mime_words(inner.get("Subject", "")), ""),
                        sender=_addr_list(inner.get("From", "")), to=_addr_list(inner.get("To", "")),
                        cc=_addr_list(inner.get("Cc", "")), date=display_date(inner.get("Date", ""), lang),
                        body=body_text(inner), note=note, forwarded_by=outer_from, forwarded=True,
                        images=collect_images(inner))
        if _usable_html(html, plain):
            parsed = mh.parse_html(html)
            view.body_html, view.styles = mh.render(parsed.tokens), parsed.styles
    else:
        plain, html = body_parts(msg)
        text = body_text(msg)
        images = collect_images(msg)
        hfwd = split_html_forward(html) if _usable_html(html, plain) else None
        fwd = None if hfwd else split_inline_forward(text)
        if hfwd:
            note, h, body_html, styles = hfwd
        elif fwd:
            note, h, body = fwd
        if hfwd or fwd:
            subject = clean_subject(decode_mime_words(h.get("subject", "")), "") or \
                clean_subject(decode_mime_words(msg.get("Subject", "")), keyword)
            view = MailView(subject=subject, sender=_addr_list(h.get("from", "")), to=_addr_list(h.get("to", "")),
                            cc=_addr_list(h.get("cc", "")), date=display_date(h.get("date", ""), lang),
                            note=note, forwarded_by=outer_from, forwarded=True, images=images)
            if hfwd:
                view.body_html, view.styles = body_html, styles
                view.body = html_to_text(body_html)
            else:
                view.body = body
        else:
            view = MailView(subject=clean_subject(decode_mime_words(msg.get("Subject", "")), keyword),
                            sender=outer_from, to=_addr_list(msg.get("To", "")), cc=_addr_list(msg.get("Cc", "")),
                            date=display_date(msg.get("Date", ""), lang), body=text, images=images)
            if _usable_html(html, plain):
                parsed = mh.parse_html(html)
                view.body_html, view.styles = mh.render(parsed.tokens), parsed.styles
    used = view.used_cids
    view.attachments = [{"name": a.filename, "size": a.size} for a in attachments
                        if a.skip_reason != "inline_image" and (a.cid or "") not in used]
    view.attachments_printed = attachments_printed and any(a.printable and (a.cid or "") not in used
                                                           for a in attachments)
    if not view.subject:
        view.subject = {"en": "(no subject)", "es": "(sin asunto)"}.get(lang, "(kein Betreff)")
    return view


def sample_view(lang: str = "de") -> MailView:
    """Example data for the preview in the web UI."""
    if lang == "en":
        return MailView(
            subject="Quote: maintenance contract 2027", sender="Sabine Berger <s.berger@supplier.example>",
            to="Purchasing <purchasing@example.com>", cc="Thomas Weber <t.weber@supplier.example>",
            date="Monday, December 14, 2026, 09:15", forwarded=True, forwarded_by="Till <till@example.com>",
            note="Please review by Friday.",
            body="Dear Sir or Madam,\n\nthank you for your request. Please find attached our quote for the "
                 "maintenance contract 2027.\n\n• Term: 01/01/2027 – 12/31/2027\n• Response time: 4 hours\n"
                 "• Flat rate: EUR 1,240.00 per quarter\n\nKind regards\n\nSabine Berger\nKey Account Management",
            attachments=[{"name": "Quote_2027.pdf", "size": 251_000}], attachments_printed=True)
    if lang == "es":
        return MailView(
            subject="Oferta: contrato de mantenimiento 2027", sender="Sabine Berger <s.berger@proveedor.example>",
            to="Compras <compras@example.com>", date="lunes, 14 de diciembre de 2026, 09:15", forwarded=True,
            forwarded_by="Till <till@example.com>", note="Revisar antes del viernes, por favor.",
            body="Estimados señores:\n\nGracias por su solicitud. Adjuntamos nuestra oferta.\n\nUn saludo\n\n"
                 "Sabine Berger", attachments=[{"name": "Oferta_2027.pdf", "size": 251_000}],
            attachments_printed=True)
    return MailView(
        subject="Angebot Wartungsvertrag 2027", sender="Sabine Berger <s.berger@lieferant.example>",
        to="Einkauf <einkauf@example.com>", cc="Thomas Weber <t.weber@lieferant.example>",
        date="Montag, 14. Dezember 2026, 09:15 Uhr", forwarded=True, forwarded_by="Till <till@example.com>",
        note="Bitte bis Freitag prüfen und mit Frau Berger abstimmen.",
        body="Sehr geehrte Damen und Herren,\n\nvielen Dank für Ihre Anfrage vom 3. Dezember. Anbei erhalten Sie "
             "unser Angebot für den Wartungsvertrag 2027.\n\nDie wichtigsten Punkte im Überblick:\n"
             "• Laufzeit: 01.01.2027 – 31.12.2027\n• Reaktionszeit: 4 Stunden an Werktagen\n"
             "• Pauschale: 1.240,00 € netto pro Quartal\n\nMit freundlichen Grüßen\n\nSabine Berger\n"
             "Key Account Management",
        attachments=[{"name": "Angebot_Wartung_2027.pdf", "size": 251_000}], attachments_printed=True)
