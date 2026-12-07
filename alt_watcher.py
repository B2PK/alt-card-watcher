import json
import os
import re
import time
import requests

# --- CONFIGURATION ---
SEARCH_QUERY = "holo"      # Searches "holo" just like Alt's search box
ONLY_HOLOS = True          # Ensures the card is actually a Holo
TARGET_CARDS = []          # Optional: e.g. ["snorlax", "charizard"] (leave [] for ALL cards)
MAX_PRICE = None           # Optional: e.g. 500 to ignore cards over $500 (leave None for no limit)

# Backup key if auto-fetch doesn't find one in JS bundles
FALLBACK_API_KEY = "NzhqV3Z6cjJxUUtkQUZiYTVmdFh1Zjg2UitiUGJ3ellKVkFVeElzUzVxbz03RnJCeyJleHBpcmVzX2F0IjogMTc5NjYyMDE5OCwgImNvbGxlY3Rpb24iOiAicHJvZHVjdGlvbl91bml2ZXJzYWxfc2VhcmNoIiwgInNlYXJjaF9jdXRvZmZfbXMiOiA0MDAwLCAibGltaXRfaGl0cyI6IDUwMDAsICJ1c2VfY2FjaGUiOiB0cnVlLCAiZXhoYXVzdGl2ZV9zZWFyY2giOiBmYWxzZX0="

# Build host dynamically so nothing gets truncated on copy-paste
SUBDOMAIN = "wxekubhryv1o2869p" + ".a1."
DOMAIN = "typesense" + ".net"
ENDPOINT = "/multi_" + "search"
TYPESENSE_HOST = "https://" + SUBDOMAIN + DOMAIN + ENDPOINT

NTFY_TOPIC = os.environ.get("NTFY_TOPIC")
SEEN_FILE = "seen_cards.json"

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Origin": "https://alt.xyz",
    "Referer": "https://alt.xyz",
}

def get_fresh_typesense_key():
    """Checks Alt's browse page and JS chunks for a fresh public Typesense search key."""
    try:
        resp = requests.get("https://alt.xyz", headers=BROWSER_HEADERS, timeout=15)
        match = re.search(r'x-typesense-api-key["\']?\s*[:=]\s*["\']([A-Za-z0-9+/=%]+)["\']', resp.text)
        if match:
            return match.group(1)

        scripts = re.findall(r'src=["\'](/_next/static/[^"\']+\.js)["\']', resp.text)
        for script_path in scripts[:10]:
            js_resp = requests.get(f"https://alt.xyz{script_path}", headers=BROWSER_HEADERS, timeout=10)
            js_match = re.search(r'["\']([A-Za-z0-9+/]{40,}={0,2}7FrB[A-Za-z0-9+/=]+)["\']', js_resp.text)
            if js_match:
                return js_match.group(1)
    except Exception as e:
        print(f"Key auto-fetch note: {e}")
    return FALLBACK_API_KEY

def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r") as f:
            return set(json.load(f))
    return set()

def save_seen(seen_ids):
    with open(SEEN_FILE, "w") as f:
        json.dump(list(seen_ids)[-2000:], f)

def send_notification(title, message, link, image_url=None):
    if not NTFY_TOPIC:
        print("Error: NTFY_TOPIC secret is not set.")
        return

    headers = {
        "Title": title,
        "Click": link,
        "Priority": "high",
    }
    if image_url:
        headers["Attach"] = image_url

    requests.post(
        f"https://ntfy.sh{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers=headers,
        timeout=15,
    )

def check_alt():
    seen_ids = load_seen()
    current_epoch = int(time.time())
    api_key = get_fresh_typesense_key()

    url = f"{TYPESENSE_HOST}?collection=production_universal_search&use_cache=true&x-typesense-api-key={api_key}"

    payload = {
        "searches": [
            {
                "q": SEARCH_QUERY,
                "preset": "timestamp_desc",
                "page": 1,
                "per_page": 50,
                "filter_by": f"category:[POKEMON_CARDS]&&gradeKey:[CGC-9]&&year:[1999,2000]&&showResult:true&&expiresAtEpoch:>{current_epoch}",
            }
        ]
    }

    headers = {**BROWSER_HEADERS, "Content-Type": "text/plain;charset=UTF-8"}
    response = requests.post(url, headers=headers, data=json.dumps(payload), timeout=15)
    response.raise_for_status()
    data = response.json()

    hits = data.get("results", [{}])[0].get("hits", [])
    is_first_run = len(seen_ids) == 0
    new_found = False

    for hit in reversed(hits):
        doc = hit.get("document", {})
        card_id = str(doc.get("id", ""))
        if not card_id or card_id in seen_ids:
            continue

        seen_ids.add(card_id)
        new_found = True

        if is_first_run:
            continue

        name = doc.get("name", "Unknown Card")
        variety = str(doc.get("variety", "")).lower()
        price = doc.get("price")
        alt_value = doc.get("altValue")
        house = doc.get("auctionHouse") or "Alt"
        listing_type = doc.get("listingType", "")
        listing_url = doc.get("url") or f"https://alt.xyz{doc.get('assetId', '')}"
        images = doc.get("images", [])
        front_image = images[0].get("url") if images else None

        if ONLY_HOLOS and "holo" not in variety and "holo" not in name.lower():
            continue

        if TARGET_CARDS and not any(t.lower() in name.lower() for t in TARGET_CARDS):
            continue

        if MAX_PRICE is not None and price is not None and float(price) > MAX_PRICE:
            continue

        price_str = f"${price:,.2f}" if isinstance(price, (int, float)) else "N/A"
        alt_str = f" | Alt Value: ${alt_value:,.2f}" if isinstance(alt_value, (int, float)) else ""
        type_label = "Buy Now" if "FIXED" in listing_type else "Auction"

        send_notification(
            title=f"CGC 9 Holo: {price_str} ({house} - {type_label})",
            message=f"{name}{alt_str}",
            link=listing_url,
            image_url=front_image,
        )
        print(f"Alert sent: {name} - {price_str} on {house}")

    if new_found:
        save_seen(seen_ids)
        if is_first_run:
            print(f"Initial sync complete: saved {len(seen_ids)} existing listings across all marketplaces.")

if __name__ == "__main__":
    check_alt()
