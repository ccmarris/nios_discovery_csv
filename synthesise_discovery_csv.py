#!/usr/bin/env python3
# vim: tabstop=8 expandtab shiftwidth=4 softtabstop=4
"""
Description:

    Generate a Discovery Metadata CSV File for NIOS setdiscoverycsv import.

    Supports both IPv4 and IPv6 networks (NIOS exposes discoverydata on
    both ipv4address and ipv6address — a single CSV may mix protocols).

Requirements:
   Python 3.8+

Author: Chris Marrison

Copyright (c) 2024 Chris Marrison / Infoblox  (BSD-2-Clause)
"""

__version__ = "0.0.2"
__author__ = "Chris Marrison"
__author_email__ = "chris@infoblox.com"

import argparse
import csv
import ipaddress
import json
import logging
import random
import sys
import time
from typing import Iterable


# Canonical NetMRI IPAM Sync writable column set (doc-confirmed).
# These are the CSV header names that NIOS's import path actually accepts;
# many of the long human-friendly aliases in discovery_fields.json are
# silently dropped. See docs/CSV_FORMAT.md for the empirical evidence.
CANONICAL_COLUMNS = (
    "ip_address",
    "first_discovered_timestamp",
    "last_discovered_timestamp",
    "discoverer",
    "discovered_name",
    "mac_address",
    "netbios_name",
    "os",
    "device_vendor",
    "device_model",
    "device_type",
    "device_location",
    "device_contact",
    "open_ports",
)

# Minimal vendor/model/OS pools so the generated CSV looks plausible.
_VENDORS = (
    ("Cisco", ("Catalyst 9300-48P", "Catalyst 2960-X-48", "ISR 4451-X"),
     "Switch", ("Cisco IOS XE 17.12.3", "Cisco IOS XE 17.9.5")),
    ("Dell", ("Latitude 7440", "PowerEdge R750", "OptiPlex 7080"),
     "Endpoint", ("Windows 11 24H2", "Ubuntu 22.04.4 LTS")),
    ("Apple", ("MacBook Pro 14", "Mac mini M2"),
     "Endpoint", ("macOS Sonoma 14.5", "macOS Sequoia 15.1")),
    ("HP", ("LaserJet Pro M428fdw", "OfficeJet Pro 9015"),
     "Printer", ("HP FutureSmart 5",)),
    ("Aruba", ("AP-635", "AP-505"),
     "Wireless AP", ("ArubaOS 8.11.2.1",)),
)


def _parse_args() -> argparse.Namespace:
    parse = argparse.ArgumentParser(
        description="Generate NIOS discovery CSV (IPv4 or IPv6)"
    )
    parse.add_argument("-n", "--network", required=True,
                       help="Target CIDR. IPv4 (e.g. 198.18.30.0/24) or "
                            "IPv6 (e.g. 2001:db8:cafe::/64).")
    parse.add_argument("-c", "--count", type=int, default=10,
                       help="Number of host rows to generate (default 10).")
    parse.add_argument("-f", "--file", default="csv_data.csv",
                       help="Output CSV path (default csv_data.csv).")
    parse.add_argument("--seed", type=int, default=None,
                       help="RNG seed for deterministic output.")
    parse.add_argument("--discoverer", default="synthesise_discovery_csv",
                       help="Value for the `discoverer` column.")
    parse.add_argument("-d", "--debug", action="store_true",
                       help="Enable debug messages.")
    return parse.parse_args()


def _pick_addresses(network_cidr: str, count: int,
                    rng: random.Random) -> list[str]:
    """Return `count` host addresses inside `network_cidr`.

    For IPv4 networks, enumerates usable hosts and samples without
    replacement. For IPv6 networks (often /64), enumerating 2^64 hosts is
    not feasible — sample random interface IDs across the address span.
    """
    net = ipaddress.ip_network(network_cidr, strict=False)
    if isinstance(net, ipaddress.IPv6Network) and net.prefixlen < 100:
        base = int(net.network_address)
        span = net.num_addresses
        seen: set[int] = set()
        while len(seen) < count:
            seen.add(rng.randrange(1, span - 1))
        return [str(ipaddress.IPv6Address(base + o)) for o in sorted(seen)]
    hosts = list(net.hosts())
    if count > len(hosts):
        raise ValueError(
            f"count={count} exceeds usable hosts ({len(hosts)}) in {net}"
        )
    return [str(h) for h in sorted(rng.sample(hosts, count))]


def _mac_address(rng: random.Random) -> str:
    return ":".join(f"{rng.randint(0, 255):02x}" for _ in range(6))


def generate_rows(network_cidr: str, *, count: int,
                  discoverer: str = "synthesise_discovery_csv",
                  seed: int | None = None) -> list[dict]:
    """Yield discovery-CSV row dicts. Works for IPv4 and IPv6 networks."""
    rng = random.Random(seed)
    addresses = _pick_addresses(network_cidr, count, rng)
    now = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    yest = time.strftime("%Y-%m-%d %H:%M:%S",
                         time.gmtime(time.time() - 86400))
    rows: list[dict] = []
    for idx, ip in enumerate(addresses, start=1):
        vendor, models, dev_type, os_pool = rng.choice(_VENDORS)
        hostname = f"host-{idx:03d}.example.net"
        rows.append({
            "ip_address": ip,
            "first_discovered_timestamp": yest,
            "last_discovered_timestamp": now,
            "discoverer": discoverer,
            "discovered_name": hostname,
            "mac_address": _mac_address(rng),
            "netbios_name": f"HOST{idx:03d}",
            "os": rng.choice(os_pool),
            "device_vendor": vendor,
            "device_model": rng.choice(models),
            "device_type": dev_type,
            "device_location": "HQ - Floor 2 IDF",
            "device_contact": "netops@example.net",
            "open_ports": "TCP:22,80,443 UDP:",
        })
    return rows


def write_csv(rows: Iterable[dict], path: str) -> int:
    rows = list(rows)
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CANONICAL_COLUMNS,
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def main() -> int:
    args = _parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    try:
        rows = generate_rows(args.network, count=args.count,
                             discoverer=args.discoverer, seed=args.seed)
    except (ValueError, ipaddress.AddressValueError) as exc:
        logging.error("generation failed: %s", exc)
        return 1
    n = write_csv(rows, args.file)
    logging.info("wrote %d rows to %s", n, args.file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
