import json
import os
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
    """Opens Alt in headless Chromium and captures the live Typesense card results."""
    captured_hits = []

    def handle_response(response):
        if "multi_search" in response.url and response.status == 200:
            try:
                body = response.json()
                for res in body.get("results", []):
                    hits = res.get("hits", [])
                    if hits:
                        captured_hits.extend(hits)
            except Exception:
                pass

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        page.on("response", handle_response)

        page.goto(ALT_BROWSE_URL, wait_until="networkidle", timeout=45000)
        page.wait_for_timeout(3000)
        browser.close()

    return captured_hits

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
    DEBUG_IDS = {
        "live_85966e4b-5704-432c-9ee9-f84c88657bec",
        "live_c5d2e486-98fd-4d04-b854-2c148baa2c4a",
        "live_41bc534d-05a3-43e2-bd07-87379493508c",
        "live_7e01f61e-30a9-48ca-abd4-76a531c14145",
    }

    for card_id, doc in unique_docs.items():
        if card_id in DEBUG_IDS:
            print("MATCHED MISSING CARD:")
            print(json.dumps(doc, indent=2, default=str))
    # Print top 3 cards seen for easy verification in logs
    for sample_doc in list(unique_docs.values())[:3]:
        print(
            f"Sample: {sample_doc.get('name')} | grade={sample_doc.get('gradeKey')} "
            f"| year={sample_doc.get('year')} | variety={sample_doc.get('variety')}"
        )

    for card_id, doc in reversed(list(unique_docs.items())):
        if card_id in seen_ids:
            continue

        if is_first_run:
            seen_ids.add(card_id)
            new_found = True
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
        seen_ids.add(card_id)
        new_found = True

    if new_found:
        save_seen(seen_ids)
        if is_first_run:
            print(f"Initial sync complete: saved {len(seen_ids)} existing listings across all marketplaces.")

if __name__ == "__main__":
    check_alt()
