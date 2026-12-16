<div align="center">

# 🖨️ mail2print

**Send an email, get paper.**<br>
mail2print watches a mailbox, prints the attachments – or the mail itself – and tells you what happened.

[![CI](https://github.com/TillitschScHocK/mail2print/actions/workflows/ci.yml/badge.svg)](https://github.com/TillitschScHocK/mail2print/actions/workflows/ci.yml)
![Docker](https://img.shields.io/badge/docker-compose-2496ED?logo=docker&logoColor=white)
![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![CUPS](https://img.shields.io/badge/print-CUPS%20%7C%20AirPrint-4c1)

[Quick start](#quick-start) · [How to use it](#how-to-use-it) · [Settings](#settings) · [FAQ](#faq) · [Full reference](docs/GUIDE.md)

<img src="docs/images/dashboard.png" alt="mail2print dashboard" width="850">

</div>

## ✨ What it does

```mermaid
flowchart LR
    A["📧 You send or forward<br>a mail to print@…"] --> B["🤖 mail2print<br>checks the inbox"]
    B --> C["🖨️ Your printer<br>(via CUPS)"]
    B --> D["✅ Confirmation mail<br>printed / failed / skipped"]
```

- 📎 **Prints attachments** – PDF, images, and Word / Excel / PowerPoint / OpenDocument files.
- 📨 **Prints the mail itself** – put `#mail` in the subject and you get a clean, office-ready page of the
  *original* mail: sender, recipients, date, subject, text, tables and logos. Invoices look like they do in Gmail.
- ✅ **Real feedback** – one confirmation per mail that says what actually happened at the printer,
  not just "sent".
- 🔒 **Only for you** – allowlist of senders, optional DKIM/SPF/DMARC check, size and rate limits.
- 🖥️ **Web UI** – dashboard, job history, live log, template editor, and settings you can change in the
  browser without a restart.
- 🧠 **Never prints twice** – read mails, restarts or mails moved back into the inbox don't cause reprints.

<a id="quick-start"></a>
## 🚀 Quick start

**You need:** a Linux machine with Docker, a printer on your network, and a mailbox just for printing
(e.g. `print@yourdomain.com` or a new Gmail address).

**1. Download and create your config**

```bash
git clone https://github.com/TillitschScHocK/mail2print.git
cd mail2print
cp .env.example .env
```

**2. Fill in these values in `.env`** – that's all you need to get going:

| Setting | What to put in | Example |
|---|---|---|
| `CUPS_ADMIN_PASSWORD` | A password for the printer admin page (you choose it) | `S3cure-Print!` |
| `IMAP_SERVER` | Incoming mail server of the print mailbox | `imap.gmail.com` |
| `SMTP_SERVER` | Outgoing mail server (for the confirmations) | `smtp.gmail.com` |
| `EMAIL_ACCOUNT` | The print mailbox address | `print@yourdomain.com` |
| `EMAIL_PASSWORD` / `SMTP_PASSWORD` | Its password (Gmail & co.: an **app password**) | `abcd efgh ijkl mnop` |
| `SMTP_USERNAME` / `FROM_ADDRESS` | Usually the same mailbox address | `print@yourdomain.com` |
| `ALLOWED_SENDERS` | Who may print: addresses or whole domains, comma separated | `me@gmail.com, @mycompany.com` |

> [!TIP]
> Leave `PRINTER_NAME` as it is for now – you can pick your printer from a list in the web UI in step 4.

**3. Start it**

```bash
docker compose up -d --build
```

**4. Add your printer**

1. Open CUPS at `http://<server-ip>:631` → *Administration* → *Add Printer*, log in with `admin` and your
   `CUPS_ADMIN_PASSWORD`, and pick your printer (network printers usually show up on their own).
2. Open mail2print at `http://<server-ip>:635` → *Settings* → choose the printer under `PRINTER_NAME` →
   *Save changes*.

**5. Test it** 🎉 – send a PDF from an allowed address to your print mailbox. Within a minute it's on paper and
a confirmation is in your inbox.

<a id="how-to-use-it"></a>
## 📬 How to use it

| You send… | mail2print prints… |
|---|---|
| a mail with attachments | every attachment |
| a forwarded mail with **`#mail`** in the subject | a clean page of the **original** mail, then its attachments |
| your own mail with **`#mail`** in the subject | a clean page of that mail |
| a mail from an address not in `ALLOWED_SENDERS` | nothing (and no reply, so spammers learn nothing) |

<table>
<tr>
<td width="50%" valign="top">

**Mail view (`#mail`)**

Just hit *Forward*, add `#mail` to the subject and send it to the print address. The printout shows the
sender, recipients and date of the **original** mail – not your forward. Your own lines above the forwarded part
appear as a short note. HTML mails keep their layout: tables, columns, colours, logos.

Works with Gmail, Outlook, Thunderbird, Apple Mail and others (also as *forward as attachment*).
Signature logos are not printed twice, scripts are removed and nothing is loaded from the internet unless you allow it.

📄 Example PDFs (German): [mail](docs/beispiel-mailansicht.pdf) · [invoice](docs/beispiel-mailansicht-rechnung.pdf)

</td>
<td width="50%"><img src="docs/images/mailview.png" alt="Mail view printout of a forwarded invoice"></td>
</tr>
</table>

<a id="settings"></a>
## ⚙️ Settings

Most settings can be changed **in the web UI** (*Settings*) and take effect without a restart. They are stored
in `mail2print/data/settings.json` and win over `.env` – the UI marks them with **UI** and has a *reset* button.
Passwords and server addresses stay in `.env`.

<img src="docs/images/settings.png" alt="Settings page of the web UI" width="850">

These are the ones you'll actually care about (✏️ = can be changed in the web UI):

#### 🖨️ Printing

| Setting | Default | What it does |
|---|---|---|
| `PRINTER_NAME` ✏️ | – | The CUPS printer to use |
| `ALLOWED_ATTACHMENT_TYPES` ✏️ | `pdf,docx,png,jpg,jpeg` | Which file types get printed – add `xlsx`, `pptx`, `odt`, … if you need them |
| `MAX_ATTACHMENT_MB` ✏️ | `25` | Bigger files are skipped (`0` = no limit) |
| `PRINT_TIMEOUT` ✏️ | `300` | Seconds to wait for the printer before reporting *status unknown* |

#### 📨 Mail view

| Setting | Default | What it does |
|---|---|---|
| `MAILVIEW_KEYWORD` ✏️ | `#mail` | Word in the subject that prints the mail itself (empty = off) |
| `MAILVIEW_ATTACHMENTS` ✏️ | `true` | Also print the attachments of such a mail |
| `MAILVIEW_LANG` ✏️ | `auto` | Language of the printout: `auto`, `de`, `en`, `es` |
| `MAILVIEW_REMOTE_IMAGES` ✏️ | `false` | Load pictures from the internet (shop logos in newsletters) |

#### 🔒 Who may print

| Setting | Default | What it does |
|---|---|---|
| `ALLOWED_SENDERS` ✏️ | – | Addresses or `@domains` allowed to print. **Empty = nobody prints.** |
| `REQUIRE_SENDER_AUTH` ✏️ | `false` | Only accept mails that passed DKIM/SPF/DMARC (stops faked senders) |
| `MAX_JOBS_PER_SENDER_PER_HOUR` ✏️ | `0` | Rate limit per sender (`0` = off) |
| `WEBUI_PASSWORD` | – | Password for the web UI – **set it** if others are on your network |

#### 📧 Mailbox & confirmations

| Setting | Default | What it does |
|---|---|---|
| `IMAP_SECURITY` / `IMAP_PORT` | `ssl` / `993` | Connection to the mail server (`ssl`, `starttls`, `none`) |
| `IMAP_PRINTED_FOLDER` ✏️ | – | Move handled mails to this folder (e.g. `Printed`) instead of just marking them read |
| `CONFIRM_TEMPLATE` | `default_en.j2` | Language/style of the confirmation: `default_de.j2`, `default_en.j2`, `default_es.j2`, `fancy.j2` – editable in the web UI |
| `ADMIN_EMAIL` ✏️ | – | Gets a technical report when something fails |
| `NOTIFY_WEBHOOK_URL` ✏️ | – | Webhook on problems (Home Assistant, ntfy, …) |
| `SLEEP_TIME` ✏️ | `60` | How often the inbox is checked, in seconds |
| `TZ` | `Europe/Berlin` | Your time zone |

<details>
<summary><b>All other settings</b></summary>

See the [full list of environment variables](docs/GUIDE.md#environment-variables) – limits for images,
office file conversion, log rotation, user IDs, SMTP details and more. The defaults are fine for almost everyone.

</details>

<a id="faq"></a>
## ❓ FAQ

<details>
<summary><b>Nothing gets printed</b></summary>

1. Is the sender in `ALLOWED_SENDERS`? Otherwise the log says `sender not in ALLOWED_SENDERS` (or `Refusing to process mail` when the list is empty).
2. Does the printer exist in CUPS and match `PRINTER_NAME`? Check with `docker exec cups lpstat -p` or on the
   web UI's *Settings* page, which shows the printer status.
3. Have a look at *Live Logs* in the web UI or run `docker compose logs -f mail2print`.

</details>

<details>
<summary><b>Gmail / Outlook won't let mail2print log in</b></summary>

Most providers don't allow your normal password for IMAP. Turn on 2-factor authentication and create an
**app password** (Gmail: *Google Account → Security → 2-Step Verification → App passwords*), then use it for `EMAIL_PASSWORD` and
`SMTP_PASSWORD`.

</details>

<details>
<summary><b>Will it print old or already read mails?</b></summary>

No. Only **unread** mails are processed, and every printed mail is remembered. Restarting, deleting mails or
marking an old mail as unread again does not print anything twice. To print something again, just send it
again.

</details>

<details>
<summary><b>The confirmation says "status unknown"</b></summary>

The printer didn't finish the job within `PRINT_TIMEOUT` seconds – it's probably off, offline or out of paper.
The job stays in the queue and prints once the printer is back. Raise `PRINT_TIMEOUT` for very large jobs.

</details>

<details>
<summary><b>Can I print Word, Excel or PowerPoint files?</b></summary>

Yes, they are converted to PDF with LibreOffice inside the container. Add the extensions to
`ALLOWED_ATTACHMENT_TYPES` (e.g. `pdf,docx,xlsx,pptx,odt,png,jpg,jpeg`). Don't need it? Set
`INSTALL_LIBREOFFICE=false` in `.env` for a ~640 MB smaller image.

</details>

<details>
<summary><b>How do I update?</b></summary>

```bash
git pull
docker compose build --pull
docker compose up -d
```

Your settings, history and templates are kept. Run `docker compose build --pull --no-cache` about once a month
to also get the latest security updates for the operating system inside the containers.

</details>

<details>
<summary><b>Docker Desktop on Windows / macOS?</b></summary>

The main stack uses the host network and needs Linux. To try mail2print on Docker Desktop, use the test
environment with a fake mail server and a PDF printer: see [Test environment](docs/GUIDE.md#test-environment).

</details>

## 🧩 What's in the box

| Service | Purpose |
|---|---|
| `mail2print` | Reads the mailbox, prints, sends confirmations, web UI on port **635** |
| `cups` | Print server with web admin on port **631** |
| `avahi` | Makes the printers visible on your network (AirPrint) |

More details – how the mail view works, what "printed" means for different printers, confirmation templates,
security notes, tests and troubleshooting – are in the **[full reference](docs/GUIDE.md)**.
