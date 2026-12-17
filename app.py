"""Local web app: queue lectures, transcribe them, write the study pages off-peak.

    python app.py            then open http://localhost:8000
"""
import base64, glob, json, mimetypes, os, re, shutil, signal, sqlite3, subprocess, sys, tempfile, threading, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

import documents
import export
import materials
from env import ENV_FILE, load_env, remember_panopto_host, save_env, viewer_url
from pricing import LATER, PEAK_WINDOWS, RATES, cost_of, is_offpeak, next_offpeak, price_known, provider_of, rate

_env_seen = {"mtime": None, "keys": set()}


def refresh_env():
    """Pick up edits to .env without a restart: cheap enough to run on every /api/state.
    True when the file changed."""
    try:
        mtime = ENV_FILE.stat().st_mtime_ns
    except OSError:
        mtime = None
    if mtime == _env_seen["mtime"]:
        return False
    _env_seen["mtime"] = mtime
    loaded = load_env() or {}
    for gone in _env_seen["keys"] - set(loaded):   # the line was deleted from .env
        os.environ.pop(gone, None)
    _env_seen["keys"] = set(loaded)
    return True


refresh_env()

HERE = Path(__file__).parent                        # the code, .env and cookies.txt
HOME = Path(os.environ.get("LUENNOT_HOME") or HERE)  # the data: queue.db, runs/ and lectures/
DB = HOME / "queue.db"
LECTURES = HOME / "lectures"
RUNS = HOME / "runs"
REGEN = LECTURES / ".regen"      # a page's old files while it's being rewritten, so Peru can restore them
LOGS = HOME / "logs"             # what each job's scripts printed, shown in the job's details
UI = HERE / "ui"
PORT = int(os.environ.get("LUENNOT_PORT") or 8000)
# Windows can map .js to text/plain in the registry, and browsers won't run a module served as text.
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
KINDS = ("lecture", "exam", "papers", "translate", "doc", "rebuild")   # what a job produces

# Bumped on every change the page shows, so /api/state can cheaply answer "nothing changed" and the page
# only repaints what did change (a repaint in the middle of a text selection loses the selection). It
# starts from the clock so that a page left open across a restart never sees the same number twice.
VERSION = {"n": int(time.time() * 1000)}


def bump():
    VERSION["n"] += 1


PROVIDER_KEY = {"deepseek": "DEEPSEEK_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "claude-code": ""}
PROVIDER_BASE = {"deepseek": "https://api.deepseek.com", "anthropic": "https://api.anthropic.com/v1/"}
PROVIDER_NAME = {"deepseek": "DeepSeek", "anthropic": "Anthropic", "claude-code": "Claude Code"}
STAGES = ["queued", "downloading", "downloaded", "transcribing", "transcribed", "waiting", "writing", "done", "error",
          "duplicate",
          "needs_course",   # transcribed, but someone has to say which course it belongs to
          "new_course"]     # transcribed, and the first lecture of a new course: waits for the course to be set up
# What each lane does while it holds a job, and where the job goes back to if the lane dies. Downloading
# has its own lane so the next lecture can download while the GPU is busy with this one.
IN_FLIGHT = {"dl": (("downloading",), "queued"),
             "gpu": (("transcribing",), "downloaded"),
             "api": (("writing", "waiting"), "transcribed")}
MAX_API_LANES = 4
for _n in range(2, MAX_API_LANES + 1):          # api2, api3...: more pages written in parallel
    IN_FLIGHT[f"api{_n}"] = IN_FLIGHT["api"]
_current = threading.local()                    # which lane the current thread belongs to

app = FastAPI()
LOCAL_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def host_ok(host):
    """Only this computer's own names. Anything else in the Host header means a page on some other
    site has pointed its DNS at us (DNS rebinding) to read the app's answers."""
    name = (host or "").strip().lower()
    if name.startswith("["):                     # [::1]:8000
        name = name[1:].split("]", 1)[0]
    elif name.count(":") == 1:
        name = name.split(":", 1)[0]
    return name in LOCAL_HOSTS or name == "testserver"     # testserver: Starlette's test client


@app.middleware("http")
async def gate(request: Request, call_next):
    """The app listens on 127.0.0.1 only, but a browser can still be tricked into talking to it:
    - a foreign Host header is DNS rebinding (a page elsewhere reading our answers): 400;
    - a foreign Origin is a page elsewhere pressing our buttons, which can spend money: 403."""
    if not host_ok(request.headers.get("host")):
        return PlainTextResponse("Invalid host header", status_code=400)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if (origin and origin not in LOCAL_ORIGINS) or request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"ok": False, "error": "cross-site request refused"}, status_code=403)
    response = await call_next(request)
    # Without this a browser guesses how long to keep the dashboard's files from their age, and after an
    # update it can go on running the old ones for days. With it, it asks every time and gets a cheap 304.
    path = request.url.path
    if path == "/" or path.startswith("/ui/") or (path.startswith("/lectures") and not path.startswith("/lectures/fig/")):
        response.headers["Cache-Control"] = "no-cache"       # pages and the library are redrawn by updates too
    return response


COURSE_KEY = re.compile(r"[0-9A-Za-zÅÄÖåäö][0-9A-Za-zÅÄÖåäö.\-]{0,31}")


def course_param(key):
    """A course code from a URL: letters, digits, dots and hyphens only, as every real code is."""
    key = str(key or "").strip()
    if not COURSE_KEY.fullmatch(key):
        raise HTTPException(status_code=400, detail="virheellinen kurssikoodi")
    return key


procs, lock = {}, threading.Lock()
publishing = {"running": False, "ok": None, "message": "", "lines": [], "at": "", "test": False}
publish_lock = threading.Lock()
# Three kinds of lane run side by side: downloads, the GPU (transcription) and writing, so one
# lecture can download while another is transcribed and a third is written.
lanes = {name: {"tick": 0.0, "job": None, "thread": None, "crashed": ""} for name in IN_FLIGHT}


def api_lane_names():
    """The writing lanes in use: 'api' plus api2… up to the api_lanes setting (1-4, default 3)."""
    try:
        n = int(setting("api_lanes") or 3)
    except (TypeError, ValueError):
        n = 3
    n = max(1, min(MAX_API_LANES, n))
    return ["api"] + [f"api{i}" for i in range(2, n + 1)]


class LoginExpired(RuntimeError):
    """Panopto turned the download away: cookies.txt has expired. The downloads wait for a new login
    instead of failing one after another."""


class KeyRejected(RuntimeError):
    """The provider turned the key down (or there is none): pause instead of failing job after job."""

    def __init__(self, provider, message):
        super().__init__(message)
        self.provider = provider


class _Conn(sqlite3.Connection):
    """A connection whose committed writes bump VERSION: no endpoint or lane can change a job and
    leave the page showing the old state until its next full refresh."""

    def __exit__(self, kind, value, tb):
        out = super().__exit__(kind, value, tb)
        if kind is None and self.total_changes:
            bump()
        return out


def db():
    c = sqlite3.connect(DB, timeout=30, factory=_Conn)
    c.row_factory = sqlite3.Row
    return c


def setup():
    with db() as c:
        # WAL mode: the page's polling never waits for a lane that's writing, and vice versa.
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("""CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY, url TEXT, title TEXT, language TEXT,
            status TEXT DEFAULT 'queued', detail TEXT DEFAULT '', progress REAL DEFAULT 0,
            run_dir TEXT, page TEXT, tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0,
            cost REAL DEFAULT 0, error TEXT, created TEXT, updated TEXT)""")
        have = {r["name"] for r in c.execute("PRAGMA table_info(jobs)")}
        for col, decl in (("write_now", "INTEGER DEFAULT 0"),   # don't wait for the cheap hours
                          ("failed_on", "TEXT"),                 # e.g. 'key:deepseek' when the API key was the problem
                          ("retry_at", "TEXT"),                  # hit a limit: don't retry before this time (UTC)
                          ("retries", "INTEGER DEFAULT 0"),      # automatic retries used so far
                          ("model_pin", "TEXT"),                 # always written with this model, whatever the setting
                          ("limit_waits", "INTEGER DEFAULT 0"),  # how often it has waited for a usage limit to reset
                          ("max_tokens", "INTEGER"),             # a bigger reply limit, after a reply was cut off
                          ("regen_from", "TEXT"),                # JSON of the finished job, so a rewrite can be cancelled
                          ("course_key", "TEXT"),                # worked out once the title is known
                          ("dup_of", "INTEGER"),                 # the job with the same recording
                          ("retranscribe", "INTEGER DEFAULT 0"),   # transcribe again, ignoring the saved transcript
                          ("model", "TEXT"),                     # the model the page was written with
                          ("course_pending", "INTEGER DEFAULT 0"),  # waiting for someone to say which course it is
                          ("course_set", "INTEGER DEFAULT 0"),    # the course was chosen by hand
                          ("archived", "INTEGER DEFAULT 0"),      # finished and put away
                          ("priority", "INTEGER DEFAULT 0"),      # higher goes first
                          ("kind", "TEXT DEFAULT 'lecture'"),     # see KINDS
                          ("scope", "TEXT"),                      # JSON: what a non-lecture job works on
                          # A new lecture is only written once someone presses Kirjoita, so slides and
                          # assignments added after the recording still make it into the page.
                          ("write_ok", "INTEGER DEFAULT 0")):
            if col not in have:
                c.execute(f"ALTER TABLE jobs ADD COLUMN {col} {decl}")
        # Every status a job goes through, with the time: the timeline in the job's details.
        c.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, job_id INTEGER, ts TEXT, "
                  "status TEXT, detail TEXT)")
        c.execute("CREATE INDEX IF NOT EXISTS events_job ON events(job_id)")
        # A trigger records every status change, whatever made it (a hand edit in the database too).
        # Progress updates that don't change the status aren't worth a row.
        now_sql = "strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')"
        c.execute(f"""CREATE TRIGGER IF NOT EXISTS job_status_changed AFTER UPDATE OF status ON jobs
                      WHEN OLD.status IS NOT NEW.status BEGIN
                      INSERT INTO events (job_id, ts, status, detail) VALUES (NEW.id, {now_sql}, NEW.status,
                                                                              substr(COALESCE(NEW.detail, ''), 1, 200));
                      END""")
        c.execute(f"""CREATE TRIGGER IF NOT EXISTS job_added AFTER INSERT ON jobs BEGIN
                      INSERT INTO events (job_id, ts, status, detail) VALUES (NEW.id, {now_sql},
                                                                              COALESCE(NEW.status, 'queued'), '');
                      END""")
        c.execute("CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT)")
        for k, v in {"offpeak_only": "1", "model": "deepseek-v4-pro", "language": "",
                     "paused": "0", "pause_reason": "", "keep_video": "0", "autopublish": "1",
                     "write_lang": "auto", "translate": "1", "api_lanes": "3",
                     "fact_check": "1", "reading_text": "0", "auto_write": "0"}.items():
            c.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", (k, v))
        # Every model call that cost money. Rows are only ever added, so rewriting or deleting a job
        # never makes money that was already spent disappear from the totals.
        fresh = not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger'").fetchone()
        c.execute("""CREATE TABLE IF NOT EXISTS ledger (
            id INTEGER PRIMARY KEY, ts TEXT, job_id INTEGER, kind TEXT, model TEXT,
            tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0, cost REAL DEFAULT 0)""")
        have_ledger = {r["name"] for r in c.execute("PRAGMA table_info(ledger)")}
        for col in ("stage", "course_key"):          # what the call was for, and for which course
            if col not in have_ledger:
                c.execute(f"ALTER TABLE ledger ADD COLUMN {col} TEXT")
        if fresh:   # copy over the costs the jobs table recorded before this table existed
            c.execute("""INSERT INTO ledger (ts, job_id, kind, model, tokens_in, tokens_out, cost)
                         SELECT COALESCE(updated, created), id, 'carried-over', '', tokens_in, tokens_out, cost
                         FROM jobs WHERE cost > 0""")
        # "fi" used to be the default spoken language, and Whisper told "fi" on an English lecture writes a
        # Finnish translation instead of a transcript. Detecting the language is the better default.
        if not c.execute("SELECT 1 FROM settings WHERE k='lang_auto_moved'").fetchone():
            c.execute("UPDATE settings SET v='' WHERE k='language' AND v='fi'")
            c.execute("UPDATE jobs SET language='' WHERE language='fi' AND status IN ('queued','downloading','transcribing')")
            c.execute("INSERT OR REPLACE INTO settings VALUES ('lang_auto_moved', '1')")
        # "claude-haiku-4.5" was never a real model id, so every call with it failed.
        c.execute("UPDATE settings SET v='claude-haiku-4-5' WHERE k='model' AND v='claude-haiku-4.5'")
        # Gemini is no longer supported; anyone who had it chosen gets the default model.
        c.execute("UPDATE settings SET v='deepseek-v4-pro' WHERE k='model' AND v LIKE 'gemini%'")
        # The reading text used to be written with every lecture; now it's written when asked for, which
        # saves a model call per lecture. Switched over once, so turning it back on later sticks.
        if not c.execute("SELECT 1 FROM settings WHERE k='paper_on_demand'").fetchone():
            c.execute("UPDATE settings SET v='0' WHERE k='reading_text'")
            c.execute("INSERT OR REPLACE INTO settings VALUES ('paper_on_demand', '1')")
        # Remote access and writing in the cloud are gone; so are their settings, password hash included.
        c.execute("DELETE FROM settings WHERE k IN ('remote', 'remote_pw', 'remote_secret', 'public_host', "
                  "'cloud', 'cloud_repo')")
        # Course codes read off a lecture hall name (LS104) mixed courses up; work them out again.
        try:
            from notes import is_room
            for r in c.execute("SELECT id, course_key FROM jobs WHERE course_key IS NOT NULL AND course_key != '' "
                               "AND COALESCE(course_set, 0) = 0").fetchall():
                if is_room(r["course_key"]):
                    c.execute("UPDATE jobs SET course_key=NULL WHERE id=?", (r["id"],))
        except Exception as e:
            safe_print(f"course keys not checked: {e}")
        c.execute("UPDATE jobs SET status='queued', detail='' WHERE status='downloading'")
        c.execute("UPDATE jobs SET status='downloaded', detail='' WHERE status='transcribing'")
        c.execute("UPDATE jobs SET status='transcribed', detail='' WHERE status IN ('writing','waiting')")
        c.execute("UPDATE jobs SET kind='lecture' WHERE kind IS NULL OR kind=''")
        # Downloads that failed on an expired login before that was tracked wait for the new login too.
        if c.execute("UPDATE jobs SET failed_on='login' WHERE status='error' AND failed_on IS NULL "
                     "AND (error LIKE 'Tämä näyttää kirjautumisongelmalta%' OR error LIKE '%registered users%')").rowcount:
            c.execute("INSERT OR REPLACE INTO settings VALUES ('login_bad', ?)", (cookies_stamp() or "missing",))


def spend(job_id, kind, model, tin, tout, cost, stage=None, course_key=None):
    with db() as c:
        c.execute("INSERT INTO ledger (ts, job_id, kind, model, tokens_in, tokens_out, cost, stage, course_key) "
                  "VALUES (?,?,?,?,?,?,?,?,?)",
                  (datetime.now(timezone.utc).isoformat(timespec="seconds"), job_id, kind, model, tin, tout, cost,
                   stage, course_key))
    bump()


def job_row(jid):
    with db() as c:
        return c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()


def safe_print(text):
    """A cp1252 Windows console cannot print '↻' — that must never take a lane down."""
    try:
        print(text)
    except Exception:
        try:
            print(str(text).encode("ascii", "replace").decode("ascii"))
        except Exception:
            pass


def setting(k, v=None):
    with db() as c:
        if v is None:
            r = c.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
            return r["v"] if r else None
        c.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (k, str(v)))
    bump()


def settings_all():
    """Every setting in one query (the page asks for a dozen of them every poll)."""
    with db() as c:
        return {r["k"]: r["v"] for r in c.execute("SELECT k, v FROM settings")}


def update(job_id, **kw):
    kw["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db() as c:          # the status change lands in the timeline by itself (see the trigger in setup)
        c.execute(f"UPDATE jobs SET {','.join(k + '=?' for k in kw)} WHERE id=?", (*kw.values(), job_id))
    bump()


def _event(c, job_id, status, detail="", ts=None):
    c.execute("INSERT INTO events (job_id, ts, status, detail) VALUES (?,?,?,?)",
              (job_id, ts or datetime.now(timezone.utc).isoformat(timespec="seconds"), status, str(detail)[:200]))


def event(job_id, status, detail=""):
    """A step inside a status, for the timeline ("writing: fact-check"). Status changes themselves
    are recorded by the database (setup's triggers), whichever code makes them."""
    with db() as c:
        _event(c, job_id, status, detail)
    bump()


def update_if(job_id, while_status, **kw):
    """update(), but only while the job is still in `while_status`: a lane finishing a moment after
    the job was cancelled or deleted must not write over what the cancel put back. True if it applied.
    (Not called `status`: the fields set usually include a new status.)"""
    kw["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db() as c:
        ok = c.execute(f"UPDATE jobs SET {','.join(k + '=?' for k in kw)} WHERE id=? AND status=?",
                       (*kw.values(), job_id, while_status)).rowcount > 0
    if ok:
        bump()
    return ok


# A rewrite overwrites the page's files long before it's finished, so the finished page is copied
# aside first and Peru can put back exactly what was there. lectures/.regen is never published
# (publish.py only sends the top-level pages and vendor/) and never shows up in the library.
def _stem(page):
    page = str(page or "")
    return page[:-5] if page.endswith(".html") and "/" not in page and "\\" not in page else ""


def backup_page(page):
    """Keep the finished page's .json and .html. The first copy wins: a second rewrite requested
    while one is pending must not replace the finished page with a half-written one."""
    stem = _stem(page)
    if not stem or not (LECTURES / f"{stem}.json").exists():
        return False
    REGEN.mkdir(parents=True, exist_ok=True)
    for ext in (".json", ".html"):
        src, dst = LECTURES / f"{stem}{ext}", REGEN / f"{stem}{ext}"
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
    return True


def restore_page(page):
    """Put the finished page back. Returns how many files were restored."""
    stem, n = _stem(page), 0
    if not stem:
        return 0
    for ext in (".json", ".html"):
        src = REGEN / f"{stem}{ext}"
        if src.exists():
            os.replace(src, LECTURES / f"{stem}{ext}")
            n += 1
    for tmp in LECTURES.glob(f".{stem}.*.tmp"):     # left over from a write that was cancelled
        try:
            tmp.unlink()
        except OSError:
            pass
    return n


def discard_backup(page):
    stem = _stem(page)
    for ext in (".json", ".html"):
        try:
            (REGEN / f"{stem}{ext}").unlink()
        except OSError:
            pass


def check_key(key, provider="deepseek"):
    """Ask the provider whether the key works, so a bad one fails here and not mid-queue."""
    who = PROVIDER_NAME.get(provider, provider)
    try:
        from openai import OpenAI

        OpenAI(api_key=key, base_url=PROVIDER_BASE[provider], timeout=20).models.list()
        return ""
    except Exception as e:
        msg = str(e)
        # Google answers a bad key with a 400 that says so; the others answer 401.
        rejected = "401" in msg or "authentication" in msg.lower() or re.search(r"API_KEY_INVALID|API key not valid|pass a valid API key", msg, re.I)
        return f"{who} hylkäsi avaimen" if rejected else msg[:200]


MEDIA = ("source.*", "*/audio.wav")


def media_files(run_root=None):
    """The big files: the downloaded video and the 16 kHz wav made from it."""
    root = run_root or RUNS
    if not root.exists():
        return []
    found = []
    for pattern in ("*/source.*", "*/*/audio.wav") if run_root is None else ("source.*", "*/audio.wav"):
        found += [f for f in root.glob(pattern) if f.is_file() and f.suffix != ".srt"]
    return found


def sweep(run_root):
    """Delete the video and wav once the transcript and page exist."""
    freed = 0
    for f in media_files(run_root):
        try:
            freed += f.stat().st_size
            f.unlink()
        except OSError:
            pass
    return freed


def child_env():
    return {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}


def popen(cmd, stdin=False):
    # Its own process group, so deleting a job can also stop the downloader it started.
    extra = {} if os.name == "nt" else {"start_new_session": True}
    return subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.PIPE if stdin else None,
                            text=True, encoding="utf-8", errors="replace", bufsize=1,
                            env=child_env(), **extra)


def kill_tree(p):
    """terminate() on Windows only stops python.exe; ffmpeg and the downloader would live on."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, timeout=20)
        else:
            os.killpg(os.getpgid(p.pid), signal.SIGTERM)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


GPU_SILENCE = 1800    # a transcription that prints nothing for this long is stuck, not just slow


def stream(job_id, cmd, on_line, lane="gpu", expect=None, silence=None):
    """Run a lane's script line by line. Returns (None, []) when the job was deleted or
    moved on before it could start — checked under the same lock a delete takes.
    expect: the status (or statuses) the job must still be in. silence: seconds without a line
    after which the script is stopped, with a STALLED line added to the tail."""
    with lock:
        if expect is not None:
            row = job_row(job_id)
            if not row or row["status"] not in ((expect,) if isinstance(expect, str) else expect):
                return None, []
        p = popen(cmd)
        procs[job_id] = p
    tail = []
    log = open_log(job_id, cmd)
    heard, quiet = [time.time()], threading.Event()
    if silence:
        def watch():
            while p.poll() is None:
                if time.time() - heard[0] > silence:
                    quiet.set()
                    kill_tree(p)
                    return
                time.sleep(15)
        threading.Thread(target=watch, daemon=True).start()
    try:
        for line in p.stdout:
            heard[0] = lanes[lane]["tick"] = time.time()
            line = line.strip()
            if line:
                tail.append(line)
                del tail[:-40]
                if log:
                    try:
                        log.write(line + "\n")
                        log.flush()
                    except Exception:
                        pass
                on_line(line)
        p.wait()
        if quiet.is_set():
            tail.append(f"STALLED: no output for {silence // 60} minutes")
    finally:
        with lock:
            procs.pop(job_id, None)
        if log:
            try:
                log.write(f"--- exit {p.returncode}\n")
                log.close()
            except Exception:
                pass
    return p.returncode, tail


def log_file(job_id):
    return LOGS / f"job-{int(job_id)}.log"


def open_log(job_id, cmd):
    """Append a run of a job's script to its log. Only the newest ~half megabyte is kept."""
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        f = log_file(job_id)
        if f.exists() and f.stat().st_size > 1_000_000:
            data = f.read_bytes()[-500_000:]
            f.write_bytes(data[data.find(b"\n") + 1:])
        log = open(f, "a", encoding="utf-8", errors="replace")
        shown = " ".join(Path(c).name if i < 2 else str(c) for i, c in enumerate(cmd))
        log.write(f"=== {datetime.now().isoformat(timespec='seconds')}  {shown}\n")
        return log
    except OSError:
        return None


LOGIN_HINT = ("Tämä näyttää kirjautumisongelmalta — cookies.txt on todennäköisesti vanhentunut. "
              "Paina ylhäältä Kirjaudu uudelleen (tai aja  .\\.venv\\Scripts\\python login.py ): "
              "lataukset jatkuvat itsestään, kun kirjautuminen onnistuu.")
COOKIES = HERE / "cookies.txt"
login_run = {"running": False, "ok": None, "message": ""}


def cookies_stamp():
    try:
        return str(COOKIES.stat().st_mtime_ns)
    except OSError:
        return ""


def login_blocked():
    """True while Panopto's login is known to be stale. A new cookies.txt (login.py, by the button or by
    hand) lifts it and sends the downloads that failed on it back to the queue."""
    bad = setting("login_bad")
    if not bad:
        return False
    if (cookies_stamp() or "missing") == bad:      # a missing cookies.txt holds the downloads too
        return True
    setting("login_bad", "")
    with db() as c:
        c.execute("UPDATE jobs SET status='queued', error=NULL, failed_on=NULL, detail='', progress=0 "
                  "WHERE status='error' AND failed_on='login'")
    bump()
    return False


# ---------- the language a course is spoken in ----------
LANG_CODE = re.compile(r"[a-z]{2,3}")
LANG_NAME = {"fi": "suomeksi", "en": "englanniksi", "sv": "ruotsiksi", "de": "saksaksi"}


def spoken_set(key):
    """The language set by hand for a course's lectures ("" = recognise it from each recording)."""
    return (setting(f"spoken:{key.upper()}") or "") if key else ""


def transcript_language(run_dir):
    """{"language": what the transcript is written in, "heard": what transcribe.py heard when it listened
    across the recording (None for transcripts made before it did)}, or None without a transcript."""
    if not run_dir:
        return None
    return cached_json("spoken", Path(run_dir) / "batched.json",
                       lambda d: {"language": d.get("language"),
                                  "heard": d.get("heard") if isinstance(d.get("heard"), dict) else None})


def learned_language(langs):
    """The language a course's lectures were heard in, once at least two agree and four in five do."""
    if len(langs) < 2:
        return None
    top = max(set(langs), key=langs.count)
    return top if langs.count(top) >= 0.8 * len(langs) else None


def course_languages():
    """{COURSE: {"lang", "fixed", "course"}}: a course's language set by hand, or else the one its
    lectures were plainly heard in. Transcripts from before the listening count for nothing: a
    lecture forced into the wrong language would otherwise teach the course that language."""
    found = {}
    with db() as c:
        for r in c.execute("SELECT k, v FROM settings WHERE k LIKE 'spoken:%' AND v != ''"):
            key = r["k"].split(":", 1)[1]
            found[key.upper()] = {"lang": r["v"], "fixed": True, "course": key}
    notes = notes_module()
    heard = {}
    for f, d in notes.read_pages(LECTURES):
        key = (notes.page_key(d) or "").upper()
        rid = str(d.get("id") or "").lower()
        if d.get("exam") or not key or key in found or not rid:
            continue
        h = (transcript_language(RUNS / rid / "full") or {}).get("heard") or {}
        if h.get("language") and (h.get("share") or 0) >= 0.6:
            heard.setdefault(key, []).append(h["language"])
    for key, langs in heard.items():
        if lang := learned_language(langs):
            found[key] = {"lang": lang, "fixed": False, "course": key}
    return found


def write_course_languages(known):
    """runs/course_languages.json, where transcribe.py looks a new recording's course up (by its Panopto
    folder, or a course code in the folder's name or the title): it downloads the recording before
    the app knows which course it is."""
    notes = notes_module()
    entries = dict(known)
    # and the course's own terms, which the transcriber listens for (courses without a language too)
    for f in sorted((LECTURES / "courses").glob("*.json")) if (LECTURES / "courses").is_dir() else []:
        if words := course_vocab(notes.load_course(LECTURES, f.stem)):
            key = f.stem.upper()
            entries[key] = {**entries.get(key, {"course": f.stem}), "vocab": words}
    folders = {}
    for k, v in notes.load_folder_map(LECTURES).items():
        if (course := str(v.get("course") or "").upper()) in entries:
            folders[str(v.get("name") or k).strip().lower()] = entries[course]
    RUNS.mkdir(parents=True, exist_ok=True)
    path = RUNS / "course_languages.json"
    path.write_text(json.dumps({"codes": {v["course"]: v for v in entries.values()}, "folders": folders},
                               ensure_ascii=False), encoding="utf-8")
    return path


def course_vocab(kb, top=12):
    """The course's own terms, those its lectures come back to most first: Whisper is told to listen
    for them (hotwords), so "laskostuminen" or "Chebyshev" is heard as itself from the second lecture on.
    Kept short — the hint shares Whisper's small prompt, and a long one makes it hear words that weren't said."""
    concepts = [c for c in (kb.get("concepts") or []) if isinstance(c, dict)]
    concepts.sort(key=lambda c: -len(c.get("lectures") or []))
    words, seen = [], set()
    for c in concepts:
        name = re.sub(r"\s*\(.*?\)", "", str(c.get("name") or "")).strip()
        if 2 < len(name) <= 40 and "$" not in name and name.lower() not in seen:
            seen.add(name.lower())
            words.append(name)
        if len(words) >= top:
            break
    return words


def off_language(t, want):
    """Whether a transcript ({"language", "heard"}) is in another language than the course's `want`
    by mistake. One the listening plainly heard in its own language (a Finnish guest lecture on an
    English course, say) is not: forcing it into the course's language would translate it."""
    got, heard = (t or {}).get("language"), (t or {}).get("heard") or {}
    if not want or not got or got == want:
        return False
    return not (heard.get("language") == got and (heard.get("share") or 0) >= 0.85)


def wrong_language(run_dir, key):
    """The course's hand-set language when this transcript came out in another one by mistake, else None."""
    want = spoken_set(key)
    return want if off_language(transcript_language(run_dir), want) else None


def has_transcript(run_dir):
    """Whether the lecture is transcribed. Its folder alone isn't enough: it's there from the download on."""
    return bool(run_dir and (Path(run_dir) / "batched.json").exists())


GPU_BATCHES = (8, 4, 0)       # batch sizes to try, smaller each time the GPU stalls (0 = unbatched)
GPU_STALL_HINT = ("Litterointi jumittui: näytönohjaimen muisti on todennäköisesti täynnä. Sulje näytönohjainta "
                  "käyttävät ohjelmat (pelit, selaimen videot) ja paina Yritä uudelleen.")
GPU_SILENT_HINT = ("Litterointi ei käynnistynyt: litteroija ei vastannut puoleen tuntiin. Paina Yritä "
                   "uudelleen, ja jos sama toistuu, käynnistä Luennot uudelleen.")
DOWNLOAD_AHEAD = 2             # how many downloaded lectures may wait for the GPU before we stop downloading
STALL_EXIT = 75                # transcribe.py's exit code when the GPU slowed to a crawl


def download_error(tail, errors, code):
    """The exception to raise for a failed download: LoginExpired when Panopto turned us away."""
    # A traceback ends in stack frames; the line worth showing is yt-dlp's ERROR: line.
    quiet = [l for l in tail[-14:] if not l.startswith(("File \"", "self.", "raise ", "    ", "Traceback"))]
    said = "\n".join(errors[-3:]) or "\n".join(quiet[-5:]) or f"the download stopped (exit code {code})"
    low = said.lower()
    if any(w in low for w in ("registered users", "403", "401", "sign in", "login",
                              "cookie", "unable to download webpage", "errorcode")):
        return LoginExpired((LOGIN_HINT + "\n\n" + said[:500])[:780])
    return RuntimeError(said[:780])


def download_job(job):
    """Download lane: fetch the recording and its title, so the GPU never waits for the network."""
    jid = job["id"]
    while True:          # don't fill the disk with downloads the GPU won't reach for hours
        with db() as c:
            ahead = c.execute("SELECT COUNT(*) FROM jobs WHERE status='downloaded'").fetchone()[0]
        if ahead < DOWNLOAD_AHEAD or not job_row(jid) or job_row(jid)["status"] != "downloading":
            break
        update(jid, detail="odottaa latausvuoroa")
        time.sleep(3)
    run_dir, errors = [None], []

    def on_line(line):
        if line.startswith("ERROR:") or "yt_dlp.utils." in line:
            errors.append(line)
        if m := re.search(r"\[download\]\s+([\d.]+)%", line):
            update(jid, progress=float(m[1]) / 100, detail="ladataan")
        elif line.startswith("title: ") and line[7:].strip():
            update(jid, title=line[7:].strip())
        elif line.startswith("Downloaded to "):
            run_dir[0] = line[len("Downloaded to "):].strip()

    cmd = [sys.executable, "transcribe.py", job["url"], "--fetch-only", "--cookies", "cookies.txt", "--out", str(RUNS)]
    code, tail = stream(jid, cmd, on_line, lane="dl", expect="downloading")
    row = job_row(jid)
    if code is None or not row or row["status"] != "downloading":
        return           # deleted or cancelled in the meantime
    if code != 0 or not run_dir[0]:
        raise download_error(tail, errors, code)
    update(jid, run_dir=run_dir[0], status="downloaded", progress=0, detail="")


class Whisper:
    """The `transcribe.py --serve` process. It keeps the model loaded between lectures and quits by
    itself after a few idle minutes, so the GPU memory comes back when there's nothing to do."""

    def __init__(self):
        self.p = None

    def ensure(self):
        if self.p is None or self.p.poll() is not None:
            self.p = popen([sys.executable, "transcribe.py", "--serve"], stdin=True)
        return self.p

    def stop(self):
        if self.p is not None and self.p.poll() is None:
            kill_tree(self.p)
        self.p = None


whisper = Whisper()


def run_whisper(jid, payload, on_line):
    """Send one job to the transcriber and follow it until it's done. Returns (outcome, tail), where
    outcome is "done", "failed", "stalled", "gone" (the job was deleted) or "died"."""
    tail = []
    log = open_log(jid, ["transcribe.py", "--serve", json.dumps(payload, ensure_ascii=False)])
    for attempt in (1, 2):
        with lock:
            row = job_row(jid)
            if not row or row["status"] != "transcribing":
                return "gone", tail
            p = whisper.ensure()
            procs[jid] = p               # deleting the job kills the transcriber, which is the safe way to stop it
        heard, quiet = [time.time()], threading.Event()

        def watch():
            while p.poll() is None and not quiet.is_set():
                if time.time() - heard[0] > GPU_SILENCE:
                    quiet.set()
                    kill_tree(p)
                    return
                time.sleep(15)

        threading.Thread(target=watch, daemon=True).start()
        outcome = None
        try:
            p.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            p.stdin.flush()
            for line in p.stdout:
                heard[0] = lanes["gpu"]["tick"] = time.time()
                line = line.strip()
                if not line or line in ("ready", "idle, exiting"):
                    continue
                tail.append(line)
                del tail[:-40]
                if log:
                    try:
                        log.write(line + "\n")
                        log.flush()
                    except Exception:
                        pass
                if line == f"done {payload['run_dir']}":
                    outcome = "done"
                    break
                if line.startswith(f"failed {payload['run_dir']}"):
                    outcome = "failed"
                    break
                on_line(line)
        except OSError:
            pass                         # the process was already gone before it could take the job
        finally:
            if outcome:
                quiet.set()              # stops the watcher thread
            with lock:
                procs.pop(jid, None)
        if outcome:
            if log:
                log.close()
            return outcome, tail
        code = p.wait()
        if log:
            try:
                log.write(f"--- exit {code}\n")
            except Exception:
                pass
        if code == STALL_EXIT or quiet.is_set() or any(l.startswith("STALLED") for l in tail[-3:]):
            if log:
                log.close()
            return "stalled", tail
        if not job_row(jid) or job_row(jid)["status"] != "transcribing":
            return "gone", tail
        if attempt == 1 and not tail:
            continue                     # it quit for being idle just as the job arrived, so start it again
        if log:
            log.close()
        return "died", tail
    return "died", tail


def transcribe_job(job):
    """GPU lane: turn a downloaded recording into a transcript."""
    jid, url, lang = job["id"], job["url"], job["language"]
    root = Path(job["run_dir"] or "")
    if root.name == "full":              # a lecture being transcribed again
        root = root.parent

    def on_line(line):
        if m := re.search(r"([\d.]+)%\s*$", line):
            update(jid, progress=float(m[1]) / 100, detail="kuunnellaan")
        elif line.startswith("[batched] "):
            update(jid, progress=0, detail="ladataan malli" if " batch=" in line else "kuunnellaan kieltä")

    payload = {"run_dir": str(root), "force": bool(job["retranscribe"])}
    try:
        known = course_languages()
        payload["course_languages"] = str(write_course_languages(known))
    except Exception as e:               # never a reason not to transcribe
        known = {}
        print(f"course languages: {e}")
    mine = known.get((job["course_key"] or "").upper())
    if mine:                             # the course's language beats whatever was picked when the link was added
        lang = mine["lang"]
    payload["language"] = lang or None
    payload["fixed"] = bool(mine and mine["fixed"])

    for batch in GPU_BATCHES:
        payload["batch"] = batch
        outcome, tail = run_whisper(jid, payload, on_line)
        if outcome != "stalled" or not tail:
            break                        # one that never said a word won't do better with a smaller batch
        update(jid, progress=0, detail="näytönohjain jumittui, yritetään pienemmällä erällä")
    row = job_row(jid)
    if outcome == "gone" or not row or row["status"] != "transcribing":
        return                           # deleted or cancelled while it ran
    if outcome != "done":
        said = next((l.split(": ", 1)[-1] for l in reversed(tail) if l.startswith("failed ")), "") \
            or "\n".join(tail[-5:]) or "the transcriber stopped"
        if outcome == "stalled":
            said = (GPU_STALL_HINT if tail else GPU_SILENT_HINT) + "\n\n" + said
        raise RuntimeError(said[:780])
    run_dir = [str(root / "full")]

    meta = read_info(run_dir[0])
    title = meta.get("title")
    key, pending = job_course(row, meta, title)
    if key and (redo := wrong_language(run_dir[0], key)):
        # The course is set to another language: transcribe it again in that one before writing anything.
        update(jid, run_dir=run_dir[0], title=title or url, course_key=key, course_pending=int(pending),
               status="queued", language=redo, retranscribe=1, progress=0,
               detail=f"litteroidaan uudelleen {LANG_NAME.get(redo, redo)}: kurssin kieli")
        return
    update(jid, run_dir=run_dir[0], title=title or url, status="transcribed", detail="", progress=1,
           course_key=key, course_pending=int(pending), retranscribe=0)
    if not row["regen_from"] and (twin := duplicate_of(jid, meta)):
        # The same recording again (another link to it, or the same slot published twice): park it
        # before it costs anything. "Kirjoita silti" sends it on.
        update(jid, status="duplicate", dup_of=twin[0], detail=f"sama luento kuin {twin[1]}")
    elif pending:
        # Nothing says which course this is. Ask once, and remember the answer for its Panopto folder.
        update(jid, status="needs_course", detail="mille kurssille tämä kuuluu?")
    elif not row["regen_from"] and course_waits(key, meta.get("channel") or ""):
        update(jid, status="new_course", detail=NEW_COURSE_DETAIL)


NEW_COURSE_DETAIL = "uusi kurssi: lisää kalvot, kurssikirja ja mitä kurssi käyttää, sitten kirjoita"


def course_waits(key, label=""):
    """Whether a lecture of this course should wait before it is written: the course is new (no lecture
    and nothing known of it yet), or it is still waiting for its first write. A new course is set up here,
    so its slides, book and focus ("Kurssi käyttää") can be added before its first page costs anything;
    "Kirjoita" on it (start_course) sends its lectures on. A course added by hand is ready already."""
    if not key or key.lower() == "muut":
        return False
    notes = notes_module()
    d = notes.load_course(LECTURES, key)
    if d or notes.course_chapters(LECTURES, key):
        return bool(d.get("waiting")) and not notes.course_chapters(LECTURES, key)
    # the Panopto folder's name without the code, when the folder is named after this course
    name = notes.course_title(label, key) if notes.course_key(label) == key else ""
    notes.save_course(LECTURES, key, {**({"name": name} if name else {}), "concepts": [], "threads": [],
                                      "pitfalls": [], "exam": [], "waiting": True})
    bump()
    return True


def job_course(row, meta, title):
    """(course code, needs confirming) for a recording that has just been transcribed.

    Certain: a course chosen by hand for this job, the course its Panopto folder is mapped to, the
    page it already has (a rewrite), or a code in the folder's own name (then remembered for the
    folder). A code only in the title is taken too; the hall's code (LS104) never is. When nothing
    names a course the job waits for a person, once per folder."""
    if row["course_set"]:
        return (row["course_key"] or ""), False
    try:
        import notes
        channel = meta.get("channel") or ""
        if (mapped := notes.folder_course(LECTURES, channel)) is not None:
            return mapped, False
        if row["regen_from"] and (stem := _stem(json.loads(row["regen_from"]).get("page"))):
            page = json.loads((LECTURES / f"{stem}.json").read_text(encoding="utf-8"))
            if key := notes.page_course(LECTURES, page):
                return key, False
        guess = course_of(meta, title)
        if channel and guess:
            notes.map_folder(LECTURES, channel, guess, auto=True)
        return guess, not guess
    except Exception as e:
        safe_print(f"course not worked out: {e}")
        return "", False


def read_info(run_dir):
    """The recording's metadata transcribe.py saved next to the transcript ({} when there is none)."""
    try:
        return json.loads((Path(run_dir).parent / "info.json").read_text(encoding="utf-8")) if run_dir else {}
    except (OSError, ValueError):
        return {}


def course_of(meta, title=None):
    """The course code for the queue list, the same way notes.py files the lecture."""
    try:
        from types import SimpleNamespace
        from notes import lecture_course_key
        return lecture_course_key(SimpleNamespace(), {**meta, "title": meta.get("title") or title}, out=LECTURES) or ""
    except Exception:
        return ""


def _same_title(a, b):
    norm = lambda t: re.sub(r"\s+", " ", str(t or "")).strip().lower()
    return bool(norm(a)) and norm(a) == norm(b)


def duplicate_of(jid, meta):
    """(id, label) of another job or a written page that is this same recording, else None.

    Same Panopto id, or the same title with nearly the same length: a second link to one
    lecture, or the same lecture published twice in two folders."""
    rid, title, dur = str(meta.get("id") or "").lower(), meta.get("title"), meta.get("duration") or 0
    close = lambda d: bool(dur and d) and abs(float(d) - float(dur)) <= max(60, 0.03 * float(dur))
    with db() as c:
        others = [dict(r) for r in c.execute("SELECT id, url, title, run_dir FROM jobs WHERE id != ? "
                                             "AND status != 'duplicate'", (jid,)).fetchall()]
    for o in others:
        m = read_info(o["run_dir"])
        if rid and (str(m.get("id") or "").lower() == rid or recording_id(o["url"] or "") == "panopto:" + rid):
            return o["id"], f"#{o['id']}"
        if _same_title(title, m.get("title") or o["title"]) and (close(m.get("duration")) or not dur):
            return o["id"], f"#{o['id']}"
    for f in LECTURES.glob("*.json"):       # written earlier; its job has since been deleted
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and not d.get("exam") and rid and str(d.get("id") or "").lower() == rid:
            return 0, f.with_suffix(".html").name
    return None


def site_ready():
    return all(os.environ.get(k) for k in ("SITE_HOST", "SITE_USER", "SITE_PATH"))


def do_publish(test=False):
    """Rebuild the index, then send only the changed pages to the site. One at a time: an
    automatic publish after a page waits for a running one instead of racing it.
    test=True only connects and lists the folder (publish.py --test)."""
    with publish_lock:
        publishing.update(running=True, test=test)
        bump()
        try:
            env = child_env()
            if not test:
                subprocess.run([sys.executable, "notes.py", "--reindex", "--out", str(LECTURES)],
                               cwd=HERE, capture_output=True, env=env)
            prune = not test and setting("prune_next") == "1"      # after starting over, the old pages go too
            r = subprocess.run([sys.executable, "publish.py"] + (["--test"] if test else ["--prune"] if prune else []),
                               cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
            out = [l.strip() for l in (r.stdout + r.stderr).splitlines() if l.strip()]
            ok = r.returncode == 0
            if test:
                lines = out[-8:]
                summary = next((l for l in out if l.startswith("connected to")), "")
            else:
                # A 'sent x' line for every file would drown out what matters: the summary and any error.
                keep = [l for l in out if not l.startswith(("sent ", "removed ", "url: "))]
                lines = (keep or out)[-5:]
                summary = next((l for l in reversed(out) if l.startswith("published:")), "")
            message = summary if ok and summary else (lines[-1] if lines else "publish.py ei tulostanut mitään")
            if ok and prune:
                setting("prune_next", 0)
        except Exception as e:
            ok, message, lines = False, str(e)[:200], [str(e)[:200]]
        publishing.update(running=False, ok=ok, message=message, lines=lines,
                          at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        bump()
        return ok, message


def off_peak_wait(jid):
    """Hold a DeepSeek job until the cheap hours. Returns False if the job should not be
    written now after all: deleted, sent back, paused, or giving way to a 'write now' one."""
    shown = None
    while True:
        lanes[getattr(_current, "lane", "api")]["tick"] = time.time()
        row = job_row(jid)
        if not row or row["status"] not in ("writing", "waiting"):
            return False                 # deleted or changed elsewhere
        if (row["write_now"] or setting("offpeak_only") != "1"
                or provider_of(row["model_pin"] or setting("model")) != "deepseek" or is_offpeak()):
            if row["status"] == "waiting":
                with db() as c:
                    ok = c.execute("UPDATE jobs SET status='writing' WHERE id=? AND status='waiting'",
                                   (jid,)).rowcount
                return bool(ok)
            return True
        if setting("paused") == "1":
            with db() as c:
                c.execute("UPDATE jobs SET status='transcribed', detail='' WHERE id=? AND status IN ('waiting','writing')", (jid,))
            return False
        with db() as c:
            jump = c.execute("SELECT 1 FROM jobs WHERE status='transcribed' AND write_now=1").fetchone()
            # Only the waiting job furthest back gives way, so exactly one lane frees up, instead of every
            # waiting lane dropping its job and taking it straight back.
            last = jump and c.execute(f"SELECT id FROM jobs WHERE status='waiting' ORDER BY {QUEUE_LAST} "
                                      "LIMIT 1").fetchone()
            if jump and (not last or last["id"] == jid):   # someone asked for another page right now
                c.execute("UPDATE jobs SET status='transcribed', detail='' WHERE id=? AND status IN ('waiting','writing')", (jid,))
                return False
        when = next_offpeak().strftime("%H:%M UTC")
        if shown != when or row["status"] != "waiting":
            with db() as c:
                c.execute("UPDATE jobs SET status='waiting', detail=?, progress=0, updated=? "
                          "WHERE id=? AND status IN ('writing','waiting')",
                          (when, datetime.now(timezone.utc).isoformat(timespec="seconds"), jid))
            shown = when
        time.sleep(2)


def job_scope(job):
    try:
        return json.loads(job["scope"] or "{}") or {}
    except (ValueError, TypeError):
        return {}


def notes_cmd(job, model):
    """The notes.py run a job of each kind needs."""
    kind = job["kind"] or "lecture"
    base = [sys.executable, "notes.py"]
    tail = ["--out", str(LECTURES), "--model", model, "--write-in", write_lang()]
    if kind == "lecture":
        cmd = base + [job["run_dir"]] + tail
        if job["course_set"]:
            cmd += ["--course-key", job["course_key"] or ""]      # the course was chosen by hand for this lecture
        # The two calls after the page are optional. The fact-check reads the whole transcript again (about
        # a third of a lecture's tokens); the reading text can be written later from the course page.
        if setting("fact_check") == "0":
            cmd.append("--no-verify")
        if setting("reading_text") != "1":
            cmd.append("--no-paper")
    elif kind == "exam":
        scope = job_scope(job)
        cmd = base + ["--exam", scope.get("course") or job["course_key"]] + tail
        if scope.get("practice"):
            cmd += ["--practice", scope["practice"]]                # a practice exam, with its own settings
        elif scope.get("assessment"):
            cmd += ["--assessment", scope["assessment"]]            # one midterm (välitentti) of the course
        elif scope.get("depth"):
            cmd += ["--depth", scope["depth"]]                      # the whole course, as deep as asked
    elif kind == "papers":
        page = job_scope(job).get("page")
        cmd = base + ["--paper"] + (["--only", page] if page else []) + tail
    elif kind == "translate":
        cmd = base + ["--translate-all", "--only", job_scope(job).get("page") or ""] + tail
    elif kind == "doc":
        scope = job_scope(job)
        cmd = [sys.executable, "documents.py", scope.get("action") or "build", "--course", job["course_key"] or "",
               "--doc", scope.get("doc") or "", "--out", str(LECTURES), "--model", model]
        if scope.get("request"):
            cmd += ["--request", scope["request"]]
    elif kind == "rebuild":
        cmd = base + ["--rebuild-course", job_scope(job).get("course") or job["course_key"]] + tail
    else:
        raise RuntimeError(f"unknown job kind {kind}")
    if job["max_tokens"] and kind in ("lecture", "exam"):
        cmd += ["--max-tokens", str(job["max_tokens"])]
    if setting("offpeak_only") == "1" and not job["write_now"] and provider_of(model) == "deepseek":
        cmd.append("--offpeak-only")         # this waits before starting; every later call in notes.py waits on its own
    return cmd


# What notes.py prints when it moves on to the next step, and the line the page shows for it.
STEP_LINES = (("building", "page", "kirjoitetaan sivua (pisin vaihe)…"),
              ("checking, filing", "check", "tarkistetaan, kootaan kurssitietoa ja lukutekstiä…"),
              ("translating", "translate", "käännetään suomeksi…"),
              ("writing revision", "exam", "kirjoitetaan kertaussivua…"),
              ("writing practice exam", "exam", "kirjoitetaan harjoituskoetta…"),
              ("writing the summary", "sheet", "kirjoitetaan tulostettavaa tiivistelmää…"),
              ("rebuilding", "rebuild", "rakennetaan kurssitietoa uudelleen luento kerrallaan…"),
              ("publishing", "publish", "julkaistaan sivustolle…"),
              ("making the", "file", "tehdään tiedostoa ladattavaksi…"),
              ("waiting for the cheap hours", "offpeak", "odottaa halpaa aikaa, jatkuu sen alkaessa…"),
              ("cheap hours: carrying on", "offpeak-done", "halpa aika alkoi, jatketaan…"))
USAGE_LABELED = re.compile(r"^(\d+) in / (\d+) out(?:.*\[([\w-]+)\])?")


def write_job(job):
    """API lane: every job that asks a model for something (no GPU involved) — a lecture's page,
    a course's revision, reading texts for older lectures, a course's knowledge rebuilt."""
    jid, kind = job["id"], job["kind"] or "lecture"
    if kind == "lecture" and not has_transcript(job["run_dir"]):
        raise RuntimeError("transcript is missing — transcribe this one again")

    if not off_peak_wait(jid):
        return

    model = job["model_pin"] or setting("model")
    provider = provider_of(model)
    if (held := hold_until(provider)) is not None:
        # The provider's usage limit is used up. Wait for it to reset instead of trying and failing again.
        # write_now goes off too: "Kirjoita nyt" can't beat a spent limit, and if it stayed on, the lanes
        # would take the job straight back (claim ignores retry_at for it) and spin.
        update(jid, status="transcribed", retry_at=held.isoformat(timespec="seconds"), progress=0, write_now=0,
               detail=f"odottaa käyttörajan nollautumista, jatkuu klo {held.astimezone().strftime('%H:%M')}")
        return
    need = PROVIDER_KEY[provider]
    if need and not os.environ.get(need):
        setting("paused", 1)
        setting("pause_reason", f"key:{provider}")
        raise KeyRejected(provider, f"{model} tarvitsee avaimen {need} — lisää se asetuksista. "
                                    "Jono pysäytettiin ja jatkuu, kun avain on tallennettu.")
    update(jid, detail=model, progress=0, model=model)
    usage = []
    expected = {"lecture": 5, "exam": 2}.get(kind, 0)      # roughly how many model calls a job makes

    def on_notes(line):
        if m := USAGE_LABELED.match(line):
            tin1, tout1 = int(m[1]), int(m[2])
            usage.append((tin1, tout1))
            # Priced at the time of each call, so a job that runs into the peak hours pays peak prices.
            offpeak = is_offpeak() or provider != "deepseek"
            spend(jid, kind, model, tin1, tout1, cost_of(model, tin1, tout1, offpeak),
                  stage=m[3] or "page", course_key=job["course_key"])
            with db() as c:
                total = c.execute("SELECT COALESCE(SUM(tokens_in),0), COALESCE(SUM(tokens_out),0), "
                                  "COALESCE(SUM(cost),0) FROM ledger WHERE job_id=? AND ts >= ?",
                                  (jid, started)).fetchone()
            update(jid, tokens_in=total[0], tokens_out=total[1], cost=round(total[2], 4),
                   progress=min(0.95, len(usage) / expected) if expected else 0.5)
            return
        if m := re.match(r"progress: (\d+) characters", line):
            update(jid, detail=f"kirjoitetaan… {int(m[1]):,} merkkiä tähän mennessä".replace(",", " "))
            return
        for prefix, step, text in STEP_LINES:
            if line.startswith(prefix):
                update(jid, detail=text)
                event(jid, "writing", step)
                return
        if kind in ("papers", "translate") and line.endswith(":") and " " not in line:
            update(jid, detail=f"kirjoitetaan: {line[:-1]}")        # the page it's working on

    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    code, tail = stream(jid, notes_cmd(job, model), on_notes, lane=getattr(_current, "lane", "api"), expect="writing")
    row = job_row(jid)
    if code is None or not row or row["status"] != "writing":
        return                           # deleted or cancelled while it ran: no page, nothing to publish
    if code != 0:
        joined = failure_text(tail, code)
        if requeue_after_limit(row, joined, model):
            return
        if KEY_ERR.search(joined):
            setting("paused", 1)
            setting("pause_reason", f"key:{provider}")
            if provider == "claude-code":
                raise KeyRejected(provider, "Claude Code ei ole kirjautunut. Jono pysäytettiin — "
                                            "aja  claude  ja kirjaudu, paina sitten ↻.")
            raise KeyRejected(provider, f"{PROVIDER_NAME[provider]} hylkäsi API-avaimen. Jono pysäytettiin — "
                                        "tallenna uusi avain, niin jono jatkuu.")
        raise RuntimeError(joined)

    page = next((l[len("page:"):].strip() for l in reversed(tail) if l.startswith("page:")), "")
    if page and not page.endswith(".html"):
        page = ""
    if kind == "lecture":
        summary = next((l for l in reversed(tail) if "steps," in l), tail[-1] if tail else "")
        if setting("keep_video") != "1" and page:
            freed = sweep(Path(row["run_dir"]).parent)
            if freed:
                summary += f" · vapautui {freed // 2**20} MB"
    else:
        summary = next((l for l in reversed(tail) if not USAGE_LINE.match(l) and not l.startswith("page:")), "valmis")

    if setting("autopublish") == "1" and site_ready() and (page or kind in ("papers", "translate", "doc", "rebuild")) \
            and job_row(jid):
        update(jid, detail="julkaistaan sivustolle…")
        event(jid, "writing", "publish")
        ok, message = do_publish()
        # A failed upload mustn't lose the page. It's on disk, and the next publish tries again.
        summary += " · julkaistu" if ok else f" · julkaisu epäonnistui: {message[:60]}"

    # Only if nobody cancelled or deleted it meanwhile (Peru has already put the old page back).
    if update_if(jid, "writing", status="done", page=page or row["page"], detail=summary[-160:], progress=1,
                 write_now=0, retries=0, retry_at=None, regen_from=None, model_pin=None, limit_waits=0):
        if row["regen_from"]:
            discard_backup(page)


# What a failed run printed, minus the "12345 in / 678 out" usage lines, so their numbers are never
# mistaken for a status code ("8401 out" is not a 401, "30429 in" is not a 429).
USAGE_LINE = re.compile(r"^\s*\d+ in / \d+ out\b")
# the provider (or Claude Code) rejected the key or the login
KEY_ERR = re.compile(r"(error code|api error|status(?: code)?|http)\W{0,3}401\b|AuthenticationError|"
                     r"authentication_error|invalid[ _-]?(?:x-)?api[ _-]?key|incorrect api key|"
                     r"API_KEY_INVALID|API key not valid|pass a valid API key|"
                     r"rejected the key|please run /login|is it signed in|not (?:signed|logged) in", re.I)


def failure_text(tail, code):
    lines = [l for l in tail if not USAGE_LINE.match(l)]
    return "\n".join(lines[-6:]) or f"notes.py exited {code}"


# A reply that ran out of room gets a bigger limit; a usage, rate or credit limit is waited out and
# tried again. Neither is the lecture's fault, so neither should need a click.
CUT_OFF = ("ran out of room", "cut off at max_tokens", "output token maximum", "max_output_tokens",
           "exceeded the", "no complete json object")
LIMITED = ("usage limit", "rate limit", "rate_limit", "ratelimit", "overloaded", "quota",
           "limit reached", "insufficient balance", "insufficient_quota", "credit balance",
           "too many requests", "try again later", "resets")
# only status codes as an error states them, so "30429 in / 5000 out" never counts as a 429
LIMIT_CODE = re.compile(r"(error code|api error|status(?: code)?|http)\W{0,3}(429|402|529)\b", re.I)
MAX_AUTO_RETRIES = 6
REPLY_CAP = 384000


def requeue_after_limit(row, said, model):
    """Put a job that hit a limit back in the queue with a later start. True if it did."""
    low = said.lower()
    tries = (row["retries"] or 0) + 1
    now = datetime.now(timezone.utc)
    if any(w in low for w in CUT_OFF):
        if tries > MAX_AUTO_RETRIES:
            return False
        if provider_of(model) == "claude-code":
            # A cut-off Claude reply has already used a big part of the subscription's daily limit, and running
            # the whole lecture again with more room would spend that again, maybe for nothing.
            return False
        room = min(max(int(row["max_tokens"] or 300000) * 2, 128000), REPLY_CAP)
        if row["max_tokens"] and room <= row["max_tokens"]:
            return False                   # already at the maximum: a person has to look at it
        update(row["id"], status="transcribed", retries=tries, max_tokens=room, retry_at=None, write_now=0,
               error=None, progress=0,
               detail=f"vastaus katkesi — yritetään uudelleen isommalla rajalla ({room // 1000}k)")
        return True
    if any(w in low for w in LIMITED) or LIMIT_CODE.search(said):
        # A limit is nobody's fault and passes by itself. The job waits for it as often as it takes, and so
        # does everything else for the same provider, so nothing behind it hits the same wall.
        waits = (row["limit_waits"] or 0) + 1 if "limit_waits" in row.keys() else 1
        known = limit_reset(said, now)
        wait = known or now + timedelta(minutes=min(20 * 2 ** min(waits - 1, 3), 180))
        credit = any(w in low for w in ("insufficient balance", "insufficient_quota", "credit balance")) or \
            bool((m := LIMIT_CODE.search(said)) and m[2] == "402")
        why = "saldo loppui — lisää saldoa" if credit else "käyttöraja täynnä"
        update(row["id"], status="transcribed", write_now=0, error=None, progress=0, limit_waits=waits,
               retry_at=wait.isoformat(timespec="seconds"),
               detail=f"{why}, jatkuu itsestään klo {wait.astimezone().strftime('%H:%M')}")
        setting("hold:" + provider_of(model), wait.isoformat(timespec="seconds"))
        return True
    return False


def hold_until(provider):
    """When a provider's spent limit resets, while that is still ahead; None when it is free to use."""
    v = setting("hold:" + provider)
    if not v:
        return None
    try:
        t = datetime.fromisoformat(v)
    except ValueError:
        return None
    return t if t > datetime.now(timezone.utc) else None


WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def limit_reset(said, now):
    """When a limit message says its limit resets, as a UTC time a couple of minutes after it:
    'limit reached|1737158400', '5-hour limit reached · resets 3pm', 'resets at 15:30', 'resets Mon 9am',
    'resets in 2 hours', 'try again in 45 seconds'. None when it does not say."""
    if m := re.search(r"\|(\d{10})\b", said):
        t = datetime.fromtimestamp(int(m[1]), tz=timezone.utc) + timedelta(minutes=2)
        if now < t < now + timedelta(days=8):
            return t
    low = said.lower()
    if m := re.search(r"(?:resets?|try again|retry)\s+in\s+(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)\b", low):
        n, u = float(m[1]), m[2][0]
        delta = timedelta(seconds=n) if u == "s" else timedelta(minutes=n) if u == "m" else timedelta(hours=n)
        return now + delta + timedelta(minutes=1)
    m = re.search(r"resets?\s+(?:at\s+)?(?:(mon|tue|wed|thu|fri|sat|sun)\w*\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\b", low)
    if m:
        hour, minute = int(m[2]), int(m[3] or 0)
        if m[4] == "pm" and hour < 12:
            hour += 12
        if m[4] == "am" and hour == 12:
            hour = 0
        if hour < 24 and minute < 60:
            local = now.astimezone()                     # the message is in the user's local time
            t = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if m[1]:
                t += timedelta(days=(WEEKDAYS[m[1]] - t.weekday()) % 7)
            while t <= local:
                t += timedelta(days=7 if m[1] else 1)
            return t.astimezone(timezone.utc) + timedelta(minutes=2)
    return None


QUEUE_ORDER = "write_now DESC, COALESCE(priority, 0) DESC, id"   # the order jobs are taken in, and listed in
QUEUE_LAST = "write_now, COALESCE(priority, 0), id DESC"          # the same order, reversed


# A transcribed lecture is ready to write when someone asked for it (write_ok), when it's a rewrite of
# a page that already exists, or when writing straight away is switched on in the settings.
READY_TO_WRITE = ("(COALESCE(kind, 'lecture') != 'lecture' OR write_ok = 1 OR regen_from IS NOT NULL "
                  "OR COALESCE(page, '') != '' OR ? = '1')")


def claim(wanted_status, claimed_status, kinds=None):
    """Take the next job atomically: two lanes or a double click can never both get it."""
    with db() as c:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        only = f" AND COALESCE(kind, 'lecture') IN ({','.join('?' * len(kinds))})" if kinds else ""
        ready, args = "", ()
        if wanted_status == "transcribed":
            ready, args = f" AND {READY_TO_WRITE}", (setting("auto_write") or "0",)
        rows = c.execute("SELECT id FROM jobs WHERE status=? AND (retry_at IS NULL OR retry_at <= ? OR write_now=1)"
                         f"{only}{ready} ORDER BY {QUEUE_ORDER} LIMIT 5",
                         (wanted_status, now, *(kinds or ()), *args)).fetchall()
        for r in rows:
            got = c.execute("UPDATE jobs SET status=?, detail='', progress=0, error=NULL, failed_on=NULL, "
                            "retry_at=NULL, updated=? WHERE id=? AND status=?",
                            (claimed_status, now, r["id"], wanted_status)).rowcount
            if got:
                bump()
                return c.execute("SELECT * FROM jobs WHERE id=?", (r["id"],)).fetchone()
    return None


def lane_worker(name, wanted_status, run):
    lane = lanes[name]
    _current.lane = name
    claimed_status = IN_FLIGHT[name][0][0]
    while True:
        lane["tick"] = time.time()
        row = None
        if name.startswith("api") and name not in api_lane_names():
            return                               # the number of writing lanes was lowered: this one stops while idle
        try:
            if setting("paused") == "1":
                time.sleep(3)
                continue
            if name == "dl" and login_blocked():
                time.sleep(3)                    # every download would fail the same way until there's a new login
                continue
            row = claim(wanted_status, claimed_status, ("lecture",) if name in ("dl", "gpu") else None)
            if not row:
                time.sleep(2)
                continue
            lane["job"] = row["id"]
            bump()
            run(row)
        except Exception as e:
            # Record the error first. Printing can fail on a Windows console, and the job mustn't be left
            # stuck in 'downloading' because of that.
            if row is not None:
                try:
                    update(row["id"], status="error", error=str(e)[:800], detail="",
                           failed_on=f"key:{e.provider}" if isinstance(e, KeyRejected)
                           else "login" if isinstance(e, LoginExpired) else None)
                    if isinstance(e, LoginExpired):
                        setting("login_bad", cookies_stamp() or "missing")
                except Exception:
                    pass
            lane["job"] = None
            safe_print(f"{name}: {e}")
            time.sleep(2)
        finally:
            if lane["job"] is not None:
                lane["job"] = None
                bump()


def ensure_worker():
    """Start both lanes, and restart either one if it ever died."""
    wanted_lanes = [("dl", "queued", download_job), ("gpu", "downloaded", transcribe_job)] + \
                   [(n, "transcribed", write_job) for n in api_lane_names()]
    for name, wanted, fn in wanted_lanes:
        t = lanes[name]["thread"]
        if t is None or not t.is_alive():
            if t is not None and lanes[name]["job"]:
                # It died holding a job. Nothing is working on that job any more, so send it back.
                busy, back = IN_FLIGHT[name]
                with db() as c:
                    c.execute(f"UPDATE jobs SET status=?, detail='' WHERE id=? AND status IN ({','.join('?' * len(busy))})",
                              (back, lanes[name]["job"], *busy))
                lanes[name]["crashed"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                lanes[name]["job"] = None
            t = threading.Thread(target=lane_worker, args=(name, wanted, fn), daemon=True)
            lanes[name]["thread"] = t
            t.start()


def write_lang():
    """What the pages are written in: always each lecture's own language. Nothing is translated."""
    return "auto"


class NewJobs(BaseModel):
    urls: str
    language: str | None = None
    course: str | None = None        # file them under this course; empty means work it out from Panopto


class Settings(BaseModel):
    anthropic_key: str | None = None
    offpeak_only: bool | None = None
    keep_video: bool | None = None
    autopublish: bool | None = None
    model: str | None = None
    language: str | None = None
    write_lang: str | None = None
    translate: bool | None = None
    api_lanes: int | None = None
    paused: bool | None = None
    fact_check: bool | None = None       # the extra call that checks a page against its transcript
    reading_text: bool | None = None     # the condensed Teksti view, a call of its own
    auto_write: bool | None = None       # write a new lecture as soon as it's transcribed, without waiting for Kirjoita
    api_key: str | None = None


def _notes_names():
    """notes.py decides the file names; a local copy keeps the app up if notes.py is broken."""
    try:
        from notes import course_key, slug
        return course_key, slug
    except Exception:
        def slug(text):
            s = re.sub(r"[^\w\s-]", "", text.lower(), flags=re.UNICODE)
            return re.sub(r"[\s_]+", "-", s).strip("-")[:60] or "lecture"
        return (lambda course: ""), slug


def exam_page(key):
    """The revision page notes.py writes for a course, if it is on disk."""
    course_key, slug = _notes_names()
    name = f"exam-{slug(course_key(key) or key)}.html"
    return name if (LECTURES / name).is_file() else ""


def lane_view(jobs):
    """What each lane is busy with, for the header above the queue."""
    by_id = {j["id"]: j for j in jobs}
    out = {}
    for name in ["dl", "gpu"] + api_lane_names():
        jid = lanes[name]["job"]
        j = by_id.get(jid) if jid else None
        if j is None or j["status"] not in IN_FLIGHT[name][0]:
            jid, j = None, None           # finished or failed a moment ago, so the lane is free
        out[name] = {"job": jid, "status": j["status"] if j else "", "title": (j["title"] or "") if j else "",
                     "progress": (j["progress"] or 0) if j else 0, "detail": (j["detail"] or "") if j else ""}
    return out


@app.get("/")
def index():
    """The dashboard, with every script and the stylesheet asked for as ?v=<when it last changed>. An import
    map does it for the modules app.js imports, so after an update the browser can't keep running an old
    file it saved earlier: the new one has an address it has never seen."""
    html = (UI / "index.html").read_text(encoding="utf-8")
    stamp = lambda f: str(int(f.stat().st_mtime))
    imports = {f"/ui/{f.name}": f"/ui/{f.name}?v={stamp(f)}" for f in sorted(UI.glob("*.js"))}
    html = html.replace('href="/ui/app.css"', f'href="/ui/app.css?v={stamp(UI / "app.css")}"')
    html = html.replace('<script type="module" src="/ui/app.js">',
                        '<script type="importmap">' + json.dumps({"imports": imports}) + '</script>\n'
                        f'<script type="module" src="{imports["/ui/app.js"]}">')
    return HTMLResponse(html)


_seen = {"at": 0.0, "hour": ""}
_media = {}      # run folder -> (mtimes of it and of full/, MB of media in it)


def media_mb(run_dir):
    """How much video and wav a lecture still holds on disk, remembered until its folders change."""
    root = Path(run_dir).parent if run_dir else None
    try:
        key = (root.stat().st_mtime_ns, (root / "full").stat().st_mtime_ns if (root / "full").exists() else 0)
    except (OSError, AttributeError):
        return 0
    hit = _media.get(str(root))
    if not hit or hit[0] != key:
        hit = _media[str(root)] = (key, sum(f.stat().st_size for f in media_files(root)) // 2**20)
    return hit[1]


def writing_times(c):
    """{kind: seconds} how long writing has usually taken lately (the median of the last six finished), from
    the move into 'writing' to 'done'. A document's change ("doc:edit") is its own kind: it's quicker than
    writing one. The page turns it into an estimate while a job of that kind is writing."""
    rows = c.execute("SELECT id, COALESCE(kind, 'lecture'), scope FROM jobs WHERE status='done' "
                     "ORDER BY id DESC LIMIT 80").fetchall()
    if not rows:
        return {}
    seen = {}
    for job_id, ts, status in c.execute(f"SELECT job_id, ts, status FROM events WHERE job_id IN "
                                        f"({','.join('?' * len(rows))}) ORDER BY id", [r[0] for r in rows]):
        seen.setdefault(job_id, []).append((ts, status))
    times = {}
    for job_id, kind, scope in rows:
        if kind == "doc":
            try:
                kind += ":edit" if (json.loads(scope or "{}") or {}).get("action") == "edit" else ""
            except ValueError:
                pass
        events = seen.get(job_id) or []
        done = max((i for i, (_, s) in enumerate(events) if s == "done"), default=None)
        if done is None:
            continue
        start = done
        while start > 0 and events[start - 1][1] == "writing":
            start -= 1
        if start == done:
            continue
        try:
            took = (datetime.fromisoformat(events[done][0]) - datetime.fromisoformat(events[start][0])).total_seconds()
        except ValueError:
            continue
        if 5 <= took <= 4 * 3600 and len(times.setdefault(kind, [])) < 6:
            times[kind].append(took)
    return {k: sorted(v)[len(v) // 2] for k, v in times.items() if v}


@app.get("/api/state")
def state(v: int = -1):
    """Everything the queue page shows. With ?v= the version the page already has, the answer is
    {"unchanged": true} unless something changed (or 30 s passed, or the hour turned, which is when
    the cheap window opens and closes)."""
    if refresh_env():
        bump()                      # a key or the site settings were added to .env by hand
    if key_pause_moot():
        bump()                      # paused over a key the chosen model doesn't use (the model was changed earlier)
    # Measured before the restart check, or the crash banner could never show.
    alive = all(lanes[n]["thread"] and lanes[n]["thread"].is_alive() for n in ["gpu"] + api_lane_names())
    ensure_worker()
    now, hour = time.time(), datetime.now(timezone.utc).strftime("%Y%m%d%H")
    if v == VERSION["n"] and alive and now - _seen["at"] < 30 and hour == _seen["hour"]:
        return {"v": v, "unchanged": True}
    version = VERSION["n"]
    with db() as c:
        jobs = [dict(r) for r in c.execute("SELECT * FROM jobs ORDER BY id DESC").fetchall()]
        spent = c.execute("SELECT COALESCE(SUM(cost), 0) FROM ledger").fetchone()[0]
        month = c.execute("SELECT COALESCE(SUM(cost), 0) FROM ledger WHERE ts >= ?",
                          (datetime.now(timezone.utc).strftime("%Y-%m-01"),)).fetchone()[0]
        # What a finished lecture has cost with each model, to help choose one.
        per_lecture = {r["model"]: {"avg": round(r["a"], 4), "n": r["n"]} for r in c.execute(
            "SELECT model, AVG(cost) a, COUNT(*) n FROM jobs WHERE COALESCE(kind, 'lecture')='lecture' "
            "AND status='done' AND cost > 0 AND model IS NOT NULL GROUP BY model")}
        # When each writing job began this run of writing (its last move into 'writing'), for the elapsed time
        started = {r[0]: r[1] for r in c.execute(
            "SELECT e.job_id, MIN(e.ts) FROM events e JOIN jobs j ON j.id = e.job_id WHERE j.status='writing' "
            "AND e.status='writing' AND e.ts >= COALESCE((SELECT MAX(x.ts) FROM events x WHERE x.job_id = e.job_id "
            "AND x.status != 'writing'), '') GROUP BY e.job_id")}
        typical = writing_times(c)
    for j in jobs:
        j["kind"] = j.get("kind") or "lecture"
        j["media_mb"] = media_mb(j["run_dir"]) if j["kind"] == "lecture" else 0
        # Anything with a transcript on disk can be written again without downloading it again.
        j["can_regen"] = j["kind"] == "lecture" and bool(j["run_dir"] and Path(j["run_dir"]).exists())
        j["can_cancel"] = bool(j.get("regen_from")) and j["status"] != "done"
        j.pop("regen_from", None)
        if j.get("course_key") is None and j["run_dir"]:
            # Jobs from before this column existed: work it out once and keep it.
            meta = read_info(j["run_dir"])
            j["course_key"] = course_of(meta, j["title"])
            update(j["id"], course_key=j["course_key"])
        j["course"] = course_label(j.get("course_key") or "")
        j["price_exact"] = not j.get("model") or price_known(j["model"])   # "≈" in front of the cost when it's an estimate
        if j["status"] == "writing":
            j["started"] = started.get(j["id"])
        if j["status"] == "needs_course":
            j["folder"] = read_info(j["run_dir"]).get("channel") or ""
    crashed = max((l["crashed"] for l in lanes.values()), default="")
    conf = settings_all()
    model = conf.get("model") or "deepseek-v4-pro"
    provider = provider_of(model)
    _seen.update(at=now, hour=hour)
    return {
        "v": version,
        "jobs": jobs,
        "settings": {k: conf.get(k) for k in ("offpeak_only", "model", "language", "write_lang", "translate",
                                              "api_lanes", "paused", "pause_reason", "keep_video", "autopublish",
                                              "prune_next", "fact_check", "reading_text", "auto_write")},
        "offpeak": is_offpeak(),
        "next_offpeak": next_offpeak().isoformat(),
        "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "spent": round(spent, 3),
        "spent_month": round(month, 3),
        "has_key": not PROVIDER_KEY[provider] or bool(os.environ.get(PROVIDER_KEY[provider])),
        "key_tail": (os.environ.get(PROVIDER_KEY[provider] or "") or "")[-4:],
        "cli": bool(shutil.which("claude") or (Path.home() / ".local/bin/claude.exe").exists()),
        # Providers whose usage limit is used up, and when it resets; their jobs carry on by themselves then.
        "holds": {p: t.isoformat(timespec="seconds") for p in PROVIDER_NAME if (t := hold_until(p))},
        "provider": provider,
        "price_known": price_known(model),
        "keys": {p: bool(os.environ.get(env)) for p, env in PROVIDER_KEY.items() if env},
        "key_tails": {p: (os.environ.get(env) or "")[-4:] for p, env in PROVIDER_KEY.items() if env},
        "rates": {m: {"peak": rate(m, False), "offpeak": rate(m, True)} for m in RATES},
        "rate_changes": {m: {"from": day.isoformat(), "rate": r} for m, (day, r) in LATER.items()
                         if day > datetime.now(timezone.utc).date()},
        "peak_windows": PEAK_WINDOWS,
        "per_lecture": per_lecture,
        "typical": typical,
        "can_publish": site_ready(),
        "site_url": (f"https://{os.environ.get('SITE_URL_HOST') or os.environ.get('SITE_HOST', '')}"
                     f"{os.environ.get('SITE_URL_PATH', '')}/index.html") if site_ready() else "",
        "pages": len([f for f in LECTURES.glob("*.html") if not f.name.startswith(".")]),
        "worker_alive": alive,
        "lane_crashed": crashed,          # when a lane last crashed and was restarted ('' = never)
        "lanes": {k: l["job"] for k, l in lanes.items()},
        "lane_view": lane_view(jobs),
        "publish": dict(publishing),
        "login_bad": bool(conf.get("login_bad")),
        "login": dict(login_run),
    }


_cache = {}      # (what, path) -> (mtime, value): big files are only read again when they change


def cached_json(what, path, build):
    try:
        mtime = Path(path).stat().st_mtime_ns
    except (OSError, TypeError):
        return None
    hit = _cache.get((what, str(path)))
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        value = build(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, AttributeError):
        value = None
    _cache[(what, str(path))] = (mtime, value)
    return value


def transcript_facts(data):
    segs = data.get("segments") or []
    return {"language": data.get("language"), "language_prob": data.get("language_prob"),
            "heard": data.get("heard") if isinstance(data.get("heard"), dict) else None,
            "realtime_x": data.get("realtime_x"), "transcribe_s": data.get("transcribe_s"),
            "minutes": round((segs[-1].get("end") or 0) / 60, 1) if segs else 0, "segments": len(segs),
            "low_conf_pct": data.get("low_conf_pct"), "suspicious": data.get("suspicious_segments")}


def page_facts(d):
    steps = [s for s in d.get("steps") or [] if isinstance(s, dict)]
    return {"title": d.get("title"), "language": d.get("language"), "steps": len(steps),
            "questions": sum(s.get("kind") == "check" for s in steps),
            "recalls": sum(s.get("kind") == "recall" for s in steps),
            "problems": sum(s.get("kind") == "problem" for s in steps),
            "flagged": [{"i": i, "title": s.get("title") or s.get("map") or "", "flags": s.get("flags")}
                        for i, s in enumerate(steps) if s.get("flags")],
            "paper": bool(d.get("paper")), "translated": bool((d.get("i18n") or {}).get("fi")),
            "course_key": d.get("courseKey") or ""}


@app.get("/api/jobs/{jid}")
def job_detail(jid: int):
    """Everything about one job: its timeline, what each call cost, its transcript and its page."""
    row = job_row(jid)
    if not row:
        raise HTTPException(status_code=404, detail="ei löydy")
    j = dict(row)
    j["kind"] = j.get("kind") or "lecture"
    j["can_cancel"] = bool(j.get("regen_from")) and j["status"] != "done"
    j["can_regen"] = j["kind"] == "lecture" and bool(j["run_dir"] and Path(j["run_dir"]).exists())
    j.pop("regen_from", None)
    j["course"] = course_label(j.get("course_key") or "")
    j["media_mb"] = media_mb(j["run_dir"]) if j["kind"] == "lecture" else 0
    j["price_exact"] = not j.get("model") or price_known(j["model"])
    with db() as c:
        events = [dict(r) for r in c.execute("SELECT ts, status, detail FROM events WHERE job_id=? ORDER BY id", (jid,))]
        costs = [dict(r) for r in c.execute("SELECT ts, stage, kind, model, tokens_in, tokens_out, cost FROM ledger "
                                            "WHERE job_id=? ORDER BY id", (jid,))]
    info = read_info(j["run_dir"]) if j["run_dir"] else {}
    if j["status"] == "needs_course" or info:
        j["folder"] = info.get("channel") or ""
    stem = _stem(j.get("page"))
    return {"job": j, "events": events, "costs": costs,
            "info": {k: info.get(k) for k in ("title", "channel", "duration", "upload_date", "id") if info.get(k)},
            "transcript": cached_json("transcript", Path(j["run_dir"]) / "batched.json", transcript_facts)
                          if j["run_dir"] else None,
            "page": cached_json("page", LECTURES / f"{stem}.json", page_facts) if stem else None,
            "has_log": log_file(jid).exists()}


@app.get("/api/jobs/{jid}/log")
def job_log(jid: int, tail: int = 400):
    f = log_file(jid)
    if not f.exists():
        return PlainTextResponse("")
    lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    return PlainTextResponse("\n".join(lines[-max(1, min(tail, 5000)):]))


@app.get("/api/jobs/{jid}/transcript")
def job_transcript(jid: int, srt: bool = False):
    """The transcript with timestamps (or the .srt), to check what the page says against it."""
    row = job_row(jid)
    run = Path(row["run_dir"]) if row and row["run_dir"] else None
    if not run or not (run / "batched.json").exists():
        raise HTTPException(status_code=404, detail="litterointia ei ole")
    if srt and (run / "batched.srt").exists():
        return FileResponse(run / "batched.srt", media_type="application/x-subrip",
                            filename=f"{_stem(row['page']) or run.parent.name}.srt")
    from notes import transcript_lines
    data = json.loads((run / "batched.json").read_text(encoding="utf-8"))
    return PlainTextResponse(transcript_lines(data.get("segments") or []))


class JobIds(BaseModel):
    ids: list[int] = []


@app.post("/api/jobs/retry-errors")
def retry_errors():
    with db() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM jobs WHERE status='error'")]
    n = sum(bool(retry(i).get("ok")) for i in ids)
    return {"ok": True, "n": n, "message": f"{n} yritetään uudelleen"}


class Move(BaseModel):
    to: str = "top"


@app.post("/api/jobs/{jid}/move")
def move_job(jid: int, body: Move):
    """First (or last) among the waiting jobs."""
    with db() as c:
        top, bottom = c.execute("SELECT COALESCE(MAX(priority), 0), COALESCE(MIN(priority), 0) FROM jobs").fetchone()
        n = c.execute("UPDATE jobs SET priority=? WHERE id=?", (top + 1 if body.to == "top" else bottom - 1, jid)).rowcount
    bump()
    return {"ok": bool(n)}


@app.post("/api/sweep-all")
def sweep_all():
    """Delete the video and wav of every finished lecture (the transcripts and pages stay)."""
    with db() as c:
        rows = c.execute("SELECT run_dir FROM jobs WHERE status='done' AND run_dir IS NOT NULL").fetchall()
    freed = sum(sweep(Path(r["run_dir"]).parent) for r in rows if Path(r["run_dir"]).parent.exists())
    _media.clear()
    bump()
    return {"ok": True, "message": f"vapautui {freed // 2**20} MB"}


def notes_module():
    import notes
    return notes


@app.get("/api/courses/{key}")
def course_detail(key: str):
    """One course: its lectures in library order, how far each has got, its folders and pages."""
    key = course_param(key)
    notes = notes_module()
    want = "" if key.lower() == "muut" else key
    pages = notes.read_pages(LECTURES)
    by_stem = {f.stem: d for f, d in pages}
    chapters = notes.course_chapters(LECTURES, want, pages)
    with db() as c:
        jobs = {r["page"]: dict(r) for r in c.execute(
            "SELECT id, page, status, detail, archived FROM jobs WHERE COALESCE(kind, 'lecture')='lecture' "
            "AND page IS NOT NULL ORDER BY id")}
    heard_langs = []
    for ch in chapters:
        facts = page_facts(by_stem.get(ch["stem"]) or {})
        ch.update({k: facts[k] for k in ("steps", "questions", "recalls", "paper", "translated", "language")})
        t = transcript_language(RUNS / str(ch.get("id") or "").lower() / "full") if ch.get("id") else None
        ch["spoken"] = (t or {}).get("language")             # the language the transcript is in
        ch["off"] = off_language(t, spoken_set(want))
        h = (t or {}).get("heard") or {}
        ch["heard"] = {k: h.get(k) for k in ("language", "share")} if h.get("language") else None
        if h.get("language") and (h.get("share") or 0) >= 0.6:
            heard_langs.append(h["language"])
        ch["flags"] = sum(len(x["flags"] or []) for x in facts["flagged"])
        job = jobs.get(ch["href"])
        ch["job"] = {"id": job["id"], "status": job["status"]} if job else None
    kb = notes.load_course(LECTURES, want) if want else {}
    fmap = notes.load_folder_map(LECTURES)
    exam_jobs, rebuild_jobs = latest_jobs("exam"), latest_jobs("rebuild")
    number = {ch["stem"]: ch for ch in chapters}
    items = materials.load_materials(LECTURES, want) if want else []
    linked = {}
    for m in items:
        for l in m.get("links") or []:
            linked.setdefault(l["lecture"], []).append({"id": m["id"], "label": m.get("label"), "pages": l["pages"],
                                                         "auto": bool(l.get("auto"))})
    for ch in chapters:
        ch["slides"] = linked.get(ch["stem"], [])
        ch["written_with"] = [x.get("id") for x in (by_stem.get(ch["stem"]) or {}).get("slides") or []
                              if isinstance(x, dict)]
    folder = f"/lectures/courses/{materials.safe_key(want)}/"
    mats = [{**{k: m.get(k) for k in ("id", "name", "kind", "label", "year", "midterm", "pages", "text_pages", "added")},
             "url": folder + m["file"],
             "links": [{**l, "n": (number.get(l["lecture"]) or {}).get("n"),
                        "title": (number.get(l["lecture"]) or {}).get("title") or l["lecture"]}
                       for l in m.get("links") or []]} for m in items]
    part_jobs = latest_jobs("exam", parts=True)
    by_id = {m["id"]: m for m in items}
    deck_version = lambda d: f"{d['pages'][0]}-{d['pages'][1]}" if d.get("pages") else "all"
    parts = []
    for a in materials.load_assessments(LECTURES, want) if want else []:
        stems = [st for st in a.get("lectures") or [] if st in number]
        decks = [d for d in a.get("slides") or [] if isinstance(d, dict) and d.get("id") in by_id]
        page = a.get("page") if a.get("page") and (LECTURES / a["page"]).is_file() else ""
        built = a.get("built_from") or {}
        stale = bool(page) and (set(built) != set(stems) | {f"m:{d['id']}" for d in decks} or any(
            notes.page_version(by_stem.get(st) or {}) != built.get(st) for st in stems) or any(
            built.get(f"m:{d['id']}") != deck_version(d) for d in decks))
        parts.append({"id": a["id"], "name": a.get("name") or a["id"], "date": a.get("date") or "",
                      "lectures": stems, "numbers": [number[st]["n"] for st in stems],
                      "label": materials.range_label([number[st]["n"] for st in stems]),
                      "missing": len(a.get("lectures") or []) - len(stems),
                      "slides": [{"id": d["id"], "pages": d.get("pages"), "label": by_id[d["id"]].get("label") or d["id"]}
                                 for d in decks],
                      "covers": a.get("covers") or "", "depth": a.get("depth") or "normal",
                      "instructions": a.get("instructions") or "",
                      "materials": a.get("materials"), "page": page, "built": a.get("built") or "",
                      "stale": stale, "build": build_state(part_jobs.get((want, a["id"])))})
    part_names = {x["id"]: x["name"] for x in parts}
    practice = []
    for pr in materials.load_practice(LECTURES, want) if want else []:
        page = pr.get("page") if pr.get("page") and (LECTURES / pr["page"]).is_file() else ""
        types = pr.get("types") or []
        practice.append({"id": pr["id"], "name": pr.get("name") or pr["id"], "scope": pr.get("scope") or "",
                         "scope_name": part_names.get(pr.get("scope")) or ("" if not pr.get("scope") else "poistettu"),
                         "types": types, "type_labels": [type_label(t) for t in types],
                         "length": pr.get("length") or "normal", "page": page, "built": pr.get("built") or "",
                         "instructions": pr.get("instructions") or "",
                         "build": build_state(part_jobs.get((want, f"p:{pr['id']}")))})
    slug = notes.slug(want) if want else ""
    exists = lambda name: (LECTURES / name).is_file()
    in_queue = {r["page"] for r in jobs.values() if r["page"]}
    return {
        "key": want or "Muut", "name": course_name(want, kb.get("name")) if want else "", "uses": str(kb.get("uses") or ""),
        "waiting": waiting_lectures(want),
        "profile": kb.get("profile") if isinstance(kb.get("profile"), dict) else {},
        "concepts": len(kb.get("concepts") or []), "threads": len(kb.get("threads") or []),
        "pitfalls": len(kb.get("pitfalls") or []), "updated": kb.get("updated", ""), "has_kb": bool(kb),
        "chapters": chapters,
        "without_job": sum(ch["href"] not in in_queue for ch in chapters),
        "folders": [{"key": k, "name": v.get("name") or k, "auto": bool(v.get("auto"))}
                    for k, v in fmap.items() if (v.get("course") or "") == want],
        "exam": exam_page(want) if want else "", "exam_build": build_state(exam_jobs.get(want)),
        "rebuild": build_state(rebuild_jobs.get(want)),
        "review": f"review-{slug}.html" if slug and exists(f"review-{slug}.html") else "",
        "glossary": f"glossary-{slug}.html" if slug and exists(f"glossary-{slug}.html") else "",
        "materials": mats, "assessments": parts, "practice": practice,
        "exam_depth": setting(f"examdepth:{want.upper()}") or "normal" if want else "normal",
        "exam_settings": materials.exam_settings(LECTURES, want) if want else {},
        # The language the lectures are spoken in: set by hand, or learned from how they sounded.
        "spoken": {"set": spoken_set(want), "learned": learned_language(heard_langs), "heard": len(heard_langs),
                   "wrong": [ch["href"] for ch in chapters if ch.get("off")]},
    }


class SpokenChoice(BaseModel):
    language: str = ""        # "fi", "en"..., or "" to detect it in each recording


@app.post("/api/courses/{key}/spoken")
def set_course_spoken(key: str, body: SpokenChoice):
    """The language a course's lectures are spoken in. Set by hand it always wins: a lecture of the
    course is transcribed in it whatever language was picked when the link was added, and one that
    came out in another language is transcribed again before a page is written from it."""
    key = course_param(key)
    lang = body.language.strip().lower()
    if lang and not LANG_CODE.fullmatch(lang):
        return {"ok": False, "message": "kieli on kaksikirjaiminen koodi, esim. fi tai en"}
    setting(f"spoken:{key.upper()}", lang)
    return {"ok": True, "message": f"{key}: luennot {LANG_NAME.get(lang, lang)}" if lang else f"{key}: kieli tunnistetaan"}


@app.get("/api/course-list")
def course_list():
    """Every course the library files lectures under, with or without a knowledge base yet."""
    notes = notes_module()
    counts = {}
    for f, d in notes.read_pages(LECTURES):
        if not d.get("exam"):
            k = notes.page_key(d) or "Muut"
            counts[k] = counts.get(k, 0) + 1
    names = {}
    root = LECTURES / "courses"
    folder_names = folder_course_names()
    for f in sorted(root.glob("*.json")) if root.exists() else []:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            k = str(d.get("course") or f.stem)
            names[k] = {"name": course_name(k, d.get("name"), folder_names), "updated": d.get("updated", ""),
                        "concepts": len(d.get("concepts") or [])}
        except (OSError, ValueError, AttributeError):
            continue
    keys = sorted(set(counts) | {k for k in names if not notes.is_room(k)}, key=lambda k: (k == "Muut", k))
    waiting, new = {}, {}
    with db() as c:
        for r in c.execute("SELECT course_key, COUNT(*) n FROM jobs WHERE status NOT IN ('done', 'error') "
                           "GROUP BY course_key"):
            waiting[r["course_key"] or ""] = r["n"]
        for r in c.execute("SELECT course_key, COUNT(*) n FROM jobs WHERE status='new_course' GROUP BY course_key"):
            new[r["course_key"] or ""] = r["n"]
    return {"courses": [{"key": k, "lectures": counts.get(k, 0), "busy": waiting.get(k, 0), "new": new.get(k, 0),
                         "materials": len(materials.load_materials(LECTURES, k)) if k != "Muut" else 0,
                         **names.get(k, {})} for k in keys]}


@app.get("/api/folders")
def folders():
    fmap = notes_module().load_folder_map(LECTURES)
    return {"folders": [{"key": k, "name": v.get("name") or k, "course": v.get("course") or "", "auto": bool(v.get("auto"))}
                        for k, v in sorted(fmap.items())]}


class FolderChoice(BaseModel):
    folder: str
    course: str = ""
    remove: bool = False


@app.post("/api/folders")
def set_folder(body: FolderChoice):
    """Which course a Panopto folder holds (or forget it). The library refiles its lectures at once."""
    course = body.course.strip()
    if course and not COURSE_KEY.fullmatch(course):
        return {"ok": False, "message": "kurssikoodissa voi olla vain kirjaimia, numeroita, pisteitä ja viivoja"}
    notes = notes_module()
    if body.remove:
        notes.unmap_folder(LECTURES, body.folder)
    else:
        notes.map_folder(LECTURES, body.folder, course)
    threading.Thread(target=lambda: subprocess.run(
        [sys.executable, "notes.py", "--reindex", "--out", str(LECTURES)], cwd=HERE, capture_output=True,
        env=child_env()), daemon=True).start()
    bump()
    return {"ok": True, "message": "tallennettu"}


_course_names = {"at": 0.0, "names": {}}


def folder_course_names():
    """{course code: its name} from the Panopto folders mapped to courses (notes.folder_course_names)."""
    return notes_module().folder_course_names(LECTURES)


def course_name(key, stored, folder_names=None):
    """The name to show for a course: its Panopto folder's when one is mapped to it, else the stored one."""
    names = folder_course_names() if folder_names is None else folder_names
    return names.get(str(key or "").upper()) or str(stored or "")


def course_label(key):
    """'LS104 · Johdatus signaalinkäsittelyyn' from the course knowledge base, re-read every 30 s."""
    if not key:
        return ""
    if time.time() - _course_names["at"] > 30:
        names = {}
        for f in (LECTURES / "courses").glob("*.json") if (LECTURES / "courses").exists() else []:
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                names[str(d.get("course") or f.stem).upper()] = str(d.get("name") or "")
            except (OSError, ValueError, AttributeError):
                pass
        try:
            names.update(folder_course_names())
        except Exception:
            pass
        _course_names.update(at=time.time(), names=names)
    name = _course_names["names"].get(key.upper(), "")
    if name.upper().startswith(key.upper()):
        name = name[len(key):].strip(" ·—-:")
    return f"{key} · {name}" if name else key


PANOPTO_ID = re.compile(r"[?&#]id=([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")


def written_recordings():
    """Recordings that already have a page in lectures/, even if their job was deleted: {id: title}."""
    found = {}
    for f in LECTURES.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and re.fullmatch(r"[0-9a-fA-F-]{36}", str(d.get("id") or "")):
            found["panopto:" + str(d["id"]).lower()] = str(d.get("title") or f.stem)
    return found


def recording_id(url):
    """The same Panopto recording under different links (Viewer.aspx, Embed.aspx, extra params)."""
    m = PANOPTO_ID.search(url)
    return ("panopto:" + m[1].lower()) if m else url.strip().rstrip("/")


@app.post("/api/jobs")
def add(body: NewJobs):
    lang = (body.language or "").strip().lower()
    course = (body.course or "").strip()
    if course and not COURSE_KEY.fullmatch(course):
        return {"added": 0, "skipped": 0, "reasons": [], "message": "virheellinen kurssikoodi"}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    urls = [u.strip() for u in re.split(r"[\s,]+", body.urls) if u.strip().startswith("http")]
    for u in urls:
        remember_panopto_host(u)
    added = skipped = 0
    reasons = []
    with lock, db() as c:
        queued = {recording_id(r["url"] or ""): r["title"] or f"#{r['id']}"
                  for r in c.execute("SELECT id, url, title FROM jobs WHERE COALESCE(kind, 'lecture')='lecture'")}
        written = written_recordings()
        seen = set()
        for u in urls:
            rid = recording_id(u)
            if rid in seen or rid in queued or rid in written:
                skipped += 1
                reasons.append("liitetty kahdesti" if rid in seen else
                               f"jo jonossa: {queued[rid]}" if rid in queued else f"jo kirjastossa: {written[rid]}")
                continue
            seen.add(rid)
            jid = new_job_id(c)
            c.execute("INSERT INTO jobs (id, url, language, kind, course_key, course_set, created, updated) "
                      "VALUES (?,?,?,?,?,?,?,?)", (jid, u, lang, "lecture", course or None, 1 if course else 0, now, now))
            added += 1
    bump()
    message = f"{added} lisätty" + (f", {skipped} ohitettu" if skipped else "")
    return {"added": added, "skipped": skipped, "reasons": reasons, "message": message}


@app.post("/api/reindex")
def reindex():
    r = subprocess.run([sys.executable, "notes.py", "--reindex", "--out", str(LECTURES)], cwd=HERE,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (r.stdout + r.stderr).strip().splitlines()
    return {"ok": r.returncode == 0, "message": out[-1] if out else ""}


@app.post("/api/jobs/{jid}/sweep")
def sweep_job(jid: int):
    with db() as c:
        row = c.execute("SELECT run_dir FROM jobs WHERE id=?", (jid,)).fetchone()
    if not row or not row["run_dir"]:
        return {"ok": False, "message": "ei tiedostoja"}
    freed = sweep(Path(row["run_dir"]).parent)
    return {"ok": True, "message": f"vapautui {freed // 2**20} MB"}


def do_login():
    with db() as c:
        r = c.execute("SELECT url FROM jobs WHERE status='error' AND failed_on='login' ORDER BY id LIMIT 1").fetchone() \
            or c.execute("SELECT url FROM jobs WHERE status='queued' AND COALESCE(kind, 'lecture')='lecture' "
                         "ORDER BY id LIMIT 1").fetchone()
    cmd = [sys.executable, "-u", "login.py", "--auto"] + (["--check", r["url"]] if r and r["url"] else [])
    last = ""
    try:
        p = subprocess.Popen(cmd, cwd=str(HERE), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace")
        for line in p.stdout:
            if line.strip():
                last = line.strip()
                if not last.startswith(("Traceback", "  File")):
                    login_run["message"] = last[:200]
                    bump()
        p.wait(timeout=15 * 60)
        ok = p.returncode == 0
        login_run.update(ok=ok, message="kirjautuminen toimii: lataukset jatkuvat" if ok else (last[:200] or "kirjautuminen epäonnistui"))
        if ok:
            login_blocked()                       # a new cookies.txt, so the waiting downloads continue
    except Exception as e:
        login_run.update(ok=False, message=str(e)[:200])
    finally:
        login_run["running"] = False
        bump()


# On Windows a console program started from here would flash a black window.
NO_WINDOW = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}


class RunCode(BaseModel):
    lang: str = "matlab"
    code: str = ""
    tests: list[str] = []          # one-line asserts run after the code, in its working folder (a coding task's checks)


TEST_MARK = re.compile(r"^LUENNOT_(PASS|FAIL) (\d+)(?: (.*))?$")


def test_script(tests):
    """A MATLAB script that runs each check on its own and says how it went, one marked line each."""
    out = []
    for k, t in enumerate(tests):
        out += ["try", "  " + t.replace("\n", " "), f"  disp('LUENNOT_PASS {k}')", "catch luennot_e",
                f"  disp(['LUENNOT_FAIL {k} ' luennot_e.message])", "end"]
    return "\n".join(out) + "\n"


def test_results(out, n):
    """The checks' marked lines taken out of what the run printed: (the rest, [{ok, msg}] per check —
    a check that never ran because the code stopped first is not ok and has no message)."""
    results, rest = [{"ok": False, "msg": None} for _ in range(n)], []
    for line in out.splitlines():
        if (m := TEST_MARK.match(line.strip())) and int(m[2]) < n:
            results[int(m[2])] = {"ok": m[1] == "PASS", "msg": (m[3] or "").strip() if m[1] == "FAIL" else ""}
        else:
            rest.append(line)
    return "\n".join(rest), results


def code_engine(lang):
    """(name, argv for a MATLAB command string) of what runs MATLAB code on this computer: MATLAB itself, or GNU
    Octave, whichever is installed (Octave first when the code is marked as Octave). None when neither is."""
    def newest(pattern):
        found = sorted(glob.glob(pattern))
        return found[-1] if found else None
    matlab = shutil.which("matlab") or newest(r"C:\Program Files\MATLAB\R*\bin\matlab.exe") \
        or newest("/usr/local/MATLAB/R*/bin/matlab") or newest("/Applications/MATLAB_R*.app/bin/matlab")
    octave = shutil.which("octave-cli") or shutil.which("octave") \
        or newest(r"C:\Program Files\GNU Octave\Octave-*\mingw64\bin\octave-cli.exe")
    engines = []
    if matlab:
        engines.append(("MATLAB", lambda cmd: [matlab, "-batch", cmd]))
    if octave:
        engines.append(("Octave", lambda cmd: [octave, "--no-gui", "--quiet", "--eval", cmd]))
    if lang == "octave":
        engines.reverse()
    return engines[0] if engines else None


@app.post("/api/run")
def run_code(body: RunCode, request: Request):
    """Runs a lecture page's MATLAB code with this computer's MATLAB or Octave when someone presses Run,
    and gives back what it printed and the figures it drew. Pages normally run MATLAB code in the browser
    (mlite); this is for what mlite can't do. Only pages opened from this app can call it (see gate)."""
    lang = (body.lang or "").lower()
    if lang not in ("matlab", "octave"):
        return {"ok": False, "message": "vain MATLAB- ja Octave-koodi ajetaan täällä"}
    if not body.code.strip() or len(body.code) > 100_000 or len(body.tests) > 12 \
            or sum(map(len, body.tests)) > 20_000:
        return {"ok": False, "message": "ei ajettavaa koodia"}
    engine = code_engine(lang)
    if not engine:
        return {"ok": False, "message": "MATLABia tai Octavea ei löytynyt tältä koneelta. Asenna MATLAB (yliopiston lisenssi) "
                                        "tai ilmainen GNU Octave, niin koodi ajetaan täällä."}
    name, argv = engine
    work = Path(tempfile.mkdtemp(prefix="luennot-run-"))
    try:
        (work / "koodi.m").write_text(body.code, encoding="utf-8")
        checks = ""
        if body.tests:            # only when the code itself ran, in the folder it left behind
            (work / "tarkistus.m").write_text(test_script(body.tests), encoding="utf-8")
            checks = " run('tarkistus.m');"
        report = "disp(getReport(err, 'basic'))" if name == "MATLAB" else "disp(err.message)"
        quiet = "" if name == "MATLAB" else "warning('off', 'Octave:gnuplot-graphics'); "
        driver = (quiet + "set(0, 'DefaultFigureVisible', 'off'); try, run('koodi.m');" + checks
                  + " catch err, " + report + "; end; "
                  "luennot_f = findall(0, 'Type', 'figure'); "
                  "for luennot_k = 1:numel(luennot_f), print(luennot_f(luennot_k), sprintf('kuva%d.png', luennot_k), "
                  "'-dpng', '-r110'); end")
        try:
            p = subprocess.run(argv(driver), cwd=str(work), capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=120, **NO_WINDOW)
        except subprocess.TimeoutExpired:
            return {"ok": False, "message": f"{name} ei valmistunut kahdessa minuutissa"}
        out = (p.stdout or "") + (("\n" + p.stderr) if p.stderr and p.stderr.strip() else "")
        out, results = test_results(out, len(body.tests))
        images = [base64.b64encode(f.read_bytes()).decode() for f in sorted(work.glob("kuva*.png"))[:6]]
        return {"ok": True, "engine": name, "out": out.strip()[-20000:], "images": images,
                **({"tests": results} if body.tests else {})}
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/login")
def login():
    """Opens a browser window for the Panopto login (or refreshes it quietly when the saved session still
    works) and writes cookies.txt. The result stays in /api/state."""
    if login_run["running"]:
        return {"ok": True, "running": True}
    login_run.update(running=True, ok=None, message="avataan selain…")
    bump()
    threading.Thread(target=do_login, daemon=True).start()
    return {"ok": True, "running": True}


@app.post("/api/publish")
def publish(test: bool = False):
    """Starts a publish (or with ?test=true a connection test) in the background; its result stays
    in /api/state until the next one."""
    if not site_ready():
        return {"ok": False, "message": "lisää SITE_HOST, SITE_USER ja SITE_PATH .env-tiedostoon"}
    if publishing["running"] or publish_lock.locked():
        return {"ok": True, "running": True, "message": "julkaisu on jo käynnissä"}
    message = "yhdistetään…" if test else "julkaistaan…"
    publishing.update(running=True, ok=None, message=message, lines=[], test=test)
    bump()
    threading.Thread(target=do_publish, args=(test,), daemon=True).start()
    return {"ok": True, "running": True, "message": message}


@app.post("/api/jobs/{jid}/regenerate")
def regenerate(jid: int, model: str = ""):
    """Write the page again from the transcript already on disk — with `model` instead of the chosen one
    when given (that one lecture only; the setting stays as it is)."""
    with db() as c:
        row = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    if not row:
        return {"ok": False, "message": "ei löydy"}
    if row["status"] in ("downloading", "transcribing", "writing"):
        return {"ok": False, "message": "työ on kesken"}
    if model and not price_known(model):
        return {"ok": False, "message": f"tuntematon malli: {model}"}
    update(jid, model_pin=model or None, limit_waits=0)
    if row["status"] == "done" and not row["regen_from"]:
        # What Peru restores: the finished page exactly as it was, both its record here and its files.
        update(jid, regen_from=json.dumps({k: row[k] for k in ("page", "detail", "tokens_in", "tokens_out", "cost")}),
               retries=0, retry_at=None, max_tokens=None)
        backup_page(row["page"])
    # These numbers are for this run; the ledger keeps what earlier runs cost.
    if has_transcript(row["run_dir"]):
        update(jid, status="needs_course" if row["course_pending"] else "transcribed", error=None, failed_on=None,
               detail="kirjoitetaan uudelleen", progress=0, tokens_in=0, tokens_out=0, cost=0, write_now=0)
        return {"ok": True, "message": "kirjoitetaan uudelleen"}
    # No transcript left, so it has to be downloaded again.
    update(jid, status="queued", error=None, failed_on=None, detail="ladataan uudelleen", progress=0,
           tokens_in=0, tokens_out=0, cost=0, write_now=0)
    return {"ok": True, "message": "litterointi puuttuu — ladataan uudelleen"}


@app.post("/api/jobs/{jid}/retranscribe")
def retranscribe(jid: int):
    """Download and listen to the recording again (language recognised afresh), then write the page."""
    with db() as c:
        row = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    if not row:
        return {"ok": False, "message": "ei löydy"}
    if row["status"] in ("downloading", "transcribing", "writing"):
        return {"ok": False, "message": "työ on kesken"}
    if row["status"] == "done" and not row["regen_from"]:
        update(jid, regen_from=json.dumps({k: row[k] for k in ("page", "detail", "tokens_in", "tokens_out", "cost")}))
        backup_page(row["page"])
    update(jid, status="queued", retranscribe=1, language="", error=None, failed_on=None, retries=0, retry_at=None,
           max_tokens=None, write_now=0, progress=0, tokens_in=0, tokens_out=0, cost=0, detail="litteroidaan uudelleen")
    return {"ok": True, "message": "litteroidaan uudelleen"}


@app.post("/api/jobs/{jid}/cancel")
def cancel_regen(jid: int):
    """Call off a rewrite: stop it wherever it is and put the finished page back."""
    with lock:
        row = job_row(jid)
        if not row or not row["regen_from"]:
            return {"ok": False, "message": "ei peruttavaa"}
        try:
            was = json.loads(row["regen_from"])
        except ValueError:
            was = {}
        # Marked done first, so a lane finishing a moment from now sees it and writes nothing.
        update(jid, status="done", error=None, failed_on=None, retry_at=None, retries=0, write_now=0,
               progress=1, regen_from=None, max_tokens=None, model_pin=None, limit_waits=0,
               **{k: was.get(k) for k in ("page", "detail", "tokens_in", "tokens_out", "cost") if k in was})
        p = procs.get(jid)
    if p:
        kill_tree(p)                     # before restoring, so nothing writes over the restored files
        try:
            p.wait(timeout=20)
        except Exception:
            pass
    restored = put_page_back(was.get("page") or row["page"])
    return {"ok": True, "message": "peruttu" + (" · valmis sivu palautettu" if restored else "")}


def put_page_back(page):
    """Restore a page's files from before its rewrite, and bring the library (and site) up to date."""
    if not restore_page(page):
        return False
    subprocess.run([sys.executable, "notes.py", "--reindex", "--out", str(LECTURES)], cwd=HERE,
                   capture_output=True, env=child_env())
    if setting("autopublish") == "1" and site_ready():
        threading.Thread(target=do_publish, daemon=True).start()
    return True


@app.post("/api/jobs/{jid}/keep")
def keep_duplicate(jid: int):
    """It was flagged as a duplicate, but write it anyway."""
    with db() as c:
        n = c.execute("UPDATE jobs SET status=CASE WHEN COALESCE(course_pending, 0)=1 THEN 'needs_course' "
                      "ELSE 'transcribed' END, detail='', dup_of=NULL WHERE id=? AND status='duplicate'",
                      (jid,)).rowcount
    return {"ok": bool(n)}


class CourseChoice(BaseModel):
    course: str = ""          # a course code, or "" for no course
    remember: bool = True     # file every recording from the same Panopto folder the same way


@app.post("/api/jobs/{jid}/course")
def set_job_course(jid: int, body: CourseChoice):
    """Say which course a lecture belongs to. Remembered for its Panopto folder, so the next
    recording from there is filed without asking; other lectures from that folder waiting for
    the same answer get it too."""
    course = body.course.strip()
    if course and not COURSE_KEY.fullmatch(course):
        return {"ok": False, "message": "kurssikoodissa voi olla vain kirjaimia, numeroita, pisteitä ja viivoja"}
    row = job_row(jid)
    if not row:
        return {"ok": False, "message": "ei löydy"}
    channel = read_info(row["run_dir"]).get("channel") or ""
    remembered = False
    if body.remember and channel:
        import notes
        remembered = notes.map_folder(LECTURES, channel, course)
    with db() as c:
        waiting = c.execute("SELECT id, run_dir, status FROM jobs WHERE id=? OR status='needs_course'", (jid,)).fetchall()
    n = 0
    for r in waiting:
        if r["id"] != jid and not (remembered and (read_info(r["run_dir"]).get("channel") or "") == channel):
            continue
        fields = {"course_key": course, "course_pending": 0, "course_set": 0 if remembered else 1}
        if r["status"] == "needs_course":
            fields.update(status="transcribed", detail="")
            if redo := wrong_language(r["run_dir"], course):      # the course has a different language set
                fields.update(status="queued", language=redo, retranscribe=1, progress=0,
                              detail=f"litteroidaan uudelleen {LANG_NAME.get(redo, redo)}: kurssin kieli")
            elif course_waits(course, read_info(r["run_dir"]).get("channel") or ""):
                fields.update(status="new_course", detail=NEW_COURSE_DETAIL)
        update(r["id"], **fields)
        n += 1
    label = course or "ei kurssia"
    return {"ok": True, "message": f"{label}: {n} luento" + ("a" if n != 1 else "") +
                                   (f" · kansio \"{channel}\" muistetaan" if remembered else "")}


def waiting_lectures(key):
    """How many lectures of a new course wait for its first write."""
    if not key:
        return 0
    with db() as c:
        return c.execute("SELECT COUNT(*) FROM jobs WHERE status='new_course' AND course_key=?", (key,)).fetchone()[0]


@app.post("/api/courses/{key}/start")
def start_course(key: str):
    """A new course is set up: write its waiting lectures, with whatever slides, book and focus it has now."""
    key = course_param(key)
    notes = notes_module()
    d = notes.load_course(LECTURES, key)
    if d.pop("waiting", None):
        notes.save_course(LECTURES, key, d)
    with db() as c:
        n = c.execute("UPDATE jobs SET status='transcribed', detail='', write_ok=1 WHERE status='new_course' "
                      "AND course_key=?", (key,)).rowcount
    bump()
    return {"ok": True, "message": f"{key}: {n} luento" + ("a" if n != 1 else "") + " kirjoitukseen"}


class WriteChoice(BaseModel):
    jobs: list[int] | None = None    # only these; None means every waiting lecture of the course


@app.post("/api/courses/{key}/write")
def write_course_lectures(key: str, body: WriteChoice):
    """Kirjoita: write the course's transcribed lectures now, with whatever material it has by now."""
    key = course_param(key)
    only = ""
    args = [key]
    if body.jobs:
        only = f" AND id IN ({','.join('?' * len(body.jobs))})"
        args += [int(j) for j in body.jobs]
    with db() as c:
        n = c.execute("UPDATE jobs SET write_ok=1, retry_at=NULL WHERE COALESCE(kind, 'lecture')='lecture' "
                      f"AND status IN ('transcribed', 'waiting') AND course_key=?{only}", args).rowcount
    bump()
    return {"ok": bool(n), "message": f"{n} luento" + ("a" if n != 1 else "") + " kirjoitukseen" if n
            else "ei kirjoitettavia luentoja"}


@app.post("/api/jobs/{jid}/now")
def write_now(jid: int):
    """Write this one without waiting for the cheap hours (it costs the peak price)."""
    with db() as c:
        n = c.execute("UPDATE jobs SET write_now=1, write_ok=1, retry_at=NULL WHERE id=? "
                      "AND status IN ('transcribed','waiting')", (jid,)).rowcount
    return {"ok": bool(n), "message": "kirjoitetaan heti" if n else "ei odota kirjoitusta"}


def page_course(d):
    """The course a written page is filed under, the way notes.py decides it."""
    try:
        from notes import page_course as filed_under
        return filed_under(LECTURES, d)
    except Exception:
        return ""


@app.post("/api/courses/{key}/regenerate")
def regenerate_course(key: str, transcribe: bool = False, only: str = "", model: str = ""):
    """Every lecture of the course back through the writer: the ones in the queue list, and the
    ones in the library whose job was deleted but whose transcript is still on disk. `only`: a
    comma-separated list of page names to limit it to (the lectures that now have slides, say, or one).
    `model`: written with that model instead of the chosen one."""
    want = course_param(key).upper()
    if model and not price_known(model):
        return {"ok": False, "message": f"tuntematon malli: {model}"}
    limit = {x.strip() for x in only.split(",") if x.strip()}
    pages = {}                                   # page file name -> recording id, for this course
    for f in LECTURES.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and not d.get("exam") and page_course(d).upper() == want \
                and (not limit or f.with_suffix(".html").name in limit):
            pages[f.with_suffix(".html").name] = str(d.get("id") or "").lower()
    with db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM jobs ORDER BY id").fetchall()]
    queued, busy, covered = 0, 0, set()
    for r in rows:
        meta = read_info(r["run_dir"])
        mine = (r["page"] in pages) or (not limit and (r["course_key"] or course_of(meta, r["title"])).upper() == want)
        if not mine or r["status"] == "duplicate":
            continue
        covered.add(r["page"])
        covered.add(str(meta.get("id") or "").lower())
        running = ("downloading", "transcribing", "writing") if transcribe else \
                  ("queued", "downloading", "downloaded", "transcribing", "transcribed", "waiting", "writing")
        if r["status"] in running:
            busy += 1                            # already on its way
            continue
        if (retranscribe(r["id"]) if transcribe else regenerate(r["id"], model)).get("ok"):
            if transcribe and model:
                update(r["id"], model_pin=model)
            queued += 1
    # Pages whose job is gone: the transcript in runs/<id>/full is all a rewrite needs.
    added, lost = 0, 0
    for name, pid in pages.items():
        if name in covered or pid in covered:
            continue
        run = RUNS / pid / "full" if pid else None
        if not transcribe and (not run or not run.exists()):
            lost += 1
            continue
        if transcribe and not pid:
            lost += 1
            continue
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        meta = read_info(str(run))
        with lock, db() as c:
            last = new_job_id(c)
            c.execute("INSERT INTO jobs (id, url, title, language, status, detail, run_dir, page, course_key, "
                      "course_set, regen_from, retranscribe, model_pin, created, updated) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (last, viewer_url(pid),
                       meta.get("title") or name, "",
                       "queued" if transcribe else "transcribed",
                       "litteroidaan uudelleen" if transcribe else "kirjoitetaan uudelleen",
                       None if transcribe else str(run), name, want, 1, json.dumps({"page": name, "detail": ""}),
                       1 if transcribe else 0, model or None, now, now))
        bump()
        backup_page(name)                        # so Peru can put it back
        added += 1
    total = queued + added
    if total:
        parts = [f"{total} luentoa jonossa " + ("uudelleenlitterointiin" if transcribe else "uudelleenkirjoitukseen")] + \
                ([f"{busy} oli jo jonossa"] if busy else [])
    else:
        parts = [f"kaikki {busy} luentoa ovat jo jonossa"] if busy else []
    if lost:
        parts.append(f"{lost} ilman litterointia (poista ja lisää linkki uudelleen)")
    if not parts:
        parts = [f"kurssille {want} ei löytynyt luentoja"]
    return {"ok": bool(total), "queued": total, "message": " · ".join(parts)}


def new_job_id(c):
    """A number no job has had before: a lane still finishing a deleted job, or the spend ledger,
    would otherwise mix the two up. Call inside the transaction that inserts the job."""
    stored = c.execute("SELECT v FROM settings WHERE k='last_job_id'").fetchone()
    last = max(int(stored["v"]) if stored else 0,
               c.execute("SELECT COALESCE(MAX(id), 0) FROM jobs").fetchone()[0],
               c.execute("SELECT COALESCE(MAX(job_id), 0) FROM ledger").fetchone()[0]) + 1
    c.execute("INSERT OR REPLACE INTO settings VALUES ('last_job_id', ?)", (str(last),))
    return last


def part_of(scope):
    """Which page a model-only job writes: "" a course's exam, "vt1" a välitentti, "p:k1" a practice exam,
    "page:<stem>" one lecture's reading text or translation."""
    scope = scope or {}
    if scope.get("doc"):
        # Every edit asked for is its own job, but asking for the same edit twice while it waits isn't.
        return f"doc:{scope['doc']}:{scope.get('action') or 'build'}:{scope.get('request') or ''}"
    if scope.get("page"):
        return f"page:{scope['page']}"
    return f"p:{scope['practice']}" if scope.get("practice") else (scope.get("assessment") or "")


def queue_model_job(kind, title, course="", scope=None):
    """Queue a job that only asks the model (a course's revision, reading texts, a knowledge rebuild).
    It waits for the cheap hours, pauses with the queue and shows its log and costs like a lecture.
    One of a kind per course page at a time: asking again while it waits returns the waiting one, with
    what was asked this time (a new depth, say) if it has not started yet."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    part = part_of(scope)
    with lock, db() as c:
        for r in c.execute("SELECT id, scope, status FROM jobs WHERE kind=? AND COALESCE(course_key, '')=? "
                           "AND status NOT IN ('done', 'error')", (kind, course)).fetchall():
            if part_of(job_scope(r)) == part:
                if r["status"] in ("transcribed", "waiting"):
                    c.execute("UPDATE jobs SET scope=? WHERE id=?", (json.dumps(scope or {}, ensure_ascii=False), r["id"]))
                return r["id"], False
        jid = new_job_id(c)
        c.execute("INSERT INTO jobs (id, url, title, status, detail, course_key, course_set, kind, scope, created, updated) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (jid, "", title, "transcribed", "jonossa", course, 1 if course else 0, kind,
                   json.dumps(scope or {}, ensure_ascii=False), now, now))
    bump()
    return jid, True


def paper_missing():
    """Lectures whose Teksti view still shows the whole walkthrough (no condensed reading text)."""
    n = 0
    for f in LECTURES.glob("*.json"):
        if f.name.startswith("."):
            continue
        try:
            raw = f.read_bytes()
        except OSError:
            continue
        if b'"steps"' not in raw:
            continue                    # library.json and the like, not lectures
        if b'"paper":' not in raw and b'"exam": true' not in raw:
            n += 1
    return n


def latest_jobs(kind, parts=False):
    """{course key: the newest job of this kind for the whole course}, for the course pages' buttons;
    with parts=True {(course key, part): the newest one for each välitentti ("vt1") and practice exam
    ("p:k1")} instead."""
    found = {}
    with db() as c:
        for r in c.execute("SELECT id, course_key, status, detail, error, page, scope FROM jobs WHERE kind=? "
                           "ORDER BY id", (kind,)):
            aid = part_of(job_scope(r))
            if bool(aid) == parts:
                found[(r["course_key"] or "", aid) if parts else (r["course_key"] or "")] = dict(r)
    return found


def build_state(job):
    """How a model job is going, as the course list shows it."""
    if not job:
        return {}
    running = job["status"] not in ("done", "error")
    return {"building": running, "job": job["id"], "ok": None if running else job["status"] == "done",
            "message": "jonossa…" if running else (job["error"] or job["detail"] or "")[:200]}


def lecture_stem(page):
    """A lecture page's name as sent from the course page (file name, .html or not), if it exists."""
    stem = Path(str(page or "")).name.removesuffix(".html").removesuffix(".json")
    return stem if stem and not stem.startswith(".") and (LECTURES / f"{stem}.json").is_file() else None


@app.post("/api/pages/{page}/paper")
def make_paper(page: str):
    """Write one lecture's reading text (the Teksti view) now."""
    stem = lecture_stem(page)
    if not stem:
        return {"ok": False, "message": "luentoa ei löydy"}
    jid, fresh = queue_model_job("papers", f"Lukuteksti: {stem}", scope={"page": stem})
    return {"ok": True, "job": jid, "message": "jonossa" if fresh else "on jo jonossa"}


@app.post("/api/pages/{page}/translate")
def make_translation(page: str):
    """Translate one lecture page into Finnish, for a lecture given in another language."""
    stem = lecture_stem(page)
    if not stem:
        return {"ok": False, "message": "luentoa ei löydy"}
    jid, fresh = queue_model_job("translate", f"Käännös: {stem}", scope={"page": stem})
    return {"ok": True, "job": jid, "message": "jonossa" if fresh else "on jo jonossa"}


# ---------- documents written from a course (documents.py) ----------

class DocumentRequest(BaseModel):
    kind: str = "diary"              # diary (oppimispäiväkirja) or custom
    title: str = ""
    lectures: list[str] = []         # page stems
    materials: list[str] = []        # material ids
    instructions: str = ""
    attachments: list[str] = []      # files attached to the instructions (POST /api/courses/{key}/attachments)
    format: str = ""                 # pdf, docx or md: made as soon as it's written, ready to download ("" = the page only)


class DocumentEdit(BaseModel):
    request: str


class PictureChoice(BaseModel):
    block: int
    src: str = ""                    # a slide page "<material id>:<page>", or "" to remove the picture


def doc_view(key, d, jobs=None):
    jobs = latest_jobs("doc", parts=True) if jobs is None else jobs
    running = [j for (k, part), j in jobs.items() if k == key and part.startswith(f"doc:{d['id']}:")
               and j["status"] not in ("done", "error")]
    last = max((j for (k, part), j in jobs.items() if k == key and part.startswith(f"doc:{d['id']}:")),
               key=lambda j: j["id"], default=None)
    page = d.get("page") if d.get("page") and (LECTURES / d["page"]).is_file() else ""
    return {**{k: d.get(k) for k in ("id", "kind", "title", "lectures", "materials", "instructions", "built")},
            "format": d.get("format") or "",
            "attachments": materials.attachment_info(LECTURES, key, d.get("attachments")),
            "template": bool(export.template_for(LECTURES, key, d)),
            "kind_name": documents.KINDS.get(d.get("kind"), ""), "page": page,
            "build": build_state(running[-1] if running else last)}


@app.get("/api/courses/{key}/documents")
def list_documents(key: str):
    key = course_param(key)
    jobs = latest_jobs("doc", parts=True)
    return {"items": [doc_view(key, d, jobs) for d in documents.load_index(LECTURES, key)]}


@app.post("/api/courses/{key}/documents")
def create_document(key: str, body: DocumentRequest):
    """Ask for a new document and queue its writing."""
    key = course_param(key)
    if body.kind not in documents.KINDS:
        return {"ok": False, "message": "tuntematon tekstin laji"}
    stems = [st for s in body.lectures if (st := lecture_stem(s))]
    if not stems:
        return {"ok": False, "message": "valitse ainakin yksi kirjoitettu luento"}
    doc = documents.upsert(LECTURES, key, {"kind": body.kind, "title": body.title, "lectures": stems,
                                           "materials": body.materials, "instructions": body.instructions,
                                           "attachments": body.attachments, "format": body.format})
    jid, _ = queue_model_job("doc", doc.get("title") or documents.KINDS[doc["kind"]], key,
                             {"course": key, "doc": doc["id"], "action": "build"})
    bump()
    return {"ok": True, "id": doc["id"], "job": jid, "message": "jonossa"}


@app.get("/api/courses/{key}/documents/{doc_id}")
def get_document(key: str, doc_id: str):
    key = course_param(key)
    d = documents.find(LECTURES, key, doc_id)
    if not d:
        raise HTTPException(status_code=404, detail="tekstiä ei löydy")
    folder = documents.versions_dir(LECTURES, key, doc_id)
    return {**doc_view(key, d), "content": documents.load_content(LECTURES, key, doc_id),
            "pictures": documents.picture_choices(LECTURES, key, d),
            "can_undo": folder.exists() and any(folder.glob("*.json"))}


@app.post("/api/courses/{key}/documents/{doc_id}/edit")
def edit_document(key: str, doc_id: str, body: DocumentEdit):
    """Queue a change to a written document, described in words."""
    key = course_param(key)
    d = documents.find(LECTURES, key, doc_id)
    request = body.request.strip()[:2000]
    if not d or not request:
        return {"ok": False, "message": "kerro, mitä muutetaan" if d else "tekstiä ei löydy"}
    jid, _ = queue_model_job("doc", f"Muutos: {d.get('title') or doc_id}", key,
                             {"course": key, "doc": doc_id, "action": "edit", "request": request})
    return {"ok": True, "job": jid, "message": "jonossa"}


@app.post("/api/courses/{key}/documents/{doc_id}/rewrite")
def rewrite_document(key: str, doc_id: str):
    key = course_param(key)
    d = documents.find(LECTURES, key, doc_id)
    if not d:
        return {"ok": False, "message": "tekstiä ei löydy"}
    jid, _ = queue_model_job("doc", d.get("title") or doc_id, key, {"course": key, "doc": doc_id, "action": "build"})
    return {"ok": True, "job": jid, "message": "jonossa"}


@app.get("/api/courses/{key}/documents/{doc_id}/export")
def export_document(key: str, doc_id: str, format: str = "pdf"):
    """The document as a file to hand in: pdf, docx or md, made (again) only if the text has changed. A PDF is
    printed by Edge in a process of its own, so a browser that hangs can't take the app with it."""
    key = course_param(key)
    if format not in export.FORMATS or not documents.find(LECTURES, key, doc_id):
        raise HTTPException(status_code=404, detail="ei löydy")
    content = documents.load_content(LECTURES, key, doc_id)
    if not content:
        raise HTTPException(status_code=409, detail="tekstiä ei ole vielä kirjoitettu")
    try:
        if format == "pdf":
            r = subprocess.run([sys.executable, "export.py", "--course", key, "--doc", doc_id, "--format", "pdf",
                                "--out", str(LECTURES)], cwd=HERE, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env=child_env(), timeout=180)
            if r.returncode != 0:
                said = [l for l in (r.stdout + r.stderr).splitlines() if l.strip()]
                raise RuntimeError((said[-1] if said else "PDF:n teko ei onnistunut").removeprefix("error: "))
            path = export.exports_dir(LECTURES, key) / f"{documents.stem_of(key, doc_id)}.pdf"
        else:
            path = export.make(LECTURES, key, doc_id, format)
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="PDF:n teko kesti liian kauan")
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e)[:300])
    return FileResponse(path, media_type=export.FORMATS[format][0], filename=export.file_name(content, format))


@app.post("/api/courses/{key}/documents/{doc_id}/undo")
def undo_document(key: str, doc_id: str):
    key = course_param(key)
    ok = documents.undo(LECTURES, key, doc_id)
    bump()
    return {"ok": ok, "message": "edellinen versio palautettu" if ok else "ei aiempaa versiota"}


@app.post("/api/courses/{key}/documents/{doc_id}/picture")
def choose_picture(key: str, doc_id: str, body: PictureChoice):
    """Swap or remove one picture by hand: free, no model involved."""
    key = course_param(key)
    d = documents.find(LECTURES, key, doc_id)
    if not d:
        return {"ok": False, "message": "tekstiä ei löydy"}
    if body.src and body.src not in {p["id"] for p in documents.picture_choices(LECTURES, key, d)}:
        return {"ok": False, "message": "kuvaa ei löydy"}
    ok = documents.set_picture(LECTURES, key, doc_id, body.block, body.src)
    bump()
    return {"ok": ok, "message": ("kuva vaihdettu" if body.src else "kuva poistettu") if ok else "ei onnistunut"}


@app.get("/api/courses/{key}/slides/{item_id}/{page}")
def slide_page(key: str, item_id: str, page: int):
    """One slide page as an image, rendered the first time it's asked for."""
    key = course_param(key)
    if not re.fullmatch(r"m[0-9a-f]{10}", item_id):
        raise HTTPException(status_code=404, detail="ei löydy")
    path = documents.page_image(LECTURES, key, item_id, page)
    if not path:
        raise HTTPException(status_code=404, detail="ei löydy")
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "max-age=86400"})


@app.delete("/api/courses/{key}/documents/{doc_id}")
def delete_document(key: str, doc_id: str):
    key = course_param(key)
    documents.remove(LECTURES, key, doc_id)
    bump()
    return {"ok": True, "message": "poistettu"}


@app.post("/api/papers")
def make_papers():
    jid, fresh = queue_model_job("papers", "Lukutekstit vanhoille luennoille")
    return {"ok": True, "job": jid, "message": "jonossa" if fresh else "on jo jonossa"}


class CourseUses(BaseModel):
    uses: str = ""


@app.post("/api/courses/{key}/uses")
def set_course_uses(key: str, body: CourseUses):
    """What the course works in, typed by hand ("Python: NumPy, scikit-learn; exam by hand").
    It goes to the model with every later page of the course and wins over what the lectures said."""
    key = course_param(key)
    try:
        from notes import load_course, save_course
        with lock:
            d = load_course(LECTURES, key)
            if not d:
                return {"ok": False, "message": "kurssia ei löydy"}
            text = body.uses.strip()[:300]
            if text:
                d["uses"] = text
            else:
                d.pop("uses", None)
            save_course(LECTURES, key, d)
        bump()
        return {"ok": True, "message": "tallennettu"}
    except Exception as e:
        return {"ok": False, "message": str(e)[:200]}


DEPTHS = ("short", "normal", "deep")                  # notes.DEPTHS: how deep a revision goes


class ExamChoice(BaseModel):
    depth: str = ""
    instructions: str | None = None       # what you know about the exam, in your own words
    date: str | None = None
    materials: list[str] | None = None    # past exams, exercises and cheat sheets to use (None means all of them)
    build: bool = True


@app.post("/api/courses/{key}/exam")
def make_exam(key: str, body: ExamChoice | None = None):
    """Write the whole course's revision; the depth chosen is remembered for the course's next one."""
    key = course_param(key)
    depth = (body.depth if body else "") or setting(f"examdepth:{key.upper()}") or "normal"
    depth = depth if depth in DEPTHS else "normal"
    setting(f"examdepth:{key.upper()}", depth)
    if body is not None:
        fields = {k: getattr(body, k) for k in ("instructions", "date") if getattr(body, k) is not None}
        if body.materials is not None or "materials" in body.model_fields_set:
            have = {m["id"] for m in materials.load_materials(LECTURES, key)}
            fields["materials"] = [m for m in body.materials if m in have] if body.materials is not None else None
        if fields:
            materials.save_exam_settings(LECTURES, key, fields)
            bump()
        if not body.build:
            return {"ok": True, "message": "tallennettu"}
    jid, fresh = queue_model_job("exam", f"Kertaus kokeeseen · {key}", key, {"course": key, "depth": depth})
    return {"ok": True, "job": jid, "message": "jonossa" if fresh else "on jo jonossa"}


@app.post("/api/courses/{key}/rebuild")
def rebuild_knowledge(key: str):
    """Build the course's knowledge base again from its own lectures (one call per lecture)."""
    key = course_param(key)
    jid, fresh = queue_model_job("rebuild", f"Kurssitieto uudelleen · {key}", key, {"course": key})
    return {"ok": True, "job": jid, "message": "jonossa" if fresh else "on jo jonossa"}


# ---------- a course's slides, past exams and välitentit (materials.py) ----------

MATERIAL_ID = re.compile(r"m[0-9a-f]{10}")
PART_ID = re.compile(r"[a-z0-9]{1,16}")


def relink_slides(key, only=None):
    """Suggest which slides belong to which lecture again (links made by hand stay as they are)."""
    notes = notes_module()
    return materials.relink(LECTURES, key, notes.lecture_docs(LECTURES, key), only)


@app.post("/api/courses/{key}/materials")
async def upload_material(key: str, request: Request, name: str = "materiaali.pdf", kind: str = ""):
    """One PDF as the request body (the page sends each file on its own, no form encoding). kind: what it is,
    when the one uploading says so (a cheat sheet attached in an exam's form); otherwise guessed from its name."""
    key = course_param(key)
    if kind and kind not in materials.KINDS:
        return {"ok": False, "message": f"tuntematon tyyppi: {kind}"}
    if int(request.headers.get("content-length") or 0) > materials.MAX_BYTES:
        return {"ok": False, "message": f"{name}: tiedosto on yli {materials.MAX_BYTES // 2**20} MB"}
    data = await request.body()
    try:
        item, fresh = await run_in_threadpool(materials.add_pdf, LECTURES, key, data, name)
    except ValueError as e:
        return {"ok": False, "message": f"{name}: {e}"}
    if kind and item["kind"] != kind:
        item = await run_in_threadpool(lambda: materials.update_item(LECTURES, key, item["id"], kind=kind))
    if fresh and item["kind"] == "slides":
        await run_in_threadpool(relink_slides, key, {item["id"]})
    bump()
    if not fresh:
        return {"ok": True, "id": item["id"], "kind": item["kind"], "message": f"{name} on jo lisätty ({item['label']})"}
    empty = item["pages"] - item["text_pages"]
    return {"ok": True, "id": item["id"], "kind": item["kind"],
            "message": f"{item['label']}: {materials.KIND_TEXT[item['kind']]}, {item['pages']} sivua"
                       + (f" · {empty} sivulla ei tekstiä" if empty else "")}


@app.post("/api/courses/{key}/attachments")
async def add_attachment(key: str, request: Request, name: str = "liite"):
    """One file attached to the instructions of something written from the course (the request body): a PDF,
    a Word document or template, or text. It is kept with the course, and its text goes to the model with
    the instructions. Returns {id, name, chars, bytes} to send along with the writing."""
    key = course_param(key)
    if int(request.headers.get("content-length") or 0) > materials.ATTACH_BYTES:
        return {"ok": False, "message": f"{name}: tiedosto on yli {materials.ATTACH_BYTES // 2**20} MB"}
    data = await request.body()
    try:
        meta = await run_in_threadpool(materials.add_attachment, LECTURES, key, data, name)
    except ValueError as e:
        return {"ok": False, "message": f"{name}: {e}"}
    return {"ok": True, **meta}


class MaterialChange(BaseModel):
    kind: str | None = None
    label: str | None = None
    year: str | None = None
    midterm: bool | None = None
    links: list[dict] | None = None


def material_id(mid):
    if not MATERIAL_ID.fullmatch(str(mid or "")):
        raise HTTPException(status_code=400, detail="virheellinen materiaali")
    return mid


@app.post("/api/courses/{key}/materials/{mid}")
def change_material(key: str, mid: str, body: MaterialChange):
    key, mid = course_param(key), material_id(mid)
    fields = body.model_dump(exclude_none=True)
    item = materials.update_item(LECTURES, key, mid, **fields)
    if item is None:
        raise HTTPException(status_code=404, detail="ei löydy")
    if fields.get("kind") == "slides" and not item.get("links"):
        relink_slides(key, {mid})
    bump()
    return {"ok": True, "message": "tallennettu"}


@app.delete("/api/courses/{key}/materials/{mid}")
def delete_material(key: str, mid: str):
    key, mid = course_param(key), material_id(mid)
    if not materials.remove_item(LECTURES, key, mid):
        raise HTTPException(status_code=404, detail="ei löydy")
    bump()
    return {"ok": True, "message": "poistettu"}


@app.post("/api/courses/{key}/relink")
def relink_course(key: str):
    key = course_param(key)
    changed = relink_slides(key)
    bump()
    return {"ok": True, "message": f"{len(changed)} kalvosarjalle ehdotettiin luennot" if changed
                                   else "ei ehdotettavaa (kalvot on linkitetty käsin tai niitä ei ole)"}


class Assessment(BaseModel):
    id: str | None = None
    name: str = ""
    lectures: list[str] = []
    slides: list[dict] | None = None      # [{id, pages: [first, last] | null}]: the slide sets it covers
    covers: str | None = None             # what it covers, in the course's own words
    instructions: str | None = None       # what you know about it: questions that will be asked, their types...
    depth: str | None = None              # short | normal | deep
    date: str = ""
    materials: list[str] | None = None
    attachments: list[str] | None = None  # files attached to the instructions


@app.post("/api/courses/{key}/assessments")
def save_assessment(key: str, body: Assessment):
    """Create or change a välitentti: its name, what it covers (lectures in course order, slide sets chosen
    by hand, or both, and in words), how far its revision goes, its date and past exams."""
    key = course_param(key)
    order = [ch["stem"] for ch in notes_module().course_chapters(LECTURES, key)]
    stems = [st for st in order if st in set(body.lectures)]
    items = {m["id"]: m for m in materials.load_materials(LECTURES, key)}
    decks = materials.clean_decks(body.slides or [], items)
    exams = [m for m in body.materials or [] if m in items]
    if not stems and not decks and not exams:
        return {"ok": False, "message": "valitse ainakin yksi luento, kalvosarja tai vanha koe"}
    fields = {"name": body.name, "lectures": stems, "date": body.date}
    if body.slides is not None:
        fields["slides"] = decks
    if body.covers is not None:
        fields["covers"] = body.covers
    if body.instructions is not None:
        fields["instructions"] = body.instructions
    if body.depth is not None:
        fields["depth"] = body.depth
    if body.attachments is not None:
        fields["attachments"] = body.attachments
    if body.materials is not None:
        fields["materials"] = exams
    if body.id:
        if not PART_ID.fullmatch(body.id):
            raise HTTPException(status_code=400, detail="virheellinen välitentti")
        fields["id"] = body.id
    item = materials.upsert_assessment(LECTURES, key, fields)
    bump()
    return {"ok": True, "id": item["id"], "message": f"{item['name']} tallennettu"}


@app.delete("/api/courses/{key}/assessments/{aid}")
def delete_assessment(key: str, aid: str):
    """Forget a välitentti, and take its revision page out of the library."""
    key = course_param(key)
    if not PART_ID.fullmatch(aid):
        raise HTTPException(status_code=400, detail="virheellinen välitentti")
    gone = materials.remove_assessment(LECTURES, key, aid)
    if gone is None:
        raise HTTPException(status_code=404, detail="ei löydy")
    stem = _stem(gone.get("page"))
    if stem and stem.startswith("exam-"):
        for suffix in (".html", ".json"):
            (LECTURES / f"{stem}{suffix}").unlink(missing_ok=True)
        threading.Thread(target=lambda: subprocess.run(
            [sys.executable, "notes.py", "--reindex", "--out", str(LECTURES)], cwd=HERE, capture_output=True,
            env=child_env()), daemon=True).start()
    bump()
    return {"ok": True, "message": f"{gone.get('name') or aid} poistettu"}


@app.post("/api/courses/{key}/assessments/{aid}/build")
def build_assessment(key: str, aid: str):
    key = course_param(key)
    found = next((a for a in materials.load_assessments(LECTURES, key) if a["id"] == aid), None)
    if not found:
        raise HTTPException(status_code=404, detail="ei löydy")
    jid, fresh = queue_model_job("exam", f"{found.get('name') or aid} · {key}", key, {"course": key, "assessment": aid})
    return {"ok": True, "job": jid, "message": "jonossa" if fresh else "on jo jonossa"}


def type_label(tid):
    """A practice exam's kind of question as its row names it."""
    try:
        from notes import QUESTION_TYPES, CODE_LANGS
    except Exception:
        return tid
    if tid in QUESTION_TYPES:
        return QUESTION_TYPES[tid][0]
    return CODE_LANGS.get(tid.removeprefix("code:"), tid)


class NewCourse(BaseModel):
    key: str = ""
    name: str = ""
    uses: str = ""


@app.post("/api/courses")
def add_course(body: NewCourse):
    """A course added by hand, before or without any lecture: its code and name. Its slides and past exams
    can then be added and its exams written from them. For a course that exists, this renames it."""
    notes = notes_module()
    typed = body.key.strip()
    key = notes.course_key(typed, rooms=True) or typed.upper()
    if not COURSE_KEY.fullmatch(key) or key.lower() == "muut":
        return {"ok": False, "message": "kurssikoodissa vain kirjaimia, numeroita, pisteitä ja viivoja, esim. CSE.SIG.100"}
    name = re.sub(r"\s+", " ", body.name).strip()[:120]
    with lock:
        d = notes.load_course(LECTURES, key)
        fresh = not d
        if fresh:
            d = {"name": name or key, "concepts": [], "threads": [], "pitfalls": [], "exam": [], "added_by_hand": True}
        elif name:
            d["name"] = name
        if name:
            d["name_set"] = True                  # what the lectures say later won't rename it
        if body.uses.strip():
            d["uses"] = body.uses.strip()[:300]
        notes.save_course(LECTURES, key, d)
    bump()
    return {"ok": True, "key": key, "message": f"{key} lisätty" if fresh else f"{key} tallennettu"}


@app.delete("/api/courses/{key}")
def delete_course(key: str):
    """Remove a course that has no lectures: its knowledge base, slides and past exams, välitentit and the
    pages written for it. A course with lectures is kept (its lectures would lose their course)."""
    key = course_param(key)
    notes = notes_module()
    if notes.course_chapters(LECTURES, key):
        return {"ok": False, "message": "kurssilla on luentoja: sitä ei poisteta"}
    slug = notes.slug(key)
    failed = []
    with lock:
        for f in [notes.course_file(LECTURES, key), materials.course_dir(LECTURES, key)] + \
                 [f for f in LECTURES.glob(f"exam-{slug}*") if f.suffix in (".html", ".json")
                  and (f.stem == f"exam-{slug}" or f.stem.startswith(f"exam-{slug}-"))]:
            if f.exists():
                remove_path(f, failed)
        with db() as c:
            c.execute("DELETE FROM settings WHERE k IN (?, ?)", (f"examdepth:{key.upper()}", f"spoken:{key.upper()}"))
            # Its revisions and practice exams still waiting in the queue have nothing left to be written from.
            c.execute("DELETE FROM jobs WHERE kind='exam' AND COALESCE(course_key, '')=? AND status IN ('transcribed', 'waiting')",
                      (key,))
    threading.Thread(target=lambda: subprocess.run(
        [sys.executable, "notes.py", "--reindex", "--out", str(LECTURES)], cwd=HERE, capture_output=True,
        env=child_env()), daemon=True).start()
    bump()
    if failed:
        return {"ok": False, "message": "kaikkea ei voitu poistaa: " + "; ".join(failed)[:300]}
    return {"ok": True, "message": f"{key} poistettu"}


@app.get("/api/courses/{key}/question-types")
def course_question_types(key: str):
    """The kinds of question a practice exam of the course can have, from what is known of the course."""
    key = course_param(key)
    return {"types": notes_module().question_types(LECTURES, key)}


class Practice(BaseModel):
    id: str | None = None
    name: str = ""
    scope: str = ""                 # "" the whole course, or a välitentti's id
    types: list[str] = []
    length: str = "normal"
    instructions: str | None = None
    attachments: list[str] | None = None
    build: bool = True


@app.post("/api/courses/{key}/practice")
def save_practice(key: str, body: Practice):
    """Create or change a practice exam and (by default) queue its writing."""
    key = course_param(key)
    if body.id is not None and not PART_ID.fullmatch(body.id):
        raise HTTPException(status_code=400, detail="virheellinen harjoituskoe")
    if not [t for t in body.types if t.strip()]:
        return {"ok": False, "message": "valitse ainakin yksi kysymystyyppi"}
    if body.scope and not any(a["id"] == body.scope for a in materials.load_assessments(LECTURES, key)):
        return {"ok": False, "message": "valittua välitenttiä ei ole"}
    fields = {"id": body.id, "name": body.name, "scope": body.scope, "types": body.types, "length": body.length}
    if body.instructions is not None:
        fields["instructions"] = body.instructions
    if body.attachments is not None:
        fields["attachments"] = body.attachments
    item = materials.upsert_practice(LECTURES, key, fields)
    bump()
    if not body.build:
        return {"ok": True, "id": item["id"], "message": f"{item['name']} tallennettu"}
    jid, fresh = queue_model_job("exam", f"{item['name']} · {key}", key, {"course": key, "practice": item["id"]})
    return {"ok": True, "id": item["id"], "job": jid, "message": f"{item['name']}: " + ("jonossa" if fresh else "on jo jonossa")}


@app.post("/api/courses/{key}/practice/{pid}/build")
def build_practice(key: str, pid: str):
    key = course_param(key)
    found = next((p for p in materials.load_practice(LECTURES, key) if p["id"] == pid), None)
    if not found:
        raise HTTPException(status_code=404, detail="ei löydy")
    jid, fresh = queue_model_job("exam", f"{found.get('name') or pid} · {key}", key, {"course": key, "practice": pid})
    return {"ok": True, "job": jid, "message": "jonossa" if fresh else "on jo jonossa"}


@app.delete("/api/courses/{key}/practice/{pid}")
def delete_practice(key: str, pid: str):
    """Forget a practice exam, and take its page out of the library."""
    key = course_param(key)
    if not PART_ID.fullmatch(pid):
        raise HTTPException(status_code=400, detail="virheellinen harjoituskoe")
    gone = materials.remove_practice(LECTURES, key, pid)
    if gone is None:
        raise HTTPException(status_code=404, detail="ei löydy")
    stem = _stem(gone.get("page"))
    if stem and stem.startswith("exam-"):
        for suffix in (".html", ".json"):
            (LECTURES / f"{stem}{suffix}").unlink(missing_ok=True)
        threading.Thread(target=lambda: subprocess.run(
            [sys.executable, "notes.py", "--reindex", "--out", str(LECTURES)], cwd=HERE, capture_output=True,
            env=child_env()), daemon=True).start()
    bump()
    return {"ok": True, "message": f"{gone.get('name') or pid} poistettu"}


@app.get("/api/courses")
def courses():
    root = LECTURES / "courses"
    found, broken = [], []
    exam_jobs = latest_jobs("exam")
    folder_names = folder_course_names()
    for f in sorted(root.glob("*.json")) if root.exists() else []:
        try:   # notes.py may be halfway through writing it, or it was edited by hand
            d = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                raise ValueError("not an object")
            key = str(d.get("course") or f.stem)
            build = build_state(exam_jobs.get(key))
            page = exam_page(key)            # read from disk, so it survives a restart
            found.append({"key": key, "name": course_name(key, d.get("name"), folder_names),
                          "concepts": len(d.get("concepts") or []),
                          "threads": len(d.get("threads") or []),
                          "updated": d.get("updated", ""),
                          "uses": str(d.get("uses") or ""),
                          "profile": d.get("profile") if isinstance(d.get("profile"), dict) else {},
                          **build,
                          "exam": bool(page), "page": page})
        except Exception as e:
            broken.append({"file": f.name, "error": str(e)[:120]})
    papers = build_state(latest_jobs("papers").get(""))
    return {"courses": found, "broken": broken,
            "papers": {"running": papers.get("building", False), "ok": papers.get("ok"),
                       "message": papers.get("message", ""), "job": papers.get("job"), "missing": paper_missing()}}


@app.post("/api/jobs/{jid}/retry")
def retry(jid: int):
    # A write that failed (a bad key, a malformed reply) still has its transcript, so it goes back to
    # the writing lane instead of taking up the GPU again.
    with db() as c:
        row = c.execute("SELECT run_dir, course_pending, failed_on FROM jobs WHERE id=?", (jid,)).fetchone()
        if not row:
            return {"ok": False, "message": "ei löydy"}
        if row["failed_on"] == "login":
            c.execute("INSERT OR REPLACE INTO settings VALUES ('login_bad', '')")   # try the login once more
        done = has_transcript(row["run_dir"])
        n = c.execute("UPDATE jobs SET status=?, error=NULL, failed_on=NULL, detail='', progress=0, updated=? "
                      "WHERE id=? AND status='error'",
                      (("needs_course" if row["course_pending"] else "transcribed") if done else "queued",
                       datetime.now(timezone.utc).isoformat(timespec="seconds"), jid)).rowcount
    return {"ok": bool(n), "from": "write" if done else "download"}


@app.delete("/api/jobs/{jid}")
def remove(jid: int):
    # The row is deleted under the same lock a lane holds while starting its script, so the lane either
    # sees the job gone and never starts, or has started and gets killed here.
    with lock:
        p = procs.get(jid)
        row = job_row(jid)
        with db() as c:
            c.execute("DELETE FROM jobs WHERE id=?", (jid,))
    if p:
        kill_tree(p)
        try:
            p.wait(timeout=20)
        except Exception:
            pass
    # Deleting a rewrite stops it; the page it was rewriting stays as it was.
    if row is not None and row["regen_from"]:
        try:
            put_page_back(json.loads(row["regen_from"]).get("page") or row["page"])
        except ValueError:
            pass
    return {"ok": True}


class ResetChoice(BaseModel):
    confirm: str = ""             # "POISTA", typed by hand
    materials: bool = False       # the uploaded slides and past exams too


def remove_path(path, failed):
    """Delete a file or a folder, trying again for a moment while Windows lets go of it."""
    err = None
    for _ in range(6):
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError as e:
            err = e
            time.sleep(0.5)
    failed.append(f"{path.name}: {err}")
    return False


@app.post("/api/reset")
def start_over(body: ResetChoice):
    """Every lecture goes, so each recording can be added again as if it were new: the queue's jobs,
    the downloaded videos and audio, the transcripts, the written pages and what the courses learnt
    from them. What was set by hand stays: settings and keys, which course each Panopto folder holds,
    each course's spoken language, name and "Kurssi käyttää", the spend history, and unless asked
    otherwise the uploaded slides and past exams (their links to lectures are cleared)."""
    if body.confirm != "POISTA":
        return {"ok": False, "message": "vahvista kirjoittamalla POISTA"}
    was_paused = setting("paused") or "0"
    setting("paused", 1)                                  # nothing is picked up while this runs
    with lock:                                            # a lane starting a script sees its job is gone
        running = list(procs.values())
        with db() as c:
            jobs = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            c.execute("DELETE FROM jobs")
            c.execute("DELETE FROM events")
            # The costs stay in the totals; new jobs start from #1 again and mustn't inherit them.
            c.execute("UPDATE ledger SET job_id = -ABS(job_id) WHERE job_id > 0")
    for p in running:
        kill_tree(p)
        try:
            p.wait(timeout=20)
        except Exception:
            pass
    failed = []
    recordings = [d for d in RUNS.iterdir() if d.is_dir()] if RUNS.exists() else []
    for d in recordings:
        remove_path(d, failed)
    for f in LOGS.glob("job-*.log") if LOGS.exists() else []:
        remove_path(f, failed)
    pages = 0
    for f in list(LECTURES.iterdir()):
        if f.is_file() and f.suffix in (".html", ".json") and not f.name.startswith("."):
            pages += f.suffix == ".html"
            remove_path(f, failed)
    for sub in ("raw", ".regen", "fig"):
        if (LECTURES / sub).exists():
            remove_path(LECTURES / sub, failed)
    courses = LECTURES / "courses"
    if courses.exists():
        for f in list(courses.glob("*.json.bak-*")):
            remove_path(f, failed)
        for f in list(courses.glob("*.json")):          # a knowledge base keeps only what was typed in by hand
            try:
                kb = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                kb = {}
            keep = {k: kb[k] for k in ("course", "name", "uses") if isinstance(kb, dict) and kb.get(k)}
            if keep:
                f.write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")
            else:
                remove_path(f, failed)
        for d in [d for d in courses.iterdir() if d.is_dir() and d.name != "_meta"]:
            if body.materials:
                remove_path(d, failed)
                continue
            items = materials._load(d / "materials.json")
            for m in items:
                m["links"] = []                           # the lectures they pointed at are gone
            if items:
                materials._write_atomic(d / "materials.json", json.dumps({"items": items}, ensure_ascii=False, indent=1))
            parts = materials._load(d / "assessments.json")
            for a in parts:
                for k in ("page", "built", "built_from"):
                    a.pop(k, None)
            if parts:
                materials._write_atomic(d / "assessments.json", json.dumps({"items": parts}, ensure_ascii=False, indent=1))
    try:
        notes_module().write_index(LECTURES)              # an empty library, here and on the site
    except Exception as e:
        failed.append(f"index.html: {e}")
    setting("prune_next", 1)                              # the next publish takes the old pages off the site
    setting("paused", was_paused)
    message = f"Poistettu: {jobs} työtä, {len(recordings)} tallennetta, {pages} sivua"
    if failed:
        message += f" · {len(failed)} ei poistunut (auki jossain ohjelmassa?)"
    return {"ok": not failed, "message": message, "failed": failed[:12]}


def key_saved(provider):
    """A new key for the provider that paused the queue: carry on where it stopped."""
    with db() as c:
        # Not a job whose work is already queued again (a "Kirjoita alusta" after the failure): it would be done twice.
        c.execute("UPDATE jobs SET status='transcribed', error=NULL, failed_on=NULL, detail='', progress=0 "
                  "WHERE status='error' AND failed_on=? AND NOT EXISTS (SELECT 1 FROM jobs o WHERE o.id > jobs.id "
                  "AND o.kind = jobs.kind AND COALESCE(o.scope, '') = COALESCE(jobs.scope, '') "
                  "AND COALESCE(o.run_dir, '') = COALESCE(jobs.run_dir, '') AND o.status NOT IN ('error', 'done'))",
                  (f"key:{provider}",))
    if setting("paused") == "1" and setting("pause_reason") == f"key:{provider}":
        setting("paused", 0)            # a pause made by hand stays
        setting("pause_reason", "")


def key_pause_moot():
    """The queue was paused because a provider turned down its key (or had none), but nothing waiting needs that
    provider any more: the model was changed to another one (the Claude subscription, say). Lift the pause and
    send the stopped jobs on with the model now chosen. A job pinned to a model of that provider keeps the pause."""
    reason = setting("pause_reason") or ""
    if setting("paused") != "1" or not reason.startswith("key:"):
        return False
    provider = reason[4:]
    if provider_of(setting("model") or "deepseek-v4-pro") == provider:
        return False
    with db() as c:
        pins = [r[0] for r in c.execute("SELECT model_pin FROM jobs WHERE model_pin IS NOT NULL AND status NOT IN "
                                        "('done', 'error')")]
    if any(provider_of(p) == provider for p in pins):
        return False
    with db() as c:      # a stopped job pinned to that provider would only stop the queue again: it waits for a key
        stuck = [r[0] for r in c.execute("SELECT id, model_pin FROM jobs WHERE status='error' AND failed_on=?",
                                         (reason,)) if r[1] and provider_of(r[1]) == provider]
        if stuck:
            c.execute(f"UPDATE jobs SET failed_on='key-wait:{provider}' WHERE id IN ({','.join('?' * len(stuck))})", stuck)
    key_saved(provider)
    with db() as c:
        c.execute("UPDATE jobs SET failed_on=? WHERE failed_on=?", (reason, f"key-wait:{provider}"))
    return True


@app.post("/api/settings")
def save_settings(body: Settings):
    fields = body.model_dump(exclude_none=True)
    for field, provider in (("api_key", "deepseek"), ("anthropic_key", "anthropic")):
        if key := fields.pop(field, None):
            key = key.strip()
            if len(key) >= 2 and key[0] == key[-1] and key[0] in "\"'":
                key = key[1:-1].strip()     # pasted together with its quotes
            if problem := check_key(key, provider):
                return {"ok": False, "error": problem}
            save_env(PROVIDER_KEY[provider], key)
            _env_seen["keys"].add(PROVIDER_KEY[provider])
            key_saved(provider)
    if "api_lanes" in fields:
        fields["api_lanes"] = max(1, min(MAX_API_LANES, int(fields["api_lanes"])))
    if "write_lang" in fields and fields["write_lang"] not in ("auto", "fi", "en"):
        return {"ok": False, "error": "kieli: auto, fi tai en"}
    if "paused" in fields:
        fields["pause_reason"] = "manual" if fields["paused"] else ""
    for k, v in fields.items():
        setting(k, int(v) if isinstance(v, bool) else v)
    if "model" in fields:
        key_pause_moot()            # switched away from the provider whose key stopped the queue
    bump()                          # a saved key changes what the page shows even when nothing else changed
    return {"ok": True}


setup()


def finish_misfiled():
    """Jobs that did all their work and were then marked failed by the last line of write_job (a slip
    in update_if, since fixed): their pages are written and paid for, so they are marked done here
    instead of being written, and paid for, again."""
    with db() as c:
        rows = c.execute("SELECT * FROM jobs WHERE status='error' AND error LIKE "
                         "'%update_if() got multiple values for argument%'").fetchall()
    for r in rows:
        page = r["page"]
        rid = Path(r["run_dir"]).parent.name.lower() if r["run_dir"] else ""
        if not page and rid:                         # a new lecture: its page is the one made from its recording
            for f in LECTURES.glob("*.json"):
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict) and not d.get("exam") and str(d.get("id") or "").lower() == rid:
                    page = f.with_suffix(".html").name
                    break
        update(r["id"], status="done", error=None, failed_on=None, page=page, progress=1, retries=0,
               retry_at=None, write_now=0, regen_from=None, detail="valmis")
        if r["regen_from"] and page:
            discard_backup(page)


try:
    finish_misfiled()
except Exception as e:                               # never a reason for the app not to start
    print(f"could not check for finished jobs marked failed: {e}")
LECTURES.mkdir(parents=True, exist_ok=True)
def keep_awake(busy):
    """Windows only: don't let the computer sleep while there's work queued. The screen may still
    turn off."""
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if busy else 0))
    except Exception:
        pass


def stay_awake():
    """Check once a minute whether there's work, and keep the computer awake while there is."""
    while True:
        try:
            with db() as c:
                busy = setting("paused") != "1" and c.execute(
                    "SELECT 1 FROM jobs WHERE status IN ('queued','downloading','downloaded','transcribing','transcribed',"
                    "'waiting','writing') LIMIT 1").fetchone() is not None
            keep_awake(busy)
        except Exception:
            pass
        time.sleep(60)


app.mount("/lectures", StaticFiles(directory=LECTURES, html=True), name="lectures")
app.mount("/ui", StaticFiles(directory=UI), name="ui")

if __name__ == "__main__":
    import uvicorn

    try:
        # An update that changed how pages or the library look: redraw them now from their saved JSON.
        if notes_module().refresh_site(LECTURES):
            print("pages and library redrawn for the updated layout")
    except Exception as e:
        print(f"pages not redrawn: {e}")
    ensure_worker()
    if os.name == "nt":
        threading.Thread(target=stay_awake, daemon=True).start()
    print(f"open http://localhost:{PORT}")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
