"""Run wapi probe in small chunks with long inter-batch sleeps.

After two consecutive grid crashes under sustained discovery CSV load, we
process the 93-field wapi manifest in chunks of N rows, sleeping S seconds
between batches. Each batch is one CSV -> one discoverytask.

Defaults are conservative: 10 rows per batch, 5 min between batches.
"""
import argparse
import csv
import json
import os
import sys
import time

from nios_client import NiosClient, load_cfg

HERE = os.path.dirname(os.path.abspath(__file__))
NETVIEW = "discovery_probe"
NETWORK = "198.51.100.0/24"
NAMEMAP = json.load(open(f"{HERE}/recon/csv_to_wapi_namemap.json")) if os.path.exists(f"{HERE}/recon/csv_to_wapi_namemap.json") else {}


def wapi_name(csv_field):
    return NAMEMAP.get(csv_field, csv_field)


CORE_COLUMNS = {"ip_address", "first_discovered_timestamp",
                 "last_discovered_timestamp", "discoverer", "discovered_name"}


def build_csv(chunk, csv_path, base_octet):
    now = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    yesterday = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - 86400))
    ip_map = {}
    fields_used = set()
    rows = []
    for i, m in enumerate(chunk):
        idx = base_octet + i
        ip = f"198.51.100.{idx}"
        row = {
            "ip_address": ip,
            "first_discovered_timestamp": yesterday,
            "last_discovered_timestamp": now,
            "discoverer": "probe",
            "discovered_name": f"chunk-{m['field']}-{idx}",
        }
        # Probing a core column with a sentinel value corrupts the batch
        # (entire chunk's discoverytask returns state=ERROR). Skip them
        # here — caller filtered them out, but defend in depth.
        if m["field"] in CORE_COLUMNS:
            continue
        row[m["field"]] = m["value"]
        fields_used.add(m["field"])
        rows.append(row)
        ip_map[ip] = m
    header = (["ip_address", "first_discovered_timestamp",
               "last_discovered_timestamp", "discoverer", "discovered_name"]
              + sorted(fields_used))
    with open(csv_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return ip_map


def wait_task_complete(cli, timeout=300, poll=15):
    deadline = time.time() + timeout
    last_state = None
    while time.time() < deadline:
        try:
            rows = cli.get("discoverytask",
                           _return_fields="state,state_time,status,csv_file_name")
            cur = next((r for r in rows if "current" in r["_ref"]), None)
            if cur:
                state = cur.get("state")
                if state != last_state:
                    print(f"    task state: {state}")
                    last_state = state
                if state == "COMPLETE":
                    return cur
        except Exception as e:
            print(f"    poll error: {e}")
        time.sleep(poll)
    return None


def classify(sent, rb):
    if rb is None or rb == "":
        return "silently_dropped"
    return "accepted_exact" if str(rb) == str(sent) else "accepted_coerced"


def run_chunk(cli, chunk, label, base_octet):
    csv_path = f"{HERE}/probes/chunk_{label}.csv"
    ip_map = build_csv(chunk, csv_path, base_octet)
    print(f"  uploading {csv_path} ({len(ip_map)} rows)")
    cli.upload_discovery_csv(csv_path, network_view=NETVIEW, merge=True)
    print("  waiting for discoverytask...")
    final = wait_task_complete(cli, timeout=300)
    if not final:
        print("  WARN: task did not complete in 300s")
    # readback
    rows = cli.get("ipv4address",
                   network=NETWORK, network_view=NETVIEW,
                   _max_results=4000,
                   _return_fields="ip_address,discovered_data")
    snap = {r["ip_address"]: r.get("discovered_data") for r in rows}
    results = []
    for ip, m in ip_map.items():
        dd = snap.get(ip)
        entry = dict(m); entry["ip"] = ip
        if not dd:
            entry["classification"] = "rejected_row"
            entry["readback"] = None
        else:
            wname = wapi_name(m["field"])
            rb = dd.get(wname)
            entry["wapi_name"] = wname
            entry["readback"] = rb
            entry["classification"] = classify(m["value"], rb)
        results.append(entry)
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("probe_set", default="wapi", nargs="?")
    ap.add_argument("--chunk-size", type=int, default=10)
    ap.add_argument("--inter-batch-sleep", type=int, default=300)
    ap.add_argument("--max-chunks", type=int, default=None,
                    help="stop after this many chunks for safety")
    args = ap.parse_args()

    cfg = load_cfg(f"{HERE}/gm.ini")
    cli = NiosClient(cfg)

    manifest = json.load(open(f"{HERE}/probes/manifest.json"))[args.probe_set]["manifest"]
    chunks = [manifest[i:i + args.chunk_size]
              for i in range(0, len(manifest), args.chunk_size)]
    if args.max_chunks:
        chunks = chunks[:args.max_chunks]
    print(f"[chunk] {len(chunks)} chunks of up to {args.chunk_size} rows each")
    print(f"[chunk] expected total time: ~{len(chunks) * (60 + args.inter_batch_sleep) // 60} min")

    out_path = f"{HERE}/probe_results_{args.probe_set}_chunked.json"
    all_results = []
    if os.path.exists(out_path):
        all_results = json.load(open(out_path))
        print(f"[chunk] resuming with {len(all_results)} prior results")

    done_fields = {r["field"] for r in all_results if "field" in r}
    base_octet = 10 + len(all_results)
    for i, chunk in enumerate(chunks, 1):
        chunk = [m for m in chunk if m["field"] not in done_fields]
        if not chunk:
            print(f"  chunk {i} fully covered by prior results, skipping")
            continue
        print(f"\n[chunk {i}/{len(chunks)}] fields: {[m['field'] for m in chunk]}")
        try:
            results = run_chunk(cli, chunk, f"{args.probe_set}_{i:02d}", base_octet)
        except Exception as e:
            print(f"  [ERR] {e}")
            print("  saving partial results and stopping")
            json.dump(all_results, open(out_path, "w"), indent=2, default=str)
            return 3
        for r in results:
            print(f"    {r['field']:35s} -> {r['classification']} rb={r.get('readback')!r}")
        all_results.extend(results)
        base_octet += len(chunk)
        json.dump(all_results, open(out_path, "w"), indent=2, default=str)
        if i < len(chunks):
            print(f"\n[chunk] sleeping {args.inter_batch_sleep}s before next batch...")
            time.sleep(args.inter_batch_sleep)

    tally = {}
    for r in all_results:
        c = r.get("classification", "?"); tally[c] = tally.get(c, 0) + 1
    print(f"\n[chunk] DONE. {len(all_results)} total results, tally: {tally}")
    print(f"[chunk] wrote {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
