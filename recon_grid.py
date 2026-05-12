#!/usr/bin/env python3
"""
Phase A recon: read-only WAPI sweep of a NIOS grid.

Outputs:
  recon/wapi_discoverydata_schema.json   canonical field/type/enum map from the grid
  recon/grid_snapshot.json               existing discovered ipv4 records
  recon/discovery_devices.json           discovery:device records
  recon/networks.json                    networks + networkviews
  recon/csv_to_wapi_namemap.json         CSV-import name -> WAPI read-back name

No writes. Safe to run repeatedly.
"""
import configparser
import json
import os
import sys

import requests
import urllib3

urllib3.disable_warnings()

HERE = os.path.dirname(os.path.abspath(__file__))
RECON = os.path.join(HERE, "recon")
os.makedirs(RECON, exist_ok=True)


def load_cfg(ini=os.path.join(HERE, "gm.ini")):
    c = configparser.ConfigParser()
    c.read(ini)
    n = c["NIOS"]
    return {k: n[k].strip("'\"") for k in n}


def wapi(cfg, path, **params):
    url = f"https://{cfg['gm']}/wapi/{cfg['api_version']}/{path}"
    r = requests.get(url, params=params, auth=(cfg["user"], cfg["pass"]),
                     verify=False, timeout=30)
    r.raise_for_status()
    return r.json()


# CSV-import field name -> WAPI read-back name. Derived from comparing
# discovery_fields.json (Chris's CSV doc) against the live grid's
# discovered_data sub-schema. The CSV import accepts the long human-friendly
# names; the WAPI returns these terse internal names. This map lets the
# verifier round-trip probes by name.
CSV_TO_WAPI = {
    "first_discovered_timestamp": "first_discovered",
    "last_discovered_timestamp": "last_discovered",
    "discovered_mac_address": "mac_address",
    "device_management_ip": "mgmt_ip_address",
    "physical_host_ip_address": "vmhost_ip_address",
    "physical_host_mac_address": "vmhost_mac_address",
    "physical_host_name": "vmhost_name",
    "physical_host's_nic_names": "vmhost_nic_names",
    "physical_host_cidr_subnet": "vmhost_subnet_cidr",
    "virtual_machine_id": "vmi_id",
    "virtual_machine_name": "vmi_name",
    "virtual_machine_tenant_id": "vmi_tenant_id",
    "virtual_machine_port_group": "vlan_port_group",
    "virtual_host": "v_host",
    "virtual_host_adapter": "v_adapter",
    "virtual_cluster": "v_cluster",
    "virtual_datacenter": "v_datacenter",
    "virtual_entity_name": "v_entity_name",
    "virtual_entity_type": "v_entity_type",
    "virtual_switch": "v_switch",
    "attached_device_address": "network_component_ip",
    "attached_device_contact": "network_component_contact",
    "attached_device_description": "network_component_description",
    "attached_device_location": "network_component_location",
    "attached_device_model": "network_component_model",
    "attached_device_name": "network_component_name",
    "attached_device_port": "network_component_port_number",
    "attached_device_port_description": "network_component_port_description",
    "attached_device_port_id": "network_component_port_number",
    "attached_device_port_name": "network_component_port_name",
    "attached_device_type": "network_component_type",
    "attached_device_vendor": "network_component_vendor",
    "attached_virtual_port_configured_mode": "vport_conf_mode",
    "attached_virtual_port_configured_speed": "vport_conf_speed",
    "attached_virtual_port_link_status": "vport_link_status",
    "attached_virtual_port_mac_address": "vport_mac_address",
    "attached_virtual_port_mode": "vport_mode",
    "attached_virtual_port_name": "vport_name",
    "attached_virtual_port_speed": "vport_speed",
    "attached_virtual_switch_id": "vswitch_id",
    "attached_virtual_switch_ipv6_enabled": "vswitch_ipv6_enabled",
    "attached_virtual_switch_name": "vswitch_name",
    "attached_virtual_switch_type": "vswitch_type",
    "attached_virtual_switch_vtep_dhcp_server": "vswitch_tep_dhcp_server",
    "attached_virtual_switch_vtep_ip": "vswitch_tep_ip",
    "attached_virtual_switch_vtep_multicast": "vswitch_tep_multicast",
    "attached_virtual_switch_vtep_port_group": "vswitch_tep_port_group",
    "attached_virtual_switch_vtep_type": "vswitch_tep_type",
    "attached_virtual_switch_vtep_vlan": "vswitch_tep_vlan",
    "network_segment_available_ports": "vswitch_available_ports_count",
    "network_segment_id": "vswitch_segment_id",
    "network_segment_name": "vswitch_segment_name",
    "network_segment_port_group": "vswitch_segment_port_group",
    "network_segment_type": "vswitch_segment_type",
    "vlan_name": "port_vlan_name",
    "vlan_id": "port_vlan_number",
    "vlan_description": "port_vlan_description",
    "port_link": "port_link_status",
    "ssid": "ap_ssid",
    "epg": "endpoint_groups",
    "cisco_ise_end_point_profile": "cisco_ise_endpoint_profile",
    "bridge_domain": "bridge_domain",
}


def main():
    cfg = load_cfg()
    print(f"[recon] target: {cfg['gm']} {cfg['api_version']}")

    # 1. Full ipv4address schema (includes nested discovered_data struct)
    schema = wapi(cfg, "ipv4address",
                  _schema=1, _schema_version=2, _get_doc=1, _schema_searchable=1)
    dd = next(f for f in schema["fields"] if f["name"] == "discovered_data")
    fields = dd["schema"]["fields"]
    out = {}
    for f in fields:
        out[f["name"]] = {
            "type": (f.get("type") or ["?"])[0],
            "is_array": f.get("is_array", False),
            "doc": f.get("doc", ""),
            "supports": f.get("supports", ""),
            **({"enum_values": f["enum_values"]} if f.get("enum_values") else {}),
        }
    json.dump(out, open(f"{RECON}/wapi_discoverydata_schema.json", "w"), indent=2)
    print(f"[recon] {len(out)} discoverydata fields ->"
          f" recon/wapi_discoverydata_schema.json")

    # 2. Network views + networks
    views = wapi(cfg, "networkview", _return_fields="name,is_default")
    nets = wapi(cfg, "network", _return_fields="network,network_view,comment")
    json.dump({"networkviews": views, "networks": nets},
              open(f"{RECON}/networks.json", "w"), indent=2)
    print(f"[recon] {len(views)} views, {len(nets)} networks -> recon/networks.json")

    # 3. Discovered ipv4 addresses across every known network
    snap = []
    for net in nets:
        rows = wapi(cfg, "ipv4address",
                    network=net["network"],
                    network_view=net["network_view"],
                    status="USED",
                    _max_results=2000,
                    _return_fields="ip_address,mac_address,names,types,usage,discovered_data")
        snap.extend(rows if isinstance(rows, list) else [])
    json.dump(snap, open(f"{RECON}/grid_snapshot.json", "w"), indent=2)
    populated = [r for r in snap if r.get("discovered_data")]
    print(f"[recon] {len(snap)} USED ipv4 / {len(populated)} with discoverydata"
          f" -> recon/grid_snapshot.json")

    # 4. discovery:device for vendor/model/type universe
    devs = wapi(cfg, "discovery:device",
                _return_fields="name,model,vendor,type,os_version,description,location",
                _max_results=2000)
    json.dump(devs, open(f"{RECON}/discovery_devices.json", "w"), indent=2)
    print(f"[recon] {len(devs)} discovery:device records"
          f" -> recon/discovery_devices.json")

    # 5. Persist name map
    json.dump(CSV_TO_WAPI, open(f"{RECON}/csv_to_wapi_namemap.json", "w"), indent=2)
    print(f"[recon] {len(CSV_TO_WAPI)} CSV->WAPI name mappings"
          f" -> recon/csv_to_wapi_namemap.json")

    # Summary: real values observed
    seen_types = sorted({r["discovered_data"].get("device_type")
                         for r in populated if r["discovered_data"].get("device_type")})
    seen_vendors = sorted({r["discovered_data"].get("device_vendor")
                           for r in populated if r["discovered_data"].get("device_vendor")})
    seen_discoverers = sorted({r["discovered_data"].get("discoverer")
                               for r in populated if r["discovered_data"].get("discoverer")})
    print()
    print(f"[recon] observed device_type values: {seen_types}")
    print(f"[recon] observed device_vendor values: {seen_vendors}")
    print(f"[recon] observed discoverer values: {seen_discoverers}")


if __name__ == "__main__":
    sys.exit(main())
