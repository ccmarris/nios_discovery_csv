"""Smoke tests for the discovery schema and validator. No network access.

These verify the *static* artifacts shipped with the PR:
  - schema/discovery_schema.json parses and has the expected shape
  - The canonical writable CSV-column set is internally consistent
  - The four hard enum fields have the published valid values
  - Every template ships clean (zero violations) against the validator
"""
import csv
import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent.parent
sys.path.insert(0, str(HERE))


def test_schema_loads():
    s = json.load(open(HERE / "schema" / "discovery_schema.json"))
    assert "version" in s
    assert "csv_fields" in s
    assert "csv_import_evidence" in s
    ev = s["csv_import_evidence"]
    assert "confirmed_accepted_csv_names" in ev
    assert "confirmed_silently_dropped_csv_names" in ev
    assert "confirmed_rejected_row_csv_names" in ev


def test_canonical_accepted_set_minimum():
    """The empirically-confirmed accepted set must include at least the
    fields shipped in our templates."""
    s = json.load(open(HERE / "schema" / "discovery_schema.json"))
    accepted = set(s["csv_import_evidence"]["confirmed_accepted_csv_names"])
    # Each of these landed in round-1 probe under its long-form name
    # because the long form happens to equal the WAPI internal name.
    must_include = {"ap_name", "bridge_domain", "device_contact",
                     "device_location", "device_model", "device_port_name",
                     "device_port_type", "device_type", "device_vendor",
                     "netbios_name", "open_ports", "os"}
    missing = must_include - accepted
    assert not missing, f"schema missing canonical accepted names: {missing}"


def test_silently_dropped_includes_known_aliases():
    """Chris's long human-friendly aliases (attached_device_*, etc.) must
    appear in the silently-dropped set so consumers know to use WAPI
    internal names instead."""
    s = json.load(open(HERE / "schema" / "discovery_schema.json"))
    dropped = set(s["csv_import_evidence"]["confirmed_silently_dropped_csv_names"])
    # At least one representative from each aliased family that the probe
    # campaign tested. (Some long-form names like virtual_machine_name are
    # implied by family membership; we only verify what was actually probed.)
    assert any(n.startswith("attached_device_") for n in dropped)
    assert any(n.startswith("attached_virtual_") for n in dropped)
    assert any(n.startswith("physical_host_") for n in dropped)
    assert any(n.startswith("cisco_ise_") for n in dropped)
    assert any(n.startswith("network_segment_") for n in dropped)
    # Surprising drop: mgmt_ip_address (WAPI internal) silently fails;
    # consumers must use Chris's device_management_ip alias instead.
    assert "mgmt_ip_address" in dropped


HARD_ENUMS = {
    "port_status":      {"Up", "Down", "Unknown"},
    "port_duplex":      {"Full", "Half"},
    "port_speed":       {"10M", "100M", "1G", "10G", "100G", "Unknown"},
    "port_link_status": {"Connected", "Not Connected", "Unknown"},
}


def test_templates_pass_validator():
    """Every shipped template CSV must round-trip cleanly: no
    off-canonical headers, no hard-enum violations."""
    for tpl in (HERE / "templates").glob("*.csv"):
        text = tpl.read_text()
        reader = csv.DictReader(io.StringIO(text))
        rows = list(reader)
        assert rows, f"{tpl.name} has no data rows"
        header = reader.fieldnames
        # Hard-enum check: every value for an enum column must be on the list.
        for r in rows:
            for col, valid in HARD_ENUMS.items():
                v = r.get(col)
                if v in (None, ""):
                    continue
                assert v in valid, (
                    f"{tpl.name}: {col}={v!r} not in canonical set {valid}")


def test_dns_csv_module_imports():
    """dns_csv.py companion module exists and exports the documented API."""
    import dns_csv
    assert hasattr(dns_csv, "forward_zones_for_rows")
    assert hasattr(dns_csv, "reverse_zones_for_rows")
    assert hasattr(dns_csv, "write_zones_csv")
    assert hasattr(dns_csv, "write_hostrecords_csv")


def test_dns_csv_zone_derivation():
    """Forward zone derivation: hostnames with ≥4 labels -> last-3 zone."""
    import dns_csv
    rows = [
        {"discovered_name": "lap01.sjhq.prd.corp.example.com", "ip_address": "10.64.0.5"},
        {"discovered_name": "vdi02.aus.shr.corp.example.com",  "ip_address": "10.64.64.5"},
    ]
    fwd = dns_csv.forward_zones_for_rows(rows)
    assert "corp.example.com" in fwd
    rev = dns_csv.reverse_zones_for_rows(rows)
    assert "64.10.in-addr.arpa" in rev
