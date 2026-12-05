"""
Pinterest_Market/weekly_report.py — Saturday email about the Pinterest autopilot
==================================================================================
GitHub Actions runs this every Saturday. It reads queue.json and emails:
  • how many pins are left and the day the queue runs out
  • whether you need to add designs now
  • whether posting looks stuck (nothing posted for 2+ days while pins wait)
  • any failed pins

Stdlib only (smtplib), so the workflow needs no pip install.

Needs these environment variables (GitHub secrets on the cloud, .env locally):
  GMAIL_ADDRESS       the Gmail account that sends the email
  GMAIL_APP_PASSWORD  a Gmail "App password" (not your normal password)
  REPORT_TO           optional; who receives it (defaults to GMAIL_ADDRESS)
"""

from __future__ import annotations

import os
import smtplib
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from Pinterest_Market.config import POSTS_PER_RUN, load_queue

PINS_PER_DAY = 3 * POSTS_PER_RUN
ADD_NOW_DAYS = 7      # runs out before next Saturday's email
HEADS_UP_DAYS = 14    # runs out within two weeks
STUCK_AFTER_DAYS = 2  # pins waiting but nothing posted for this long


def _parse(ts: str | None) -> datetime | None:
    try:
        return datetime.strptime(ts or "", "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def build() -> tuple[str, str]:
    """Return (subject, body)."""
    items = load_queue()["items"]
    now = datetime.now(timezone.utc)
    pending = [it for it in items if it.get("status") == "pending"]
    failed = [it for it in items if it.get("status") == "failed"]
    posted_times = [t for t in (_parse(it.get("posted_at")) for it in items
                                if it.get("status") == "posted") if t]
    last_post = max(posted_times) if posted_times else None
    this_week = sum(1 for t in posted_times if now - t <= timedelta(days=7))

    days_left = len(pending) / PINS_PER_DAY
    runs_out = (now + timedelta(days=days_left)).strftime("%a %b %d")
    autopost = (os.getenv("PINTEREST_AUTOPOST") or "").strip().lower()
    stuck = bool(pending) and (last_post is None or now - last_post > timedelta(days=STUCK_AFTER_DAYS))

    if not pending:
        subject, verdict = ("🚨 Nullish Pinterest: queue is EMPTY — add designs",
                            "Nothing left to post. Pinterest is silent until you add designs.")
    elif days_left < ADD_NOW_DAYS:
        subject, verdict = (f"⚠️ Nullish Pinterest: {days_left:.0f} days left — add designs now",
                            "The queue runs out before next Saturday. Add designs this weekend.")
    elif days_left < HEADS_UP_DAYS:
        subject, verdict = (f"🟡 Nullish Pinterest: {days_left:.0f} days left — add designs soon",
                            "About two weeks left. Plan your next batch of designs.")
    else:
        subject, verdict = (f"✅ Nullish Pinterest: {days_left:.0f} days left — all good",
                            "Plenty of pins queued. Nothing to do this week.")
    if stuck:
        subject = f"🛑 Nullish Pinterest: posting looks STUCK — {len(pending)} pins waiting"
        verdict = "Pins are queued but nothing is going out. See below."
        if days_left < HEADS_UP_DAYS:
            verdict += " Also: the queue is getting low, so add designs soon."

    lines = [verdict, ""]
    if autopost and autopost != "on":
        lines += [f"!! Autopost is switched OFF (PINTEREST_AUTOPOST = {autopost}). Nothing will post.", ""]
    if stuck:
        when = last_post.strftime("%b %d") if last_post else "never"
        lines += [f"!! Pins are waiting but the last post was {when}.",
                  "   Check GitHub → Actions → Pinterest autopost for a red run.", ""]
    lines += [
        f"Pins waiting:        {len(pending)}",
        f"Days left:           ~{days_left:.0f}  (at {PINS_PER_DAY} pins/day)",
        f"Runs out around:     {runs_out}" if pending else "Runs out around:     already empty",
        f"Posted this week:    {this_week}",
        f"Posted all time:     {len(posted_times)}",
        f"Failed pins:         {len(failed)}",
    ]
    if last_post:
        lines.append(f"Last pin posted:     {last_post.strftime('%a %b %d, %H:%M UTC')}")
    if pending:
        lines.append(f"Next up:             {pending[0].get('title') or pending[0]['id']}")
    for it in failed[:10]:
        lines.append(f"  failed: {it['id']}: {str(it.get('error', ''))[:120]}")
    if not pending or days_left < HEADS_UP_DAYS:
        lines += ["", "To add designs:",
                  "  1. Drop PNGs (max ~4500 px) into Pinterest_Market/Designs_To_Use/",
                  "  2. git pull",
                  "  3. python -m scripts.pinterest_marketing prepare",
                  "  4. Commit + push Designs_To_Use/, ready/ and queue.json"]
    lines += ["", f"— Nullish autopilot · {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}"]
    return subject, "\n".join(lines)


def run(dry_run: bool = False) -> int:
    subject, body = build()
    if dry_run:
        print(f"Subject: {subject}\n\n{body}")
        return 0

    # Strip ALL whitespace: pasted app passwords often carry spaces, tabs,
    # newlines or non-breaking spaces from Google's popup.
    sender = "".join(os.getenv("GMAIL_ADDRESS", "").split())
    password = "".join(os.getenv("GMAIL_APP_PASSWORD", "").split())
    to = "".join(os.getenv("REPORT_TO", "").split()) or sender
    if not sender or not password:
        print("❌ GMAIL_ADDRESS and GMAIL_APP_PASSWORD must be set.")
        return 1
    if "@" not in sender:
        print("❌ GMAIL_ADDRESS doesn't look like an email address. Use the full address, e.g. name@gmail.com.")
        return 1
    if len(password) != 16 or not password.isascii() or not password.isalpha():
        # Never print the password itself — only its shape.
        print(f"⚠️  GMAIL_APP_PASSWORD is {len(password)} characters after removing spaces; "
              "a Gmail app password is exactly 16 letters. Re-paste it if sending fails.")

    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, f"Nullish Autopilot <{sender}>", to
    msg.set_content(body)

    # Try SSL on 465 first; some cloud runners get cut off there, so fall back to STARTTLS on 587.
    last_err: Exception | None = None
    for port in (465, 587):
        try:
            if port == 465:
                smtp = smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30)
            else:
                smtp = smtplib.SMTP("smtp.gmail.com", 587, timeout=30)
                smtp.ehlo()
                smtp.starttls()
                smtp.ehlo()
            with smtp:
                smtp.login(sender, password)
                smtp.send_message(msg)
            print(f"📧 Sent via port {port}: {subject}")
            return 0
        except smtplib.SMTPAuthenticationError as e:
            print(f"❌ Gmail rejected the login ({e.smtp_code}). Check that:\n"
                  "   • GMAIL_ADDRESS is the same Google account you made the app password in\n"
                  "   • GMAIL_APP_PASSWORD is the 16-letter app password, not your normal password\n"
                  "   • 2-Step Verification is still on (turning it off deletes app passwords)")
            return 1
        except (smtplib.SMTPException, OSError) as e:
            print(f"⚠️  Port {port} failed: {type(e).__name__}: {e}")
            last_err = e

    print(f"❌ Could not send the email on either port. Last error: {last_err}\n"
          "   Usually a wrong app password or address. Re-create the app password,\n"
          "   paste it again into GMAIL_APP_PASSWORD, and re-run the workflow.")
    return 1
