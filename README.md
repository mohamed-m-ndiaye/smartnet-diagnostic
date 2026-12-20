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

À chaque panne détectée, `alerting.py` prévient les départements concernés (ntfy, mail, SMS). Aucune coordonnée réelle n'est dans le dépôt : **chacun renseigne les siennes en local**.

### 1. Où mettre le topic ntfy, le mail et le numéro

Copier le modèle, puis le modifier :

```bash
cp alert_config.example.json alert_config.local.json
```

`alert_config.local.json` est ignoré par Git (il ne sera jamais publié). Exemple :

```json
{
  "departments": {
    "reseau":    {"channels": ["ntfy", "email", "sms"],
                  "ntfy_topic": "mon-topic-long-et-aleatoire",
                  "emails": ["admin.reseau@mondomaine.com"],
                  "phones": ["+221770000000"]},
    "systemes":  {"channels": ["ntfy", "email"],
                  "ntfy_topic": "mon-topic-long-et-aleatoire",
                  "emails": ["admin.systemes@mondomaine.com"],
                  "phones": []},
    "direction": {"channels": ["ntfy"],
                  "ntfy_topic": "mon-topic-long-et-aleatoire",
                  "emails": [],
                  "phones": []}
  }
}
```

| Champ | Rôle |
|---|---|
| `channels` | canaux utilisés par le département : `ntfy`, `email`, `sms` |
| `ntfy_topic` | nom du topic ntfy (l'application sur le téléphone doit s'y abonner) |
| `emails` | liste des adresses qui reçoivent le mail |
| `phones` | numéros au format international (`+221...`) pour les SMS |

Quelle panne prévient quel département : `routing` dans `alerting.py` (par défaut : réseau pour congestion, perte et latence ; réseau + systèmes pour le DNS ; réseau + systèmes + direction pour une rupture). Le fichier doit être lancé depuis le dossier du projet (là où se trouve `alert_config.local.json`).

### 2. Secrets (jamais dans un fichier du projet)

```bash
# mail (Gmail : créer un « mot de passe d'application »)
export SMTP_HOST=smtp.gmail.com SMTP_PORT=587
export SMTP_USER=mon.adresse@gmail.com SMTP_PASS='mot_de_passe_application'

# SMS (optionnel, via Twilio)
export TWILIO_SID=... TWILIO_TOKEN=... TWILIO_FROM=+1...

export ALERT_DRY_RUN=0      # 0 = envoi réel, 1 = simulation (rien n'est envoyé)
```

### 3. ntfy sur le téléphone

Installer l'application **ntfy**, puis s'abonner au topic choisi. Choisir un nom **long et imprévisible** : sur ntfy.sh, toute personne qui connaît le nom peut lire et envoyer des messages.

### 4. Tester

```bash
ALERT_DRY_RUN=0 python3 -c "
import alerting
for r in alerting.notify('rupture_connectivite', 0.97, force=True): print(r)"
```

### Exemple d'alerte reçue sur téléphone (panne : rupture de connectivité)

Une notification est envoyée à chaque département concerné, avec la panne probable, la confiance, l'heure et l'action corrective.

<img src="alerte_ntfy.jpg" alt="Alertes SmartNet reçues via ntfy" width="320">
