"""E-Mail-Benachrichtigung (SMTP) nach jedem Import."""
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText


def send_email(cfg: dict, subject: str, html: str) -> dict:
    host = cfg.get("host")
    port = int(cfg.get("port") or 587)
    user = cfg.get("username")
    password = cfg.get("password")
    from_email = cfg.get("from_email") or user
    to_raw = cfg.get("to_emails") or ""
    recipients = [e.strip() for e in str(to_raw).replace(";", ",").split(",") if e.strip()]
    if not (host and from_email and recipients):
        return {"ok": False, "error": "SMTP unvollständig konfiguriert (Host/Absender/Empfänger)"}

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = from_email
    msg["To"] = ", ".join(recipients)
    msg.attach(MIMEText(html, "html", "utf-8"))

    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=30, context=ssl.create_default_context()) as s:
                if user:
                    s.login(user, password)
                s.sendmail(from_email, recipients, msg.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=30) as s:
                if cfg.get("use_tls", True):
                    s.starttls(context=ssl.create_default_context())
                if user:
                    s.login(user, password)
                s.sendmail(from_email, recipients, msg.as_string())
        return {"ok": True, "recipients": recipients}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def build_import_html(seller_name: str, result: dict, vehicles: list) -> str:
    rows = ""
    for v in vehicles:
        rows += (
            f"<tr>"
            f"<td style='padding:6px 10px;border-bottom:1px solid #eee'>{v.get('badge','')}</td>"
            f"<td style='padding:6px 10px;border-bottom:1px solid #eee'>{v.get('title','')}</td>"
            f"<td style='padding:6px 10px;border-bottom:1px solid #eee'>{v.get('price','')}</td>"
            f"<td style='padding:6px 10px;border-bottom:1px solid #eee;text-align:center'>{v.get('images',0)}</td>"
            f"<td style='padding:6px 10px;border-bottom:1px solid #eee;text-align:center'>{v.get('blocked',0)}</td>"
            f"<td style='padding:6px 10px;border-bottom:1px solid #eee;text-align:center'>{v.get('plates',0)}</td>"
            f"</tr>"
        )
    status = result.get("status", "?")
    color = "#1a9d54" if status == "success" else "#c0392b"
    return f"""
    <div style="font-family:Arial,sans-serif;color:#222;max-width:720px">
      <div style="background:#0b0b0b;color:#e8c874;padding:18px 22px;border-radius:10px 10px 0 0">
        <h2 style="margin:0">MR Autohaus – Import-Bericht</h2>
        <div style="color:#bbb;font-size:13px">Verkäufer: {seller_name}</div>
      </div>
      <div style="border:1px solid #eee;border-top:none;padding:18px 22px;border-radius:0 0 10px 10px">
        <p>Status: <b style="color:{color}">{status.upper()}</b> · Auslöser: {result.get('trigger','')}<br>
        Neu: <b>{result.get('added',0)}</b> · Aktualisiert: <b>{result.get('updated',0)}</b> ·
        Entfernt: <b>{result.get('removed',0)}</b> · Kennzeichen verpixelt: <b>{result.get('plates_blurred',0)}</b> ·
        Gesperrte Bilder: <b>{result.get('blocked_images',0)}</b><br>
        Dauer: {result.get('duration_sec','?')}s</p>
        <table style="border-collapse:collapse;width:100%;font-size:13px">
          <thead><tr style="background:#f6f6f6">
            <th style="padding:6px 10px;text-align:left">Aktion</th>
            <th style="padding:6px 10px;text-align:left">Fahrzeug</th>
            <th style="padding:6px 10px;text-align:left">Preis</th>
            <th style="padding:6px 10px">Bilder</th>
            <th style="padding:6px 10px">Gesperrt</th>
            <th style="padding:6px 10px">Kennz.</th>
          </tr></thead>
          <tbody>{rows or '<tr><td colspan=6 style=padding:10px>Keine Änderungen</td></tr>'}</tbody>
        </table>
        {('<p style="color:#c0392b">Fehler: ' + result.get('error','') + '</p>') if result.get('error') else ''}
      </div>
    </div>"""
