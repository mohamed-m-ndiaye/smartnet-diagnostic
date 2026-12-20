# SmartNet Diagnostic

Assistant de diagnostic intelligent des pannes réseau : à partir de mesures (ping, iperf3, DNS, traceroute), un modèle de machine learning identifie la panne probable, donne un **score de confiance**, recommande des **actions correctives** et **alerte** les départements concernés (ntfy, mail, SMS).

Projet de Licence 3 Réseaux et Systèmes Informatiques — IA & Administration réseau.

## Pannes reconnues

| Classe | Simulation |
|---|---|
| `normal` | lien sain (1 à 5 ms) |
| `congestion` | trafic UDP parasite de 12 à 30 Mbit/s sur un lien de 10 Mbit/s |
| `perte_paquets` | perte de 5 à 30 % (`tc netem`) |
| `latence_elevee` | délai de 80 à 400 ms avec gigue |
| `panne_dns` | arrêt du serveur DNS (dnsmasq) |
| `rupture_connectivite` | perte de 100 % sur le lien |

## Architecture

```
h1, h3 --- s1 --- r1 ==(lien 10 Mbit/s, pannes injectées ici)== r2 --- srv
10.0.1.0/24     10.0.12.0/24                 10.0.2.0/24     (iperf3 + dnsmasq)
```

Simulation : Mininet + Linux (`tc netem`/`tbf`). Mesures prises depuis `h1` vers `srv` :
`ping_loss, rtt_min, rtt_avg, rtt_max, rtt_mdev, tput_mbps, retrans, dns_ok, dns_ms, hops_reached`.

## Contenu

| Fichier | Rôle |
|---|---|
| `collect.py` | topologie Mininet, injection des pannes, collecte → `dataset.csv` |
| `dataset.csv` | 900 mesures (6 classes × 150), générées par `collect.py` |
| `SmartNet_Diagnostic.ipynb` | exploration, entraînement, comparaison, explicabilité, assistant |
| `custom_model.py` | modèle SmartNet : variables dérivées + ensemble empilé |
| `alerting.py` | alertes ntfy / mail / SMS par département |
| `app.py` | interface Streamlit |
| `alert_config.example.json` | modèle de configuration des destinataires |

## Modèle

Variables dérivées (log des RTT, jitter relatif, débit normalisé, retransmissions par Mbit/s…), puis **stacking** de Random Forest, Extra Trees, HistGradientBoosting et SVM calibré avec une régression logistique comme méta-modèle. Les hyperparamètres de RF et HGB sont optimisés (`RandomizedSearchCV`). Explicabilité : importance des variables et SHAP.

## Résultats

F1 macro en validation croisée : SmartNet 0,998 · Random Forest 0,998 · Decision Tree 0,997 · SVM 0,997. Sur le jeu de test (225 exemples), 0 erreur.

**Limites** : les pannes sont simulées et bien séparées, donc tous les modèles sont proches du maximum. Ces scores ne garantissent pas les mêmes performances sur un réseau réel, où il faudrait collecter de nouvelles données.

## Installation

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Pour regénérer le dataset (Linux, root) : Mininet, Open vSwitch, iperf3, dnsmasq, dnsutils (`dig`), traceroute.

```bash
sudo python3 collect.py --n 150 --out dataset.csv
```

## Utilisation

```bash
jupyter lab SmartNet_Diagnostic.ipynb     # Run All : entraîne et crée model.joblib
streamlit run app.py                      # interface de diagnostic
```

## Alertes

Les alertes sont envoyées par département selon la panne (`alerting.py`). Par défaut, aucun destinataire réel : copier `alert_config.example.json` en `alert_config.local.json` (ignoré par Git) et le remplir. Les secrets se passent par variables d'environnement, jamais dans le code :

```bash
export SMTP_HOST=smtp.gmail.com SMTP_PORT=587 SMTP_USER=... SMTP_PASS=...   # mail
export TWILIO_SID=... TWILIO_TOKEN=... TWILIO_FROM=...                        # SMS (optionnel)
export ALERT_DRY_RUN=0      # 1 = n'envoie rien, affiche seulement
```

ntfy : installer l'application, s'abonner à son topic (choisir un nom long et imprévisible).

### Exemple d'alerte reçue sur téléphone (panne : rupture de connectivité)

Une notification est envoyée à chaque département concerné, avec la panne probable, la confiance, l'heure et l'action corrective.

<img src="alerte_ntfy.jpg" alt="Alertes SmartNet reçues via ntfy" width="320">
