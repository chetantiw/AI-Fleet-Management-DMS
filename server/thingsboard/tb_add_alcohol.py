#!/usr/bin/env python3
"""
Add the alcohol box to the fleet dashboards that already exist ("Fleet DMS", "Fleet Command Center"),
changing only the widgets that show the driver, and keeping every other edit made in the UI.

  python3 tb_add_alcohol.py --url http://127.0.0.1:8081 [--user tenant@example.com]
      (asks for the e-mail if not given and for the password; saves a backup of each dashboard before changing it)
  python3 tb_add_alcohol.py --test-file dash.json     (patch a saved configuration, print what changed)

What it adds (the DMS sends these keys since the alcohol box was added):
  - "Driver now" card: alcohol test state, sensor state, live MQ-3 reading (mV), rise in the last test
  - speed / tiredness chart: the MQ-3 reading on its own right-hand axis
  - vehicles tables: an "Alcohol" column
  - fleet map pop-ups: an "Alcohol" line
Safe to re-run: a widget that already shows a key is left alone.
"""
import argparse
import copy
import datetime
import getpass
import json
import os
import random
import sys

DASHBOARDS = ("Fleet DMS", "Fleet Command Center")
ALC_ROWS = (
    '<div class="row"><span>Alcohol test</span><b>${alcohol}</b></div>\n'
    '<div class="row"><span>Alcohol sensor</span><b>${alcohol_sensor}</b></div>\n'
    '<div class="row"><span>MQ-3 reading</span><b>${alcohol_mv:0} mV</b></div>\n'
    '<div class="row"><span>Rise in last test</span><b>${alcohol_rise_mv:0} mV</b></div>\n')
ALC_KEYS = ("alcohol", "alcohol_sensor", "alcohol_mv", "alcohol_rise_mv")
# smaller rows so the 4 extra lines fit in the same card height
COMPACT_CSS = ".dms{padding:6px 14px !important;font-size:14px !important}.dms .row{padding:3px 0 !important}"


def key(name, label=None, **settings):
    return {"name": name, "type": "timeseries", "label": label or name, "color": "#2196f3",
            "settings": settings, "_hash": random.random()}


def ds_keys(ds):
    return [k["name"] for k in ds.get("dataKeys", [])]


def patch(conf):
    """Change conf in place; return a list of what changed."""
    done = []
    for wid, w in conf.get("widgets", {}).items():
        c = w.get("config", {})
        title = c.get("title", "")
        s = c.get("settings", {}) or {}
        fqn = w.get("typeFullFqn", "")
        dss = c.get("datasources") or []

        # "Driver now" markdown card
        pat = s.get("markdownTextPattern") or ""
        if fqn.endswith("markdown_card") and "${perclos" in pat and "${alcohol}" not in pat and dss:
            anchor = '<div class="row"><span>Speed</span>'
            if anchor in pat:
                s["markdownTextPattern"] = pat.replace(anchor, ALC_ROWS + anchor, 1)
            else:
                s["markdownTextPattern"] = pat.replace("</div>\n</div>", "</div>\n" + ALC_ROWS + "</div>")
                if "${alcohol}" not in s["markdownTextPattern"]:
                    s["markdownTextPattern"] = pat.rstrip()[:-len("</div>")] + ALC_ROWS + "</div>"
            have = ds_keys(dss[0])
            dss[0]["dataKeys"] += [key(k) for k in ALC_KEYS if k not in have]
            s["markdownCss"] = (s.get("markdownCss") or "") + COMPACT_CSS
            done.append(f"{title}: 4 alcohol rows")

        # speed / tiredness line chart
        elif fqn.endswith("line_chart") and dss and "perclos" in ds_keys(dss[0]) \
                and "alcohol_mv" not in ds_keys(dss[0]):
            k = copy.deepcopy(next(k for k in dss[0]["dataKeys"] if k["name"] == "perclos"))
            k.update(name="alcohol_mv", label="MQ-3 alcohol mV", color="#8E24AA", _hash=random.random())
            k.setdefault("settings", {}).update(showSeparateAxis=True, axisPosition="right",
                                                axisTitle="MQ-3 mV")
            dss[0]["dataKeys"].append(k)
            done.append(f"{title}: MQ-3 mV line (right axis)")

        # vehicles tables
        elif fqn.endswith("entities_table") and dss and "driver" in ds_keys(dss[0]) \
                and "alcohol" not in ds_keys(dss[0]):
            keys = dss[0]["dataKeys"]
            at = next((i for i, k in enumerate(keys) if k["name"] == "event"), len(keys))
            keys.insert(at, key("alcohol", "Alcohol"))
            done.append(f"{title}: Alcohol column")

        # fleet map pop-ups
        elif fqn == "system.map":
            for m in s.get("markers", []):
                tip = (m.get("tooltip") or {}).get("pattern") or ""
                if "${driver}" in tip and "${alcohol}" not in tip:
                    line = "Last event: ${event}"
                    m["tooltip"]["pattern"] = tip.replace(line, "Alcohol: ${alcohol}<br/>" + line, 1) \
                        if line in tip else tip + "<br/>Alcohol: ${alcohol}"
                    extra = m.setdefault("additionalDataKeys", [])
                    if "alcohol" not in [k["name"] for k in extra]:
                        extra.append(key("alcohol"))
                    done.append(f"{title}: Alcohol line in map pop-up")
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8081")
    ap.add_argument("--user")
    ap.add_argument("--backup-dir", default="/opt/fleet-dms/backups")
    ap.add_argument("--test-file", help="patch this saved configuration JSON and print the changes only")
    a = ap.parse_args()

    if a.test_file:
        conf = json.load(open(a.test_file))
        for line in patch(conf) or ["nothing to change"]:
            print(" -", line)
        json.dump(conf, open(a.test_file + ".patched", "w"))
        return

    import requests
    if not a.user:
        a.user = input("ThingsBoard tenant administrator e-mail: ").strip()
    pw = getpass.getpass(f"ThingsBoard password for {a.user}: ")
    r = requests.post(a.url + "/api/auth/login", json={"username": a.user, "password": pw}, timeout=20)
    if r.status_code != 200:
        sys.exit(f"login failed ({r.status_code})")
    h = {"X-Authorization": "Bearer " + r.json()["token"]}
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    for title in DASHBOARDS:
        found = requests.get(a.url + "/api/tenant/dashboards", headers=h, timeout=20,
                             params={"pageSize": 100, "page": 0, "textSearch": title}).json()["data"]
        found = [d for d in found if d["title"] == title]
        if not found:
            print(f"{title}: not found, skipped")
            continue
        did = found[0]["id"]["id"]
        dash = requests.get(f"{a.url}/api/dashboard/{did}", headers=h, timeout=20).json()
        backup = os.path.join(a.backup_dir, f"dashboard-{title.replace(' ', '-')}-before-alcohol-{stamp}.json")
        with open(backup, "w") as f:
            json.dump(dash, f)
        changes = patch(dash["configuration"])
        if not changes:
            print(f"{title}: already shows alcohol, nothing changed")
            continue
        r = requests.post(a.url + "/api/dashboard", headers=h, json=dash, timeout=30)
        if r.status_code != 200:
            sys.exit(f"{title}: save failed ({r.status_code}) {r.text[:300]}  (backup: {backup})")
        print(f"{title}: saved. Backup: {backup}")
        for line in changes:
            print("   -", line)
    print("Done. Reload the dashboard page in the browser.")


if __name__ == "__main__":
    main()
