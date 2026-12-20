#!/usr/bin/env python3
"""
collect.py - SmartNet Diagnostic
Topologie Mininet + injection de pannes + collecte de mesures -> dataset.csv

Topologie :
  h1, h3 -- s1 -- r1 ==(lien 10 Mbit/s)== r2 -- srv (iperf3 + dnsmasq)
  10.0.1.0/24     10.0.12.0/24          10.0.2.0/24

Usage : sudo python3 collect.py --n 60 --out dataset.csv
"""
import argparse
import csv
import json
import random
import re
import time

from mininet.log import setLogLevel
from mininet.net import Mininet
from mininet.node import Node, OVSBridge

SRV_IP = "10.0.2.10"
LINK = "r1-eth1"  # interface sur laquelle on injecte les pannes
CLASSES = [
    "normal",
    "congestion",
    "perte_paquets",
    "latence_elevee",
    "panne_dns",
    "rupture_connectivite",
]
FEATURES = [
    "ping_loss", "rtt_min", "rtt_avg", "rtt_max", "rtt_mdev",
    "tput_mbps", "retrans", "dns_ok", "dns_ms", "hops_reached",
]
NO_REPLY_RTT = 5000.0  # valeur sentinelle si aucun ping ne repond


class Router(Node):
    def config(self, **params):
        super().config(**params)
        self.cmd("sysctl -w net.ipv4.ip_forward=1")

    def terminate(self):
        self.cmd("sysctl -w net.ipv4.ip_forward=0")
        super().terminate()


def build():
    net = Mininet(controller=None, switch=OVSBridge)
    h1 = net.addHost("h1", ip="10.0.1.10/24", defaultRoute="via 10.0.1.1")
    h3 = net.addHost("h3", ip="10.0.1.11/24", defaultRoute="via 10.0.1.1")
    srv = net.addHost("srv", ip=SRV_IP + "/24", defaultRoute="via 10.0.2.1")
    r1 = net.addHost("r1", cls=Router, ip=None)
    r2 = net.addHost("r2", cls=Router, ip=None)
    s1 = net.addSwitch("s1")

    net.addLink(h1, s1)
    net.addLink(h3, s1)
    net.addLink(s1, r1, intfName2="r1-eth0", params2={"ip": "10.0.1.1/24"})
    net.addLink(r1, r2, intfName1="r1-eth1", intfName2="r2-eth0",
                params1={"ip": "10.0.12.1/24"}, params2={"ip": "10.0.12.2/24"})
    net.addLink(r2, srv, intfName1="r2-eth1",
                params1={"ip": "10.0.2.1/24"})
    net.start()
    r1.cmd("ip route add 10.0.2.0/24 via 10.0.12.2")
    r2.cmd("ip route add 10.0.1.0/24 via 10.0.12.1")
    return net, h1, h3, srv, r1


# ---------- services ----------
def start_dns(srv):
    srv.cmd("dnsmasq -C /dev/null --no-resolv --no-hosts --bind-interfaces "
            f"--listen-address={SRV_IP} --address=/srv.lab/{SRV_IP} "
            "--pid-file=/tmp/smartnet_dnsmasq.pid")


def stop_dns(srv):
    srv.cmd("kill $(cat /tmp/smartnet_dnsmasq.pid) 2>/dev/null")
    time.sleep(0.3)


def start_iperf(srv):
    srv.cmd("iperf3 -s -p 5201 -D")
    srv.cmd("iperf3 -s -p 5202 -D")


# ---------- injection de pannes (tc netem + tbf 10 Mbit/s) ----------
def tc_set(r1, delay=2.0, jitter=0.5, loss=0.0):
    r1.cmd(f"tc qdisc del dev {LINK} root 2>/dev/null")
    r1.cmd(f"tc qdisc add dev {LINK} root handle 1: netem "
           f"delay {delay:.1f}ms {jitter:.1f}ms loss {loss:.1f}%")
    r1.cmd(f"tc qdisc add dev {LINK} parent 1:1 handle 10: "
           "tbf rate 10mbit burst 32kbit latency 400ms")


def inject(label, r1, h3, srv):
    if label == "normal":
        tc_set(r1, random.uniform(1, 5), random.uniform(0, 1))
    elif label == "congestion":
        tc_set(r1, random.uniform(1, 5), random.uniform(0, 1))
        rate = random.randint(12, 30)
        h3.cmd(f"timeout 25 iperf3 -c {SRV_IP} -u -b {rate}M -t 20 -p 5202 "
               ">/dev/null 2>&1 &")
        time.sleep(2)
    elif label == "perte_paquets":
        tc_set(r1, random.uniform(1, 5), random.uniform(0, 1),
               random.uniform(5, 30))
    elif label == "latence_elevee":
        tc_set(r1, random.uniform(80, 400), random.uniform(5, 50))
    elif label == "panne_dns":
        tc_set(r1, random.uniform(1, 5), random.uniform(0, 1))
        stop_dns(srv)
    elif label == "rupture_connectivite":
        tc_set(r1, 2, 0, 100)


def recover(label, r1, h3, srv):
    if label == "congestion":
        h3.cmd(f'pkill -f "iperf3 -c {SRV_IP} -u"')
        time.sleep(1)
    elif label == "panne_dns":
        start_dns(srv)
        time.sleep(0.5)
    tc_set(r1, 2, 0.5, 0)


# ---------- mesures depuis h1 ----------
def measure(h1):
    f = {}
    out = h1.cmd(f"ping -c 10 -i 0.2 -W 1 {SRV_IP}")
    m = re.search(r"([\d.]+)% packet loss", out)
    f["ping_loss"] = float(m.group(1)) if m else 100.0
    m = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms", out)
    if m:
        f["rtt_min"], f["rtt_avg"], f["rtt_max"], f["rtt_mdev"] = map(float, m.groups())
    else:
        f["rtt_min"] = f["rtt_avg"] = f["rtt_max"] = NO_REPLY_RTT
        f["rtt_mdev"] = 0.0

    out = h1.cmd(f"timeout 8 iperf3 -c {SRV_IP} -p 5201 -t 3 -J --connect-timeout 2000")
    try:
        j = json.loads(out)
        f["tput_mbps"] = j["end"]["sum_received"]["bits_per_second"] / 1e6
        f["retrans"] = j["end"]["sum_sent"].get("retransmits", 0)
    except Exception:
        f["tput_mbps"], f["retrans"] = 0.0, 0

    t0 = time.time()
    res = h1.cmd(f"dig +short +time=1 +tries=1 @{SRV_IP} srv.lab").strip()
    f["dns_ms"] = (time.time() - t0) * 1000
    f["dns_ok"] = 1 if re.match(r"^\d+\.\d+\.\d+\.\d+$", res) else 0

    out = h1.cmd(f"traceroute -n -m 4 -w 1 -q 1 {SRV_IP}")
    f["hops_reached"] = sum(1 for l in out.splitlines()[1:] if l.strip() and "*" not in l)
    return {k: round(v, 3) if isinstance(v, float) else v for k, v in f.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=60, help="echantillons par classe")
    ap.add_argument("--out", default="dataset.csv")
    args = ap.parse_args()

    setLogLevel("warning")
    net, h1, h3, srv, r1 = build()
    start_dns(srv)
    start_iperf(srv)
    tc_set(r1)
    time.sleep(1)

    plan = [c for c in CLASSES for _ in range(args.n)]
    random.shuffle(plan)

    try:
        with open(args.out, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=FEATURES + ["label"])
            w.writeheader()
            for i, label in enumerate(plan, 1):
                inject(label, r1, h3, srv)
                row = measure(h1)
                row["label"] = label
                w.writerow(row)
                fh.flush()
                recover(label, r1, h3, srv)
                print(f"[{i}/{len(plan)}] {label:22s} loss={row['ping_loss']}% "
                      f"rtt={row['rtt_avg']}ms tput={row['tput_mbps']:.1f}Mbps "
                      f"dns={row['dns_ok']} hops={row['hops_reached']}")
    finally:
        stop_dns(srv)
        srv.cmd("pkill iperf3")
        net.stop()


if __name__ == "__main__":
    main()
