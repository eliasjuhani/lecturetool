"""Log in to Panopto once in a dedicated browser window and save the session to cookies.txt.

    python login.py              # opens a window, log in, press Enter
    python login.py --refresh    # no window: reuse the saved session, just rewrite cookies.txt
    python login.py --auto --check <lecture link>
                                 # what app.py's "Kirjaudu uudelleen" runs: a window that closes by itself
                                 # as soon as Panopto hands that lecture over (at once, if still logged in)
"""
import argparse
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

from env import load_env, panopto_host

load_env()


def netscape(cookies):
    lines = ["# Netscape HTTP Cookie File", "# Written by login.py", ""]
    for c in cookies:
        domain = c["domain"]
        expires = int(c.get("expires") or 0)
        lines.append("\t".join([
            domain,
            "TRUE" if domain.startswith(".") else "FALSE",
            c.get("path") or "/",
            "TRUE" if c.get("secure") else "FALSE",
            str(expires if expires > 0 else 0),
            c["name"],
            c["value"],
        ]))
    return "\n".join(lines) + "\n"


VIEWER = re.compile(r"(https?://[^/]+/Panopto)/Pages/(?:Viewer|Embed)\.aspx\S*?[?&]id=([0-9a-f-]+)", re.I)


def can_watch(ctx, lecture):
    """Asks Panopto for the lecture the way yt-dlp does (DeliveryInfo): True when it hands it over,
    False when it wants a login, None when there is no lecture to ask about or no clear answer."""
    m = VIEWER.search(lecture or "")
    if not m:
        return None
    try:
        r = ctx.request.get(m[1] + "/Pages/Viewer/DeliveryInfo.aspx", timeout=15000,
                            headers={"accept": "application/json"},
                            params={"deliveryId": m[2], "invocationId": "", "isLiveNotes": "false",
                                    "refreshAuthCookie": "true", "isActiveBroadcast": "false", "isEditing": "false",
                                    "isKollectiveAgentInstalled": "false", "isEmbed": "false", "responseType": "json"})
        d = r.json()
    except Exception:
        return None
    if not isinstance(d, dict):
        return None
    if d.get("ErrorCode") is not None:
        return False
    return "Delivery" in d or None


def signed_in(ctx, page, url):
    """Without a lecture to ask about: back on Panopto's own pages with its sign-in cookie set."""
    now, want = urlparse(page.url), urlparse(url)
    return (now.netloc == want.netloc and "login" not in page.url.lower()
            and any("aspxauth" in c["name"].lower() and c["value"] for c in ctx.cookies()))


def ytdlp_ok(cookiefile, lecture):
    """The download's own check, with the cookies as written: what the queue will see."""
    if not VIEWER.search(lecture or ""):
        return True
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL({"cookiefile": cookiefile, "quiet": True, "no_warnings": True}) as y:
            y.extract_info(lecture, download=False, process=False)
        return True
    except Exception as e:
        print(f"yt-dlp: {str(e).splitlines()[0][:220]}", flush=True)
        return False


def auto(pw, args):
    """No Enter to press: app.py runs this without a console. The window opens at once on the lecture
    that failed; a session that still works closes it again within seconds, otherwise it waits until
    Panopto really hands that lecture over."""
    lecture = args.check
    print("avataan selain…", flush=True)
    ctx = getattr(pw, args.browser).launch_persistent_context(
        user_data_dir=str(Path(args.profile).absolute()), headless=False)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    cookies = None
    try:
        page.goto(lecture if VIEWER.search(lecture or "") else args.url, wait_until="commit", timeout=60000)
    except Exception:
        pass
    print("kirjaudu avautuneessa ikkunassa", flush=True)
    end = time.time() + 14 * 60
    while time.time() < end:
        try:
            ok = can_watch(ctx, lecture)
            if ok or (ok is None and signed_in(ctx, page, args.url)):
                cookies = ctx.cookies()
                break
            page.wait_for_timeout(1500)
        except Exception:                             # the window was closed by hand
            break
    try:
        ctx.close()
    except Exception:
        pass
    return cookies


def login_page(url, check=""):
    """Where the window opens: --url, else the Panopto front page of the --check link or of PANOPTO_HOST."""
    if url:
        return url
    if m := VIEWER.search(check or ""):
        return m[1] + "/Pages/Sessions/List.aspx"
    host = panopto_host()
    return f"https://{host}/Panopto/Pages/Sessions/List.aspx" if host else ""


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="", help="the Panopto page to log in on (default: from PANOPTO_HOST)")
    p.add_argument("--profile", default=".browser", help="where the logged-in browser profile is kept")
    p.add_argument("--out", default="cookies.txt")
    p.add_argument("--browser", default="firefox", choices=["firefox", "chromium"])
    p.add_argument("--refresh", action="store_true", help="run hidden, assume the saved session still works")
    p.add_argument("--auto", action="store_true", help="a window that closes by itself once Panopto lets you in")
    p.add_argument("--check", default="", help="--auto: a lecture link that must play once you are logged in")
    args = p.parse_args()
    args.url = login_page(args.url, args.check)
    if not args.url:
        sys.exit("Set PANOPTO_HOST in .env to your university's Panopto server "
                 "(e.g. PANOPTO_HOST=yourschool.cloud.panopto.eu), or pass --url.")

    if args.auto:
        with sync_playwright() as pw:
            cookies = auto(pw, args)
        if not cookies or not any("panopto" in c["domain"] for c in cookies):
            sys.exit("kirjautuminen jäi kesken: ikkuna suljettiin tai aika loppui")
        Path(args.out).write_text(netscape(cookies), encoding="utf-8")
        if not ytdlp_ok(args.out, args.check):
            sys.exit("kirjautuminen tallennettiin, mutta Panopto ei silti anna ladata luentoa")
        print(f"kirjautuminen toimii ({len(cookies)} evästettä tallennettu)")
        return

    with sync_playwright() as pw:
        ctx = getattr(pw, args.browser).launch_persistent_context(
            user_data_dir=str(Path(args.profile).absolute()), headless=args.refresh
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(args.url, wait_until="domcontentloaded")
        if args.refresh:
            page.wait_for_timeout(5000)
        else:
            print("\nA browser window opened. Log in with your university account and open any lecture.")
            input("When the video page is loaded, come back here and press Enter... ")
        cookies = ctx.cookies()
        ctx.close()

    Path(args.out).write_text(netscape(cookies), encoding="utf-8")
    panopto = sum("panopto" in c["domain"] for c in cookies)
    print(f"saved {len(cookies)} cookies to {args.out} ({panopto} for panopto)")
    if not panopto:
        print("No Panopto cookies — was the lecture page actually open and logged in?")


if __name__ == "__main__":
    main()
