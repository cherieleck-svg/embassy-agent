"""
Myanmar Embassy Passport Renewal List Checker
-----------------------------------------------
Runs every Monday ~11am via Railway cron.

What it does:
1. Fetches the embassy homepage HTML.
2. Finds this week's passport renewal list images (pattern: <DAY><MONTH><LETTER>.jpeg,
   e.g. 8JUNEA.jpeg, 9JUNEB.jpeg).
3. Downloads each image.
4. Sends each image to Claude (vision) asking if the target helper's name/passport
   number appears, and if so, which date.
5. Sends a Telegram message to a DEDICATED chat (separate from meal planning bot)
   summarizing the result, or flags that expected images were not found.

Environment variables required:
  ANTHROPIC_API_KEY        - Claude API key
  TELEGRAM_BOT_TOKEN       - existing bot token (reused from meal planning agent)
  TELEGRAM_EMBASSY_CHAT_ID - the NEW chat id dedicated to embassy alerts
  HELPER_NAME              - e.g. "NAW NA WE NA WE EH"
  HELPER_PASSPORT          - e.g. "MF637842"
"""

import os
import re
import base64
import requests
from datetime import datetime

EMBASSY_URL = "http://www.myanmarembassy.sg/"
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"]
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_EMBASSY_CHAT_ID"]
HELPER_NAME = os.environ.get("HELPER_NAME", "NAW NA WE NA WE EH")
HELPER_PASSPORT = os.environ.get("HELPER_PASSPORT", "MF637842")

CLAUDE_MODEL = "claude-sonnet-4-6"


def send_telegram(text: str):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    resp = requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "text": text})
    resp.raise_for_status()


def fetch_homepage_html() -> str:
    resp = requests.get(EMBASSY_URL, timeout=30, headers={
        "User-Agent": "Mozilla/5.0 (compatible; EmbassyChecker/1.0)"
    })
    resp.raise_for_status()
    return resp.text


def find_this_week_image_urls(html: str) -> list[str]:
    """
    Looks for image filenames matching the renewal-list pattern, e.g.:
      8JUNEA.jpeg, 8JUNEB.jpeg, 9JUNEA.jpeg, 12JUNED.jpeg
    Pattern: 1-2 digit day, month name, single letter, .jpeg/.jpg (case-insensitive)
    Returns full URLs, in the order they appear on the page.
    """
    # Structural pattern: day (1-2 digits) + month letters (any spelling, 2-9 chars)
    # + image suffix (A-E) + .jpeg/.jpg, hosted at root of myanmarembassy.sg
    # Intentionally loose on month spelling to handle JUL/JULY/JULY etc.
    # without needing regex updates every time the embassy changes their naming convention.
    pattern = re.compile(
        r'http://(?:www\.)?myanmarembassy\.sg/(\d{1,2}[A-Z]{2,9}[A-E])\.(?:jpeg|jpg)',
        re.IGNORECASE
    )
    matches = pattern.findall(html)
    # de-dupe while preserving order
    seen = set()
    filenames = []
    for m in matches:
        fname = f"{m}.jpeg"
        if fname.upper() not in seen:
            seen.add(fname.upper())
            filenames.append(fname)

    urls = [f"http://www.myanmarembassy.sg/{f}" for f in filenames]
    return urls


def download_image(url: str) -> bytes | None:
    try:
        resp = requests.get(url, timeout=30, headers={
            "User-Agent": "Mozilla/5.0 (compatible; EmbassyChecker/1.0)"
        })
        resp.raise_for_status()
        content_type = resp.headers.get("Content-Type", "")
        if "image" not in content_type:
            return None
        return resp.content
    except requests.RequestException:
        return None


def ask_claude_if_name_present(image_bytes: bytes, image_url: str) -> dict:
    """
    Sends the image to Claude's vision API and asks whether the helper's
    name/passport number appears in it.
    Returns dict: {"found": bool, "detail": str}
    """
    b64_image = base64.b64encode(image_bytes).decode("utf-8")

    prompt = (
        f"This is a screenshot of a passport renewal appointment list from the "
        f"Myanmar Embassy in Singapore. It contains a list of names and passport numbers "
        f"written in English/Myanmar script.\n\n"
        f"I am looking for this specific person:\n"
        f"Name: {HELPER_NAME}\n"
        f"Passport number: {HELPER_PASSPORT}\n\n"
        f"Carefully check if this name OR this passport number appears anywhere in the image "
        f"(allow for minor OCR-style spelling variation in the name, but the passport number "
        f"should match closely).\n\n"
        f"Respond ONLY in this exact JSON format, nothing else:\n"
        f'{{"found": true or false, "detail": "short explanation, e.g. row text matched"}}'
    )

    response = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "x-api-key": ANTHROPIC_API_KEY,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": CLAUDE_MODEL,
            "max_tokens": 300,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": b64_image,
                            },
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        },
        timeout=60,
    )
    response.raise_for_status()
    data = response.json()
    text_blocks = [b["text"] for b in data["content"] if b["type"] == "text"]
    raw_text = "\n".join(text_blocks).strip()

    # Strip markdown fences if Claude adds them despite instructions
    raw_text = re.sub(r"^```json|```$", "", raw_text, flags=re.MULTILINE).strip()

    import json
    try:
        parsed = json.loads(raw_text)
        return {"found": bool(parsed.get("found")), "detail": parsed.get("detail", "")}
    except (json.JSONDecodeError, AttributeError):
        return {"found": False, "detail": f"Could not parse Claude response: {raw_text[:200]}"}


def extract_date_label(image_url: str) -> str:
    """Turns '8JUNEA.jpeg' into a readable '8 JUNE' label."""
    fname = image_url.rsplit("/", 1)[-1]
    m = re.match(r"(\d{1,2})([A-Z]+)([A-D])\.jpeg", fname, re.IGNORECASE)
    if m:
        day, month, _letter = m.groups()
        return f"{day} {month.upper()}"
    return fname


def main():
    today_str = datetime.now().strftime("%d %b %Y")

    print(f"[{today_str}] Starting embassy check for {HELPER_NAME} ({HELPER_PASSPORT})")
    print(f"Fetching homepage: {EMBASSY_URL}")

    try:
        html = fetch_homepage_html()
        print("Homepage fetched successfully.")
    except requests.RequestException as e:
        print(f"ERROR fetching homepage: {e}")
        send_telegram(
            f"⚠️ Embassy check FAILED ({today_str})\n"
            f"Could not even load the embassy website. Error: {e}\n"
            f"Please check manually: {EMBASSY_URL}"
        )
        return

    image_urls = find_this_week_image_urls(html)
    print(f"Found {len(image_urls)} candidate image URL(s) for this week:")
    for u in image_urls:
        print(f"  - {u}")

    if not image_urls:
        print("No matching images found — sending warning message.")
        send_telegram(
            f"⚠️ Embassy check done ({today_str})\n"
            f"Could not find expected renewal-list images this week — "
            f"site may not have posted yet, or page format changed.\n"
            f"Worth checking manually: {EMBASSY_URL}"
        )
        return

    found_result = None
    failed_downloads = []

    for url in image_urls:
        print(f"Downloading: {url}")
        image_bytes = download_image(url)
        if image_bytes is None:
            print(f"  FAILED to download or not an image: {url}")
            failed_downloads.append(url)
            continue

        print(f"  Downloaded OK ({len(image_bytes)} bytes). Asking Claude to check for match...")
        result = ask_claude_if_name_present(image_bytes, url)
        print(f"  Claude result: found={result['found']} detail={result['detail'][:120]}")
        if result["found"]:
            found_result = {
                "date_label": extract_date_label(url),
                "detail": result["detail"],
                "url": url,
            }
            print(f"  MATCH FOUND on {found_result['date_label']}. Stopping further checks.")
            break  # stop as soon as we find her

    print(f"Finished checking. Images checked: {len(image_urls) - len(failed_downloads)}/{len(image_urls)}. "
          f"Failed downloads: {len(failed_downloads)}. Match found: {found_result is not None}")

    if found_result:
        send_telegram(
            f"✅ Embassy check done ({today_str})\n\n"
            f"Helper: {HELPER_NAME}\n"
            f"FOUND — appointment for {found_result['date_label']}\n"
            f"Detail: {found_result['detail']}\n"
            f"Source image: {found_result['url']}"
        )
        print("Telegram message sent (FOUND).")
    else:
        note = ""
        if failed_downloads:
            note = (
                f"\n\n⚠️ Note: {len(failed_downloads)} image(s) could not be downloaded "
                f"and were not checked: {', '.join(failed_downloads)}"
            )
        send_telegram(
            f"✅ Embassy check done ({today_str})\n\n"
            f"Helper: {HELPER_NAME}\n"
            f"Not found in this week's renewal list "
            f"({len(image_urls)} image(s) checked)."
            f"{note}"
        )
        print("Telegram message sent (NOT FOUND).")


if __name__ == "__main__":
    main()
