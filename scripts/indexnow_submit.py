#!/usr/bin/env python3
"""Submit every URL in the live sitemap to IndexNow (api.indexnow.org), once.

    .venv/bin/python scripts/indexnow_submit.py            # submit
    .venv/bin/python scripts/indexnow_submit.py --dry-run  # list what would be sent

It first checks that the key file is served at https://agentsurvivor.com/<key>.txt,
since IndexNow fetches it to confirm the site owns the key. Prints the HTTP status:
200 or 202 means accepted. IndexNow is a supplement to the sitemap, not a substitute.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.seo import INDEXNOW_ENDPOINT, INDEXNOW_KEY, SITE  # noqa: E402

UA = {"User-Agent": "agent-survivor-indexnow/1.0"}


def _get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as response:
        return response.read()


def main() -> int:
    host = SITE.split("://", 1)[1]
    key_url = f"{SITE}/{INDEXNOW_KEY}.txt"
    if _get(key_url).decode().strip() != INDEXNOW_KEY:
        print(f"key file at {key_url} does not hold the key", file=sys.stderr)
        return 1
    tree = ElementTree.fromstring(_get(f"{SITE}/sitemap.xml"))
    urls = [loc.text for loc in tree.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc") if loc.text]
    if "--dry-run" in sys.argv:
        print("\n".join(urls))
        return 0
    body = json.dumps({"host": host, "key": INDEXNOW_KEY, "keyLocation": key_url, "urlList": urls}).encode()
    request = urllib.request.Request(INDEXNOW_ENDPOINT, data=body, method="POST", headers={**UA, "Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            print(f"IndexNow: HTTP {response.status} for {len(urls)} URLs")
            return 0
    except urllib.error.HTTPError as error:
        print(f"IndexNow: HTTP {error.code} for {len(urls)} URLs: {error.read()[:300]!r}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
