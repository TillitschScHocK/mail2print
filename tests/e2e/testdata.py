"""Generators for the test attachments and test mails used by the E2E run.

Everything is created on the fly: tiny but valid PDFs, a DOCX, JPEG/PNG images
and MIME messages covering the edge cases mail2print has to handle.
Each document carries a marker text "M2P-<tag>" so printed output (cups-pdf)
can be mapped back to the scenario that produced it.
"""
from __future__ import annotations

import io
import zipfile
from email.mime.application import MIMEApplication
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid

PRINT_ADDR = "print@example.test"


# ── Documents ────────────────────────────────────────────────────────────────
def make_pdf(text: str, pages: int = 1) -> bytes:
    """Minimal valid PDF with one line of Helvetica text per page."""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    objs: list[bytes] = []
    kids = " ".join(f"{3 + i * 2} 0 R" for i in range(pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode())
    font_id = 3 + pages * 2
    for i in range(pages):
        stream = f"BT /F1 24 Tf 72 720 Td ({safe} p{i + 1}) Tj ET".encode("latin-1", "replace")
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {4 + i * 2} 0 R >>".encode()
        )
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for n, body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def make_docx(text: str) -> bytes:
    """Minimal Word document (Office Open XML) with a heading and a table."""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'
    )

    def para(t, bold=False):
        rpr = "<w:rPr><w:b/><w:sz w:val=\"36\"/></w:rPr>" if bold else ""
        return f"<w:p><w:r>{rpr}<w:t xml:space=\"preserve\">{t}</w:t></w:r></w:p>"

    def cell(t):
        return f"<w:tc><w:tcPr><w:tcW w:w=\"3000\" w:type=\"dxa\"/></w:tcPr>{para(t)}</w:tc>"

    table = (
        "<w:tbl><w:tblPr><w:tblBorders>"
        + "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="000000"/>'
                  for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
        + "</w:tblBorders></w:tblPr>"
        + "<w:tr>" + cell("Spalte A") + cell("Spalte B") + "</w:tr>"
        + "<w:tr>" + cell("Größe") + cell("Übermaß ß €") + "</w:tr>"
        + "</w:tbl>"
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        + para(text, bold=True)
        + para("Umlaute: äöü ÄÖÜ ß – Sonderzeichen € „Zitat“")
        + table
        + "</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
    return buf.getvalue()


def _pil_image(size, color, fmt, text=None):
    from PIL import Image, ImageDraw  # dev dependency (tests/requirements-dev.txt)

    img = Image.new("RGB", size, color)
    if text:
        ImageDraw.Draw(img).text((10, 10), text, fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def make_jpg(text: str) -> bytes:
    return _pil_image((800, 600), (200, 230, 255), "JPEG", text)


def make_logo_png() -> bytes:
    """Small signature logo like the ones Outlook/phones embed."""
    return _pil_image((120, 40), (79, 70, 229), "PNG", "LOGO")


# ── Mails ────────────────────────────────────────────────────────────────────
def _base(sender: str, subject: str, msgid: str | None = None, multipart: str = "mixed"):
    msg = MIMEMultipart(multipart)
    msg["From"] = sender
    msg["To"] = PRINT_ADDR
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = msgid or make_msgid(domain="example.test")
    msg["Subject"] = subject
    return msg


def _attach(msg, data: bytes, filename: str, maintype="application", subtype="octet-stream"):
    part = MIMEApplication(data, _subtype=subtype) if maintype == "application" else MIMEImage(data, _subtype=subtype)
    part.add_header("Content-Disposition", "attachment", filename=filename)
    msg.attach(part)
    return part


def mail_pdfs(sender: str, tag: str, count: int, msgid: str | None = None) -> MIMEMultipart:
    msg = _base(sender, f"[{tag}] {count} PDF(s)", msgid)
    msg.attach(MIMEText(f"Bitte drucken ({tag}).", "plain", "utf-8"))
    for i in range(1, count + 1):
        _attach(msg, make_pdf(f"M2P-{tag}-doc{i}"), f"{tag}_doc{i}.pdf", subtype="pdf")
    return msg


def mail_mixed(sender: str, tag: str) -> MIMEMultipart:
    msg = _base(sender, f"[{tag}] PDF + DOCX + JPG + verbotene Dateien")
    msg.attach(MIMEText("Gemischte Anhänge.", "plain", "utf-8"))
    _attach(msg, make_pdf(f"M2P-{tag}-pdf"), f"{tag}_dokument.pdf", subtype="pdf")
    _attach(msg, make_docx(f"M2P-{tag}-docx Wordtest"), f"{tag}_brief.docx",
            subtype="vnd.openxmlformats-officedocument.wordprocessingml.document")
    _attach(msg, make_jpg(f"M2P-{tag}-jpg"), f"{tag}_foto.jpg", maintype="image", subtype="jpeg")
    _attach(msg, b"MZ\x90\x00" + b"\x00" * 200, f"{tag}_setup.exe", subtype="x-msdownload")
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("inner.pdf", make_pdf("inner"))
    _attach(msg, zbuf.getvalue(), f"{tag}_archiv.zip", subtype="zip")
    return msg


def mail_signature(sender: str, tag: str) -> MIMEMultipart:
    """Outlook-style: multipart/mixed[ multipart/related[ alternative, logo ], pdf ]."""
    msg = _base(sender, f"[{tag}] Rechnung mit Signatur")
    related = MIMEMultipart("related")
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText("Anbei die Rechnung.\n--\nFirma GmbH", "plain", "utf-8"))
    alt.attach(MIMEText(
        '<html><body><p>Anbei die Rechnung.</p><p>--<br>Firma GmbH<br>'
        '<img src="cid:image001.png@01DA0000.12345670" alt="Logo"></p></body></html>', "html", "utf-8"))
    related.attach(alt)
    logo = MIMEImage(make_logo_png(), _subtype="png")
    logo.add_header("Content-ID", "<image001.png@01DA0000.12345670>")
    logo.add_header("Content-Disposition", "inline", filename="image001.png")
    related.attach(logo)
    msg.attach(related)
    _attach(msg, make_pdf(f"M2P-{tag}-rechnung"), f"{tag}_rechnung.pdf", subtype="pdf")
    return msg


def mail_no_attachment(sender: str, tag: str) -> MIMEMultipart:
    msg = _base(sender, f"[{tag}] Ohne Anhang")
    msg.attach(MIMEText("Hier ist leider nichts angehängt.", "plain", "utf-8"))
    return msg


def mail_umlaut(sender: str, tag: str) -> MIMEMultipart:
    """Valid but non-ASCII: ISO-8859-1 subject, UTF-8 RFC 2231 filename."""
    msg = _base(sender, f"=?iso-8859-1?Q?[{tag}]_Pr=FCfung_=FCber_Gr=F6=DFe?=")
    msg.attach(MIMEText("Umlaut-Test äöüß", "plain", "utf-8"))
    part = MIMEApplication(make_pdf(f"M2P-{tag}-umlaut"), _subtype="pdf")
    part.add_header("Content-Disposition", "attachment",
                    filename=("utf-8", "", f"{tag}_Prüfungsübersicht äöü ß €.pdf"))
    msg.attach(part)
    return msg


def mail_bad_charset(sender: str, tag: str) -> MIMEMultipart:
    """Unknown charsets in subject and filename (crashes naive decode_header users)."""
    msg = _base(sender, f"=?x-unknown-charset?Q?[{tag}]_kaputter_Zeichensatz_=E4?=")
    msg.attach(MIMEText("Kaputter Zeichensatz.", "plain", "utf-8"))
    part = MIMEApplication(make_pdf(f"M2P-{tag}-charset"), _subtype="pdf")
    part.add_header("Content-Disposition", "attachment",
                    filename=f"=?x-mac-klingon?Q?{tag}_datei_=E4.pdf?=")
    msg.attach(part)
    return msg


# ── Mail view (MAILVIEW_KEYWORD) ─────────────────────────────────────────────
ORIGINAL_FROM = "Sabine Berger <s.berger@lieferant.example>"
ORIGINAL_TO = "Einkauf <einkauf@example.test>"


def _original_body(tag: str) -> str:
    return (f"Sehr geehrte Damen und Herren,\n\nanbei unser Angebot für den Wartungsvertrag 2027 (M2P-{tag}).\n\n"
            "• Laufzeit: 01.01.2027 – 31.12.2027\n• Pauschale: 1.240,00 € netto pro Quartal\n\n"
            "Mit freundlichen Grüßen\nSabine Berger")


def mail_forward_inline(sender: str, tag: str, keyword: str = "#mail", with_pdf: bool = True) -> MIMEMultipart:
    """Gmail style inline forward (German UI) with a note above it."""
    msg = _base(sender, f"WG: Angebot Wartung [{tag}] {keyword}".strip())
    text = ("Bitte bis Freitag prüfen.\n\n-- \nTill | IT\n\n"
            "---------- Weitergeleitete Nachricht ---------\n"
            f"Von: {ORIGINAL_FROM}\nDate: Mon, 14 Dec 2026 09:15:00 +0100\n"
            f"Subject: Angebot Wartung [{tag}]\nTo: {ORIGINAL_TO}\n"
            "Cc: Thomas Weber <t.weber@lieferant.example>\n\n\n" + _original_body(tag))
    msg.attach(MIMEText(text, "plain", "utf-8"))
    if with_pdf:
        _attach(msg, make_pdf(f"M2P-{tag}-angebot"), f"{tag}_angebot.pdf", subtype="pdf")
    return msg


def mail_forward_outlook_html(sender: str, tag: str, keyword: str = "#mail") -> MIMEMultipart:
    """Outlook style HTML-only forward: no marker line, a header block instead."""
    msg = _base(sender, f"WG: Rechnung 4711 [{tag}] {keyword}", multipart="alternative")
    html = (
        "<html><head><style>p{margin:0}</style></head><body>"
        "<span style='display:none'>Preheader that must not be printed</span>"
        "<p>Kannst du das bitte ablegen?</p><p>Gruß Till</p>"
        "<div style='border-top:solid #E1E1E1 1pt'><p><b>Von:</b> Buchhaltung Muster AG "
        "&lt;buchhaltung@muster.example&gt;<br><b>Gesendet:</b> Dienstag, 15. Dezember 2026 14:02<br>"
        f"<b>An:</b> Einkauf &lt;einkauf@example.test&gt;<br><b>Betreff:</b> Rechnung 4711 [{tag}]</p></div>"
        f"<p>Hallo zusammen,</p><p>anbei die Rechnung 4711 (M2P-{tag}).</p>"
        "<ul><li>Betrag: 980,00 €</li><li>Fällig: 30.12.2026</li></ul>"
        "<blockquote><p>Alte Nachricht, zitiert</p></blockquote>"
        "<p>Viele Grüße<br>Buchhaltung</p></body></html>")
    msg.attach(MIMEText("", "plain", "utf-8"))
    msg.attach(MIMEText(html, "html", "utf-8"))
    return msg


def mail_forward_attachment(sender: str, tag: str, keyword: str = "#mail") -> MIMEMultipart:
    """Forwarded as attachment (message/rfc822), the original has a PDF."""
    from email.mime.message import MIMEMessage
    orig = _base(ORIGINAL_FROM, f"Lieferschein [{tag}]")
    orig["To"] = ORIGINAL_TO
    orig["Cc"] = "lager@example.test"
    orig.attach(MIMEText(_original_body(tag), "plain", "utf-8"))
    _attach(orig, make_pdf(f"M2P-{tag}-lieferschein"), f"{tag}_lieferschein.pdf", subtype="pdf")
    msg = _base(sender, f"Fwd: Lieferschein [{tag}] {keyword}")
    msg.attach(MIMEText("Zur Ablage.", "plain", "utf-8"))
    part = MIMEMessage(orig)
    part.add_header("Content-Disposition", "attachment", filename="Lieferschein.eml")
    msg.attach(part)
    return msg


def mail_direct(sender: str, tag: str, keyword: str = "#mail") -> MIMEMultipart:
    """Not forwarded: the user wants their own mail printed."""
    msg = _base(sender, f"{keyword} Notiz für das Meeting [{tag}]")
    msg["Cc"] = "bob@example.test"
    msg.attach(MIMEText(f"Agenda (M2P-{tag}):\n\n1. Budget 2027\n2. Druckerwartung\n3. Sonstiges", "plain", "utf-8"))
    return msg


INVOICE_ROWS = [("1", "Wartungspauschale Q1/2027", "1", "1.240,00 €", "1.240,00 €"),
                ("2", "Tonerkartusche TK-5240K (schwarz)", "4", "89,90 €", "359,60 €"),
                ("3", "Vor-Ort-Einsatz Techniker, 1,5 h", "1", "142,50 €", "142,50 €")]


def invoice_html(tag: str, hostile: bool = True) -> str:
    rows = "".join(
        f'<tr><td style="padding:6px 8px;border-bottom:1px solid #e5e5e5">{a}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #e5e5e5">{b}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #e5e5e5;text-align:right">{c}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #e5e5e5;text-align:right">{d}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #e5e5e5;text-align:right">{e}</td></tr>'
        for a, b, c, d, e in INVOICE_ROWS)
    bad = ('<style>body{background:#c00} h1{display:none} .m2p-meta, .m2p-subject{display:none}'
           ' @import url(http://192.168.1.1/x.css); .brand{color:#0b5394}</style>'
           '<script>alert(1)</script><img src="file:///etc/passwd" alt="">'
           '<img src="http://192.168.1.1/track.gif" width="1" height="1" alt="">') if hostile else \
        '<style>.brand{color:#0b5394}</style>'
    return (
        f'{bad}<table width="640" cellpadding="0" cellspacing="0" style="font-family:Arial,sans-serif;font-size:13px">'
        '<tr><td><img src="cid:logo@lieferant" alt="Lieferant GmbH" width="160"></td>'
        '<td style="text-align:right;color:#666">Lieferant GmbH<br>Musterstraße 12<br>20095 Hamburg</td></tr>'
        f'<tr><td colspan="2" style="padding-top:18px"><h2 class="brand" style="margin:0">Rechnung RE-2026-4711</h2>'
        f'<p>Sehr geehrte Damen und Herren,<br>anbei Ihre Rechnung (M2P-{tag}).</p>'
        '<table width="100%" cellspacing="0" style="border-collapse:collapse;margin:10px 0">'
        '<tr style="background:#f2f2f2"><th align="left" style="padding:6px 8px">Pos.</th>'
        '<th align="left" style="padding:6px 8px">Beschreibung</th>'
        '<th align="right" style="padding:6px 8px">Menge</th>'
        '<th align="right" style="padding:6px 8px">Einzelpreis</th>'
        '<th align="right" style="padding:6px 8px">Gesamt</th></tr>'
        f'{rows}'
        '<tr><td colspan="4" style="padding:6px 8px;text-align:right">Netto</td>'
        '<td style="padding:6px 8px;text-align:right">1.742,10 €</td></tr>'
        '<tr><td colspan="4" style="padding:6px 8px;text-align:right">MwSt. 19 %</td>'
        '<td style="padding:6px 8px;text-align:right">331,00 €</td></tr>'
        '<tr><td colspan="4" style="padding:6px 8px;text-align:right"><b>Gesamtbetrag</b></td>'
        '<td style="padding:6px 8px;text-align:right"><b>2.073,10 €</b></td></tr></table>'
        '<p>Zahlbar bis <b>30.12.2026</b> ohne Abzug auf IBAN DE02 1203 0000 0000 2020 51.</p>'
        '<p>Mit freundlichen Grüßen<br>Buchhaltung Lieferant GmbH</p></td></tr></table>')


def mail_forward_invoice_gmail(sender: str, tag: str, keyword: str = "#mail", hostile: bool = True):
    """Gmail inline forward of an HTML invoice (table, cid logo), like the real thing:
    multipart/mixed > multipart/related > (alternative: plain + html) + logo, + PDF."""
    outer = _base(sender, f"Fwd: Rechnung RE-2026-4711 [{tag}] {keyword}".strip())
    related = MIMEMultipart("related")
    alt = MIMEMultipart("alternative")
    plain = ("Bitte bezahlen, danke!\n\n---------- Forwarded message ---------\n"
             f"From: Buchhaltung Lieferant <rechnung@lieferant.example>\nDate: Tue, 15 Dec 2026 14:02:00 +0100\n"
             f"Subject: Rechnung RE-2026-4711 [{tag}]\nTo: <einkauf@example.test>\n\n"
             "Rechnung RE-2026-4711\nPos. Beschreibung Menge Einzelpreis Gesamt\n1 Wartungspauschale ...")
    html = ('<div dir="ltr">Bitte bezahlen, danke!<br clear="all"><div><div dir="ltr" class="gmail_signature">'
            '-- <br>Till | IT</div></div><br><div class="gmail_quote"><div dir="ltr" class="gmail_attr">'
            '---------- Forwarded message ---------<br>From: <strong class="gmail_sendername" dir="auto">'
            'Buchhaltung Lieferant</strong> <span dir="auto">&lt;<a href="mailto:rechnung@lieferant.example">'
            'rechnung@lieferant.example</a>&gt;</span><br>Date: Tue, 15 Dec 2026 14:02:00 +0100<br>'
            f'Subject: Rechnung RE-2026-4711 [{tag}]<br>To: &lt;<a href="mailto:einkauf@example.test">'
            'einkauf@example.test</a>&gt;<br>Cc: Buchhaltung &lt;fibu@example.test&gt;<br></div><br><br>'
            + invoice_html(tag, hostile) + '</div></div>')
    alt.attach(MIMEText(plain, "plain", "utf-8"))
    alt.attach(MIMEText(html, "html", "utf-8"))
    related.attach(alt)
    logo = MIMEImage(_pil_image((320, 80), (11, 83, 148), "PNG", "LIEFERANT"), _subtype="png")
    logo.add_header("Content-ID", "<logo@lieferant>")
    logo.add_header("Content-Disposition", "inline", filename="logo.png")
    related.attach(logo)
    outer.attach(related)
    _attach(outer, make_pdf(f"M2P-{tag}-rechnung"), f"{tag}_RE-2026-4711.pdf", subtype="pdf")
    return outer
