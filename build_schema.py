"""Build schema/discovery_schema.json by merging:
  - discovery_fields.json           (Chris's CSV import names + UI labels)
  - recon/wapi_discoverydata_schema.json (live WAPI types + enum_values + doc)
  - recon/csv_to_wapi_namemap.json  (CSV <-> WAPI translation)
  - recon/grid_snapshot.json        (real-world observed values)

Output (per CSV field):
  {
    ui_label, csv_name, wapi_name, type, is_array, doc, supports,
    enum_values (from grid schema if any),
    observed_values (from existing discoverydata),
    notes
  }
"""
import json
import os
from collections import Counter, defaultdict


def main() -> int:
    HERE = os.path.dirname(os.path.abspath(__file__))
    ui_to_csv = json.load(open(f"{HERE}/discovery_fields.json"))
    wapi_schema = json.load(open(f"{HERE}/recon/wapi_discoverydata_schema.json"))
    namemap = json.load(open(f"{HERE}/recon/csv_to_wapi_namemap.json"))
    snapshot = json.load(open(f"{HERE}/recon/grid_snapshot.json"))

    # observed values per WAPI field
    observed = defaultdict(Counter)
    for r in snapshot:
        dd = r.get("discovered_data") or {}
        for k, v in dd.items():
            if v not in (None, "", []):
                observed[k][str(v)[:200]] += 1

    # Empirical CSV-import acceptance from two probe rounds:
    #   probe_results_coverage.json    - round 1, long CSV-doc names (Chris's discovery_fields.json)
    #   probe_results_wapi_chunked.json - round 2, WAPI-internal names on a fresh test grid
    # Round-2 chunks that completed cleanly: 1, 3, 4. Chunks 2 + 5 lost to grid degradation
    # (state=ERROR or connection refused mid-task); their rejected_row results are unreliable.
    UNRELIABLE_ROUND2_FIELDS = {
        # Chunk 2 had discoverytask state=ERROR
        "device_contact", "device_location", "device_model", "device_port_name",
        "device_port_type", "device_type", "device_vendor", "discovered_name",
        "discoverer", "endpoint_groups",
        # Chunk 5 had grid HTTPS refused mid-task (rows uploaded but task never finished)
        "port_link_status", "port_speed", "port_status", "port_type",
        "port_vlan_description", "port_vlan_name", "port_vlan_number",
        "task_name", "tenant", "v_adapter",
    }
    probe_classifications = {}
    round1_path = f"{HERE}/probe_results_coverage.json"
    if os.path.exists(round1_path):
        for entry in json.load(open(round1_path)):
            probe_classifications[entry["field"]] = (entry["classification"], "round1_long_name")
    round2_path = f"{HERE}/probe_results_wapi_chunked.json"
    if os.path.exists(round2_path):
        for entry in json.load(open(round2_path)):
            if entry["field"] in UNRELIABLE_ROUND2_FIELDS:
                continue  # chunk task errored or grid crashed mid-batch
            # round 2 trumps round 1 if both present (round 2 used the WAPI name directly)
            probe_classifications[entry["field"]] = (entry["classification"], "round2_wapi_name")

    # inverse map: wapi -> csv
    wapi_to_csv = {v: k for k, v in namemap.items()}

    schema = {}
    all_csv_fields = set(ui_to_csv.values())
    csv_to_ui = {v: k for k, v in ui_to_csv.items()}

    for csv_name in sorted(all_csv_fields):
        wapi_name = namemap.get(csv_name, csv_name)
        w = wapi_schema.get(wapi_name, {})
        obs = observed.get(wapi_name, Counter())
        entry = {
            "ui_label": csv_to_ui.get(csv_name, ""),
            "csv_name": csv_name,
            "wapi_name": wapi_name,
            "type": w.get("type", "string"),
            "is_array": w.get("is_array", False),
            "doc": w.get("doc", ""),
            "supports": w.get("supports", ""),
        }
        if w.get("enum_values"):
            entry["enum_values"] = w["enum_values"]
        if obs:
            entry["observed_values"] = [v for v, _ in obs.most_common(15)]
        if csv_name in probe_classifications:
            cls, source = probe_classifications[csv_name]
            entry["csv_probe"] = cls
            entry["csv_probe_source"] = source
        schema[csv_name] = entry

    # WAPI fields with no CSV mapping (fields that exist on read but unclear if
    # settable via CSV — worth listing for completeness).
    extra = {}
    for wapi_name, w in wapi_schema.items():
        if wapi_name in wapi_to_csv:
            continue
        # skip a few WAPI-internal ones
        if wapi_name in ("cmp_type", "duid"):
            # cmp_type / duid: read-only IPv6/discovery-internal
            pass
        entry = {
            "wapi_name": wapi_name,
            "type": w.get("type", "string"),
            "is_array": w.get("is_array", False),
            "doc": w.get("doc", ""),
            "supports": w.get("supports", ""),
            "csv_mapping_unknown": True,
        }
        if w.get("enum_values"):
            entry["enum_values"] = w["enum_values"]
        obs = observed.get(wapi_name, Counter())
        if obs:
            entry["observed_values"] = [v for v, _ in obs.most_common(15)]
        extra[wapi_name] = entry

    accepted_csv_names = sorted(k for k, v in probe_classifications.items()
                                 if v[0] == "accepted_exact")
    silently_dropped_csv_names = sorted(k for k, v in probe_classifications.items()
                                         if v[0] == "silently_dropped")
    rejected_csv_names = sorted(k for k, v in probe_classifications.items()
                                 if v[0] == "rejected_row")

    out = {
        "version": "0.3",
        "source": ("merged from discovery_fields.json + live WAPI struct on"
                   " 10.10.0.54 v2.12 + empirical CSV-import probe results"
                   " across two rounds; round 1 (Chris's long names, 63/84 rows"
                   " before crash) + round 2 (WAPI internal names, chunks 1+3+4"
                   " of 9 clean, 50 rows total; chunks 2+5 unreliable)."),
        "csv_import_evidence": {
            "method": "fileop?_function=setdiscoverycsv via 198.51.100.0/24 in"
                      " network_view=discovery_probe; readback via"
                      " /ipv4address?network=...&_return_fields=discovered_data",
            "confirmed_accepted_csv_names": accepted_csv_names,
            "confirmed_silently_dropped_csv_names": silently_dropped_csv_names,
            "confirmed_rejected_row_csv_names": rejected_csv_names,
            "rule": ("CSV header names that match WAPI internal names are accepted."
                     " Long human-friendly names from discovery_fields.json that DO"
                     " NOT match a WAPI internal name are silently dropped."
                     " The full set of accepted CSV names is therefore the WAPI"
                     " discoverydata field names (see wapi_only_fields below for"
                     " the inverse view)."),
        },
        "csv_fields": schema,
        "wapi_only_fields": extra,
        "groups": {
            "physical_host": [k for k in schema if k.startswith("physical_host")],
            "virtual_machine": [k for k in schema if k.startswith("virtual_machine")],
            "virtual_host_cluster": ["virtual_host", "virtual_host_adapter", "virtual_cluster",
                                     "virtual_datacenter", "virtual_switch",
                                     "virtual_entity_name", "virtual_entity_type"],
            "attached_device": [k for k in schema if k.startswith("attached_device")],
            "attached_virtual_port": [k for k in schema if k.startswith("attached_virtual_port")],
            "attached_virtual_switch": [k for k in schema if k.startswith("attached_virtual_switch")],
            "cisco_ise": [k for k in schema if k.startswith("cisco_ise")],
            "ap_wireless": ["ap_name", "ssid"],
            "vlan": [k for k in schema if k.startswith("vlan")],
            "vrf": [k for k in schema if k.startswith("vrf")],
            "network_segment": [k for k in schema if k.startswith("network_segment")],
        },
        "format_rules": {
            "timestamps": {
                "csv_format": "YYYY-MM-DD HH:MM:SS (GMT)",
                "wapi_readback": "uint epoch seconds",
                "fields": ["first_discovered_timestamp", "last_discovered_timestamp"],
            },
            "open_ports": {
                "format": 'literal: "TCP:port1,port2,... UDP:port1,port2,..."',
                "example": "TCP:22,53,80,443 UDP:67",
                "empty_proto": 'trailing colon, e.g. "TCP:22 UDP:" means no UDP open ports',
            },
            "device_type": {
                "kind": "free string in practice; conventional values from NetMRI category",
                "observed": ["Switch", "Router", "Switch-Router", "vNIOS",
                             "Linux", "FreeBSD", "Windows", "OpenBSD", "unknown"],
            },
        },
    }

    os.makedirs(f"{HERE}/schema", exist_ok=True)
    with open(f"{HERE}/schema/discovery_schema.json", "w") as fh:
        json.dump(out, fh, indent=2)

    print(f"[schema] {len(schema)} CSV-mapped fields, {len(extra)} WAPI-only fields")
    print("[schema] wrote schema/discovery_schema.json")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
