import json
import os
import time
import requests
from playwright.sync_api import sync_playwright

# --- CONFIGURATION ---
ONLY_HOLOS = True          # True = only alerts when the card is a Holo
TARGET_CARDS = []          # Optional: e.g. ["snorlax", "charizard", "lugia"] (leave [] for ALL cards)
MAX_PRICE = None           # Optional: e.g. 500 to ignore cards over $500 (leave None for no limit)

ALT_BROWSE_URL = (
    "https://alt.xyz" + chr(47) + "browse"
    "?category=POKEMON_CARDS"
    "&gradeKey=CGC-9"
    "&sortBy=newest_first"
    "&year=1999&year=2000"
    "&query=holo"
)

SUBDOMAIN = "wxekubhryv1o2869p" + ".a1."
DOMAIN = "typesense" + ".net"
ENDPOINT = chr(47) + "multi_" + "search"
TYPESENSE_HOST = "https://" + SUBDOMAIN + DOMAIN + ENDPOINT

NTFY_TOPIC = os.environ.get("NTFY_TOPIC")
SEEN_FILE = "seen_cards.json"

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

    base = "https://ntfy" + ".sh"
    target_url = base + chr(47) + NTFY_TOPIC.strip()
    resp = requests.post(
        target_url,
        data=message.encode("utf-8"),
        headers=headers,
        timeout=15,
    )
    print(f"ntfy status: {resp.status_code}")

def fetch_alt_hits():
    """Opens Alt in headless Chrome, grabs the live SearchServiceConfig key (or hits), and queries Typesense."""
    captured_hits = []
    fresh_api_key = []

    def handle_response(response):
        url = response.url
        if response.status != 200:
            return

        # 1. Grab fresh Typesense key from SearchServiceConfig
        if "SearchServiceConfig" in url:
            try:
                body = response.json()
                key = (
                    body.get("data", {})
                    .get("serviceConfig", {})
                    .get("search", {})
                    .get("universalSearch", {})
                    .get("clientConfig", {})
                    .get("apiKey")
                )
                if key:
                    fresh_api_key.append(key)
            except Exception:
                pass

        # 2. Also capture any direct multi_search responses
        if "multi_search" in url:
            try:
                body = response.json()
                for res in body.get("results", []):
                    hits = res.get("hits", [])
                    if hits:
                        captured_hits.extend(hits)
            except Exception:
                pass

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1366, "height": 768},
            locale="en-US",
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

        page = context.new_page()
        page.on("response", handle_response)

        try:
            page.goto(ALT_BROWSE_URL, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(5000)
            # Scroll down slightly to trigger lazy-loaded search grid if needed
            page.mouse.wheel(0, 600)
            page.wait_for_timeout(4000)
        except Exception as e:
            print(f"Navigation note: {e}")

        browser.close()

    # If direct multi_search hits were captured, return them
    if captured_hits:
        return captured_hits

    # Otherwise, use the fresh apiKey from SearchServiceConfig to query Typesense directly!
    if fresh_api_key:
        print("Using fresh SearchServiceConfig key to query Typesense directly...")
        current_epoch = int(time.time())
        ts_url = f"{TYPESENSE_HOST}?collection=production_universal_search&use_cache=true&x-typesense-api-key={fresh_api_key[0]}"
        payload = {
            "searches": [
                {
                    "q": "holo",
                    "preset": "timestamp_desc",
                    "page": 1,
                    "per_page": 50,
                    "filter_by": f"category:[POKEMON_CARDS]&&gradeKey:[CGC-9]&&year:[1999,2000]&&showResult:true&&expiresAtEpoch:>{current_epoch}",
                }
            ]
        }
        headers = {
            "Content-Type": "text/plain;charset=UTF-8",
            "Origin": "https://alt.xyz",
            "Referer": "https://alt.xyz",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        }
        r = requests.post(ts_url, headers=headers, data=json.dumps(payload), timeout=15)
        r.raise_for_status()
        return r.json().get("results", [{}])[0].get("hits", [])

    return []

def check_alt():
    seen_ids = load_seen()
    hits = fetch_alt_hits()
    print(f"Fetched {len(hits)} raw listings from Alt.")

    if not hits:
        print("Warning: No hits captured on this run.")
        return

    is_first_run = len(seen_ids) == 0
    new_found = False

    unique_docs = {}
    for hit in hits:
        doc = hit.get("document", {})
        cid = str(doc.get("id", ""))
        if cid and cid not in unique_docs:
            unique_docs[cid] = doc

    for sample_doc in list(unique_docs.values())[:3]:
        print(
            f"Sample: {sample_doc.get('name')} | grade={sample_doc.get('gradeKey')} "
            f"| year={sample_doc.get('year')} | variety={sample_doc.get('variety')}"
        )

    for card_id, doc in reversed(list(unique_docs.items())):
        if card_id in seen_ids:
            continue

        seen_ids.add(card_id)
        new_found = True

        if is_first_run:
            continue

        category = str(doc.get("category", ""))
        grade_key = str(doc.get("gradeKey", ""))
        year = doc.get("year")
        name = doc.get("name", "Unknown Card")
        variety = str(doc.get("variety", "")).lower()

        if category != "POKEMON_CARDS":
            continue

        if grade_key != "CGC-9":
            continue

        if year not in (1999, 2000, "1999", "2000"):
            continue

        if ONLY_HOLOS and "holo" not in variety and "holo" not in name.lower():
            continue

        if TARGET_CARDS and not any(t.lower() in name.lower() for t in TARGET_CARDS):
            continue

        price = doc.get("price")
        if MAX_PRICE is not None and price is not None and float(price) > MAX_PRICE:
            continue

        alt_value = doc.get("altValue")
        house = doc.get("auctionHouse") or "Alt"
        listing_type = doc.get("listingType", "")
        listing_url = doc.get("url") or ("https://alt.xyz" + chr(47) + "asset" + chr(47) + str(doc.get("assetId", "")))
        images = doc.get("images", [])
        front_image = images[0].get("url") if images else None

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
