"""
app.py - SmartNet Diagnostic (interface Streamlit)
Usage : streamlit run app.py
"""
import joblib
import pandas as pd
import streamlit as st

from alerting import notify

st.set_page_config(page_title="SmartNet Diagnostic", page_icon="🛰️", layout="wide")

bundle = joblib.load("model.joblib")
model, FEATURES = bundle["model"], bundle["features"]

RECO = {
    "normal": ["Aucune action requise.", "Continuer la supervision (Zabbix/SNMP)."],
    "congestion": [
        "Identifier les flux gourmands (iftop, NetFlow, SNMP ifInOctets).",
        "Mettre en place de la QoS / traffic shaping sur le lien saturé.",
        "Envisager d'augmenter la capacité du lien ou un chemin alternatif.",
    ],
    "perte_paquets": [
        "Vérifier les erreurs d'interface (ip -s link, SNMP ifInErrors).",
        "Contrôler câbles, SFP, duplex/vitesse et interférences.",
        "Tester chaque saut avec mtr pour localiser la perte.",
    ],
    "latence_elevee": [
        "Localiser le saut fautif avec traceroute / mtr.",
        "Vérifier la charge CPU des équipements et la bufferbloat (QoS).",
        "Examiner le routage : chemin sous-optimal ou lien de secours actif.",
    ],
    "panne_dns": [
        "Vérifier le service DNS (systemctl status, port 53 ouvert).",
        "Tester avec dig @serveur et un second résolveur.",
        "Basculer sur le DNS secondaire et corriger la configuration.",
    ],
    "rupture_connectivite": [
        "Vérifier l'état physique et logique des liens (ip link, show interfaces).",
        "Contrôler les routes, l'OSPF (voisinages) et les ACL/pare-feu.",
        "Remonter le traceroute jusqu'au dernier saut atteint pour isoler la panne.",
    ],
}

PRESETS = {
    "Normal": dict(ping_loss=0, rtt_min=1.5, rtt_avg=2.5, rtt_max=4, rtt_mdev=0.6,
                   tput_mbps=9.4, retrans=0, dns_ok=1, dns_ms=8, hops_reached=3),
    "Congestion": dict(ping_loss=3, rtt_min=60, rtt_avg=250, rtt_max=420, rtt_mdev=90,
                       tput_mbps=3.5, retrans=40, dns_ok=1, dns_ms=300, hops_reached=3),
    "Perte de paquets": dict(ping_loss=20, rtt_min=1.5, rtt_avg=3, rtt_max=6, rtt_mdev=1,
                             tput_mbps=1.2, retrans=60, dns_ok=1, dns_ms=15, hops_reached=3),
    "Latence élevée": dict(ping_loss=0, rtt_min=180, rtt_avg=250, rtt_max=330, rtt_mdev=35,
                           tput_mbps=2.0, retrans=1, dns_ok=1, dns_ms=250, hops_reached=3),
    "Panne DNS": dict(ping_loss=0, rtt_min=1.5, rtt_avg=2.5, rtt_max=4, rtt_mdev=0.6,
                      tput_mbps=9.4, retrans=0, dns_ok=0, dns_ms=1000, hops_reached=3),
    "Rupture": dict(ping_loss=100, rtt_min=5000, rtt_avg=5000, rtt_max=5000, rtt_mdev=0,
                    tput_mbps=0, retrans=0, dns_ok=0, dns_ms=1000, hops_reached=1),
}

st.title("🛰️ SmartNet Diagnostic")
st.caption(f"Assistant de diagnostic de pannes réseau — modèle : {bundle['name']}")

preset = st.sidebar.selectbox("Charger un exemple", ["—"] + list(PRESETS))
vals = PRESETS.get(preset, PRESETS["Normal"])

st.sidebar.header("Mesures")
inp = {}
for f in FEATURES:
    v = vals[f]
    if f in ("dns_ok", "hops_reached", "retrans"):
        inp[f] = st.sidebar.number_input(f, value=int(v), step=1)
    else:
        inp[f] = st.sidebar.number_input(f, value=float(v), step=0.5)

send_alert = st.sidebar.checkbox("Envoyer les alertes (ntfy / mail / SMS)", value=True)
clicked = st.sidebar.button("Diagnostiquer", type="primary")

if clicked or preset != "—":
    X = pd.DataFrame([inp])[FEATURES]
    proba = model.predict_proba(X)[0]
    classes = list(model.classes_)
    best = classes[proba.argmax()]
    conf = proba.max() * 100

    c1, c2 = st.columns([1, 1])
    with c1:
        st.subheader("Panne probable")
        st.metric(best.replace("_", " ").title(), f"{conf:.1f} % de confiance")
        if conf < 60:
            st.warning("Confiance faible : refaire des mesures ou vérifier manuellement.")
        st.subheader("Actions recommandées")
        for a in RECO.get(best, []):
            st.markdown(f"- {a}")
    with c2:
        st.subheader("Probabilités par classe")
        st.bar_chart(pd.Series(proba * 100, index=classes))

    if clicked and send_alert and best != "normal":
        st.subheader("Alertes envoyées")
        st.dataframe(pd.DataFrame(notify(best, proba.max(), inp)), width="stretch")
else:
    st.info("Saisis les mesures (ping, iperf3, DNS, traceroute) dans la barre latérale puis clique sur Diagnostiquer.")
