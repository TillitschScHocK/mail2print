"""Render a MailView as a clean A4 PDF with WeasyPrint (HTML/CSS, no
JavaScript, no browser).

Layout: small header line, subject as title, a compact block with sender,
recipients, date and attachments, an optional note of the person who
forwarded the mail, then the original mail as its client shows it: tables,
columns, bold text, colours and embedded (cid:) pictures. The mail's own CSS
is scoped to the body so it cannot change the header block. Plain text mails
keep their paragraphs; space-aligned "text tables" are set in a monospace font.

Nothing is loaded from the network or the file system, except http(s)
pictures on public hosts when MAILVIEW_REMOTE_IMAGES is on.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import socket
from datetime import datetime
from html import escape
from urllib.parse import unquote, urlsplit

from app.mailview import MailView, format_date
from app.mailview_html import scope_css

logging.getLogger("weasyprint").setLevel(logging.ERROR)   # missing pictures etc. are expected
logging.getLogger("fontTools").setLevel(logging.ERROR)

MAX_REMOTE_BYTES = 5 * 1024 * 1024

LABELS = {
    "de": {"kind": "E-Mail", "from": "Von", "to": "An", "cc": "Kopie", "date": "Datum", "att": "Anhänge",
           "att_printed": "Anhänge folgen als eigener Ausdruck.", "note": "Hinweis von", "printed": "Gedruckt am",
           "page": "Seite {p} von {n}", "empty": "(Kein Nachrichtentext)"},
    "en": {"kind": "Email", "from": "From", "to": "To", "cc": "Cc", "date": "Date", "att": "Attachments",
           "att_printed": "Attachments follow as separate printouts.", "note": "Note from", "printed": "Printed",
           "page": "Page {p} of {n}", "empty": "(No message text)"},
    "es": {"kind": "Correo", "from": "De", "to": "Para", "cc": "Cc", "date": "Fecha", "att": "Adjuntos",
           "att_printed": "Los adjuntos se imprimen por separado.", "note": "Nota de", "printed": "Impreso el",
           "page": "Página {p} de {n}", "empty": "(Sin texto)"},
}

FONT = '"DejaVu Sans", "Liberation Sans", Arial, Helvetica, sans-serif'
CSS = """
@page {
  size: A4; margin: 16mm 20mm 20mm 20mm;
  @bottom-left { content: %(footer)s; font: 7.5pt %(font)s; color: #9CA3AF; vertical-align: top;
                 padding-top: 2mm; border-top: .5pt solid #D1D5DB; width: 75%%; }
  @bottom-right { content: %(pages)s; font: 7.5pt %(font)s; color: #9CA3AF; vertical-align: top;
                  padding-top: 2mm; border-top: .5pt solid #D1D5DB; width: 25%%; }
}
html { font-family: %(font)s; color: #111827; font-size: %(base)s; }
.m2p-text { font-size: %(text)s; }
body { margin: 0; }
.m2p-top { width: 100%%; border-collapse: collapse; border-bottom: 1.2pt solid #1F3A5F; margin-bottom: 9pt; }
.m2p-top td { padding: 0 0 3pt 0; font-size: 7.5pt; vertical-align: bottom; }
.m2p-kind { color: #1F3A5F; font-weight: bold; letter-spacing: .04em; }
.m2p-printed { color: #9CA3AF; text-align: right; }
h1.m2p-subject { font-size: 16pt; line-height: 1.25; margin: 0 0 9pt 0; font-weight: bold; color: #111827; }
.m2p-meta { width: 100%%; border-collapse: separate; border-spacing: 0; background: #F3F4F6; border-radius: 3pt;
            padding: 4pt 2pt; margin-bottom: 10pt; }
.m2p-meta td { padding: 2.5pt 6pt; vertical-align: top; font-size: 9.5pt; line-height: 1.3; }
.m2p-meta td.m2p-l { color: #6B7280; font-size: 8pt; width: 20mm; padding-top: 3.5pt; }
.m2p-name { font-weight: bold; }
.m2p-addr, .m2p-size { color: #6B7280; }
.m2p-hint { color: #6B7280; font-size: 8pt; margin-top: 1pt; }
.m2p-note { border-left: 2.5pt solid #1F3A5F; padding: 1pt 0 1pt 8pt; margin: 0 0 12pt 0; font-size: 9.5pt;
            line-height: 1.4; }
.m2p-note-label { color: #1F3A5F; font-weight: bold; font-size: 8pt; margin-bottom: 2pt; }
.m2p-rule { border: 0; border-top: .5pt solid #D1D5DB; margin: 0 0 10pt 0; }
.m2p-text p { margin: 0 0 7pt 0; line-height: 1.45; }
.m2p-quote { border-left: 1.5pt solid #D1D5DB; padding-left: 8pt; color: #6B7280; font-size: 9.5pt;
             margin: 0 0 7pt 0; }
.m2p-pre { font-family: "DejaVu Sans Mono", "Liberation Mono", monospace; font-size: 8.5pt; white-space: pre-wrap;
           margin: 0 0 7pt 0; line-height: 1.35; }
.m2p-empty { color: #6B7280; font-style: italic; }
/* the original mail */
.mailbody { position: relative; line-height: 1.4; overflow-wrap: break-word; }
.mailbody img { max-width: 100%% !important; height: auto; }
%(table_fit)s
.mailbody td, .mailbody th { overflow-wrap: break-word; }
.mailbody pre { white-space: pre-wrap; }
.mailbody blockquote { margin-left: 0; padding-left: 8pt; border-left: 1.5pt solid #D1D5DB; color: #4B5563; }
.mailbody tr, .mailbody img { page-break-inside: avoid; }
"""


def _size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB".replace(".", ",")
    return f"{max(1, round(n / 1024))} KB"


def _css_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def _counter_string(fmt: str) -> str:
    """'Seite {p} von {n}' -> CSS content with page counters."""
    out = []
    for part in re.split(r"(\{p\}|\{n\})", fmt):
        if part == "{p}":
            out.append("counter(page)")
        elif part == "{n}":
            out.append("counter(pages)")
        elif part:
            out.append(_css_string(part))
    return " ".join(out)


def _persons(value: str) -> str:
    parts = []
    for item in [x.strip() for x in value.split(",") if x.strip()] if value else []:
        if "<" in item and item.endswith(">"):
            name, addr = item[:-1].split("<", 1)
            parts.append(f'<span class="m2p-name">{escape(name.strip())}</span> '
                         f'<span class="m2p-addr">&lt;{escape(addr)}&gt;</span>')
        else:
            parts.append(escape(item))
    return ", ".join(parts) or "—"


def _is_text_table(lines: list[str]) -> bool:
    aligned = [ln for ln in lines if "\t" in ln or re.search(r"\S {3,}\S", ln)]
    return len(aligned) >= 2


def text_to_html(text: str, empty: str) -> str:
    paragraphs = [p for p in (text or "").split("\n\n") if p.strip()]
    if not paragraphs:
        return f'<p class="m2p-empty">{escape(empty)}</p>'
    out = []
    for para in paragraphs:
        lines = para.split("\n")
        if all(ln.lstrip().startswith(">") for ln in lines if ln.strip()):
            lines = [re.sub(r"^\s*>\s?", "", ln) for ln in lines]
            out.append('<div class="m2p-quote">' + "<br>".join(escape(ln) for ln in lines) + "</div>")
        elif _is_text_table(lines):
            out.append(f'<div class="m2p-pre">{escape(para)}</div>')
        else:
            out.append("<p>" + "<br>".join(escape(ln) for ln in lines) + "</p>")
    return '<div class="m2p-text">' + "".join(out) + "</div>"


def _scaled(css: str, k: float) -> str:
    """Multiply every pt/mm length of our own CSS by k (see render_pdf)."""
    if k == 1:
        return css
    return re.sub(r"(\d+(?:\.\d+)?)(pt|mm)\b", lambda m: f"{float(m.group(1)) * k:.3f}{m.group(2)}", css)


def build_html(view: MailView, lang: str = "de", now: datetime | None = None, scale: float = 1.0,
               squeeze_tables: bool = True) -> str:
    L = LABELS.get(lang, LABELS["de"])
    now = now or datetime.now()
    rows = [(L["from"], _persons(view.sender))]
    if view.to:
        rows.append((L["to"], _persons(view.to)))
    if view.cc:
        rows.append((L["cc"], _persons(view.cc)))
    if view.date:
        rows.append((L["date"], escape(view.date)))
    if view.attachments:
        atts = " &nbsp;·&nbsp; ".join(f'{escape(a["name"])} <span class="m2p-size">({_size(a["size"])})</span>'
                                      for a in view.attachments)
        if view.attachments_printed:
            atts += f'<div class="m2p-hint">{escape(L["att_printed"])}</div>'
        rows.append((L["att"], atts))
    meta = "".join(f'<tr><td class="m2p-l">{escape(k)}</td><td>{v}</td></tr>' for k, v in rows)

    note = ""
    if view.note and view.forwarded:
        by = view.forwarded_by.split("<")[0].strip() or view.forwarded_by
        note = (f'<div class="m2p-note"><div class="m2p-note-label">{escape(L["note"])} {escape(by)}</div>'
                + "<br>".join(escape(x) for x in view.note.split("\n")) + "</div>")

    has_html = bool(view.body_html.strip())
    body = view.body_html if has_html else text_to_html(view.body, L["empty"])
    footer = view.subject if len(view.subject) <= 80 else view.subject[:77] + "…"
    css = _scaled(CSS.replace("size: A4;", "size: 210mm 297mm;"), scale) % {
        "footer": _css_string(footer), "pages": _counter_string(L["page"]), "font": FONT,
        # the mail inherits the base size: not scaled, so it shrinks with the page (fit to width)
        "base": "10.5pt", "text": f"{10.5 * scale:.3f}pt",
        "table_fit": ".mailbody table { max-width: 100% !important; }" if squeeze_tables else ""}
    mail_css = "\n".join(scope_css(s) for s in view.styles) if has_html else ""
    return (f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8">'
            f"<title>{escape(view.subject)}</title><meta name=\"author\" content=\"{escape(view.sender)}\">"
            f"<meta name=\"generator\" content=\"mail2print\"><style>{css}</style><style>{mail_css}</style>"
            f'</head><body><table class="m2p-top"><tr><td class="m2p-kind">{escape(L["kind"].upper())}</td>'
            f'<td class="m2p-printed">{escape(L["printed"])} {escape(format_date(now, lang))}</td></tr></table>'
            f'<h1 class="m2p-subject">{escape(view.subject)}</h1>'
            f'<table class="m2p-meta">{meta}</table>{note}<hr class="m2p-rule">'
            f'<div class="mailbody">{body}</div></body></html>')


def _public_http(url: str) -> bool:
    """Only http(s) on ports 80/443 to hosts that resolve to public addresses
    (no router, NAS or other devices in the local network)."""
    try:
        u = urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname or (u.port and u.port not in (80, 443)):
            return False
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))
        return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)
    except (OSError, ValueError):
        return False


def make_fetcher(images: dict, remote: bool):
    from weasyprint.urls import URLFetcher, URLFetcherResponse

    class MailFetcher(URLFetcher):
        def __init__(self):
            super().__init__(timeout=5, allow_redirects=False)

        def fetch(self, url, headers=None):
            scheme = url.split(":", 1)[0].lower()
            if scheme == "cid":
                key = unquote(url[4:]).strip().strip("<>").lower()
                if key in images:
                    data, ctype = images[key]
                    return URLFetcherResponse(url, body=data, headers={"Content-Type": ctype})
                raise ValueError(f"unknown cid {key}")
            if scheme == "data":
                return super().fetch(url, headers)
            if scheme in ("http", "https") and remote and _public_http(url):
                resp = super().fetch(url, headers)
                data = resp.read(MAX_REMOTE_BYTES + 1)
                if len(data) > MAX_REMOTE_BYTES:
                    raise ValueError("remote picture too large")
                return URLFetcherResponse(url, body=data, headers=dict(resp.headers.items()))
            raise ValueError(f"blocked: {scheme}")  # file:, ftp:, local network, remote pictures off

    return MailFetcher()


def _overflow(document) -> float:
    """How much wider than the page the widest content is (1.0 = fits)."""
    worst = 1.0
    for page in document.pages:
        box = page._page_box  # noqa: SLF001 - WeasyPrint has no public layout API
        left = box.content_box_x()
        width = box.width
        stack = list(getattr(box, "children", []))
        right = left + width
        while stack:
            b = stack.pop()
            try:
                right = max(right, b.position_x + b.margin_width())
            except (AttributeError, TypeError):
                pass
            stack.extend(getattr(b, "children", []) or [])
        worst = max(worst, (right - left) / width if width else 1.0)
    return worst


def render_pdf(view: MailView, path: str, lang: str = "de", now: datetime | None = None,
               remote_images: bool = False) -> str:
    """Wide mails (fixed 900 px tables, many columns) are shrunk to the page
    width like "fit to page" in a browser: the page is laid out wider and
    zoomed down, while our own header keeps its size (its CSS is scaled up)."""
    from weasyprint import HTML

    def layout(scale: float, squeeze: bool):
        # presentational_hints: honour width=, align=, bgcolor=, cellpadding= ... (used by nearly every HTML mail)
        return HTML(string=build_html(view, lang, now, scale, squeeze), base_url=None,
                    url_fetcher=make_fetcher(view.images, remote_images)).render(presentational_hints=True)

    # first pass: tables at their natural width, to see how wide the mail really is
    document, scale = layout(1.0, False), 1.0
    over = _overflow(document)
    if over > 1.01:
        scale = min(over * 1.02, 2.5)   # beyond 2.5x the text would be too small to read anyway
        document = layout(scale, True)
    document.write_pdf(path, zoom=1 / scale)
    return path
