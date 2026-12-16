"""End-to-end checks for read/old mails, the mail view and settings changed in
the web UI, against the simulated environment (docker-compose.test.yml).

    docker compose -f docker-compose.test.yml up -d --build
    python tests/e2e/run_e2e_mailview.py

Report: test-output/e2e-mailview.md, mail view printouts are copied to
test-output/mailview-samples/.
"""
from __future__ import annotations

import imaplib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import printer_mode  # noqa: E402
import run_e2e as e  # noqa: E402
import testdata as td  # noqa: E402

UI = f"http://{e.HOST}:6350"
SAMPLES = e.OUT / "mailview-samples"
rows: list[dict] = []


def check(cid: str, title: str, expected: str, ok: bool, actual: str) -> None:
    rows.append({"id": cid, "title": title, "expected": expected, "actual": actual, "ok": ok})
    print(f"{'OK  ' if ok else 'FAIL'} {cid} {title}: {actual}")


def new_outputs(before: set[str], expect: int, timeout: float = 60) -> list[str]:
    """Wait until `expect` new PDFs appeared (or timeout), then let things settle."""
    start = time.time()
    while time.time() - start < timeout:
        if len(e.outputs() - before) >= expect and e.print_inbox_state()["unseen"] == 0:
            break
        time.sleep(2)
    time.sleep(8)  # catch unexpected extra printouts and the confirmation
    return sorted(e.outputs() - before)


def confirmations(tag: str, user: str = e.ALICE) -> list[dict]:
    return [m for m in e.fetch_all(user) if f"[{tag}]" in m["subject"] + m["html"] + m["text"]]


def append(raw: bytes, flags: str) -> None:
    c = e.imap(td.PRINT_ADDR)
    c.append("INBOX", flags, imaplib.Time2Internaldate(time.time()), raw)
    c.logout()


def restore_unread(tag: str) -> int:
    """User drags a handled mail back into the inbox and marks it unread."""
    c = e.imap(td.PRINT_ADDR)
    c.select("Printed")
    _, data = c.uid("search", None, "SUBJECT", f'"[{tag}]"')
    uids = data[0].split()
    for uid in uids:
        c.uid("copy", uid, "INBOX")
    c.select("INBOX")
    _, data = c.uid("search", None, "SUBJECT", f'"[{tag}]"')
    for uid in data[0].split():
        c.uid("store", uid, "-FLAGS", r"(\Seen)")
    c.logout()
    return len(uids)


def delete_everything() -> None:
    c = e.imap(td.PRINT_ADDR)
    for folder in ("INBOX", "Printed", "Failed"):
        if c.select(folder)[0] == "OK":
            c.store("1:*", "+FLAGS", r"(\Deleted)")
            c.expunge()
    c.logout()


def ui_settings(body: dict) -> dict:
    req = urllib.request.Request(f"{UI}/api/settings", data=json.dumps(body).encode(), method="POST", headers={
        "Content-Type": "application/json", "X-Requested-With": "mail2print"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


RENDER_IN_CONTAINER = (
    "import sys, email, tempfile\n"
    "from app.config import load_config\nfrom app.mime_parse import parse_mail\n"
    "from app.mailview import build_view\nfrom app.mailview_pdf import render_pdf\n"
    "raw = sys.stdin.buffer.read(); msg = email.message_from_bytes(raw); cfg = load_config()\n"
    "v = build_view(msg, parse_mail(msg, raw, cfg).attachments, sys.argv[1], 'de', True)\n"
    "p = tempfile.mktemp(suffix='.pdf'); render_pdf(v, p, 'de')\n"
    "sys.stdout.buffer.write(open(p, 'rb').read())\n")


def container_text(msg, keyword: str = "#mail") -> str:
    """Text of the mail view PDF as the running container renders it (fonts,
    Pango and WeasyPrint of the image). The printed copy from cups-pdf cannot
    be used for this: its Ghostscript step turns the fonts into Type 3 glyphs
    without text."""
    import io

    from pypdf import PdfReader
    res = subprocess.run(printer_mode.COMPOSE + ["exec", "-T", "mail2print", "python", "-c", RENDER_IN_CONTAINER,
                                                 keyword], input=msg.as_bytes(), capture_output=True)
    if res.returncode != 0 or not res.stdout.startswith(b"%PDF"):
        return f"[render failed: {res.stderr.decode(errors='replace')[-300:]}]"
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(res.stdout)).pages)


def texts(files: list[str]) -> list[str]:
    return [e.pdf_text(e.PRINTED / f) for f in files]


def keep_sample(files: list[str], name: str) -> None:
    for f in files:
        if "E-Mail" in f or "Email" in f or f.startswith("E-Mail"):
            shutil.copy(e.PRINTED / f, SAMPLES / name)
            return
    for f, t in zip(files, texts(files), strict=True):
        if "Seite 1 von" in t:
            shutil.copy(e.PRINTED / f, SAMPLES / name)
            return


def main() -> int:
    e.purge_mail()
    printer_mode.set_mode("pdf")
    e.prepare_output_dir()
    SAMPLES.mkdir(parents=True, exist_ok=True)
    try:
        ui_settings({"reset": ["MAILVIEW_KEYWORD", "MAILVIEW_ATTACHMENTS"]})
    except OSError as exc:
        print(f"web UI not reachable at {UI}: {exc}")
        return 2
    time.sleep(7)

    # ── Q1: read / old mails ────────────────────────────────────────────────
    before = e.outputs()
    append(td.mail_pdfs(e.ALICE, "r1", 1).as_bytes(), r"(\Seen)")
    out = new_outputs(before, 1, timeout=20)
    st = e.print_inbox_state()
    check("r1", "Bereits gelesene Mail im Posteingang", "wird ignoriert: kein Druck, keine Antwort",
          not out and not confirmations("r1"), f"{len(out)} Ausdruck(e), {len(confirmations('r1'))} Antwort(en), "
          f"Posteingang {st['inbox']} Mail(s), davon {st['unseen']} ungelesen")

    before = e.outputs()
    e.send(td.mail_pdfs(e.ALICE, "r2", 1))
    out = new_outputs(before, 1)
    printed_once = len(out) == 1
    subprocess.run(printer_mode.COMPOSE + ["restart", "mail2print"], capture_output=True, check=True)
    time.sleep(20)
    out2 = new_outputs(before | set(out), 1, timeout=20)
    check("r2", "Neustart des Dienstes nach dem Drucken", "kein zweiter Ausdruck",
          printed_once and not out2 and len(confirmations("r2")) == 1,
          f"vor Neustart {len(out)} Ausdruck, nach Neustart {len(out2)}, {len(confirmations('r2'))} Antwort(en)")

    before = e.outputs()
    moved = restore_unread("r2")
    out = new_outputs(before, 1, timeout=25)
    st = e.print_inbox_state()
    check("r3", "Gedruckte Mail zurück in den Posteingang + als ungelesen markiert",
          "Duplikat erkannt (Message-ID): kein Druck, keine zweite Antwort",
          moved == 1 and not out and len(confirmations("r2")) == 1 and st["unseen"] == 0,
          f"{moved} Mail zurückgelegt, {len(out)} Ausdruck(e), {len(confirmations('r2'))} Antwort(en) gesamt, "
          f"danach {st['unseen']} ungelesen")

    before = e.outputs()
    delete_everything()
    e.send(td.mail_pdfs(e.ALICE, "r4", 1))
    out = new_outputs(before, 1)
    check("r4", "Alle Mails gelöscht, danach neue Mail", "nur die neue Mail wird gedruckt",
          len(out) == 1 and all("M2P-r4" in t for t in texts(out)), f"{len(out)} Ausdruck(e): {out}")

    # ── mail view ───────────────────────────────────────────────────────────
    cases = [
        ("m1", "Gmail-Weiterleitung inline + PDF, Betreff mit #mail", td.mail_forward_inline(e.ALICE, "m1"), 2,
         ["Sabine Berger", "Angebot Wartung [m1]", "Hinweis von", "Bitte bis Freitag", "Seite 1 von 1"],
         "mailansicht-gmail-weiterleitung.pdf"),
        ("m2", "Outlook-HTML-Weiterleitung ohne Anhang", td.mail_forward_outlook_html(e.ALICE, "m2"), 1,
         ["Buchhaltung Muster AG", "Rechnung 4711 [m2]", "Betrag: 980,00 €"], "mailansicht-outlook-html.pdf"),
        ("m3", "Als Anhang weitergeleitet (.eml mit PDF)", td.mail_forward_attachment(e.ALICE, "m3"), 2,
         ["Lieferschein [m3]", "lager@example.test", "Zur Ablage."], "mailansicht-als-anhang.pdf"),
        ("m6", "HTML-Rechnung (Tabelle, Logo, Angriffs-CSS) per Gmail weitergeleitet",
         td.mail_forward_invoice_gmail(e.ALICE, "m6"), 2,
         ["Gesamtbetrag", "2.073,10", "Wartungspauschale Q1/2027", "Einzelpreis", "Rechnung RE-2026-4711 [m6]",
          "Buchhaltung Lieferant"], "mailansicht-html-rechnung.pdf"),
        ("m5", "Eigene Mail (nicht weitergeleitet) mit #mail", td.mail_direct(e.BOB, "m5"), 1,
         ["Notiz für das Meeting [m5]", "bob@example.test", "Druckerwartung"], "mailansicht-direkt.pdf"),
    ]
    for cid, title, msg, n, needles, sample in cases:
        before = e.outputs()
        e.send(msg)
        out = new_outputs(before, n)
        joined = container_text(msg)
        missing = [x for x in needles if x not in joined]
        sender = e.BOB if cid == "m5" else e.ALICE
        conf = confirmations(cid, sender)
        lists_view = any("E-Mail:" in m["html"] for m in conf)
        keep_sample(out, sample)
        check(cid, title, f"{n} Ausdruck(e) inkl. Mailansicht, 1 Bestätigung",
              len(out) == n and not missing and len(conf) == 1 and lists_view,
              f"{len(out)} Ausdruck(e), {len(conf)} Bestätigung(en)"
              + (f", fehlt im PDF: {missing}" if missing else "") + ("" if lists_view else ", Mailansicht fehlt"))

    before = e.outputs()
    e.send(td.mail_forward_inline(e.MALLORY, "m4"))
    out = new_outputs(before, 1, timeout=20)
    check("m4", "Fremder Absender mit #mail", "nichts gedruckt, keine Antwort",
          not out and not confirmations("m4", e.MALLORY), f"{len(out)} Ausdruck(e)")

    # ── settings changed in the web UI while running ────────────────────────
    res = ui_settings({"values": {"MAILVIEW_KEYWORD": "[druck]", "MAILVIEW_ATTACHMENTS": False}})
    time.sleep(8)  # worker picks it up before its next poll (SLEEP_TIME=5)
    before = e.outputs()
    e.send(td.mail_forward_inline(e.ALICE, "u1", keyword="[DRUCK]"))
    out = new_outputs(before, 1)
    conf = confirmations("u1")
    only_view = len(out) == 1 and out[0].startswith("E-Mail")
    noted = any("Nur der Mailtext wurde gedruckt" in m["html"] for m in conf)
    check("u1", "Web-UI: Stichwort auf [druck], Anhänge aus (ohne Neustart)",
          "nur Mailansicht gedruckt, Anhang als übersprungen gemeldet",
          only_view and noted and res.get("ok"), f"{len(out)} Ausdruck(e), Hinweis in Bestätigung: {noted}")

    before = e.outputs()
    e.send(td.mail_forward_inline(e.ALICE, "u2", keyword="#mail"))
    out = new_outputs(before, 1)
    check("u2", "Altes Stichwort #mail nach der Änderung", "nur der PDF-Anhang wird gedruckt",
          len(out) == 1 and "M2P-u2-angebot" in " ".join(texts(out)), f"{len(out)} Ausdruck(e)")
    ui_settings({"reset": ["MAILVIEW_KEYWORD", "MAILVIEW_ATTACHMENTS"]})

    log = subprocess.run(printer_mode.COMPOSE + ["logs", "--no-log-prefix", "mail2print"], capture_output=True,
                         text=True).stdout
    check("u3", "Worker-Log meldet das Neuladen", "\"Settings reloaded from the web UI\"",
          "Settings reloaded from the web UI" in log,
          next((ln.strip() for ln in reversed(log.splitlines()) if "Settings reloaded" in ln), "nicht gefunden")[-120:])

    md = ["# E2E: gelesene Mails, Mailansicht, Web-UI-Einstellungen", "", f"Zeit: {time.strftime('%Y-%m-%d %H:%M')}",
          "", "| # | Fall | Erwartet | Tatsächlich | OK |", "|---|---|---|---|---|"]
    md += [f"| {r['id']} | {r['title']} | {r['expected']} | {r['actual']} | {'✅' if r['ok'] else '❌'} |"
           for r in rows]
    (e.OUT / "e2e-mailview.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
