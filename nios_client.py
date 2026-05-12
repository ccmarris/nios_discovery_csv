"""WAPI client — extracted from nios_discovery_import.py so probe and verifier
can share session/upload/readback. No CLI here; just functions.
"""
import configparser
import os

import requests
import urllib3

urllib3.disable_warnings()


def _read_dotenv(path):
    """Tiny .env parser — KEY=VALUE, # comments, whitespace ignored. No quotes."""
    if not os.path.exists(path):
        return {}
    out = {}
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        # strip inline comments and surrounding whitespace/quotes
        v = v.split("#", 1)[0].strip().strip("'\"")
        out[k.strip()] = v
    return out


def load_cfg(ini_path=None):
    """Resolve grid config from (in order of precedence):
      1. real env vars (NIOS_GM, NIOS_USER, ...) — for CI
      2. .env file in the repo root
      3. gm.ini (legacy Chris-style ini) at ini_path
      4. defaults
    Returns a dict with keys: gm, api_version, user, pass, valid_cert
    """
    here = os.path.dirname(os.path.abspath(__file__))
    dotenv = _read_dotenv(os.path.join(here, ".env"))

    def pick(env_key, ini_key, default=""):
        if os.environ.get(env_key):
            return os.environ[env_key]
        if env_key in dotenv:
            return dotenv[env_key]
        return None  # signal to fall through to ini

    cfg = {}
    keys = [("NIOS_GM", "gm"), ("NIOS_API_VERSION", "api_version"),
            ("NIOS_USER", "user"), ("NIOS_PASS", "pass"),
            ("NIOS_VERIFY_CERT", "valid_cert")]
    for env_key, ini_key in keys:
        v = pick(env_key, ini_key)
        if v is not None:
            cfg[ini_key] = v

    # Fall back to gm.ini for any missing keys
    if ini_path is None:
        ini_path = os.path.join(here, "gm.ini")
    if os.path.exists(ini_path):
        c = configparser.ConfigParser()
        c.read(ini_path)
        if "NIOS" in c:
            for k in c["NIOS"]:
                cfg.setdefault(k, c["NIOS"][k].strip("'\""))

    cfg.setdefault("api_version", "v2.12")
    cfg.setdefault("valid_cert", "false")
    cfg.setdefault("user", "admin")
    cfg.setdefault("pass", "infoblox")
    return cfg


class NiosClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.base = f"https://{cfg['gm']}/wapi/{cfg['api_version']}/"
        self.auth = (cfg["user"], cfg["pass"])
        self.verify = cfg.get("valid_cert", "false").lower() == "true"

    def get(self, path, **params):
        r = requests.get(self.base + path, params=params,
                         auth=self.auth, verify=self.verify, timeout=60)
        if not r.ok:
            raise RuntimeError(f"GET {path} {r.status_code}: {r.text}")
        return r.json()

    def post(self, path, json_body=None, **params):
        r = requests.post(self.base + path, params=params, json=json_body,
                          auth=self.auth, verify=self.verify, timeout=60)
        if not r.ok:
            raise RuntimeError(f"POST {path} {r.status_code}: {r.text}")
        return r.json()

    def delete(self, ref):
        r = requests.delete(self.base + ref, auth=self.auth, verify=self.verify, timeout=60)
        if not r.ok:
            raise RuntimeError(f"DELETE {ref} {r.status_code}: {r.text}")
        return r.json() if r.text else {}

    def upload_discovery_csv(self, csv_path, network_view="default", merge=True,
                              verbose=False):
        def vlog(*a):
            if verbose: print("[upload]", *a)
        # 1. uploadinit
        r = requests.post(self.base + "fileop",
                          params={"_function": "uploadinit",
                                  "filename": os.path.basename(csv_path)},
                          auth=self.auth, verify=self.verify, timeout=60)
        vlog("uploadinit", r.status_code, r.text[:300])
        r.raise_for_status()
        init = r.json()
        upload_url = init["url"]
        token = init["token"]
        cookies = {"ibapauth": r.cookies["ibapauth"]}

        # 2. upload the file
        with open(csv_path, "rb") as fh:
            r = requests.post(upload_url,
                              files={"filedata": fh},
                              cookies=cookies, verify=self.verify, timeout=120)
            vlog("upload", r.status_code, r.text[:300])
            r.raise_for_status()

        # 3. setdiscoverycsv
        r = requests.post(self.base + "fileop",
                          params={"_function": "setdiscoverycsv",
                                  "token": token,
                                  "merge_data": merge,
                                  "network_view": network_view},
                          cookies=cookies, verify=self.verify, timeout=120)
        vlog("setdiscoverycsv", r.status_code, "body:", r.text[:500])
        if not r.ok:
            raise RuntimeError(f"setdiscoverycsv failed {r.status_code}: {r.text}")
        try:
            return r.json()
        except Exception:
            return {"status_code": r.status_code, "text": r.text}

    def csv_import(self, csv_path, operation="INSERT", on_error="CONTINUE",
                    update_method="OVERRIDE", separator="COMMA"):
        """Standard NIOS CSV import (fileop?_function=csv_import) — for DNS
        zones, host records, fixed addresses, etc. Different from
        setdiscoverycsv. Handles millions of rows per Infoblox docs.

        operation: INSERT|UPDATE|REPLACE|DELETE|CUSTOM
                   (NIOS rejects OVERRIDE; REPLACE fails on empty zones
                   with "Perform INSERT operation instead of REPLACE" —
                   use INSERT for first writes.)
        on_error : CONTINUE|STOP
        """
        # 1. uploadinit
        r = requests.post(self.base + "fileop",
                          params={"_function": "uploadinit",
                                  "filename": os.path.basename(csv_path)},
                          auth=self.auth, verify=self.verify, timeout=60)
        r.raise_for_status()
        init = r.json()
        cookies = {"ibapauth": r.cookies["ibapauth"]}
        # 2. upload
        with open(csv_path, "rb") as fh:
            r = requests.post(init["url"], files={"filedata": fh},
                              cookies=cookies, verify=self.verify, timeout=300)
            r.raise_for_status()
        # 3. csv_import — kicks off a csvimporttask
        r = requests.post(self.base + "fileop",
                          params={"_function": "csv_import",
                                  "token": init["token"],
                                  "operation": operation,
                                  "on_error": on_error,
                                  "update_method": update_method,
                                  "separator": separator},
                          cookies=cookies, verify=self.verify, timeout=120)
        if not r.ok:
            raise RuntimeError(f"csv_import failed {r.status_code}: {r.text[:500]}")
        return r.json()

    def get_ipv4_discoverydata(self, network, network_view, fields=None):
        """Return list of {ip_address, discovered_data} dicts for a network."""
        rf = "ip_address,mac_address,names,types,usage,discovered_data"
        if fields:
            rf = fields
        rows = self.get("ipv4address",
                        network=network, network_view=network_view,
                        _max_results=4000, _return_fields=rf)
        if isinstance(rows, dict) and rows.get("Error"):
            raise RuntimeError(rows["Error"])
        return rows
