"""Upload the finished lecture pages to your own server over SFTP.

Put these in .env (the app writes the key there too):

    SITE_HOST=ssh.example-host.com
    SITE_USER=u1234567
    SITE_PASS=...            # or SITE_KEY=C:\\Users\\<you>\\.ssh\\id_ed25519 for SFTP
    SITE_PATH=/l-7f3k9x2q    # an unlisted folder under the web root
    SITE_PROTOCOL=sftp       # sftp (default) or ftps for hosts without SSH
    SITE_PORT=22             # 21 for ftps

    python publish.py            # upload what changed
    python publish.py --all      # upload everything again
    python publish.py --prune    # also delete files it uploaded that are gone here
    python publish.py --test     # just connect and show what is on the server

The server's SSH key is trusted the first time it is seen and kept in .known_hosts beside the
scripts; if it ever changes, publishing stops instead of sending your password to whoever
answered. --test shows the key's fingerprint and asks before trusting a new one.
"""
import argparse, base64, hashlib, json, os, shutil, sys
from pathlib import Path

from env import load_env

load_env()

HERE = Path(__file__).parent
HOME = Path(os.environ.get("LUENNOT_HOME") or HERE)
LECTURES = HOME / "lectures"
# What was uploaded where. It describes lectures/, so it lives there (and out of git).
MANIFEST = LECTURES / ".published.json"
OLD_MANIFEST = HERE / ".published.json"
KNOWN_HOSTS = HERE / ".known_hosts"


def sha1(path):
    return hashlib.sha1(path.read_bytes()).hexdigest()[:16]


def protocol():
    return (os.environ.get("SITE_PROTOCOL") or "sftp").lower()


class Ftps:
    """Same three calls as the SFTP client, over FTP with TLS."""

    def __init__(self, host, user, password, port):
        import ssl
        from ftplib import FTP_TLS

        # FTP_TLS on its own doesn't check the certificate at all. SITE_TLS_VERIFY=0 is the escape hatch
        # for a host whose certificate doesn't match its name.
        verify = (os.environ.get("SITE_TLS_VERIFY") or "1") != "0"
        context = ssl.create_default_context() if verify else ssl._create_unverified_context()
        self.ftp = FTP_TLS(context=context)
        self.ftp.connect(host, port or 21, timeout=25)
        self.ftp.login(user, password)
        self.ftp.prot_p()

    def stat(self, path):
        here = self.ftp.pwd()
        try:
            self.ftp.cwd(path)
        except Exception as e:
            raise IOError(str(e))
        finally:
            self.ftp.cwd(here)

    def mkdir(self, path):
        self.ftp.mkd(path)

    def put(self, local, remote):
        with open(local, "rb") as f:
            self.ftp.storbinary("STOR " + remote, f)

    def listdir(self, path):
        return self.ftp.nlst(path)

    def remove(self, path):
        self.ftp.delete(path)

    def close(self):
        try:
            self.ftp.quit()
        except Exception:
            self.ftp.close()


def fingerprint(key):
    """SHA256:… as `ssh-keygen -lf` shows it, so it can be compared with what the host publishes."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


def host_key_policy(ask):
    """Trust a server's key the first time it is seen (asking first when there is someone to ask),
    remember it in .known_hosts, and let paramiko refuse the connection if it ever changes."""
    import paramiko

    class TrustOnFirstUse(paramiko.MissingHostKeyPolicy):
        def missing_host_key(self, client, hostname, key):
            fp = fingerprint(key)
            if ask:
                print(f"{hostname} is new here. Its {key.get_name()} key is {fp}")
                if input("Trust it and remember it? [y/N] ").strip().lower() not in ("y", "yes", "k", "kyllä"):
                    raise paramiko.SSHException(f"{hostname}: key not trusted")
            else:
                print(f"trusting {hostname} on first use: {key.get_name()} {fp}")
            client.get_host_keys().add(hostname, key.get_name(), key)
            client.save_host_keys(str(KNOWN_HOSTS))

    return TrustOnFirstUse()


def connect(ask=False):
    host, user = os.environ.get("SITE_HOST"), os.environ.get("SITE_USER")
    remote = os.environ.get("SITE_PATH")
    if not (host and user and remote):
        sys.exit("error: set SITE_HOST, SITE_USER and SITE_PATH in .env")
    if protocol() == "ftps":
        client = Ftps(host, user, os.environ.get("SITE_PASS"), int(os.environ.get("SITE_PORT", 21)))
        return client, client, remote.rstrip("/")
    return connect_sftp(host, user, remote, ask)


def connect_sftp(host, user, remote, ask=False):
    try:
        import paramiko
    except ModuleNotFoundError:
        sys.exit("error: paramiko is missing from this venv — run:\n"
                 "    .\\.venv\\Scripts\\pip install paramiko\n"
                 "(a plain `pip install` goes to your system Python, not the venv)")

    client = paramiko.SSHClient()
    client.load_system_host_keys()
    if KNOWN_HOSTS.exists():
        client.load_host_keys(str(KNOWN_HOSTS))
    client.set_missing_host_key_policy(host_key_policy(ask))
    kw = {"hostname": host, "username": user, "port": int(os.environ.get("SITE_PORT", 22)), "timeout": 25}
    if key := os.environ.get("SITE_KEY"):
        kw["key_filename"] = key
    else:
        kw["password"] = os.environ.get("SITE_PASS")
    try:
        client.connect(**kw)
    except paramiko.BadHostKeyException as e:
        sys.exit(f"error: {host} answered with a different key than the one trusted before "
                 f"({fingerprint(e.key)}). If the host really changed its key, delete its line from "
                 f"{KNOWN_HOSTS.name} and run  python publish.py --test  to trust the new one.")
    return client, client.open_sftp(), remote.rstrip("/")


def ensure_dir(sftp, remote):
    parts, path = remote.strip("/").split("/"), ""
    for part in parts:
        path += "/" + part
        try:
            sftp.stat(path)
        except IOError:
            sftp.mkdir(path)


def target():
    """The manifest remembers uploads per destination, so a new host or folder starts empty."""
    return f"{os.environ.get('SITE_HOST', '')}:{(os.environ.get('SITE_PATH') or '').rstrip('/')}"


def load_manifest():
    """{"version": 2, "targets": {"host:path": {"relative/path": digest}}}"""
    if not MANIFEST.exists() and OLD_MANIFEST.exists():
        # This file used to sit next to the scripts; carry the record of what's on the server over.
        LECTURES.mkdir(parents=True, exist_ok=True)
        shutil.copy2(OLD_MANIFEST, MANIFEST)
    try:
        data = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    except ValueError:
        data = {}
    if data.get("version") == 2 and isinstance(data.get("targets"), dict):
        return data
    # The old flat {name: digest} file only ever described the one site it was used with.
    flat = {k: v for k, v in data.items() if isinstance(v, str)}
    return {"version": 2, "targets": {target(): flat} if flat else {}}


def local_files(with_json):
    """Everything that belongs on the site, as paths relative to lectures/.

    The pages (lecture, index, review-, exam-, glossary-) sit at the top level, vendor/ holds
    KaTeX and the fonts the formulas need, fig/ the slide and book figures the pages show, and library.json tells each lecture its course and the
    next lecture. courses/ is the private knowledge base and never goes, and neither do the
    dot-files (.published.json, .regen/)."""
    found = sorted(f for f in LECTURES.glob("*.html") if not f.name.startswith("."))
    if with_json:
        found += sorted(f for f in LECTURES.glob("*.json") if not f.name.startswith(".") and f.name != "library.json")
    vendor, figs = LECTURES / "vendor", LECTURES / "fig"
    assets = sorted(f for f in vendor.rglob("*") if f.is_file()) if vendor.is_dir() else []
    # The figures pages show from their course's slides and book (copied there when a page is written).
    assets += sorted(f for f in figs.glob("*.webp") if f.is_file()) if figs.is_dir() else []
    library = [LECTURES / "library.json"] if (LECTURES / "library.json").is_file() else []
    # vendor/ first and the index last, so no page goes live before what it links to.
    pages = [f for f in found if f.name != "index.html"] + library + [f for f in found if f.name == "index.html"]
    return [(f.relative_to(LECTURES).as_posix(), f) for f in assets + pages]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--all", action="store_true", help="ignore the manifest and upload everything")
    p.add_argument("--prune", action="store_true",
                   help="delete remote files this script uploaded earlier that no longer exist here")
    p.add_argument("--with-json", action="store_true", help="also upload the page data files")
    p.add_argument("--test", action="store_true", help="connect, list the folder, upload nothing")
    args = p.parse_args()

    if args.test:
        client, sftp, remote = connect(ask=sys.stdin.isatty())
        print(f"connected to {os.environ['SITE_HOST']} over {protocol()} as {os.environ['SITE_USER']}")
        for probe in ("", "/", "/public_html", "/www", "/htdocs", remote):
            try:
                names = sorted(sftp.listdir(probe or "."))[:12]
                print(f"  {probe or '(home)'}: {', '.join(names) or '(empty)'}")
            except Exception as e:
                print(f"  {probe or '(home)'}: {str(e)[:70]}")
        sftp.close()
        if client is not sftp:
            client.close()
        return

    files = local_files(args.with_json)
    if not any("/" not in rel for rel, _ in files):
        sys.exit("error: no pages in lectures/ yet")

    manifest = load_manifest()
    client, sftp, remote = connect()
    done = manifest["targets"].setdefault(target(), {})
    ensure_dir(sftp, remote)
    made = {""}

    sent, kept, removed = [], 0, []
    try:
        for rel, f in files:
            digest = sha1(f)
            if not args.all and done.get(rel) == digest:
                kept += 1
                continue
            folder = rel.rpartition("/")[0]
            if folder not in made:
                ensure_dir(sftp, f"{remote}/{folder}")
                made.add(folder)
            sftp.put(str(f), f"{remote}/{rel}")
            done[rel] = digest
            sent.append(rel)
            print(f"sent {rel}")

        if args.prune:
            # Only files this script uploaded itself, and only once they're gone from disk here. Anything else
            # in the folder (an about.html, a page's .json uploaded earlier with --with-json whose page still
            # exists) is left alone.
            for rel in sorted(done):
                if rel.startswith("courses/") or (LECTURES / rel).is_file():
                    continue
                try:
                    sftp.remove(f"{remote}/{rel}")
                    removed.append(rel)
                    print(f"removed {rel}")
                except IOError:
                    pass                    # already gone on the server
                done.pop(rel, None)
    finally:
        LECTURES.mkdir(parents=True, exist_ok=True)
        MANIFEST.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        sftp.close()
        if client is not sftp:
            client.close()
    print(f"published: {len(sent)} sent, {kept} unchanged, {len(removed)} removed")
    # SITE_HOST is the SFTP server, which is rarely the address the site is served from.
    site = os.environ.get("SITE_URL_HOST") or os.environ["SITE_HOST"]
    path = os.environ.get("SITE_URL_PATH", "")
    print(f"url: https://{site}{path}/index.html" if path else "open your unlisted folder's index.html")


if __name__ == "__main__":
    main()
