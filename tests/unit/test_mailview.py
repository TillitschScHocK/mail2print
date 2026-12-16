import email
import importlib
import json
import os
import shutil
import time

import pytest
import testdata as td
from pypdf import PdfReader
from unit.helpers import LOG, FakeIPP, make_cfg, sent_mails

from app import printer
from app.config import load_config, read_overrides
from app.db import DB
from app.mailview import build_view, clean_subject, has_keyword, html_to_text, split_inline_forward
from app.mailview_pdf import render_pdf
from app.mime_parse import parse_mail
from app.processor import ACCEPTED, REJECTED, JobTracker, Processor

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ALICE = "alice@example.test"


@pytest.fixture(autouse=True)
def berlin_time(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _msg(m):
    raw = m.as_bytes()
    return email.message_from_bytes(raw), raw


# ── keyword / subject ────────────────────────────────────────────────────────
@pytest.mark.parametrize("subject,expected", [
    ("WG: Angebot #mail", True), ("#MAIL Angebot", True), ("Angebot (#mail)", True),
    ("Angebot #mailing", False), ("Angebot ##mail", False), ("Angebot", False), ("mail Angebot", False),
])
def test_keyword_whole_word(subject, expected):
    assert has_keyword(subject, "#mail") is expected


def test_keyword_empty_is_off():
    assert not has_keyword("anything #mail", "")


def test_clean_subject():
    assert clean_subject("WG: Fwd: Angebot 2027 #mail", "#mail") == "Angebot 2027"
    assert clean_subject("#mail AW: Re: Termin", "#mail") == "Termin"
    assert clean_subject("[DRUCK] Rechnung", "[druck]") == "Rechnung"


# ── parsing ──────────────────────────────────────────────────────────────────
def test_gmail_inline_forward(tmp_path):
    cfg = make_cfg(tmp_path)
    msg, raw = _msg(td.mail_forward_inline(ALICE, "u1"))
    v = build_view(msg, parse_mail(msg, raw, cfg).attachments, "#mail", "de", attachments_printed=True)
    assert v.forwarded
    assert v.subject == "Angebot Wartung [u1]"
    assert v.sender == "Sabine Berger <s.berger@lieferant.example>"   # original, not the forwarder
    assert v.to == "Einkauf <einkauf@example.test>"
    assert v.cc == "Thomas Weber <t.weber@lieferant.example>"
    assert v.date == "Montag, 14. Dezember 2026, 09:15 Uhr"
    assert v.note == "Bitte bis Freitag prüfen."                      # signature removed
    assert v.body.startswith("Sehr geehrte") and "M2P-u1" in v.body
    assert [a["name"] for a in v.attachments] == ["u1_angebot.pdf"] and v.attachments_printed


def test_outlook_html_forward(tmp_path):
    cfg = make_cfg(tmp_path)
    msg, raw = _msg(td.mail_forward_outlook_html(ALICE, "u2"))
    v = build_view(msg, parse_mail(msg, raw, cfg).attachments, "#mail", "de")
    assert v.forwarded
    assert v.sender == "Buchhaltung Muster AG <buchhaltung@muster.example>"
    assert v.subject == "Rechnung 4711 [u2]"
    assert v.date == "Dienstag, 15. Dezember 2026 14:02"
    assert "Kannst du das bitte ablegen?" in v.note
    assert "• Betrag: 980,00 €" in v.body
    assert "> Alte Nachricht, zitiert" in v.body
    assert "Preheader" not in v.body + v.note


def test_forward_as_attachment(tmp_path):
    cfg = make_cfg(tmp_path)
    msg, raw = _msg(td.mail_forward_attachment(ALICE, "u3"))
    pm = parse_mail(msg, raw, cfg)
    v = build_view(msg, pm.attachments, "#mail", "en")
    assert v.forwarded and v.subject == "Lieferschein [u3]"
    assert v.sender == "Sabine Berger <s.berger@lieferant.example>"
    assert v.cc == "lager@example.test"
    assert v.note == "Zur Ablage."
    assert "M2P-u3" in v.body and "Zur Ablage" not in v.body
    assert [a.filename for a in pm.printable] == ["u3_lieferschein.pdf"]  # attachment of the original


def test_direct_mail_is_printed_as_is(tmp_path):
    cfg = make_cfg(tmp_path)
    msg, raw = _msg(td.mail_direct(ALICE, "u4"))
    v = build_view(msg, parse_mail(msg, raw, cfg).attachments, "#mail", "de")
    assert not v.forwarded and v.subject == "Notiz für das Meeting [u4]"
    assert v.sender == ALICE and v.to == td.PRINT_ADDR and v.cc == "bob@example.test"
    assert "2. Druckerwartung" in v.body


@pytest.mark.parametrize("text", [
    # Thunderbird (German)
    "Hinweis\n\n-------- Weitergeleitete Nachricht --------\nBetreff: \tTest\nDatum: \tMon, 14 Dec 2026 "
    "09:15:00 +0100\nVon: \tMax <max@x.example>\nAn: \tteam@x.example\n\nBody text",
    # Apple Mail (English)
    "Hinweis\n\nBegin forwarded message:\n\nFrom: Max <max@x.example>\nSubject: Test\nDate: 14 December 2026\n"
    "To: team@x.example\n\nBody text",
    # Outlook plain text (German) with [mailto:]
    "Hinweis\n\n________________________________\nVon: Max [mailto:max@x.example]\nGesendet: Montag, 14. "
    "Dezember 2026 09:15\nAn: team@x.example\nBetreff: Test\n\nBody text",
])
def test_inline_forward_formats(text):
    note, headers, body = split_inline_forward(text)
    assert note == "Hinweis" and headers["subject"] == "Test" and "max@x.example" in headers["from"]
    assert body == "Body text"


def test_no_forward_detected_in_normal_text():
    assert split_inline_forward("Hallo,\nVon: heute an gilt\nder neue Plan.") is None


def test_html_to_text_links_and_tables():
    t = html_to_text("<p>Siehe <a href='https://x.example/very/long?track=1'>hier</a></p>"
                     "<table><tr><td>A</td><td>1</td></tr><tr><td>B</td><td>2</td></tr></table>"
                     "<script>alert(1)</script>")
    assert "hier" in t and "track" not in t and "alert" not in t
    assert "A 1" in t and "B 2" in t


def test_malformed_mail_never_raises(tmp_path):
    cfg = make_cfg(tmp_path)
    raw = (b"From: =?bogus?Q?x?= <a@b>\r\nSubject: #mail\r\n"
           b"Content-Type: text/html; charset=nonsense\r\n\r\n<p>\xff\xfe<b")
    msg = email.message_from_bytes(raw)
    v = build_view(msg, parse_mail(msg, raw, cfg).attachments, "#mail", "de")
    assert v.subject == "(kein Betreff)"
    render_pdf(v, str(tmp_path / "x.pdf"), "de")


# ── PDF ──────────────────────────────────────────────────────────────────────
def test_pdf_content_and_page_numbers(tmp_path):
    cfg = make_cfg(tmp_path)
    msg, raw = _msg(td.mail_forward_inline(ALICE, "u5"))
    v = build_view(msg, parse_mail(msg, raw, cfg).attachments, "#mail", "de", attachments_printed=True)
    v.body += "\n\n" + "\n\n".join(f"Absatz {i}: " + "Lorem ipsum dolor sit amet. " * 12 for i in range(40))
    path = render_pdf(v, str(tmp_path / "v.pdf"), "de")
    reader = PdfReader(path)
    text = "\n".join(p.extract_text() for p in reader.pages)
    assert len(reader.pages) >= 3
    for s in ("Angebot Wartung [u5]", "Sabine Berger", "einkauf@example.test", "Kopie",
              "Hinweis von alice@example.test", "u5_angebot.pdf", "Anhänge folgen als eigener Ausdruck",
              "1.240,00 €", f"Seite 1 von {len(reader.pages)}"):
        assert s in text, s
    assert reader.metadata.title == "Angebot Wartung [u5]"


# ── processing ───────────────────────────────────────────────────────────────
@pytest.fixture
def env(tmp_path, monkeypatch):
    def setup(**extra):
        cfg = make_cfg(tmp_path, **{"OFFICE_CONVERT": "off", "CONFIRM_TEMPLATE": "default_de.j2",
                                    "MAILVIEW_KEYWORD": "#mail", **extra})
        if not os.path.exists(cfg.templates_dir):
            shutil.copytree(os.path.join(ROOT, "templates"), cfg.templates_dir)
        db = DB(cfg.db_path)
        submitted = []

        def fake_submit(path, prn, title, server, logger):
            with open(path, "rb") as f:
                submitted.append((title, f.read()))
            return printer.SubmitResult(True, cups_job_id=len(submitted))
        monkeypatch.setattr(printer, "submit", fake_submit)
        return cfg, db, submitted, sent_mails(monkeypatch)
    return setup


def _handle(proc, m):
    msg, raw = _msg(m)
    return proc.handle(msg, raw)


def test_mailview_printed_first_then_attachments(env):
    cfg, db, submitted, box = env()
    assert _handle(Processor(cfg, db, LOG), td.mail_forward_inline(ALICE, "p1")) == ACCEPTED
    assert [t for t, _ in submitted] == ["E-Mail: Angebot Wartung [p1]", "p1_angebot.pdf"]
    assert submitted[0][1].startswith(b"%PDF")
    JobTracker(cfg, db, LOG, client=FakeIPP({1: 9, 2: 9})).tick()
    assert len(box) == 1 and "E-Mail: Angebot Wartung [p1]" in box[0].body
    assert box[0].headers["X-Mail2Print-Status"].startswith("printed=2;")


def test_mailview_without_attachments_setting(env):
    cfg, db, submitted, box = env(MAILVIEW_ATTACHMENTS="false")
    _handle(Processor(cfg, db, LOG), td.mail_forward_inline(ALICE, "p2"))
    assert [t for t, _ in submitted] == ["E-Mail: Angebot Wartung [p2]"]
    JobTracker(cfg, db, LOG, client=FakeIPP({1: 9})).tick()
    assert "Nur der Mailtext wurde gedruckt" in box[0].body


def test_keyword_needs_explicit_listing(env):
    # ALLOW_ALL_SENDERS prints attachments for everyone, but never the mail view
    cfg, db, submitted, _ = env(ALLOWED_SENDERS="", ALLOW_ALL_SENDERS="true")
    _handle(Processor(cfg, db, LOG), td.mail_forward_inline("stranger@else.example", "p3"))
    assert [t for t, _ in submitted] == ["p3_angebot.pdf"]


def test_keyword_from_unknown_sender_is_rejected(env):
    cfg, db, submitted, box = env()
    assert _handle(Processor(cfg, db, LOG), td.mail_forward_inline("mallory@evil.test", "p4")) == REJECTED
    assert submitted == [] and box == []


def test_no_keyword_unchanged(env):
    cfg, db, submitted, _ = env()
    _handle(Processor(cfg, db, LOG), td.mail_forward_inline(ALICE, "p5", keyword=""))
    assert [t for t, _ in submitted] == ["p5_angebot.pdf"]


def test_mailview_language_follows_template(env):
    cfg, db, submitted, _ = env(CONFIRM_TEMPLATE="default_en.j2")
    _handle(Processor(cfg, db, LOG), td.mail_direct(ALICE, "p6"))
    assert submitted[0][0] == "Email: Notiz für das Meeting [p6]"


def test_tracker_uses_queue_of_the_job(env):
    cfg, db, submitted, box = env()
    _handle(Processor(cfg, db, LOG), td.mail_direct(ALICE, "p7"))
    cfg.printer_name = "other-queue"  # changed in the UI while the job is running
    seen = []

    class Spy(FakeIPP):
        def get_job(self, prn, job_id):
            seen.append(prn)
            return super().get_job(prn, job_id)
    JobTracker(cfg, db, LOG, client=Spy({1: 9})).tick()
    assert seen == ["testprinter"] and len(box) == 1


# ── settings from the web UI ─────────────────────────────────────────────────
def test_overrides_take_precedence(tmp_path):
    cfg = make_cfg(tmp_path)
    os.makedirs(cfg.data_dir, exist_ok=True)
    with open(os.path.join(cfg.data_dir, "settings.json"), "w") as f:
        json.dump({"MAILVIEW_KEYWORD": "[druck]", "PRINT_TIMEOUT": "99", "IMAP_SERVER": "evil"}, f)
    cfg = make_cfg(tmp_path)
    assert cfg.mailview_keyword == "[druck]" and cfg.print_timeout == 99
    assert cfg.imap_server == "imap.test"  # not editable in the UI
    assert cfg.overridden == ["MAILVIEW_KEYWORD", "PRINT_TIMEOUT"]


@pytest.fixture
def ui(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    for k, v in {"DATA_DIR": tmp_path / "data", "LOG_DIR": tmp_path / "logs", "TEMPLATES_DIR": tmp_path / "templates",
                 "PRINTER_NAME": "testprinter", "CUPS_SERVER": "127.0.0.1:9", "ALLOWED_SENDERS": "alice@example.test",
                 "CONFIRM_TEMPLATE": "default_de.j2"}.items():
        monkeypatch.setenv(k, str(v))
    monkeypatch.delenv("WEBUI_PASSWORD", raising=False)
    monkeypatch.delenv("MAILVIEW_KEYWORD", raising=False)
    shutil.copytree(os.path.join(ROOT, "templates"), tmp_path / "templates")
    import app.webui.server as server
    server = importlib.reload(server)
    return TestClient(server.app), server, str(tmp_path / "data")


H = {"X-Requested-With": "mail2print"}


def test_ui_save_and_reset(ui):
    c, server, data = ui
    assert "MAILVIEW_KEYWORD" in c.get("/settings").text
    r = c.post("/api/settings", json={"values": {"MAILVIEW_KEYWORD": "#mail", "MAILVIEW_ATTACHMENTS": False,
                                                 "ALLOWED_SENDERS": "alice@example.test\n@firma.example"}},
               headers=H)
    assert r.status_code == 200, r.text
    assert read_overrides(data) == {"MAILVIEW_KEYWORD": "#mail", "MAILVIEW_ATTACHMENTS": "false",
                                    "ALLOWED_SENDERS": "alice@example.test,@firma.example"}
    assert server.cfg.mailview_keyword == "#mail" and server.cfg.sender_listed("x@firma.example")
    worker_cfg = load_config(require_mail=False)  # what the worker sees after its reload
    assert worker_cfg.mailview_keyword == "#mail" and worker_cfg.mailview_attachments is False
    page = c.get("/settings").text
    assert "reset" in page and "badge-active" in page
    c.post("/api/settings", json={"reset": ["MAILVIEW_KEYWORD"]}, headers=H)
    assert "MAILVIEW_KEYWORD" not in read_overrides(data)


def test_ui_same_value_as_env_is_not_stored(ui):
    c, _, data = ui
    c.post("/api/settings", json={"values": {"ALLOWED_SENDERS": "alice@example.test"}}, headers=H)
    assert read_overrides(data) == {}


def test_ui_rejects_invalid_and_cross_site(ui):
    c, _, data = ui
    assert c.post("/api/settings", json={"values": {"MAILVIEW_KEYWORD": "x"}}).status_code == 403
    r = c.post("/api/settings", json={"values": {"PRINT_TIMEOUT": "abc"}}, headers=H)
    assert r.status_code == 400 and "PRINT_TIMEOUT" in r.json()["error"]
    assert c.post("/api/settings", json={"values": {"EMAIL_PASSWORD": "x"}}, headers=H).status_code == 400
    assert c.post("/api/settings", json={"values": {"MAILVIEW_LANG": "fr"}}, headers=H).status_code == 400
    assert c.post("/api/settings", json={"values": {"PRINTER_NAME": ""}}, headers=H).status_code == 400
    assert read_overrides(data) == {}


def test_ui_sample_pdf_and_printer_list(ui):
    c, _, _ = ui
    r = c.get("/api/mailview/sample.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert c.get("/api/printers").json() == {"printers": [], "current": "testprinter"}  # CUPS unreachable


# ── HTML mail view (tables, pictures, safety) ────────────────────────────────
def test_html_invoice_keeps_table_and_blocks_hostile_content(tmp_path):
    from app.mailview_pdf import build_html
    cfg = make_cfg(tmp_path)
    msg, raw = _msg(td.mail_forward_invoice_gmail("Till <till@example.test>", "h1"))
    pm = parse_mail(msg, raw, cfg)
    v = build_view(msg, pm.attachments, "#mail", "de", attachments_printed=True)
    assert v.sender == "Buchhaltung Lieferant <rechnung@lieferant.example>"
    assert v.cc == "Buchhaltung <fibu@example.test>" and v.note == "Bitte bezahlen, danke!"
    assert "Forwarded message" not in v.body_html and "Bitte bezahlen" not in v.body_html
    assert "<table" in v.body_html and "<th" in v.body_html
    for bad in ("<script", "alert(1)", "file:"):
        assert bad not in v.body_html
    assert v.used_cids == {"logo@lieferant"}
    assert [a["name"] for a in v.attachments] == ["h1_RE-2026-4711.pdf"]   # logo is shown, not listed
    html = build_html(v, "de")
    assert ".mailbody .m2p-meta" in html and "\n.m2p-meta" not in html.split("</style><style>")[1]
    assert "@import" not in html and "background:#c00" not in html
    path = render_pdf(v, str(tmp_path / "inv.pdf"), "de")
    text = PdfReader(path).pages[0].extract_text()
    for s in ("Rechnung RE-2026-4711 [h1]", "Von", "Gesamtbetrag", "2.073,10 €", "Tonerkartusche TK-5240K",
              "Einzelpreis"):
        assert s in text, s
    # table cells stay in one row: description and price on the same line
    assert any("Wartungspauschale Q1/2027" in ln and "1.240,00 €" in ln for ln in text.splitlines())


def test_fetcher_only_serves_mail_pictures(monkeypatch):
    from app import mailview_pdf as mp
    f = mp.make_fetcher({"logo@x": (b"PNGDATA", "image/png")}, remote=True)
    assert f.fetch("cid:logo@x").read() == b"PNGDATA"
    for url in ("file:///etc/passwd", "http://192.168.1.1/x.png", "http://127.0.0.1/x", "http://[::1]/x",
                "ftp://example.com/x", "cid:unknown", "http://example.com:8080/x"):
        with pytest.raises(ValueError):
            f.fetch(url)
    off = mp.make_fetcher({}, remote=False)
    with pytest.raises(ValueError):
        off.fetch("https://example.com/logo.png")
    monkeypatch.setattr(mp.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("10.0.0.5", 80))])
    assert not mp._public_http("http://intranet.example/x.png")   # name resolving to a LAN address


def test_scope_css():
    from app.mailview_html import scope_css
    out = scope_css("body{background:red;color:#333} h1, .x > p{color:blue} "
                    "@media (max-width:600px){td{display:block}} @import url(x.css); @font-face{src:url(x)} "
                    "div{position:fixed}")
    assert ".mailbody {color:#333}" in out.replace(";", "") or ".mailbody {color:#333" in out
    assert "background" not in out
    assert ".mailbody h1, .mailbody .x > p" in out and "@media (max-width:600px)" in out
    assert ".mailbody td" in out and "@import" not in out and "font-face" not in out
    assert "position:static" in out and "fixed" not in out


@pytest.mark.parametrize("html,sender,first_body", [
    # Thunderbird
    ('<p>Zur Info</p><div class="moz-forward-container">-------- Weitergeleitete Nachricht --------'
     '<table class="moz-email-headers-table"><tr><th>Betreff:</th><td>Lieferung</td></tr>'
     '<tr><th>Datum:</th><td>Mon, 14 Dec 2026 09:15:00 +0100</td></tr>'
     '<tr><th>Von:</th><td>Max &lt;max@x.example&gt;</td></tr><tr><th>An:</th><td>team@x.example</td></tr>'
     '</table><br><table><tr><td>Artikel</td><td>Menge</td></tr></table></div>', "Max <max@x.example>", "<table>"),
    # Outlook (new) with divRplyFwdMsg
    ('<div>Bitte ablegen</div><hr><div id="divRplyFwdMsg"><b>Von:</b> Max &lt;max@x.example&gt;<br>'
     '<b>Gesendet:</b> Montag, 14. Dezember 2026 09:15<br><b>An:</b> team@x.example<br>'
     '<b>Betreff:</b> Lieferung</div><div><table><tr><td>Artikel</td></tr></table></div>',
     "Max <max@x.example>", "<div><table>"),
])
def test_html_forward_formats(tmp_path, html, sender, first_body):
    from email.mime.text import MIMEText
    m = MIMEText(html, "html", "utf-8")
    m["From"], m["To"], m["Subject"] = ALICE, td.PRINT_ADDR, "WG: Lieferung #mail"
    msg, raw = _msg(m)
    v = build_view(msg, [], "#mail", "de")
    assert v.forwarded and v.sender == sender and v.subject == "Lieferung"
    assert v.note in ("Zur Info", "Bitte ablegen")
    assert first_body in v.body_html and "Betreff" not in v.body_html


def test_plain_text_table_is_monospace():
    from app.mailview_pdf import text_to_html
    out = text_to_html("Hallo\n\nPos   Artikel        Preis\n1     Toner          89,90\n2     Papier         12,00",
                       "")
    assert 'class="m2p-pre"' in out and "<p>Hallo</p>" in out


def test_processor_does_not_print_shown_logo_twice(env):
    cfg, db, submitted, _ = env()
    _handle(Processor(cfg, db, LOG), td.mail_forward_invoice_gmail(ALICE, "h2"))
    assert [t for t, _ in submitted] == ["E-Mail: Rechnung RE-2026-4711 [h2]", "h2_RE-2026-4711.pdf"]


def test_wide_table_is_fitted_to_the_page(tmp_path):
    from app.mailview import MailView
    cells = "".join(f"<th>Spalte {i}</th>" for i in range(1, 11))
    row = "".join(f"<td>{i * 1234},56 €</td>" for i in range(1, 11))
    v = MailView(subject="Breit", sender="shop@x.example", to="a@b.example",
                 body_html=f'<table width="900" border="1"><tr>{cells}</tr>' + f"<tr>{row}</tr>" * 5 + "</table>")
    text = PdfReader(render_pdf(v, str(tmp_path / "w.pdf"))).pages[0].extract_text()
    assert "Spalte 10" in text
    # last column fully on the page, amounts not wrapped
    assert any(ln.strip().endswith("12340,56 €") and "1234,56 €" in ln for ln in text.splitlines())
    assert "Breit" in text and "Von" in text
