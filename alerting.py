"""
alerting.py - SmartNet Diagnostic
Envoie une alerte (ntfy, mail, SMS) aux departements concernes quand une panne est detectee.

Secrets via variables d'environnement (ne jamais les commiter) :
  NTFY_SERVER (defaut https://ntfy.sh), NTFY_TOKEN (optionnel)
  SMTP_HOST, SMTP_PORT (defaut 587), SMTP_USER, SMTP_PASS, ALERT_FROM
  TWILIO_SID, TWILIO_TOKEN, TWILIO_FROM
  ALERT_DRY_RUN=1  -> n'envoie rien, affiche seulement
"""
import json
import os
import smtplib
import time
from email.message import EmailMessage

import requests

CONFIG = {
    "min_confidence": 0.5,     # en dessous, pas d'alerte automatique
    "cooldown_s": 300,         # anti-spam : meme panne + meme departement
    # panne -> departements a prevenir
    "routing": {
        "congestion":           ["reseau"],
        "perte_paquets":        ["reseau"],
        "latence_elevee":       ["reseau"],
        "panne_dns":            ["reseau", "systemes"],
        "rupture_connectivite": ["reseau", "systemes", "direction"],
    },
    "severity": {              # priorite ntfy 1..5
        "congestion": 3, "perte_paquets": 3, "latence_elevee": 3,
        "panne_dns": 4, "rupture_connectivite": 5,
    },
    # departement -> canaux et destinataires (a adapter)
    "departments": {
        "reseau": {
            "channels": ["ntfy", "email", "sms"],
            "ntfy_topic": "smartnet-reseau-CHANGE-MOI",
            "emails": ["reseau@exemple.sn"],
            "phones": ["+221770000000"],
        },
        "systemes": {
            "channels": ["ntfy", "email"],
            "ntfy_topic": "smartnet-systemes-CHANGE-MOI",
            "emails": ["systemes@exemple.sn"],
            "phones": [],
        },
        "direction": {
            "channels": ["sms"],
            "ntfy_topic": "",
            "emails": [],
            "phones": ["+221770000001"],
        },
    },
}

ACTIONS = {
    "congestion": "Identifier les flux gourmands, appliquer QoS, verifier la capacite du lien.",
    "perte_paquets": "Verifier erreurs d'interface, cables/SFP, duplex ; localiser avec mtr.",
    "latence_elevee": "Localiser le saut fautif (traceroute/mtr), verifier charge CPU et routage.",
    "panne_dns": "Verifier le service DNS (port 53), tester avec dig, basculer sur le DNS secondaire.",
    "rupture_connectivite": "Verifier l'etat des liens, routes/OSPF et ACL ; utiliser le dernier saut atteint.",
}

_last_sent = {}


LOCAL_CONFIG = "alert_config.local.json"   # fichier PRIVE (dans .gitignore) : vrais destinataires


def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load_config(path=None):
    """CONFIG par defaut, completee par alert_config.local.json (prive) puis par ALERT_CONFIG si defini."""
    cfg = json.loads(json.dumps(CONFIG))
    for p in (LOCAL_CONFIG, path or os.getenv("ALERT_CONFIG")):
        if p and os.path.exists(p):
            _merge(cfg, json.load(open(p, encoding="utf-8")))
    return cfg


def _dry():
    return os.getenv("ALERT_DRY_RUN") == "1"


def send_ntfy(topic, title, body, priority=3):
    if not topic:
        return "ignore (pas de topic)"
    if _dry():
        return f"[dry-run] ntfy -> {topic}"
    server = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    headers = {"Title": title.encode("ascii", "ignore").decode(), "Priority": str(priority), "Tags": "warning,rotating_light"}
    if os.getenv("NTFY_TOKEN"):
        headers["Authorization"] = "Bearer " + os.getenv("NTFY_TOKEN")
    r = requests.post(f"{server}/{topic}", data=body.encode("utf-8"), headers=headers, timeout=10)
    r.raise_for_status()
    return f"ntfy ok -> {topic}"


def send_email(to_list, subject, body):
    if not to_list:
        return "ignore (pas de destinataire)"
    if _dry():
        return f"[dry-run] email -> {', '.join(to_list)}"
    msg = EmailMessage()
    msg["Subject"], msg["To"] = subject, ", ".join(to_list)
    msg["From"] = os.getenv("ALERT_FROM", os.getenv("SMTP_USER", "smartnet@localhost"))
    msg.set_content(body)
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587")), timeout=15) as s:
        s.starttls()
        s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"])
        s.send_message(msg)
    return f"email ok -> {', '.join(to_list)}"


def send_sms(phones, body):
    """SMS via Twilio (API REST). Remplacer par Orange/Africa's Talking si besoin."""
    if not phones:
        return "ignore (pas de numero)"
    if _dry():
        return f"[dry-run] sms -> {', '.join(phones)}"
    sid, token, sender = os.environ["TWILIO_SID"], os.environ["TWILIO_TOKEN"], os.environ["TWILIO_FROM"]
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    for p in phones:
        r = requests.post(url, auth=(sid, token), data={"From": sender, "To": p, "Body": body[:300]}, timeout=15)
        r.raise_for_status()
    return f"sms ok -> {', '.join(phones)}"


def notify(fault, confidence, measures=None, cfg=None, force=False):
    """Alerte les departements concernes. Retourne la liste des envois (dicts)."""
    cfg = cfg or load_config()
    out = []
    if fault == "normal":
        return out
    if confidence < cfg["min_confidence"] and not force:
        return [{"departement": "-", "canal": "-", "resultat": f"pas d'alerte (confiance {confidence:.0%} < seuil)"}]

    label = fault.replace("_", " ")
    mes = ""
    if measures:
        mes = "\nMesures : " + ", ".join(f"{k}={v}" for k, v in measures.items())
    body_tpl = (f"Departement : {{dept}}\nPanne probable : {label}\nConfiance : {confidence:.1%}\n"
            f"Heure : {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"Action : {ACTIONS.get(fault, '-')}{mes}")
    sms_body = f"SmartNet: {label} ({confidence:.0%}). {ACTIONS.get(fault, '')}"

    for dept in cfg["routing"].get(fault, []):
        key = (fault, dept)
        if not force and time.time() - _last_sent.get(key, 0) < cfg["cooldown_s"]:
            out.append({"departement": dept, "canal": "-", "resultat": "ignore (anti-spam, deja alerte)"})
            continue
        d = cfg["departments"][dept]
        title = f"SmartNet [{dept}] : {label} ({confidence:.0%})"
        body = body_tpl.replace("{dept}", dept)
        for ch in d["channels"]:
            try:
                if ch == "ntfy":
                    res = send_ntfy(d.get("ntfy_topic"), title, body, cfg["severity"].get(fault, 3))
                elif ch == "email":
                    res = send_email(d.get("emails"), title, body)
                elif ch == "sms":
                    res = send_sms(d.get("phones"), sms_body)
                else:
                    res = "canal inconnu"
            except Exception as e:  # une panne d'alerte ne doit pas casser le diagnostic
                res = f"ERREUR {type(e).__name__}: {e}"
            out.append({"departement": dept, "canal": ch, "resultat": res})
        _last_sent[key] = time.time()
    return out


if __name__ == "__main__":
    os.environ.setdefault("ALERT_DRY_RUN", "1")
    for r in notify("rupture_connectivite", 0.97, {"ping_loss": 100}, force=True):
        print(r)
