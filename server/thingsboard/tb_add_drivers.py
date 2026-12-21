#!/usr/bin/env python3
"""
Add a "Drivers" panel to the vehicle pages of the fleet dashboards ("Fleet DMS": vehicle page,
"Fleet Command Center": driver safety page). Only that panel is added; every other edit made in
the UI is kept, and each dashboard is backed up first. Re-running updates the panel in place.

  python3 tb_add_drivers.py --url http://127.0.0.1:8081 [--user tenant@example.com]
      (asks for the e-mail if not given and for the password)
  python3 tb_add_drivers.py --test-file dash.json     (patch a saved configuration, print the result)

The panel shows the drivers enrolled on the bus (client attribute `drivers`), the progress of the
last driver command (`driver_job`) and who is in the seat, with buttons that send RPC commands to
the bus (dms/fleet_agent.py). In a markdown card a click action fires for the HTML element whose id
is the action's name (drv_enrol, ...), so the buttons carry those ids: Enrol driver in the seat, Remove driver, Who is in the seat?,
Refresh list, Cancel enrolment, Restart DMS. Commands need the bus online; the answer pops up.
"""
import argparse
import copy
import datetime
import getpass
import json
import os
import random
import sys
import uuid

TITLE = "Drivers"
TARGETS = {"Fleet DMS": "vehicle", "Fleet Command Center": "dms"}   # dashboard -> state
SIZE = (12, 7)                                                     # columns, rows

PANEL_FN = r"""var d = (data && data[0]) || {};
function esc(s){ return String(s === undefined || s === null ? '' : s).replace(/[&<>"]/g, function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }
var list = d.drivers && d.drivers !== 'none' ? String(d.drivers).split(', ') : [];
var when = d.driver_job_ts ? new Date(Number(d.driver_job_ts)).toLocaleString() : '';
var live = d.drivers !== undefined && d.drivers !== null && d.drivers !== '';
function b(n, t){ return '<button id="drv_' + n + '" class="b">' + t + '</button>'; }
var h = '<div class="drv">' + (live ? '' : '<div class="warn">This vehicle has not reported a driver list: ' +
  'it does not run the live DMS with driver commands (software ' + esc(d.fw_version || '?') +
  ', needs 0.5.0 or later), or it has not been online since. Commands below will not work for it.</div>') +
  '<div class="cnt">' + list.length + ' driver' + (list.length == 1 ? '' : 's') +
  ' enrolled on this bus</div><div class="names">' +
  (list.length ? list.map(function(n){ return '<span>' + esc(n) + '</span>'; }).join('') :
   '<i>none yet: everyone shows as Unknown #n</i>') + '</div>' +
  '<div class="row"><b>In the seat now:</b> ' + (esc(d.driver) || '-') + '</div>' +
  (d.driver_job ? '<div class="job">' + esc(d.driver_job) + '<small>' + esc(when) + '</small></div>' : '') +
  '<div class="acts">' +
  b('enrol', 'Enrol driver in the seat') + b('remove', 'Remove driver') + b('who', 'Who is in the seat?') +
  b('list', 'Refresh list') + b('cancel', 'Cancel enrolment') + b('restart', 'Restart DMS') + '</div>' +
  '<div class="hint">Enrol: the driver sits in the seat, looks ahead, then slowly turns the head a little. ' +
  'Takes about 10 s; the bus must be online.</div></div>';
return h;"""

PANEL_CSS = (".drv{padding:10px 14px;font-size:14px}.drv .cnt{font-weight:600;margin-bottom:6px}"
             ".drv .names span{display:inline-block;background:rgba(91,141,239,.25);color:inherit;border-radius:12px;padding:2px 10px;"
             "margin:0 6px 6px 0}.drv .row{margin:6px 0}.drv .job{background:rgba(249,168,37,.15);border-left:3px solid "
             "#f9a825;padding:6px 8px;margin:6px 0}.drv .job small{display:block;opacity:.6}"
             ".drv .acts{margin-top:8px;display:flex;flex-wrap:wrap;gap:8px}.drv .b{display:inline-block;"
             "background:#3f6fd8;color:#fff;border:0;border-radius:6px;padding:6px 12px;font-size:13px;"
             "cursor:pointer}.drv .b:hover{background:#2f5bc0}.drv #drv_restart,.drv #drv_cancel,"
             ".drv #drv_remove{background:transparent;color:inherit;border:1px solid rgba(128,128,128,.6)}"
             ".drv .hint{opacity:.6;"
             "font-size:12px;margin-top:6px}.drv .warn{background:rgba(229,57,53,.12);border-left:3px solid "
             "#e53935;padding:6px 8px;margin-bottom:8px}")

# Shared JavaScript of every action: sends a two-way RPC to the bus and shows its answer.
SEND = r"""var id = (entityId && entityId.id) ||
  (widgetContext.datasources && widgetContext.datasources[0] && widgetContext.datasources[0].entityId);
function send(method, params, label) {
  if (!id) { alert('Open a vehicle first.'); return; }
  widgetContext.http.post('/api/rpc/twoway/' + id, {method: method, params: params || {}, timeout: 15000})
    .subscribe(function (r) {
      if (r && r.error) { alert(label + ' failed: ' + r.error); return; }
      var m = r && r.message ? r.message : JSON.stringify(r, null, 1);
      alert(label + ':\n' + m);
    }, function (e) {
      var s = e && e.status;
      alert(label + ' failed: ' + ((s == 504 || s == 408 || s == 409) ?
        'the bus did not answer (it is offline or busy). Try again when it is online.' :
        ((e && e.error && e.error.message) || (e && e.message) || ('error ' + s))));
    });
}
"""
ACTIONS = {
    "enrol": SEND + r"""var name = prompt('Name of the driver sitting in the seat now (as it should appear in reports):');
if (name && name.trim()) { send('driver_enrol', {name: name.trim()}, 'Enrol ' + name.trim()); }""",
    "remove": SEND + r"""var name = prompt('Name of the driver to remove (exactly as listed):');
if (name && name.trim() && confirm('Remove ' + name.trim() + ' from this bus?')) {
  send('driver_remove', {name: name.trim()}, 'Remove ' + name.trim()); }""",
    "who": SEND + r"""send('driver_who', {}, 'In the seat');""",
    "list": SEND + r"""send('driver_list', {}, 'Drivers on this bus');""",
    "cancel": SEND + r"""send('driver_cancel', {}, 'Cancel enrolment');""",
    "restart": SEND + r"""if (confirm('Restart the DMS app on this bus? Monitoring stops for about 30 seconds.')) {
  send('dms_restart', {}, 'Restart DMS'); }""",
}


def key(name, kind):
    return {"name": name, "type": kind, "label": name, "color": "#2196f3", "settings": {},
            "_hash": random.random()}


def configure(c, alias):
    """Turn a markdown_card widget config into the Drivers panel for entity alias `alias`."""
    c["title"] = TITLE
    c["showTitle"] = True
    c["datasources"] = [{"type": "entity", "name": None, "entityAliasId": alias, "filterId": None,
                         "dataKeys": [key("drivers", "attribute"), key("drivers_count", "attribute"),
                                      key("driver_job", "attribute"), key("driver_job_ts", "attribute"),
                                      key("fw_version", "attribute"), key("driver", "timeseries")]}]
    c.setdefault("settings", {}).update(useMarkdownTextFunction=True, markdownTextFunction=PANEL_FN,
                                        applyDefaultMarkdownStyle=False, markdownCss=PANEL_CSS)
    c["actions"] = {"elementClick": [
        {"id": str(uuid.uuid4()), "name": "drv_" + n, "icon": "more_horiz", "type": "custom", "customFunction": fn}
        for n, fn in ACTIONS.items()]}
    return c


def patch(conf):
    """Add the panel to whichever target state this dashboard has. Returns a list of changes."""
    done = []
    for state in set(TARGETS.values()):
        st = conf.get("states", {}).get(state)
        if not st:
            continue
        lay = st["layouts"]["main"]["widgets"]
        ws = {i: conf["widgets"][i] for i in lay if i in conf["widgets"]}
        old = [w for w in ws.values() if w.get("config", {}).get("title") == TITLE]
        if old:
            c = old[0]["config"]
            configure(c, c["datasources"][0]["entityAliasId"])
            done.append(f"state {state}: Drivers panel updated")
            continue
        # template + alias: the "Driver now" card of this page
        tmpl = next((w for w in ws.values() if w.get("typeFullFqn", "").endswith("markdown_card")
                     and "${perclos" in (w["config"].get("settings", {}).get("markdownTextPattern") or "")),
                    None)
        if tmpl is None:
            continue
        alias = tmpl["config"]["datasources"][0]["entityAliasId"]
        w = copy.deepcopy(tmpl)
        wid = str(uuid.uuid4())
        w["id"] = wid
        configure(w["config"], alias)
        bottom = max((p["row"] + p["sizeY"] for p in lay.values()), default=0)
        conf["widgets"][wid] = w
        lay[wid] = {"sizeX": SIZE[0], "sizeY": SIZE[1], "row": bottom, "col": 0}
        done.append(f"state {state}: Drivers panel added at row {bottom}")
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8081")
    ap.add_argument("--user")
    ap.add_argument("--backup-dir", default="/opt/fleet-dms/backups")
    ap.add_argument("--test-file")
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
    for title in TARGETS:
        found = requests.get(a.url + "/api/tenant/dashboards", headers=h, timeout=20,
                             params={"pageSize": 100, "page": 0, "textSearch": title}).json()["data"]
        found = [d for d in found if d["title"] == title]
        if not found:
            print(f"{title}: not found, skipped")
            continue
        dash = requests.get(f"{a.url}/api/dashboard/{found[0]['id']['id']}", headers=h, timeout=20).json()
        backup = os.path.join(a.backup_dir, f"dashboard-{title.replace(' ', '-')}-before-drivers-{stamp}.json")
        with open(backup, "w") as f:
            json.dump(dash, f)
        changes = patch(dash["configuration"])
        if not any(("added" in c or "updated" in c) for c in changes):
            print(f"{title}: {'; '.join(changes) or 'no driver page found'}; nothing changed")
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
