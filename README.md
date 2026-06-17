# Myanmar Embassy Passport Renewal Checker

Checks the Myanmar Embassy Singapore website every Monday at 11am for whether
your helper's name/passport number appears in that week's passport renewal
appointment list, and sends you a Telegram message with the result.

## Files
- `embassy_check.py` — main script, run once per execution (no loop, no scheduler inside)
- `requirements.txt` — Python dependencies

## How it works
1. Fetches http://www.myanmarembassy.sg/ (plain HTML, no JS rendering needed)
2. Finds image URLs matching this week's pattern (e.g. `8JUNEA.jpeg`)
3. Downloads each image
4. Sends each image to Claude's vision API, asking if the helper's name or
   passport number appears
5. Sends ONE Telegram message summarizing the result:
   - ✅ Found — which date
   - ✅ Not found this week
   - ⚠️ Could not find expected images / site didn't load — check manually

## Setup on Railway

1. Create a new Railway service (or reuse your existing project, as a
   separate service) pointing at this code.
2. Set environment variables in Railway's dashboard:
   - `ANTHROPIC_API_KEY`
   - `TELEGRAM_BOT_TOKEN` — your existing bot token
   - `TELEGRAM_EMBASSY_CHAT_ID` — the NEW dedicated chat id (see below)
   - `HELPER_NAME` = `NAW NA WE NA WE EH`
   - `HELPER_PASSPORT` = `MF637842`
3. Set the Railway Cron Schedule to run weekly, Monday 11:00am Singapore time.
   Railway cron uses UTC, so Singapore 11:00am = UTC 03:00am.
   Cron expression: `0 3 * * 1`
4. Set the start command to: `python embassy_check.py`

## Getting the new Telegram chat ID

1. In Telegram, create a new group (or just a saved/private chat) dedicated
   to embassy alerts.
2. Add your existing bot to that chat.
3. Send any message in that chat (e.g. "hello").
4. In a browser, visit:
   `https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getUpdates`
5. Look for `"chat":{"id": ... }` in the JSON response — that number
   (often negative for group chats) is your `TELEGRAM_EMBASSY_CHAT_ID`.

## Testing locally before deploying

Run once manually with environment variables set, to confirm the Telegram
message arrives and the matching logic behaves as expected, ideally during
a week when the embassy has actually posted a list. The script does not
require Mondays specifically to run — it always checks whatever the embassy
homepage currently shows.

## Known fragility (the embassy site is manually maintained, so watch for):
- Inconsistent capitalization of month names
- Occasional missing letter (e.g. only A/B/C, no D) — script already
  tolerates this, it just checks however many images it finds
- If the embassy changes their filename convention entirely (e.g. switches to
  a different image host or naming scheme), the regex will return zero
  matches and you'll get the "could not find expected images" alert — at
  which point the regex pattern in `find_this_week_image_urls()` will need
  a manual update to match the new pattern.
