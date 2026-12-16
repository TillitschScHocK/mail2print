"""Central configuration, read once from environment variables.

Both processes (mail worker and web UI) use this module so that defaults and
validation live in one place.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Mapping

DEFAULT_TEMPLATE = "default_en.j2"
SETTINGS_FILE = "settings.json"

# Settings that may be changed in the web UI. They are stored in
# <DATA_DIR>/settings.json and take precedence over the environment.
# Credentials and connection settings stay in .env on purpose.
# key -> (type, group, description); type: str | int | bool | list | choice:a/b/c
EDITABLE_SETTINGS: dict[str, tuple[str, str, str]] = {
    "PRINTER_NAME": ("str", "Printing", "CUPS queue that receives the jobs"),
    "PRINT_TIMEOUT": ("int", "Printing", "Seconds to wait for a final job state"),
    "ALLOWED_ATTACHMENT_TYPES": ("list", "Printing", "Printable file extensions"),
    "MAX_ATTACHMENT_MB": ("int", "Printing", "Larger files are skipped (0 = no limit)"),
    "MAX_ATTACHMENTS_PER_MAIL": ("int", "Printing", "Further files are skipped (0 = no limit)"),
    "MAX_JOBS_PER_SENDER_PER_HOUR": ("int", "Printing", "Rate limit per sender (0 = off)"),
    "INLINE_IMAGE_MAX_KB": ("int", "Printing", "Embedded images below this size count as signature"),
    "MIN_IMAGE_KB": ("int", "Printing", "Skip any image smaller than this (0 = off)"),
    "MAILVIEW_KEYWORD": ("str", "Mail view", "Subject keyword that prints the mail text (empty = off)"),
    "MAILVIEW_ATTACHMENTS": ("bool", "Mail view", "Also print the attachments of such a mail"),
    "MAILVIEW_LANG": ("choice:auto/de/en/es", "Mail view", "Language of the printout (auto = like the template)"),
    "MAILVIEW_REMOTE_IMAGES": ("bool", "Mail view", "Load images from the internet (logos in newsletters/invoices)"),
    "ALLOWED_SENDERS": ("list", "Security", "Addresses or @domains that may print"),
    "ALLOW_ALL_SENDERS": ("bool", "Security", "With an empty list: print for everyone"),
    "REQUIRE_SENDER_AUTH": ("bool", "Security", "Require DMARC/DKIM/SPF pass"),
    "TRUSTED_AUTHSERV_ID": ("str", "Security", "authserv-id of your provider"),
    "SLEEP_TIME": ("int", "Mailbox", "Poll interval in seconds"),
    "IMAP_PRINTED_FOLDER": ("str", "Mailbox", "Move handled mails here (empty = keep, mark read)"),
    "IMAP_FAILED_FOLDER": ("str", "Mailbox", "Move rejected mails here"),
    "CONFIRM_SUBJECT": ("str", "Notifications", "Fixed subject prefix (empty = from template)"),
    "SEND_NO_ATTACHMENT_NOTICE": ("bool", "Notifications", "Reply when nothing printable was found"),
    "ADMIN_EMAIL": ("str", "Notifications", "Receives a report on failed jobs"),
    "NOTIFY_WEBHOOK_URL": ("str", "Notifications", "JSON POST on failed jobs"),
    "JOB_HISTORY_DAYS": ("int", "Notifications", "Job history retention in days"),
}


def settings_path(data_dir: str) -> str:
    return os.path.join(data_dir, SETTINGS_FILE)


def read_overrides(data_dir: str) -> dict[str, str]:
    """Values saved in the web UI (only known keys, all as strings)."""
    try:
        with open(settings_path(data_dir), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: "" if v is None else str(v) for k, v in data.items() if k in EDITABLE_SETTINGS}


def write_overrides(data_dir: str, values: dict[str, str]) -> None:
    os.makedirs(data_dir, exist_ok=True)
    path = settings_path(data_dir)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in values.items() if k in EDITABLE_SETTINGS}, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def settings_mtime(data_dir: str) -> float:
    try:
        return os.stat(settings_path(data_dir)).st_mtime
    except OSError:
        return 0.0


class ConfigError(ValueError):
    pass


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _list(value: str | None) -> list[str]:
    return [x.strip().lower() for x in (value or "").split(",") if x.strip()]


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


@dataclass
class Config:
    # paths
    data_dir: str = "/app/data"
    log_dir: str = "/app/logs"
    templates_dir: str = "/app/templates"
    # IMAP
    imap_server: str = ""
    imap_port: int = 993
    imap_security: str = "ssl"            # ssl | starttls | none
    email_account: str = ""
    email_password: str = ""
    imap_folder: str = "INBOX"
    imap_printed_folder: str = ""         # move processed mails here (empty: keep, mark \Seen)
    imap_failed_folder: str = ""          # move rejected/broken mails here (empty: keep, mark \Seen + \Flagged)
    sleep_time: int = 60
    # SMTP
    smtp_server: str = ""
    smtp_port: int = 587
    smtp_security: str = "starttls"       # starttls | ssl | none
    smtp_tls_verify: bool = True
    smtp_username: str = ""
    smtp_password: str = ""
    from_address: str = ""
    confirm_subject: str = ""             # empty: subject comes from the template
    confirm_template: str = DEFAULT_TEMPLATE
    admin_email: str = ""
    send_no_attachment_notice: bool = True
    # printing
    printer_name: str = ""
    cups_server: str = ""
    print_timeout: int = 300
    status_poll_interval: float = 3.0
    allowed_types: list[str] = field(default_factory=lambda: ["pdf", "png", "jpg", "jpeg", "docx"])
    office_types: list[str] = field(default_factory=lambda: ["doc", "docx", "odt", "rtf", "xls", "xlsx", "ods",
                                                            "ppt", "pptx", "odp"])
    office_convert: str = "auto"          # auto | on | off
    convert_timeout: int = 120
    max_attachment_mb: int = 25
    max_attachments_per_mail: int = 20
    max_jobs_per_sender_per_hour: int = 0  # 0 = unlimited
    # mail view: print the mail text when the subject contains the keyword
    mailview_keyword: str = ""            # empty = feature off
    mailview_attachments: bool = True     # also print the attachments
    mailview_lang: str = "auto"           # auto | de | en | es
    mailview_remote_images: bool = False  # load http(s) images of the mail (public hosts only)
    inline_image_max_kb: int = 200        # cid-referenced images smaller than this are treated as signature
    min_image_kb: int = 0                 # drop any image attachment smaller than this (0 = off)
    # security
    allowed_senders: list[str] = field(default_factory=list)
    allow_all_senders: bool = False
    require_sender_auth: bool = False
    trusted_authserv_id: str = ""
    # misc
    job_history_days: int = 365
    webhook_url: str = ""
    webui_port: int = 635
    webui_username: str = ""
    webui_password: str = ""
    warnings: list[str] = field(default_factory=list)
    overridden: list[str] = field(default_factory=list)   # keys set in the web UI

    @property
    def db_path(self) -> str:
        return os.path.join(self.data_dir, "mail2print.db")

    @property
    def heartbeat_file(self) -> str:
        return os.path.join(self.data_dir, "heartbeat")

    @property
    def active_template_file(self) -> str:
        return os.path.join(self.data_dir, "active_template.txt")

    @property
    def log_file(self) -> str:
        return os.path.join(self.log_dir, "email2print.log")

    def sender_allowed(self, addr: str) -> bool:
        if not self.allowed_senders:
            return self.allow_all_senders
        return self.sender_listed(addr)

    def sender_listed(self, addr: str) -> bool:
        """Sender is named in ALLOWED_SENDERS (ALLOW_ALL_SENDERS does not count)."""
        addr = (addr or "").lower()
        domain = addr.rsplit("@", 1)[-1] if "@" in addr else ""
        for entry in self.allowed_senders:
            if entry == addr:
                return True
            # "@example.com" allows a whole domain
            if entry.startswith("@") and domain == entry[1:]:
                return True
        return False


def load_config(env: Mapping[str, str] | None = None, *, require_mail: bool = True,
                overrides: bool = True) -> Config:
    env = os.environ if env is None else env
    data_dir = (env.get("DATA_DIR") or Config.data_dir).strip()
    saved = read_overrides(data_dir) if overrides else {}
    if saved:
        env = {**env, **saved}
    g = lambda name, default="": (env.get(name) or default).strip()  # noqa: E731

    c = Config()
    c.data_dir = g("DATA_DIR", c.data_dir)
    c.log_dir = g("LOG_DIR", c.log_dir)
    c.templates_dir = g("TEMPLATES_DIR", c.templates_dir)

    c.imap_server = g("IMAP_SERVER")
    c.imap_port = _int(env, "IMAP_PORT", 993)
    c.imap_security = g("IMAP_SECURITY", "ssl").lower()
    c.email_account = g("EMAIL_ACCOUNT")
    c.email_password = env.get("EMAIL_PASSWORD") or ""
    c.imap_folder = g("IMAP_FOLDER", "INBOX")
    c.imap_printed_folder = g("IMAP_PRINTED_FOLDER")
    c.imap_failed_folder = g("IMAP_FAILED_FOLDER")
    c.sleep_time = max(5, _int(env, "SLEEP_TIME", 60))

    c.smtp_server = g("SMTP_SERVER")
    c.smtp_port = _int(env, "SMTP_PORT", 587)
    c.smtp_security = g("SMTP_SECURITY", "ssl" if c.smtp_port == 465 else "starttls").lower()
    c.smtp_tls_verify = _bool(env.get("SMTP_TLS_VERIFY"), default=True)
    c.smtp_username = g("SMTP_USERNAME") or c.email_account
    c.smtp_password = env.get("SMTP_PASSWORD") or c.email_password
    c.from_address = g("FROM_ADDRESS") or c.email_account
    c.confirm_subject = g("CONFIRM_SUBJECT")
    c.confirm_template = g("CONFIRM_TEMPLATE", DEFAULT_TEMPLATE)
    c.admin_email = g("ADMIN_EMAIL")
    c.send_no_attachment_notice = _bool(env.get("SEND_NO_ATTACHMENT_NOTICE"), True)

    c.printer_name = g("PRINTER_NAME")
    c.cups_server = g("CUPS_SERVER")
    c.print_timeout = max(5, _int(env, "PRINT_TIMEOUT", 300))
    if env.get("ALLOWED_ATTACHMENT_TYPES") is not None and env.get("ALLOWED_ATTACHMENT_TYPES").strip():
        c.allowed_types = [x.lstrip(".") for x in _list(env.get("ALLOWED_ATTACHMENT_TYPES"))]
    c.office_convert = g("OFFICE_CONVERT", "auto").lower()
    c.convert_timeout = _int(env, "CONVERT_TIMEOUT", 120)
    c.max_attachment_mb = _int(env, "MAX_ATTACHMENT_MB", 25)
    c.max_attachments_per_mail = _int(env, "MAX_ATTACHMENTS_PER_MAIL", 20)
    c.max_jobs_per_sender_per_hour = _int(env, "MAX_JOBS_PER_SENDER_PER_HOUR", 0)
    c.mailview_keyword = g("MAILVIEW_KEYWORD")
    c.mailview_attachments = _bool(env.get("MAILVIEW_ATTACHMENTS"), True)
    c.mailview_lang = g("MAILVIEW_LANG", "auto").lower()
    c.mailview_remote_images = _bool(env.get("MAILVIEW_REMOTE_IMAGES"), False)
    c.inline_image_max_kb = _int(env, "INLINE_IMAGE_MAX_KB", 200)
    c.min_image_kb = _int(env, "MIN_IMAGE_KB", 0)

    # ALLOWED_SENDERS is the new name; ALLOWED_RECIPIENTS stays as fallback.
    if (env.get("ALLOWED_SENDERS") or "").strip():
        c.allowed_senders = _list(env.get("ALLOWED_SENDERS"))
    elif (env.get("ALLOWED_RECIPIENTS") or "").strip():
        c.allowed_senders = _list(env.get("ALLOWED_RECIPIENTS"))
        c.warnings.append("ALLOWED_RECIPIENTS is deprecated, please rename it to ALLOWED_SENDERS.")
    # Unset = compatibility with installations from before ALLOWED_SENDERS was
    # enforced: an empty list keeps printing for everyone (with a warning).
    # New installations get ALLOW_ALL_SENDERS=false from .env.example.
    c.allow_all_senders = _bool(env.get("ALLOW_ALL_SENDERS"), default=True)
    c.require_sender_auth = _bool(env.get("REQUIRE_SENDER_AUTH"))
    c.trusted_authserv_id = g("TRUSTED_AUTHSERV_ID").lower()

    c.job_history_days = _int(env, "JOB_HISTORY_DAYS", 365)
    c.webhook_url = g("NOTIFY_WEBHOOK_URL")
    c.webui_port = _int(env, "WEBUI_PORT", 635)
    c.webui_username = g("WEBUI_USERNAME", "admin")
    c.webui_password = env.get("WEBUI_PASSWORD") or ""

    if c.imap_security not in ("ssl", "starttls", "none"):
        raise ConfigError("IMAP_SECURITY must be ssl, starttls or none")
    if c.smtp_security not in ("ssl", "starttls", "none"):
        raise ConfigError("SMTP_SECURITY must be ssl, starttls or none")
    if c.office_convert not in ("auto", "on", "off"):
        raise ConfigError("OFFICE_CONVERT must be auto, on or off")
    if c.mailview_lang not in ("auto", "de", "en", "es"):
        raise ConfigError("MAILVIEW_LANG must be auto, de, en or es")
    for name in ("PRINT_TIMEOUT", "MAX_ATTACHMENT_MB", "MAX_ATTACHMENTS_PER_MAIL", "MAX_JOBS_PER_SENDER_PER_HOUR",
                 "INLINE_IMAGE_MAX_KB", "MIN_IMAGE_KB"):
        if _int(env, name, 0) < 0:
            raise ConfigError(f"{name} must not be negative")
    c.overridden = sorted(saved)

    if require_mail:
        missing = [n for n, v in (("IMAP_SERVER", c.imap_server), ("EMAIL_ACCOUNT", c.email_account),
                                   ("EMAIL_PASSWORD", c.email_password), ("PRINTER_NAME", c.printer_name)) if not v]
        if missing:
            raise ConfigError(f"Missing required env var(s): {', '.join(missing)}")

    if not c.allowed_senders:
        if c.allow_all_senders:
            c.warnings.append("SECURITY: no ALLOWED_SENDERS configured — anyone who knows the address can print "
                              "and will receive confirmations. Set ALLOWED_SENDERS (and ALLOW_ALL_SENDERS=false).")
        else:
            c.warnings.append("No ALLOWED_SENDERS configured: nothing will be printed. Set ALLOWED_SENDERS "
                              "(or ALLOW_ALL_SENDERS=true if you really want an open printer).")
    if c.require_sender_auth and not c.trusted_authserv_id:
        c.warnings.append("REQUIRE_SENDER_AUTH without TRUSTED_AUTHSERV_ID: only the topmost "
                          "Authentication-Results header is trusted.")
    return c
