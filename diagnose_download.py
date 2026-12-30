#!/usr/bin/env python3
"""Diagnostic: check how to get download URLs from Bandcamp collection.

    sudo /opt/bandcamp-plex/venv/bin/python ~/bandcamp-plex/diagnose_download.py \
        /etc/bandcamp-plex/cookies.txt neilsherwood
"""
from __future__ import annotations
import json, re, sys
from http.cookiejar import MozillaCookieJar
from pathlib import Path
from bs4 import BeautifulSoup
import requests

cookies_file = Path(sys.argv[1])
username = sys.argv[2]

jar = MozillaCookieJar()
jar.load(str(cookies_file), ignore_discard=True, ignore_expires=True)
sess = requests.Session()
sess.cookies = jar

# 1) Check cookie domains
print("=== Cookie domains ===")
domains = set()
for c in jar:
    domains.add(c.domain)
for d in sorted(domains):
    count = sum(1 for c in jar if c.domain == d)
    print(f"  {d}: {count} cookie(s)")

# 2) Visit collection page
print(f"\n=== Fetching https://bandcamp.com/{username} ===")
resp = sess.get(f"https://bandcamp.com/{username}", timeout=30)
print(f"Status: {resp.status_code}")
soup = BeautifulSoup(resp.text, "html.parser")
node = soup.find(id="pagedata")
if node and node.get("data-blob"):
    blob = json.loads(node["data-blob"])
    print(f"pagedata keys: {sorted(blob.keys())}")

    cdata = blob.get("collection_data") or {}
    rdl = cdata.get("redownload_urls") or {}
    print(f"redownload_urls count: {len(rdl)}")
    if rdl:
        first_key = next(iter(rdl))
        print(f"  sample: {first_key} -> {rdl[first_key]}")

    fan_data = blob.get("fan_data") or {}
    print(f"fan_id: {fan_data.get('fan_id')}")

    item_cache = ((blob.get("item_cache") or {}).get("collection")) or {}
    print(f"item_cache count: {len(item_cache)}")
    if item_cache:
        sample_key = next(iter(item_cache))
        sample = item_cache[sample_key]
        print(f"  sample item keys: {sorted(sample.keys())}")
        for k in ("sale_item_id", "sale_item_type", "item_id", "item_type",
                   "band_name", "item_title", "item_url", "redownload_url",
                   "download_url", "download_page_url", "token"):
            if k in sample:
                print(f"    {k}: {sample[k]}")

# 3) Visit purchases page
print(f"\n=== Fetching https://bandcamp.com/{username}/purchases ===")
resp2 = sess.get(f"https://bandcamp.com/{username}/purchases", timeout=30)
print(f"Status: {resp2.status_code}")
print(f"URL after redirects: {resp2.url}")
soup2 = BeautifulSoup(resp2.text, "html.parser")
node2 = soup2.find(id="pagedata")
if node2 and node2.get("data-blob"):
    blob2 = json.loads(node2["data-blob"])
    print(f"pagedata keys: {sorted(blob2.keys())}")

    cdata2 = blob2.get("collection_data") or {}
    rdl2 = cdata2.get("redownload_urls") or {}
    print(f"redownload_urls count: {len(rdl2)}")
    if rdl2:
        first_key = next(iter(rdl2))
        print(f"  sample: {first_key} -> {rdl2[first_key]}")

    pinfo2 = cdata2.get("purchase_infos") or {}
    print(f"purchase_infos count: {len(pinfo2)}")
    if pinfo2:
        first_key = next(iter(pinfo2))
        print(f"  sample key: {first_key}")
        print(f"  sample value: {json.dumps(pinfo2[first_key], indent=2)}")

    item_cache2 = ((blob2.get("item_cache") or {}).get("collection")) or {}
    print(f"item_cache count: {len(item_cache2)}")
    if item_cache2:
        sample_key = next(iter(item_cache2))
        sample = item_cache2[sample_key]
        print(f"  sample item keys: {sorted(sample.keys())}")
        for k in ("sale_item_id", "sale_item_type", "item_id", "item_type",
                   "band_name", "item_title", "redownload_url",
                   "download_url", "download_page_url"):
            if k in sample:
                print(f"    {k}: {sample[k]}")

    # Check for any other keys containing 'download'
    for k in sorted(blob2.keys()):
        if "download" in k.lower():
            val = blob2[k]
            if isinstance(val, dict):
                print(f"  {k}: <dict with {len(val)} keys>")
            else:
                print(f"  {k}: {val}")

# 4) Look for download links in the HTML
print("\n=== Download links on purchases page ===")
for a in soup2.find_all("a", href=True):
    href = a["href"]
    if "download" in href.lower() and "help" not in href.lower():
        print(f"  {href[:120]}")

# 5) Try direct download page access with just payment_id
print("\n=== Trying download page with payment_id only (no sig) ===")
if node and node.get("data-blob"):
    blob = json.loads(node["data-blob"])
    item_cache = ((blob.get("item_cache") or {}).get("collection")) or {}
    if item_cache:
        sample_key = next(iter(item_cache))
        sample = item_cache[sample_key]
        sid = sample.get("sale_item_id")
        iid = sample.get("item_id")
        itype = sample.get("item_type", "album")
        tc = "a" if itype == "album" else "t"

        test_url = f"https://bandcamp.com/download?payment_id={sid}&sitem_id={sid}&id={iid}&type={tc}"
        print(f"  URL: {test_url}")
        r = sess.get(test_url, timeout=30, allow_redirects=True)
        print(f"  Status: {r.status_code}")
        print(f"  Final URL: {r.url}")
        # Check if it landed on a download page
        s = BeautifulSoup(r.text, "html.parser")
        pn = s.find(id="pagedata")
        if pn and pn.get("data-blob"):
            pb = json.loads(pn["data-blob"])
            di = pb.get("download_items") or pb.get("digital_items") or []
            print(f"  download_items count: {len(di)}")
            if di:
                print(f"  First item keys: {sorted(di[0].keys())}")
                downloads = di[0].get("downloads") or {}
                print(f"  Available formats: {sorted(downloads.keys())}")
        else:
            # Check page title
            title = s.find("title")
            print(f"  Page title: {title.get_text() if title else 'none'}")
            print(f"  Page snippet: {r.text[:300]}")
