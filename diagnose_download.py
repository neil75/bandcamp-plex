#!/usr/bin/env python3
"""Diagnostic: visit a Bandcamp item page and dump what download-related
data is present.  Run on the Pi with:

    /opt/bandcamp-plex/venv/bin/python diagnose_download.py \
        /etc/bandcamp-plex/cookies.txt \
        https://aotns.bandcamp.com/album/the-golden-seal
"""
from __future__ import annotations
import json, re, sys
from http.cookiejar import MozillaCookieJar
from pathlib import Path
from bs4 import BeautifulSoup
import requests

cookies_file = Path(sys.argv[1])
item_url = sys.argv[2]

jar = MozillaCookieJar()
jar.load(str(cookies_file), ignore_discard=True, ignore_expires=True)
sess = requests.Session()
sess.cookies = jar

print(f"=== Fetching {item_url} ===")
resp = sess.get(item_url, timeout=30)
print(f"Status: {resp.status_code}")
print(f"URL after redirects: {resp.url}")

html = resp.text
soup = BeautifulSoup(html, "html.parser")

# 1) pagedata blob
node = soup.find(id="pagedata")
if node and node.get("data-blob"):
    blob = json.loads(node["data-blob"])
    print("\n=== pagedata keys ===")
    print(sorted(blob.keys()))
    for k in ("free_download_page", "freeDownloadPage", "download_page_url",
              "download_url", "download_perm", "is_purchased",
              "has_digital_download", "current_fan", "fan_data",
              "fan_tralbum_data", "download_data", "identities"):
        if k in blob:
            val = blob[k]
            if isinstance(val, dict) and len(str(val)) > 2000:
                print(f"  {k}: <dict with {len(val)} keys: {sorted(val.keys())[:20]}>")
            elif isinstance(val, dict):
                print(f"  {k}: {json.dumps(val, indent=2)}")
            else:
                print(f"  {k}: {val}")
else:
    print("\nNo pagedata blob found")

# 2) tralbum data
tralbum_node = soup.find(attrs={"data-tralbum": True})
if tralbum_node:
    tralbum = json.loads(tralbum_node["data-tralbum"])
    print("\n=== tralbum keys ===")
    print(sorted(tralbum.keys()))
    for k in ("free_download_page", "freeDownloadPage", "download_page_url",
              "id", "item_type", "is_purchased", "has_digital_download",
              "is_preorder", "tralbum_subscriber_only", "items_purchased",
              "current"):
        if k in tralbum:
            val = tralbum[k]
            if isinstance(val, dict) and len(str(val)) > 2000:
                print(f"  {k}: <dict with {len(val)} keys: {sorted(val.keys())[:20]}>")
            elif isinstance(val, dict):
                print(f"  {k}: {json.dumps(val, indent=2)}")
            else:
                print(f"  {k}: {val}")
else:
    print("\nNo tralbum data found")

# 3) data-buy blob
buy_node = soup.find(attrs={"data-buy": True})
if buy_node:
    buy = json.loads(buy_node["data-buy"])
    print("\n=== data-buy keys ===")
    print(sorted(buy.keys()))
    for k, v in buy.items():
        print(f"  {k}: {v}")
else:
    print("\nNo data-buy blob found")

# 4) all links containing "download"
print("\n=== Links containing 'download' ===")
for a in soup.find_all("a", href=True):
    if "download" in a["href"].lower():
        print(f"  {a.get('class', '')} -> {a['href']}")

# 5) any element with download-related classes/ids
print("\n=== Elements with download-related class/id ===")
for el in soup.find_all(True):
    cls = " ".join(el.get("class", []))
    eid = el.get("id", "")
    if "download" in cls.lower() or "download" in eid.lower():
        text = el.get_text(strip=True)[:100] if el.get_text(strip=True) else ""
        print(f"  <{el.name} class='{cls}' id='{eid}'> {text}")

# 6) check collection download page (no sig)
print("\n=== Trying collection download page (no sig) ===")
# We need sale_item_id from the tralbum or pagedata
sale_item_id = None
if tralbum_node:
    tralbum = json.loads(tralbum_node["data-tralbum"])
    sale_item_id = tralbum.get("id")
    item_type = tralbum.get("item_type", "album")

if node and node.get("data-blob"):
    blob = json.loads(node["data-blob"])
    for k in ("sale_item_id", "item_id", "tralbum_param"):
        if k in blob:
            print(f"  pagedata.{k}: {blob[k]}")

# 7) Try mobile API
if sale_item_id:
    type_char = "a" if item_type == "album" else "t"
    print(f"\n=== Trying mobile download API (id={sale_item_id}, type={type_char}) ===")
    mobile_url = f"https://bandcamp.com/api/mobile/25/tralbum_download?payment_id=0&sitem_id=0&id={sale_item_id}&type={type_char}&encoding=json"
    r2 = sess.get(mobile_url, timeout=30)
    print(f"  Status: {r2.status_code}")
    if r2.status_code == 200:
        try:
            print(f"  Response: {r2.json()}")
        except Exception:
            print(f"  Response (text): {r2.text[:500]}")
    else:
        print(f"  Response: {r2.text[:500]}")

# 8) Try purchases page
print("\n=== Checking collection page for download URLs ===")
# Get username from cookies page
profile_resp = sess.get("https://bandcamp.com", timeout=30)
profile_soup = BeautifulSoup(profile_resp.text, "html.parser")
# Look for fan page link
fan_link = profile_soup.find("a", href=re.compile(r"bandcamp\.com/[^/]+$"))
if fan_link:
    print(f"  Fan page: {fan_link['href']}")
