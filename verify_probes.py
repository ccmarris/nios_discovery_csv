"""Run each probe CSV against the grid, read back, classify per (field, value).

Output: probe_results.json keyed by probe set name. Each entry includes the
manifest row plus a classification:

  accepted_exact     - field readback under the WAPI-mapped name == value sent (string match)
  accepted_coerced   - field readback present but value normalized
  silently_dropped   - field absent on readback
  rejected_row       - row's ip_address has NO discovered_data at all
"""
import json
import os
import sys
import time

from nios_client import NiosClient, load_cfg

HERE = os.path.dirname(os.path.abspath(__file__))
NETVIEW = "discovery_probe"
NETWORK = "198.51.100.0/24"

cfg = load_cfg(f"{HERE}/gm.ini")
cli = NiosClient(cfg)
NAMEMAP = json.load(open(f"{HERE}/recon/csv_to_wapi_namemap.json")) if os.path.exists(f"{HERE}/recon/csv_to_wapi_namemap.json") else {}


def wapi_name(csv_field):
    return NAMEMAP.get(csv_field, csv_field)


def classify(sent_value, readback):
    """sent_value is a string (CSV). readback is whatever WAPI returned."""
    if readback is None or readback == "":
        return "silently_dropped"
    if str(readback) == str(sent_value):
        return "accepted_exact"
    return "accepted_coerced"


def fetch_snapshot():
    """ip -> discovered_data dict (or None if no discoverydata)."""
    rows = cli.get_ipv4_discoverydata(NETWORK, NETVIEW)
    return {r["ip_address"]: r.get("discovered_data") for r in rows}


def run_one(probe_name, csv_path, manifest, settle_seconds=8):
    print(f"\n[probe] uploading {probe_name} ({csv_path})...")
    cli.upload_discovery_csv(csv_path, network_view=NETVIEW, merge=True)
    print(f"[probe] sleeping {settle_seconds}s for grid to settle...")
    time.sleep(settle_seconds)
    snap = fetch_snapshot()
    print(f"[probe] readback: {len(snap)} ipv4 rows with USED status")
    results = []
    for m in manifest:
        ip = m["ip"]
        dd = snap.get(ip)
        entry = dict(m)
        if not dd:
            entry["classification"] = "rejected_row"
            entry["readback"] = None
            entry["readback_full"] = None
            results.append(entry)
            continue
        # For conflicts probe: record every field of interest
        if "fields" in m:
            entry["readback_full"] = dd
            entry["per_field"] = {}
            for csv_f, sent in m["fields"].items():
                wname = wapi_name(csv_f)
                rb = dd.get(wname)
                entry["per_field"][csv_f] = {
                    "wapi_name": wname,
                    "sent": sent,
                    "readback": rb,
                    "classification": classify(sent, rb),
                }
            results.append(entry)
            continue
        wname = wapi_name(m["field"])
        rb = dd.get(wname)
        entry["wapi_name"] = wname
        entry["readback"] = rb
        entry["classification"] = classify(m["value"], rb)
        results.append(entry)
    return results


def main():
    manifest_idx = json.load(open(f"{HERE}/probes/manifest.json"))
    only = sys.argv[1:] if len(sys.argv) > 1 else list(manifest_idx.keys())
    all_results = {}
    for name in only:
        if name not in manifest_idx:
            print(f"[probe] skipping unknown probe set: {name}")
            continue
        info = manifest_idx[name]
        all_results[name] = run_one(name, info["csv"], info["manifest"])
        with open(f"{HERE}/probe_results.json", "w") as fh:
            json.dump(all_results, fh, indent=2, default=str)
        # quick tally
        tally = {}
        for r in all_results[name]:
            c = r.get("classification") or "conflict_probe"
            tally[c] = tally.get(c, 0) + 1
        print(f"[probe] {name} tally: {tally}")
    print("\n[probe] wrote probe_results.json")


if __name__ == "__main__":
    main()
