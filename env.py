"""Read key=value lines from a .env file next to the scripts."""
import os, re
from pathlib import Path

ENV_FILE = Path(__file__).parent / ".env"
QUOTES = "\"'"


def _read():
    # utf-8-sig: Notepad likes to put a BOM at the start, which would otherwise end up in the first key.
    return ENV_FILE.read_text(encoding="utf-8-sig") if ENV_FILE.exists() else ""


def parse_line(line):
    """KEY=value -> (key, value), or None for blank lines, comments and junk.

    Quoted values keep everything between one matching pair of quotes (a '#' or a
    quote inside a password stays); unquoted values lose a trailing ' # comment'."""
    s = line.strip()
    if not s or s.startswith("#") or "=" not in s:
        return None
    k, raw = s.split("=", 1)
    k = k.strip()
    if k.startswith("export "):
        k = k[len("export "):].strip()
    if not k:
        return None
    v = raw.strip()
    if len(v) >= 2 and v[0] in QUOTES and v[-1] == v[0]:
        return k, v[1:-1]
    if v and v[0] in QUOTES and (m := re.match(r"^([\"'])(.*)\1\s+#.*$", v, flags=re.S)):
        return k, m[2]                      # KEY="value"   # comment
    # Unquoted: a comment starts at a '#' that follows whitespace (KEY=ab#c keeps its '#').
    return k, re.sub(r"\s+#.*$", "", raw).strip()


def read_env():
    """Everything the .env file sets, in file order."""
    found = {}
    for line in _read().splitlines():
        if parsed := parse_line(line):
            found[parsed[0]] = parsed[1]
    return found


def load_env():
    found = read_env()
    for k, v in found.items():
        # The file wins: a stale value left in the shell mustn't hide it.
        os.environ[k] = v
    return found


def quote(value):
    """Quote a value when reading it back unquoted would change it."""
    if value == "" or re.search(r"[\s#]", value) or value[0] in QUOTES or value[-1] in QUOTES:
        return f'"{value}"'
    return value


def save_env(key, value):
    value = str(value).replace("\r", "").replace("\n", "")
    new, placed = f"{key}={quote(value)}", False
    lines = []
    for line in _read().splitlines():
        parsed = parse_line(line)
        if parsed and parsed[0] == key:
            if not placed:
                lines.append(new)           # keep the key where it was
                placed = True
            continue                        # and drop any later duplicate of it
        lines.append(line)
    if not placed:
        lines.append(new)
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[key] = value


PANOPTO_LINK = re.compile(r"https?://([^/\s]+)/Panopto/", re.I)


def panopto_host():
    """Your university's Panopto server from PANOPTO_HOST, e.g. yourschool.cloud.panopto.eu."""
    host = (os.environ.get("PANOPTO_HOST") or "").strip()
    return re.sub(r"^https?://|/.*$", "", host)


def remember_panopto_host(url):
    """Take the host from the first lecture link anyone pastes, so it never has to be typed in."""
    if not panopto_host() and (m := PANOPTO_LINK.match(url or "")):
        save_env("PANOPTO_HOST", m[1])


def viewer_url(recording_id):
    host = panopto_host()
    return f"https://{host}/Panopto/Pages/Viewer.aspx?id={recording_id}" if host else ""
