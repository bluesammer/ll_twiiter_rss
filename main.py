#!/usr/bin/env python
# coding: utf-8

# In[2]:


import os
import re
import json
import hashlib
from datetime import datetime, timezone

import requests
import pandas as pd

# -------------------------
# CONFIG
# -------------------------
RSS_CSV_URL = "https://rss.app/feeds/No8ZqqmLwfJaUxMA.csv"

SHEET_ID = "1mJs7PHoD9XcllAPEG27i2WC1SOAx7YVNYzSzRL8cNrs"
INCLUDE_GID = "0"
EXCLUDE_GID = "1330356489"

WORDS_COL = "words"
CODE_COL = "Word_code"

# -------------------------
# DISCORD ALERTS (3 channels via 3 webhooks)
# -------------------------
DISCORD_WEBHOOK_URL_ALL = os.getenv("DISCORD_WEBHOOK_URL_ALL", "").strip()
DISCORD_WEBHOOK_URL_CHANGED = os.getenv("DISCORD_WEBHOOK_URL_CHANGED", "").strip()
DISCORD_WEBHOOK_URL_ERROR = os.getenv("DISCORD_WEBHOOK_URL_ERROR", "").strip()

def send_discord_webhook(webhook_url: str, message: str) -> bool:
    if not webhook_url:
        print("Discord skipped. Webhook missing.")
        return False

    payload = {"content": message[:1900]}
    try:
        r = requests.post(webhook_url, json=payload, timeout=30)
        print("Discord status:", r.status_code)
        if r.status_code >= 400:
            print("Discord failed:", r.text[:800])
            return False
        print("Discord sent ok")
        return True
    except Exception as e:
        print("Discord exception:", e)
        return False

def safe_url(u: str) -> str:
    u = str(u or "")
    return u.replace("https://", "hxxps://").replace("http://", "hxxp://")

# -------------------------
# EMAIL ALERTS (SendGrid)
# -------------------------
SENDGRID_API_KEY = os.getenv("SENDGRID_API_KEY", "").strip()
ALERT_FROM_EMAIL = os.getenv("ALERT_FROM_EMAIL", "").strip()

ALERT_TO_EMAILS_RAW = os.getenv("ALERT_TO_EMAILS", "").strip()
if not ALERT_TO_EMAILS_RAW:
    ALERT_TO_EMAILS_RAW = os.getenv("ALERT_TO_EMAIL", "").strip()

ALERT_TO_EMAILS = [e.strip() for e in ALERT_TO_EMAILS_RAW.split(",") if e.strip()]

def send_sendgrid_email(subject: str, body_text: str) -> bool:
    if not SENDGRID_API_KEY or not ALERT_FROM_EMAIL or not ALERT_TO_EMAILS:
        print("Email skipped. Missing SendGrid configuration.")
        return False

    payload = {
        "personalizations": [{"to": [{"email": e} for e in ALERT_TO_EMAILS]}],
        "from": {"email": ALERT_FROM_EMAIL},
        "subject": subject,
        "content": [{"type": "text/plain", "value": body_text}],
    }

    try:
        r = requests.post(
            "https://api.sendgrid.com/v3/mail/send",
            headers={
                "Authorization": f"Bearer {SENDGRID_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=30,
        )

        if r.status_code >= 400:
            print(f"SendGrid failed {r.status_code}: {r.text[:800]}")
            return False

        print("SendGrid sent ok:", subject)
        return True

    except Exception as e:
        print(f"SendGrid exception: {e}")
        return False

# -------------------------
# DEDUPE STATE (avoid repeat alerts)
# -------------------------
SEEN_PATH = os.getenv("SEEN_PATH", "seen_rss_items.json").strip()

def item_key(row) -> str:
    link = str(row.get("Link", "") or "").strip()
    title = str(row.get("Title", "") or "").strip()
    dt = str(row.get("Date", "") or "").strip()
    base = link or (title + "|" + dt)
    return hashlib.sha256(base.encode("utf-8", errors="ignore")).hexdigest()

def load_seen() -> set[str]:
    try:
        if os.path.exists(SEEN_PATH):
            with open(SEEN_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return set(map(str, data))
    except Exception as e:
        print("Seen load error:", e)
    return set()

def save_seen(seen: set[str]) -> None:
    try:
        with open(SEEN_PATH, "w", encoding="utf-8") as f:
            json.dump(sorted(list(seen)), f)
    except Exception as e:
        print("Seen save error:", e)

# -------------------------
# HELPERS
# -------------------------
def gsheet_csv_url(sheet_id: str, gid: str) -> str:
    return f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv&gid={gid}"

def load_include_pairs(sheet_csv_url: str) -> list[tuple[str, str]]:
    df = pd.read_csv(sheet_csv_url)

    for col in [CODE_COL, WORDS_COL]:
        if col not in df.columns:
            raise ValueError(f"Missing column '{col}' in Include sheet. Found: {list(df.columns)}")

    df[CODE_COL] = df[CODE_COL].fillna("").astype(str).str.strip()
    df[WORDS_COL] = df[WORDS_COL].fillna("").astype(str).str.strip()

    pairs = []
    for _, r in df.iterrows():
        code = r[CODE_COL]
        word = r[WORDS_COL]
        if code and word:
            pairs.append((code, word))
    return pairs

def load_word_list(sheet_csv_url: str, words_col: str = "words") -> list[str]:
    df = pd.read_csv(sheet_csv_url)
    if words_col not in df.columns:
        raise ValueError(f"Missing column '{words_col}' in Exclude sheet. Found: {list(df.columns)}")

    words = df[words_col].fillna("").astype(str).str.strip()
    return [w for w in words.tolist() if w]

def clean_html_to_text(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", str(s))
    s = re.sub(r"\s+", " ", s).strip()
    return s

def is_regex_pattern(p: str) -> bool:
    return any(ch in p for ch in ["\\", "[", "]", "(", ")", "+", "*", "?", "{", "}", "|", "^", "$", "."])

def match_pattern(text: str, pattern: str) -> bool:
    pattern = str(pattern).strip()
    if not pattern:
        return False

    if is_regex_pattern(pattern):
        try:
            return bool(re.search(pattern, text, flags=re.IGNORECASE))
        except re.error:
            return False
    return pattern.lower() in text.lower()

def matched_codes(text: str, include_pairs: list[tuple[str, str]]) -> list[str]:
    codes = []
    for code, pattern in include_pairs:
        if match_pattern(text, pattern):
            codes.append(code)
    seen = set()
    out = []
    for c in codes:
        if c not in seen:
            out.append(c)
            seen.add(c)
    return out

def matches_any(text: str, patterns: list[str]) -> bool:
    for p in patterns:
        if match_pattern(text, p):
            return True
    return False

def pick_snippet_source(row) -> str:
    plain = row.get("Plain Description")
    desc = row.get("Description")
    title = row.get("Title")

    if isinstance(plain, str) and plain.strip():
        return plain
    if isinstance(desc, str) and desc.strip():
        return desc
    return title if isinstance(title, str) else ""

def build_hits_lines(hits_df, limit: int = 12) -> list[str]:
    lines = []
    take = hits_df.head(limit)
    for _, row in take.iterrows():
        dt = row.get("Date", "")
        title = str(row.get("Title", "") or "").strip()
        link = str(row.get("Link", "") or "").strip()

        codes = row.get("include_codes", [])
        codes_str = ",".join(codes) if isinstance(codes, list) else str(codes)

        snippet_src = pick_snippet_source(row)
        snippet = clean_html_to_text(snippet_src)[:240]

        lines.append(f"- Codes={codes_str} | Date={dt} | {title}")
        if link:
            lines.append(f"  Link: {link}")
        if snippet:
            lines.append(f"  Snip: {snippet}")
    return lines

def build_run_summary(run_time_str: str, new_count: int, total_hits: int) -> str:
    return "\n".join([
        f"RUN {run_time_str}",
        f"New hits: {new_count}",
        f"Total hits after filters: {total_hits}",
    ])

def print_new_hits_dataset(new_hits: pd.DataFrame, limit: int = 50) -> None:
    if new_hits.empty:
        print("\nNEW_HITS_DATASET: empty")
        return

    cols = []
    for c in ["Date", "Title", "Link", "include_codes", "text_clean"]:
        if c in new_hits.columns:
            cols.append(c)

    out = new_hits.copy()

    if "include_codes" in out.columns:
        out["include_codes"] = out["include_codes"].apply(
            lambda x: ",".join(x) if isinstance(x, list) else str(x)
        )

    if "text_clean" in out.columns:
        out["snippet"] = out["text_clean"].astype(str).str.slice(0, 220)
        cols = [c for c in cols if c != "text_clean"] + ["snippet"]

    print("\nNEW_HITS_DATASET")
    print(out[cols].head(limit).to_string(index=False))

# -------------------------
# MAIN
# -------------------------
def main():
    run_time_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    try:
        include_pairs = load_include_pairs(gsheet_csv_url(SHEET_ID, INCLUDE_GID))
        exclude_words = load_word_list(gsheet_csv_url(SHEET_ID, EXCLUDE_GID), WORDS_COL)

        df = pd.read_csv(RSS_CSV_URL)

        df["text"] = (
            df.get("Plain Description", pd.Series([""] * len(df))).fillna("").astype(str) + " " +
            df.get("Description", pd.Series([""] * len(df))).fillna("").astype(str) + " " +
            df.get("Title", pd.Series([""] * len(df))).fillna("").astype(str)
        )
        df["text_clean"] = df["text"].apply(clean_html_to_text)

        df["include_codes"] = df["text_clean"].apply(lambda t: matched_codes(t, include_pairs))
        include_mask = df["include_codes"].apply(lambda codes: len(codes) > 0)

        exclude_mask = df["text_clean"].apply(lambda t: matches_any(t, exclude_words))

        hits = df[include_mask & (~exclude_mask)].copy()

        if "Date" in hits.columns:
            hits["Date"] = pd.to_datetime(hits["Date"], utc=True, errors="coerce")
            hits = hits.sort_values("Date", ascending=False)

        seen = load_seen()
        hits["k"] = hits.apply(item_key, axis=1)
        new_hits = hits[~hits["k"].isin(seen)].copy()

        # PRINT DATASET OF NEW HITS FOR DEBUG
        print_new_hits_dataset(new_hits, limit=50)

        summary_msg = build_run_summary(run_time_str, len(new_hits), len(hits))
        send_discord_webhook(DISCORD_WEBHOOK_URL_ALL, summary_msg)

        if new_hits.empty:
            print("No new matches found.")
            return

        changed_msg = "\n".join(
            [f"NEW RSS HITS {run_time_str}", ""] + build_hits_lines(new_hits, limit=12)
        )
        send_discord_webhook(DISCORD_WEBHOOK_URL_CHANGED, changed_msg)

        email_subject = f"RSS hits {run_time_str} ({len(new_hits)} new)"
        email_body = "\n".join(
            [summary_msg, "", "TOP NEW HITS", ""] + build_hits_lines(new_hits, limit=20)
        )
        send_sendgrid_email(email_subject, email_body)

        for k in new_hits["k"].tolist():
            seen.add(str(k))
        save_seen(seen)

        print(f"Sent alerts for {len(new_hits)} new items.")

    except Exception as e:
        err = f"ERROR {run_time_str}\n{type(e).__name__}: {e}"
        print(err)
        send_discord_webhook(DISCORD_WEBHOOK_URL_ERROR, err)
        send_discord_webhook(DISCORD_WEBHOOK_URL_ALL, err)
        send_sendgrid_email(f"RSS script error {run_time_str}", err)
        raise

if __name__ == "__main__":
    main()


# In[ ]:





# In[ ]:





# In[ ]:





# In[ ]:


#Railway variables to add

#DISCORD_WEBHOOK_URL_ALL
#DISCORD_WEBHOOK_URL_CHANGED
#DISCORD_WEBHOOK_URL_ERROR
#SENDGRID_API_KEY
#ALERT_FROM_EMAIL
#ALERT_TO_EMAILS

#ptional for dedupe file path
#SEEN_PATH=/data/seen_rss_items.json


# In[ ]:





# In[ ]:





# In[ ]:




