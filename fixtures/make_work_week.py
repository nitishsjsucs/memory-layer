"""Generate fixtures/work_week.json: four earlier days of work at Orbit, for workflow discovery.

Three kinds of recurring work cross several apps, each with one run that goes off the usual path:
- refund requests: support ticket, order lookup, payment refund, reply, team chat (one needs finance approval)
- hotfix releases: merged pull request, tag, CI release run, production rollout, team chat (one CI run fails first)
- merchant onboarding: new merchant, identity verification, approval, team chat (one document has expired)
plus stand-ups, personal moments and other noise between runs. Everything here is invented.

Run: uv run python fixtures/make_work_week.py
"""

import json
from pathlib import Path

OUT = Path(__file__).with_name("work_week.json")
M: list[dict] = []


def ocr(day, time, app, window, text, url=None):
    M.append({"type": "OCR", "day": day, "time": time, "app": app, "window": window, "url": url, "text_source": "accessibility", "text": text})


def audio(day, time, speaker, text):
    M.append({"type": "Audio", "day": day, "time": time, "speaker": speaker, "text": text})


def at(t, minutes):
    h, m, s = map(int, t.split(":"))
    total = h * 3600 + m * 60 + s + minutes * 60
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def refund(day, t, ticket, order, customer, email, amount, charge=None, reason="arrived damaged"):
    ch = charge or amount
    ocr(day, t, "Google Chrome", f"Refund request #{ticket} — Orbit Support",
        f"Ticket #{ticket} · {customer} <{email}> asks for a refund of order {order} ({reason}). Amount ${amount}.",
        f"https://support.orbitpay.dev/tickets/{ticket}")
    ocr(day, at(t, 1), "Google Chrome", f"Order {order} — Orbit Admin",
        f"Order {order} · {customer} · delivered · order total ${amount} · paid by card",
        f"https://admin.orbitpay.dev/orders/{order}")
    ocr(day, at(t, 2), "Google Chrome", "Payments — Stripe",
        f"Charge for {order} · ${ch} · succeeded" + (f" · charge includes ${float(ch) - float(amount):.2f} shipping, order total ${amount}: amounts differ" if charge else ""),
        f"https://dashboard.stripe.com/payments?order={order}")
    step = 3
    if charge:
        ocr(day, at(t, 3), "Slack", "#finance — Orbit",
            f"You: refund for {order} needs approval: charge ${ch} vs order total ${amount} (shipping). Full or partial? · Priya: partial, keep shipping")
        step = 6
    ocr(day, at(t, step), "Google Chrome", "Payments — Stripe",
        f"Refund issued for {order} · ${amount} · pending to card", f"https://dashboard.stripe.com/payments?order={order}&refund=1")
    ocr(day, at(t, step + 1), "Google Chrome", f"Refund request #{ticket} — Orbit Support",
        f"Reply sent on #{ticket}: Hi {customer.split()[0]}, we refunded ${amount} for order {order}. It shows on your statement in 5 to 10 days.",
        f"https://support.orbitpay.dev/tickets/{ticket}/reply")
    ocr(day, at(t, step + 2), "Slack", "#support — Orbit", f"You: refunded {order} (${amount}) for ticket #{ticket}")


def release(day, t, pr, title, version, ci_run, fail=False):
    ocr(day, t, "Google Chrome", f"{title} · Pull Request #{pr} · orbit/orbit-api",
        f"Merged #{pr} into main: {title}", f"https://github.com/orbit/orbit-api/pull/{pr}")
    ocr(day, at(t, 2), "Terminal", "zsh — orbit-api", f"git tag {version} && git push origin {version}")
    if fail:
        ocr(day, at(t, 4), "Google Chrome", f"Release {version} · orbit/orbit-api",
            f"Release {version}: build ✓ · tests failed: test_checkout_integration timed out · publish skipped",
            f"https://github.com/orbit/orbit-api/actions/runs/{ci_run}")
        ocr(day, at(t, 5), "Google Chrome", f"Release {version} · orbit/orbit-api",
            f"Re-run failed jobs for release {version}", f"https://github.com/orbit/orbit-api/actions/runs/{ci_run}/retry")
        t = at(t, 9)
    ocr(day, at(t, 4), "Google Chrome", f"Release {version} · orbit/orbit-api",
        f"Release {version}: build ✓ · tests ✓ · image published (6m 12s)", f"https://github.com/orbit/orbit-api/actions/runs/{ci_run}")
    ocr(day, at(t, 6), "Terminal", "zsh — orbit-api",
        f"kubectl rollout status deploy/orbit-api -n prod → deployment successfully rolled out ({version})")
    ocr(day, at(t, 7), "Slack", "#releases — Orbit", f"You: shipped {version} to prod: {title}")


def onboard(day, t, merchant, mid, owner, expired=False):
    ocr(day, t, "Google Chrome", f"New merchant {mid} — Orbit Admin",
        f"New merchant: {merchant} ({mid}) · owner {owner} · documents uploaded 3/3 · payouts on hold",
        f"https://admin.orbitpay.dev/merchants/{mid}")
    ocr(day, at(t, 2), "Google Chrome", f"Verification {mid} — Orbit Verify",
        f"Identity check passed for {owner} · business registration "
        + ("expired on 2026-10-31: request a current document" if expired else "verified"),
        f"https://verify.orbitpay.dev/cases/{mid}")
    if expired:
        ocr(day, at(t, 3), "Google Chrome", f"New merchant {mid} — Orbit Admin",
            f"Requested a current business registration from {owner} for {merchant} ({mid})",
            f"https://admin.orbitpay.dev/merchants/{mid}/request-document")
        ocr(day, at(t, 40), "Google Chrome", f"Verification {mid} — Orbit Verify",
            f"New business registration received for {merchant}: verified", f"https://verify.orbitpay.dev/cases/{mid}")
        t = at(t, 40)
    ocr(day, at(t, 4), "Google Chrome", f"New merchant {mid} — Orbit Admin",
        f"{merchant} ({mid}) approved · payouts enabled", f"https://admin.orbitpay.dev/merchants/{mid}/approve")
    ocr(day, at(t, 5), "Slack", "#onboarding — Orbit", f"You: approved {merchant} ({mid}), payouts are live")


# ---------------------------------------------------------------- the week (day -4 is four days ago)
audio(-4, "09:05:10", "Priya Shah", "Stand-up: refunds queue is at twelve tickets, please clear the damaged-item ones first.")
refund(-4, "09:40:00", 4801, "ORD-20911", "Dana Kim", "dana.kim@lumen-coffee.example", "64.00")
release(-4, "11:30:00", 324, "Retry webhook deliveries with backoff", "v1.4.7", 9011)
ocr(-4, "12:30:00", "Spotify", "Spotify", "Now playing: Focus mix")
refund(-4, "15:10:00", 4806, "ORD-20937", "Sam Ortiz", "sam.ortiz@northwind-goods.example", "129.00", charge="139.00", reason="wrong size")
ocr(-4, "18:20:00", "Messages", "Mom", "Mom: dinner on Sunday?")

audio(-3, "09:04:30", "Marco Ruiz", "Stand-up: two merchants waiting on verification since Friday, and I'll cut a hotfix for the checkout timeout.")
onboard(-3, "10:15:00", "Lumen Coffee", "MER-1203", "Ana Lopez")
release(-3, "14:00:00", 327, "Raise checkout timeout to 30 seconds", "v1.4.8", 9034, fail=True)
ocr(-3, "16:45:00", "Notion", "Refunds policy draft", "Refunds policy draft: partial refunds keep shipping unless the item arrived damaged.")

audio(-2, "09:06:00", "Priya Shah", "Stand-up: finance wants a refunds policy review on Thursday. Please send me any approval cases.")
refund(-2, "10:20:00", 4812, "ORD-20958", "Lee Park", "lee.park@harbor-tea.example", "48.50")
onboard(-2, "13:30:00", "Harbor Tea Co", "MER-1209", "Joon Park", expired=True)
ocr(-2, "15:00:00", "Figma", "Checkout redesign", "Checkout redesign v4 · review comments")

audio(-1, "09:05:20", "Marco Ruiz", "Stand-up: v1.4.9 is the webhook signature fix, shipping this afternoon.")
onboard(-1, "10:05:00", "Kite Bikes", "MER-1214", "Mia Chen")
refund(-1, "11:45:00", 4820, "ORD-20977", "Ravi Shah", "ravi@kite-bikes.example", "212.00", reason="duplicate order")
release(-1, "16:10:00", 331, "Verify webhook signatures against the raw body", "v1.4.9", 9060)
ocr(-1, "19:10:00", "Messages", "Mom", "Mom: did the deploy go ok?")

# today: the calendar, for "prepare for a call"
ocr(0, "08:55:00", "Calendar", "Today — Calendar", "16:00 Refunds policy review with Priya Shah (finance) · agenda: partial refunds, approval cases, shipping")

doc = {
    "description": "Four earlier days of work at Orbit for workflow discovery: refund requests, hotfix releases and merchant "
                   "onboarding, each with one exception, plus stand-ups and noise. 'day' is relative to today; times are local. "
                   "Generated by fixtures/make_work_week.py. Everything is invented.",
    "moments": M,
}
lines = ["{", f'  "description": {json.dumps(doc["description"], ensure_ascii=False)},', '  "moments": [']
lines += ["    " + json.dumps(m, ensure_ascii=False) + ("," if i < len(M) - 1 else "") for i, m in enumerate(M)]
lines += ["  ]", "}"]
OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"wrote {OUT} ({len(M)} moments)")
