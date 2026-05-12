"""Generate probe CSVs for the discovery import.

Sentinel IP scheme: 198.51.100.<n>  (n=1..253)
Each row sets a single field-under-test with a candidate value, plus the bare
minimum required to be a valid record (ip_address, first/last discovered,
discoverer, discovered_name).

The discovered_name encodes (probe_id, field, value_idx) so the verifier can
identify rows on readback regardless of name-translation.

Probe sets (each writes one CSV under probes/):
  coverage   one row per CSV field, sentinel string value  (which header names are accepted?)
  types      strings of varying length / unicode / specials
  ints       0, 1, max-uint32, max-uint32+1, negative, max-uint64+1, string-int
  timestamps various formats for first/last_discovered_timestamp
  enums      candidate enums per known-enum field
  conflicts  competing groups in one row (physical vs virtual etc)
"""
import csv
import json
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
_fields_path = f"{HERE}/discovery_fields.json"
FIELDS = json.load(open(_fields_path)) if os.path.exists(_fields_path) else {}
CSV_FIELDS = sorted(set(FIELDS.values()))
PROBE_NET = "198.51.100."                                   # /24
NOW_EPOCH = int(time.time())
# CSV import expects "YYYY-MM-DD HH:MM:SS" per Chris's sample.
NOW = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(NOW_EPOCH))
YESTERDAY = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(NOW_EPOCH - 86400))

# Core columns required for the row to be meaningful.
CORE = ["ip_address", "first_discovered_timestamp", "last_discovered_timestamp",
        "discoverer", "discovered_name"]


def _row(idx, field, value, probe_id):
    """Build one probe row. idx = last octet of probe IP."""
    return {
        "ip_address": f"{PROBE_NET}{idx}",
        "first_discovered_timestamp": YESTERDAY,
        "last_discovered_timestamp": NOW,
        "discoverer": "probe",
        "discovered_name": f"{probe_id}-{field}-{idx}",
        field: value,
    }


def _write(rows, name, all_columns):
    """Write a CSV with header that includes every column any row uses."""
    cols = list(dict.fromkeys(CORE + sorted(c for c in all_columns if c not in CORE)))
    path = f"{HERE}/probes/{name}.csv"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return path


# --- probe set: coverage --------------------------------------------------

def probe_coverage():
    """One row per CSV field, sentinel string. IP=198.51.100.<idx>.
    Skips CORE fields (they're set on every row anyway).
    Returns (csv_path, manifest list)."""
    rows = []
    manifest = []
    probe_id = "cov"
    idx = 1
    for f in CSV_FIELDS:
        if f in CORE:
            continue
        sentinel = f"SENTINEL_{idx:03d}"
        rows.append(_row(idx, f, sentinel, probe_id))
        manifest.append({"idx": idx, "ip": f"{PROBE_NET}{idx}",
                         "field": f, "value": sentinel, "probe_id": probe_id})
        idx += 1
    path = _write(rows, "coverage", CSV_FIELDS)
    return path, manifest


# --- probe set: enums -----------------------------------------------------

ENUM_CANDIDATES = {
    "device_type": ["Switch", "Router", "Switch-Router", "Firewall", "Load Balancer",
                    "Wireless Controller", "Access Point", "Printer", "IP Camera",
                    "VoIP Phone", "Hypervisor", "Virtual Machine", "Endpoint",
                    "Server", "Storage", "unknown", "Linux", "Windows"],
    "port_duplex": ["Full", "Half", "Auto", "Full-duplex", "Half-duplex", "Unknown"],
    "port_link": ["Connected", "Disconnected", "Up", "Down", "Unknown"],
    "port_status": ["Up", "Down", "Unknown", "Open", "Closed", "Connected"],
    "attached_virtual_switch_ipv6_enabled": ["true", "false", "True", "False",
                                             "1", "0", "yes", "no",
                                             "enabled", "disabled"],
    "attached_virtual_switch_type": ["Unknown", "Standard", "Distributed"],
    "attached_virtual_port_mode": ["Unknown", "Full-duplex", "Half-duplex",
                                   "Full", "Half"],
    "attached_virtual_port_configured_mode": ["Unknown", "Full-duplex", "Half-duplex"],
    "cisco_ise_session_state": ["AUTHENTICATED", "AUTHENTICATING", "DISCONNECTED",
                                "POSTURED", "STARTED", "authenticated", "garbage"],
    "open_ports": ["TCP:22", "TCP:22,80 UDP:53", "TCP:22,53,80,443 UDP:",
                   "22/tcp,80/tcp", "22", ""],
    "virtual_entity_type": ["VMACHINE", "VHOST", "VCLUSTER", "VDATACENTER"],
    "port_speed": ["1000", "10000", "Unknown", "1 Gbps", "10 Gbps", "auto"],
}


def probe_enums():
    rows = []
    manifest = []
    probe_id = "enum"
    idx = 100  # separate IP range so coverage and enum don't collide
    for field, candidates in ENUM_CANDIDATES.items():
        for v in candidates:
            rows.append(_row(idx, field, v, probe_id))
            manifest.append({"idx": idx, "ip": f"{PROBE_NET}{idx}",
                             "field": field, "value": v, "probe_id": probe_id})
            idx += 1
    path = _write(rows, "enums", list({m["field"] for m in manifest}))
    return path, manifest


# --- probe set: types -----------------------------------------------------

TYPE_VARIANTS = [
    ("short_ascii", "hello"),
    ("empty", ""),
    ("with_comma", "a,b,c"),
    ("with_quote", 'a"b'),
    ("unicode", "naïve-✓-日本"),
    ("len_256", "x" * 256),
    ("len_4096", "x" * 4096),
    ("numeric_str", "12345"),
    ("negative", "-1"),
    ("hex", "0xff"),
]


def probe_types(target_fields=None):
    """Type-stress a sample of string fields. Default: a representative subset."""
    if target_fields is None:
        target_fields = ["discovered_name", "device_model", "device_vendor",
                         "device_location", "device_contact", "os", "netbios_name",
                         "attached_device_name", "tenant", "vrf_name"]
    rows = []
    manifest = []
    probe_id = "type"
    idx = 150
    for field in target_fields:
        for tag, v in TYPE_VARIANTS:
            rows.append(_row(idx, field, v, probe_id))
            manifest.append({"idx": idx, "ip": f"{PROBE_NET}{idx}",
                             "field": field, "value": v, "variant": tag,
                             "probe_id": probe_id})
            idx += 1
            if idx > 253:
                break
        if idx > 253:
            break
    path = _write(rows, "types", target_fields)
    return path, manifest


# --- probe set: timestamps ------------------------------------------------

TS_VARIANTS = [
    ("epoch_sec", str(NOW_EPOCH)),
    ("epoch_ms", str(NOW_EPOCH * 1000)),
    ("space_naive", "2026-05-11 10:00:00"),
    ("iso_z", "2026-05-11T10:00:00Z"),
    ("iso_offset", "2026-05-11T10:00:00-07:00"),
    ("rfc1123", "Mon, 11 May 2026 10:00:00 GMT"),
    ("date_only", "2026-05-11"),
    ("garbage", "not-a-date"),
]


def probe_timestamps():
    rows = []
    manifest = []
    probe_id = "ts"
    idx = 200
    for field in ("first_discovered_timestamp", "last_discovered_timestamp"):
        for tag, v in TS_VARIANTS:
            r = {
                "ip_address": f"{PROBE_NET}{idx}",
                "discoverer": "probe",
                "discovered_name": f"{probe_id}-{field}-{tag}",
                field: v,
            }
            other = ("last_discovered_timestamp" if field == "first_discovered_timestamp"
                     else "first_discovered_timestamp")
            r[other] = NOW  # canonical string format on the partner field
            rows.append(r)
            manifest.append({"idx": idx, "ip": f"{PROBE_NET}{idx}",
                             "field": field, "value": v, "variant": tag,
                             "probe_id": probe_id})
            idx += 1
    path = _write(rows, "timestamps", CORE)
    return path, manifest


# --- probe set: conflicts -------------------------------------------------

CONFLICT_SETS = [
    # (label, dict of fields to set together)
    ("phys_vs_virt", {
        "physical_host_name": "CONFLICT_PHYS_HOST",
        "physical_host_ip_address": "10.10.10.1",
        "virtual_machine_name": "CONFLICT_VM",
        "virtual_machine_id": "vm-abc",
    }),
    ("attached_dev_vs_virt", {
        "attached_device_name": "CONFLICT_ATTACHED_DEV",
        "attached_device_port_name": "Gi0/1",
        "attached_virtual_switch_name": "CONFLICT_VSWITCH",
        "attached_virtual_port_name": "vmnic0",
    }),
    ("device_vs_phys", {
        "device_model": "CONFLICT_DEVMODEL",
        "device_vendor": "CONFLICT_DEVVENDOR",
        "physical_host_name": "CONFLICT_PHYS_2",
    }),
]


def probe_conflicts():
    rows = []
    manifest = []
    probe_id = "conf"
    idx = 240
    all_fields = set()
    for label, fields in CONFLICT_SETS:
        r = {
            "ip_address": f"{PROBE_NET}{idx}",
            "first_discovered_timestamp": YESTERDAY,
            "last_discovered_timestamp": NOW,
            "discoverer": "probe",
            "discovered_name": f"{probe_id}-{label}",
        }
        r.update(fields)
        all_fields.update(fields.keys())
        rows.append(r)
        manifest.append({"idx": idx, "ip": f"{PROBE_NET}{idx}",
                         "label": label, "fields": fields, "probe_id": probe_id})
        idx += 1
    path = _write(rows, "conflicts", list(all_fields))
    return path, manifest


# --- main: write all probes & manifests -----------------------------------

ALL_PROBES = {
    "coverage": probe_coverage,
    "enums": probe_enums,
    "types": probe_types,
    "timestamps": probe_timestamps,
    "conflicts": probe_conflicts,
}


def main():
    out = {}
    for name, fn in ALL_PROBES.items():
        path, manifest = fn()
        out[name] = {"csv": path, "manifest": manifest}
        print(f"[probe-gen] {name:11s} -> {path} ({len(manifest)} rows)")
    json.dump(out, open(f"{HERE}/probes/manifest.json", "w"), indent=2)


if __name__ == "__main__":
    main()
