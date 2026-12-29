import json
import os
import re
import time
import requests
from bs4 import BeautifulSoup

STATE_FILE = "ramayana_state.json"
BASE_URL = "https://www.srivalmikiramayana.com/en"
WEBHOOK_URL = os.environ.get("RAMAYANA_WEBHOOK_URL")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SriVaishnavaRamayanaBot/1.0)"
}

KANDA_INFO = {
    1: ("Bāla-kāṇḍa", 0xD4AF37),       # Royal Gold
    2: ("Ayodhyā-kāṇḍa", 0xC68B2E),    # Warm Ochre
    3: ("Āraṇya-kāṇḍa", 0x8F9E4A),     # Forest Gold-Green
    4: ("Kiṣkindhā-kāṇḍa", 0xB87333),  # Copper
    5: ("Sundara-kāṇḍa", 0xE67E22),    # Saffron
    6: ("Yuddha-kāṇḍa", 0xA93226),     # Crimson
    7: ("Uttara-kāṇḍa", 0x7D6608),     # Deep Bronze
}

DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
MEANING_LABELS = ("meaning", "translation", "english translation", "purport")
BHASHYA_LABELS = ("commentary", "bhashya", "bhāṣya", "govindaraja", "govindarāja", "notes", "explanation")
WORD_LABELS = ("word-by-word", "word by word", "synonyms", "padaccheda")


def load_state():
    if not os.path.exists(STATE_FILE):
        return {"kanda": 1, "sarga": 1, "sloka": 1}
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def clean_line(text):
    text = " ".join(text.split())
    # Keep footnote markers like [1] neatly attached
    text = re.sub(r"\s+\[(\d+)\]", r"[\1]", text)
    return text.strip()


def chunk_text(text, max_len=3600):
    """Splits long text at paragraph, sentence, or space boundaries."""
    if not text:
        return []
    chunks = []
    remaining = text.strip()
    while len(remaining) > max_len:
        split_at = remaining.rfind("\n\n", 0, max_len)
        if split_at == -1:
            split_at = remaining.rfind("\n", 0, max_len)
        if split_at == -1:
            split_at = remaining.rfind(". ", 0, max_len)
        if split_at == -1:
            split_at = remaining.rfind(" ", 0, max_len)
        if split_at == -1:
            split_at = max_len
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


def fetch_page(url, retries=3):
    """Fetches a URL with retry logic for temporary network hiccups."""
    for attempt in range(retries):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=20)
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.text
        except requests.RequestException as e:
            if attempt == retries - 1:
                raise
            print(f"Fetch retry {attempt + 1}/{retries} for {url}: {e}")
            time.sleep(2 * (attempt + 1))
    return None


def is_label_line(text, keywords):
    low = text.lower().strip(" :–-")
    return any(low == kw or low.startswith(kw + ":") for kw in keywords)


def parse_sloka_html(html):
    """Adaptively parses sloka sections even if site headings or layout shift."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form", "button"]):
        tag.decompose()

    main = soup.find("main") or soup.find("article") or soup.body
    if not main:
        return None

    # Collect clean leaf blocks in reading order
    blocks = []
    for el in main.find_all(["h1", "h2", "h3", "h4", "p", "div", "blockquote"]):
        if el.name == "div" and el.find(["p", "div", "h1", "h2", "h3", "h4", "blockquote"]):
            continue
        txt = clean_line(el.get_text(" ", strip=True))
        if txt and (not blocks or blocks[-1] != txt):
            blocks.append(txt)

    if not blocks:
        return None

    # Extract chapter/sarga title if present before the sloka
    chapter_title = ""
    start_idx = 0
    for i, b in enumerate(blocks):
        if "chapter" in b.lower() or "sarga" in b.lower():
            if len(b) < 120:
                chapter_title = b
        if DEVANAGARI_RE.search(b):
            start_idx = i
            break

    content = blocks[start_idx:]
    sections = {
        "chapter": chapter_title,
        "sanskrit": [],
        "transliteration": [],
        "word_by_word": [],
        "meaning": [],
        "bhashya": [],
    }

    stage = "sanskrit"
    for line in content:
        # Ignore stray site footer/copyright lines
        low = line.lower()
        if any(skip in low for skip in ("all rights reserved", "copyright ©", "previous text", "next text")):
            continue

        # Explicit label switching if the site uses headings
        if is_label_line(line, WORD_LABELS):
            stage = "word_by_word"
            continue
        if is_label_line(line, MEANING_LABELS):
            stage = "meaning"
            continue
        if is_label_line(line, BHASHYA_LABELS):
            stage = "bhashya"
            continue

        has_deva = bool(DEVANAGARI_RE.search(line))
        if stage == "sanskrit":
            if has_deva:
                sections["sanskrit"].append(line)
            else:
                sections["transliteration"].append(line)
                stage = "transliteration"
        elif stage == "transliteration":
            if "=" in line and ";" in line:
                sections["word_by_word"].append(line)
                stage = "word_by_word"
            elif len(line.split()) <= 25 and not line.endswith("."):
                sections["transliteration"].append(line)
            else:
                sections["meaning"].append(line)
                stage = "meaning"
        elif stage == "word_by_word":
            if "=" in line:
                sections["word_by_word"].append(line)
            else:
                sections["meaning"].append(line)
                stage = "meaning"
        elif stage == "meaning":
            # Once the first full meaning paragraph is captured, subsequent paragraphs go to bhashya
            if sections["meaning"]:
                sections["bhashya"].append(line)
                stage = "bhashya"
            else:
                sections["meaning"].append(line)
        else:
            sections["bhashya"].append(line)

    return {
        "chapter": sections["chapter"],
        "sanskrit": "\n".join(sections["sanskrit"]).strip(),
        "transliteration": "\n".join(sections["transliteration"]).strip(),
        "word_by_word": "\n\n".join(sections["word_by_word"]).strip(),
        "meaning": "\n\n".join(sections["meaning"]).strip(),
        "bhashya": "\n\n".join(sections["bhashya"]).strip(),
    }


def fetch_ramayana_sloka(k, s, v):
    url = f"{BASE_URL}/{k}/{s}/{v}"
    html = fetch_page(url)
    if not html:
        return None, url
    parsed = parse_sloka_html(html)
    if not parsed or not (parsed["sanskrit"] or parsed["meaning"]):
        return None, url
    return parsed, url


def send_embed(embed):
    resp = requests.post(WEBHOOK_URL, json={"embeds": [embed]}, timeout=15)
    if resp.status_code == 429:
        retry_after = resp.json().get("retry_after", 2)
        time.sleep(float(retry_after) + 0.5)
        resp = requests.post(WEBHOOK_URL, json={"embeds": [embed]}, timeout=15)
    resp.raise_for_status()
    time.sleep(1.1)


def post_section(heading, text, color, kanda_name, k, s, v, url=None, wrap=None):
    if not text:
        return
    chunks = chunk_text(text, max_len=3600)
    total = len(chunks)
    for i, chunk in enumerate(chunks, start=1):
        body = f"{wrap}{chunk}{wrap}" if wrap else chunk
        title = f"{heading}  ({i}/{total})" if total > 1 else heading
        embed = {
            "title": title,
            "description": body,
            "color": color,
            "footer": {
                "text": f"Śrī Vālmīki Rāmāyaṇa • {kanda_name} {k}.{s}.{v}"
                + (f" • Part {i} of {total}" if total > 1 else "")
            },
        }
        if url and i == 1:
            embed["url"] = url
        send_embed(embed)


def post_to_discord(data, k, s, v, url):
    if not WEBHOOK_URL:
        raise ValueError("RAMAYANA_WEBHOOK_URL secret is not set.")

    kanda_name, theme_color = KANDA_INFO.get(k, (f"Kanda {k}", 0xD4AF37))
    subtitle = f"{data['chapter']}\n" if data.get("chapter") else ""

    # Header card introducing today's sloka
    send_embed({
        "title": f"🪔 Śrī Vālmīki Rāmāyaṇa — {kanda_name} ({k}.{s}.{v})",
        "url": url,
        "description": f"{subtitle}━━━━━━━━━━━━━━━━━━━━",
        "color": theme_color,
        "footer": {"text": "Daily Sri Vaishnava Sloka • Read in sequence"},
    })

    # Separate clean heading & embed for every available section
    post_section("🕉️ Sanskrit Sloka", data["sanskrit"], theme_color, kanda_name, k, s, v, wrap="**")
    post_section("🔤 Transliteration", data["transliteration"], 0xC9A227, kanda_name, k, s, v, wrap="*")
    post_section("📝 Word-by-Word", data["word_by_word"], 0xA68A2D, kanda_name, k, s, v)
    post_section("📖 Meaning", data["meaning"], 0x8E7324, kanda_name, k, s, v)
    post_section("📜 Bhashya / Commentary", data["bhashya"], 0xB8860B, kanda_name, k, s, v)

    print(f"Posted {kanda_name} {k}.{s}.{v} successfully.")


def main():
    state = load_state()
    k, s, v = state["kanda"], state["sarga"], state["sloka"]

    data, url = fetch_ramayana_sloka(k, s, v)

    # Auto-rollover: next sarga -> next kanda -> restart at Bala Kanda
    if data is None:
        s, v = s + 1, 1
        data, url = fetch_ramayana_sloka(k, s, v)
        if data is None:
            k, s, v = k + 1, 1, 1
            if k > 7:
                k = 1
            data, url = fetch_ramayana_sloka(k, s, v)

    if data is None:
        print(f"Could not fetch Ramayana sloka at {url}. State unchanged.")
        return

    post_to_discord(data, k, s, v, url)
    save_state({"kanda": k, "sarga": s, "sloka": v + 1})


if __name__ == "__main__":
    main()


if __name__ == "__main__":
    main()
