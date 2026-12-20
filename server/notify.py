"""Alert delivery channels. Each returns a short status string; failures never raise into the alert engine."""
import ipaddress
import json
import smtplib
import socket
import ssl
import urllib.parse
import urllib.request
from email.message import EmailMessage

from . import config


def send_email(to, subject, body):
    if not config.SMTP_URL:
        return "email not configured"
    u = urllib.parse.urlparse(config.SMTP_URL)
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = config.MAIL_FROM or u.username, to, subject
    msg.set_content(body)
    if u.scheme == "smtp+ssl":
        s = smtplib.SMTP_SSL(u.hostname, u.port or 465, context=ssl.create_default_context(), timeout=20)
    else:
        s = smtplib.SMTP(u.hostname, u.port or 587, timeout=20)
        s.starttls(context=ssl.create_default_context())
    with s:
        if u.username:
            s.login(urllib.parse.unquote(u.username), urllib.parse.unquote(u.password or ""))
        s.send_message(msg)
    return "sent"


def send_telegram(chat_id, text):
    if not config.TELEGRAM_BOT_TOKEN:
        return "telegram not configured"
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage", data=data, timeout=15).read()
    return "sent"


def safe_url(url):
    """Webhooks: https only, public hosts only (no SSRF into the local network)."""
    p = urllib.parse.urlparse(url or "")
    if p.scheme != "https" or not p.hostname:
        return False
    try:
        for info in socket.getaddrinfo(p.hostname, 443):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
    except socket.gaierror:
        return False
    return True


def send_webhook(url, payload):
    if not safe_url(url):
        return "blocked: webhook must be a public https URL"
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json",
                                                                                     "User-Agent": "mws-charts-alerts"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return f"HTTP {r.status}"
