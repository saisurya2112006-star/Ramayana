import json
import os
import requests
from bs4 import BeautifulSoup

STATE_FILE = "ramayana_state.json"
BASE_URL = "https://www.srivalmikiramayana.com/en"
WEBHOOK_URL = os.environ.get("RAMAYANA_WEBHOOK_URL")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SriVaishnavaRamayanaBot/1.0)"
}


def load_state():
    if not os.path.exists(STATE_FILE):
        return {"kanda": 1, "sarga": 1, "sloka": 1}
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def clean_text(el):
    if not el:
        return ""
    lines = [line.strip() for line in el.get_text("\n").splitlines() if line.strip()]
    return "\n".join(lines)


def trim(text, limit=1000):
    """Discord embed field value limit is 1024 chars."""
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def fetch_ramayana_sloka(k, s, v):
    url = f"{BASE_URL}/{k}/{s}/{v}"
    resp = requests.get(url, headers=HEADERS, timeout=20)
    if resp.status_code == 404:
        return None, url
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "aside"]):
        tag.decompose()

    main = soup.find("main") or soup.find("article") or soup.body
    full_text = clean_text(main)
    if not full_text:
        return None, url

    # Split into rough sections based on common headings on commentary pages
    sloka_text = ""
    meaning_text = ""
    bhashya_text = ""

    lower = full_text.lower()
    # Try to detect where meaning / commentary start
    m_idx = next(
        (lower.find(h) for h in ["meaning:", "translation:", "english translation", "meaning\n"] if lower.find(h) != -1),
        -1,
    )
    b_idx = next(
        (lower.find(h) for h in ["commentary", "bhāṣya", "bhashya", "govindaraja", "govindarāja", "notes:"] if lower.find(h) != -1),
        -1,
    )

    if m_idx != -1 and b_idx != -1 and b_idx > m_idx:
        sloka_text = full_text[:m_idx].strip()
        meaning_text = full_text[m_idx:b_idx].strip()
        bhashya_text = full_text[b_idx:].strip()
    elif m_idx != -1:
        sloka_text = full_text[:m_idx].strip()
        meaning_text = full_text[m_idx:].strip()
    else:
        # Fallback: put the entire extracted text cleanly in description
        sloka_text = full_text

    return {
        "sloka": sloka_text,
        "meaning": meaning_text,
        "bhashya": bhashya_text,
    }, url


def post_to_discord(data, k, s, v, url):
    if not WEBHOOK_URL:
        raise ValueError("RAMAYANA_WEBHOOK_URL secret is not set.")

    fields = []
    if data["meaning"]:
        fields.append({
            "name": "📖 Meaning",
            "value": trim(data["meaning"], 1000),
            "inline": False,
        })
    if data["bhashya"]:
        fields.append({
            "name": "🪔 Bhashya / Commentary",
            "value": trim(data["bhashya"], 1000),
            "inline": False,
        })

    embed = {
        "title": f"Valmiki Ramayana • {k}.{s}.{v}",
        "url": url,
        "description": trim(data["sloka"], 3800),
        "color": 0xD4AF37,
        "fields": fields,
        "footer": {
            "text": f"Kanda {k}, Sarga {s}, Sloka {v} • Daily Sri Vaishnava Sloka"
        },
    }

    resp = requests.post(WEBHOOK_URL, json={"embeds": [embed]}, timeout=15)
    resp.raise_for_status()
    print(f"Posted Ramayana {k}.{s}.{v}")


def main():
    state = load_state()
    k, s, v = state["kanda"], state["sarga"], state["sloka"]

    data, url = fetch_ramayana_sloka(k, s, v)

    # Roll over to next sarga if sloka 404s
    if data is None:
        s, v = s + 1, 1
        data, url = fetch_ramayana_sloka(k, s, v)

        # Roll over to next kanda if sarga 404s
        if data is None:
            k, s, v = k + 1, 1, 1
            if k > 6:  # Restart after Yuddha Kanda
                k = 1
            data, url = fetch_ramayana_sloka(k, s, v)

    if data is None:
        print(f"Could not fetch Ramayana sloka at {url}. State unchanged.")
        return

    post_to_discord(data, k, s, v, url)
    save_state({"kanda": k, "sarga": s, "sloka": v + 1})


if __name__ == "__main__":
    main()
