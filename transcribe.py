"""Download a Panopto recording and transcribe it with Whisper on the GPU.

    python transcribe.py "https://yourschool.cloud.panopto.eu/Panopto/Pages/Viewer.aspx?id=..." --cookies cookies.txt
    python transcribe.py lecture.mp4 --language fi
    python transcribe.py URL --fetch-only        # just download it
    python transcribe.py --serve                 # stay running and take jobs from stdin (the app uses this)
    python transcribe.py --check                 # is the GPU set up?

Everything for one recording goes in runs/<panopto id>/: the downloaded file (source.*), its metadata
(info.json) and the transcript (full/batched.json, plus .txt and .srt copies).
"""
import argparse
import glob
import json
import os
import re
import sys
import sysconfig
import threading
import time
from pathlib import Path


def add_cuda_dlls():
    # On Windows the pip-installed cuBLAS and cuDNN live in site-packages/nvidia/*/bin, which isn't on
    # the DLL search path by default.
    if os.name != "nt":
        return
    for d in glob.glob(os.path.join(sysconfig.get_paths()["purelib"], "nvidia", "*", "bin")):
        os.add_dll_directory(d)
        os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]


add_cuda_dlls()
# The app reads our output line by line through a pipe. Without this Python buffers it in big chunks,
# and a job that is busy transcribing looks like it's still stuck on the download.
sys.stdout.reconfigure(line_buffering=True)

MODEL = "large-v3"
# 8-bit weights: on real lectures 0.5-0.8 % of words came out differently from float16 and it ran
# about 10 % slower, but it needs about 2 GB less video memory. On an 8 GB card that is the
# difference between a steady 40x real time and crawling whenever another program uses the GPU.
COMPUTE = "int8_float16"
BATCH = 8
SAMPLE_RATE = 16000
AUDIO_EXT = {".mp4", ".m4a", ".mp3", ".wav", ".webm", ".mkv", ".flac", ".ogg", ".aac", ".ts"}

# If a GPU run is still slower than real time after this many seconds, something is wrong. On an 8 GB
# card the usual cause is running out of video memory: Windows then quietly moves part of it into
# system RAM and everything gets about a thousand times slower instead of failing. A healthy run is
# 5-70x faster than real time.
STALL_AFTER = 300
STALL_EXIT = 75          # the app sees this exit code and tries again with a smaller batch
IDLE_EXIT = 300          # in --serve mode, give the GPU memory back after this long without work

# The course's own terms are passed to Whisper as hotwords so that e.g. "laskostuminen" comes out
# right. They go in front of every 30-second window it decodes, so a long list costs a lot: forty
# terms made transcription several times slower. About 120 characters is plenty.
HINT_CHARS = 120

# Whisper only looks at the first 30 seconds to guess the language, and lectures often start with
# small talk or a video clip. So we listen at eight spots spread across the recording instead.
LISTEN_AT = (0.08, 0.2, 0.32, 0.44, 0.56, 0.68, 0.8, 0.92)


# ---------- downloading ----------

def run_dir_for(source, out):
    """runs/<id>/ for a Panopto link (the app and notes.py look recordings up by that id), or
    runs/<file name>/ for a local file."""
    if Path(source).is_file():
        return Path(out) / Path(source).stem
    m = re.search(r"id=([a-f0-9-]{36})", source, re.I)
    return Path(out) / (m[1].lower() if m else re.sub(r"\W+", "_", source)[-40:])


def find_source(run_dir):
    found = [p for p in Path(run_dir).glob("source.*") if p.suffix in AUDIO_EXT]
    return found[0] if found else None


def fetch(url, run_dir, cookies=None, browser="firefox"):
    """Download the recording's audio (or the whole video when Panopto offers nothing smaller)
    and save its metadata. Does nothing if it's already there."""
    run_dir.mkdir(parents=True, exist_ok=True)
    if src := find_source(run_dir):
        return src
    import yt_dlp

    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(run_dir / "source.%(ext)s"),
        "noplaylist": True,
    }
    if cookies:
        opts["cookiefile"] = cookies
    else:
        opts["cookiesfrombrowser"] = tuple(browser.split(":", 1))
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    meta = {k: info.get(k) for k in ("id", "title", "duration", "uploader", "channel", "timestamp", "upload_date")}
    (run_dir / "info.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return find_source(run_dir)


def load_audio(src):
    """The recording as 16 kHz mono floats, decoded straight from the downloaded file. Whisper does
    its own normalising, so there's no need to write a WAV or level the volume first."""
    from faster_whisper.audio import decode_audio

    return decode_audio(str(src), sampling_rate=SAMPLE_RATE)


# ---------- the language ----------

def hear_language(model, audio):
    """Whisper's language guess for a minute of audio at each spot in LISTEN_AT:
    [(language, probability, {language: probability} for the top five)]."""
    span = SAMPLE_RATE * 60
    n = len(audio)
    starts = [0] if n <= span else sorted({int((n - span) * f) for f in LISTEN_AT})
    heard = []
    for start in starts:
        try:
            lang, p, probs = model.detect_language(audio=audio[start:start + span], vad_filter=True)
        except Exception:          # nobody talking in this stretch
            continue
        top = {l: float(q) for l, q in list(probs)[:5]} or {lang: float(p)}
        heard.append((lang, float(p), top))
    return heard


def vote(heard):
    """(language, share, stretches it came first in). Probabilities are added up, so a stretch
    Whisper is unsure about counts for less than one it's certain of."""
    total = {}
    for _, _, probs in heard:
        for lang, p in probs.items():
            total[lang] = total.get(lang, 0.0) + p
    if not total:
        return None, 0.0, 0
    lang = max(total, key=total.get)
    return lang, total[lang] / len(heard), sum(1 for top, _, _ in heard if top == lang)


def pick_language(asked, heard, name="", fixed=False):
    """Which language to transcribe in, plus a record of what we heard (saved with the transcript).

    Telling Whisper the wrong language doesn't just give a bad transcript: it translates the whole
    lecture into that language. So whatever we were asked is checked against what we heard:
    - fixed (set by hand for the course) wins, unless the recording is very clearly in another language;
    - asked (a hint) loses if most of the recording is plainly something else;
    - with nothing asked, we go with what most of the recording sounds like.
    """
    lang, share, tops = vote(heard)
    n = len(heard)
    said = f"{lang} {share:.0%}, first in {tops}/{n} stretches" if lang else "no speech found"
    record = {"language": lang, "share": round(share, 3), "top": tops, "stretches": n,
              "asked": asked or None, "fixed": bool(fixed and asked)}
    if fixed and asked:
        if lang and lang != asked and share >= 0.85 and tops * 4 >= n * 3:
            print(f"[{name}] language: {lang}. The course is set to {asked!r}, but this recording is clearly "
                  f"{lang!r} ({said}), so it's transcribed as spoken.")
            return lang, record
        print(f"[{name}] language: {asked} (set for the course; heard {said})")
        return asked, record
    if asked:
        if lang and lang != asked and share >= 0.6 and tops * 2 >= n:
            print(f"[{name}] asked for {asked!r}, but the recording is {lang!r} ({said}), using {lang!r}")
            return lang, record
        print(f"[{name}] language: {asked} (heard {said})")
        return asked, record
    if lang and share >= 0.4:
        print(f"[{name}] language: {lang} (heard {said})")
        return lang, record
    print(f"[{name}] language: left to Whisper (heard {said})")
    return None, record


def course_language(run_dir, table_file):
    """What the app knows about this recording's course: {"lang", "course", "fixed", "vocab"}, found
    by its Panopto folder or by a course code in the folder name or title. None if nothing matches."""
    try:
        table = json.loads(Path(table_file).read_text(encoding="utf-8"))
        info = json.loads((Path(run_dir) / "info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    folder = str(info.get("channel") or "").strip().lower()
    if folder and folder in (table.get("folders") or {}):
        return table["folders"][folder]
    text = f"{info.get('channel') or ''} {info.get('title') or ''}".upper()
    for code, found in (table.get("codes") or {}).items():
        if re.search(r"(?<![A-Z0-9])" + re.escape(code.upper()) + r"(?![A-Z0-9])", text):
            return found
    return None


def hint(terms):
    """The course's terms as one hotword string, cut to HINT_CHARS."""
    out = ""
    for t in terms or []:
        nxt = f"{out}, {t}" if out else t
        if len(nxt) > HINT_CHARS:
            break
        out = nxt
    return out or None


# ---------- transcribing ----------

def srt_time(t):
    ms = round(t * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def watch_speed(done, began, stop):
    """Kill the process if the GPU has slowed to a crawl (see STALL_AFTER). Runs in a thread."""
    while not stop.wait(10):
        took = time.perf_counter() - began
        if took > STALL_AFTER and done[0] < took:
            print(f"\nSTALLED: {done[0]:.0f} s of audio in {took:.0f} s, slower than real time "
                  "(the GPU is probably out of memory)", flush=True)
            os._exit(STALL_EXIT)


class Transcriber:
    """Holds the Whisper model, so that in --serve mode it's loaded once instead of once per lecture."""

    def __init__(self, device="cuda", compute=COMPUTE, model=MODEL):
        self.device = device
        self.compute = compute if device == "cuda" else "int8"
        self.model_name = model
        self.model = None
        self.load_s = 0.0

    def load(self):
        if self.model is None:
            from faster_whisper import WhisperModel

            t0 = time.perf_counter()
            self.model = WhisperModel(self.model_name, device=self.device, compute_type=self.compute)
            self.load_s = round(time.perf_counter() - t0, 1)
        return self.model

    def run(self, run_dir, language=None, fixed=False, course_languages=None, force=False, batch=BATCH, src=None):
        """Transcribe runs/<id>/source.* into runs/<id>/full/batched.json and return the result."""
        run_dir = Path(run_dir)
        out = run_dir / "full"
        out.mkdir(parents=True, exist_ok=True)
        result_file = out / "batched.json"
        if result_file.exists() and not force:
            print(f"[{run_dir.name}] already transcribed")
            return json.loads(result_file.read_text(encoding="utf-8"))
        src = src or find_source(run_dir)
        if not src:
            raise RuntimeError(f"nothing downloaded in {run_dir}")

        found = course_language(run_dir, course_languages) if course_languages else None
        if found and found.get("lang") and not fixed:
            # what the app knows about the course beats the language picked when the link was added
            language, fixed = found["lang"], bool(found.get("fixed"))
            print(f"course {found.get('course') or '?'}: its lectures are in {language}"
                  + (" (set by hand)" if fixed else ""))
        vocab = hint((found or {}).get("vocab"))
        if vocab:
            print(f"listening for {vocab.count(',') + 1} of the course's own terms")

        audio = load_audio(src)
        duration = len(audio) / SAMPLE_RATE
        print(f"[batched] {self.model_name} {self.compute} beam=5 batch={batch or '-'}")
        model = self.load()

        done, stop = [0.0], threading.Event()
        if self.device == "cuda":
            threading.Thread(target=watch_speed, args=(done, time.perf_counter(), stop), daemon=True).start()
        try:
            language, heard = pick_language(language, hear_language(model, audio), "batched", fixed)
            kw = dict(language=language, beam_size=5, vad_filter=True,
                      condition_on_previous_text=False, hotwords=vocab)
            engine = model
            if batch:
                from faster_whisper import BatchedInferencePipeline

                engine, kw["batch_size"] = BatchedInferencePipeline(model), batch
            t0 = time.perf_counter()
            gen, info = engine.transcribe(audio, **kw)
            segments = []
            for s in gen:
                segments.append(s)
                done[0] = s.end
                print(f"\r  {min(s.end / duration, 1):6.1%}", end="", flush=True)
            took = time.perf_counter() - t0
            print()
        finally:
            stop.set()
        del audio

        text = "\n".join(s.text.strip() for s in segments)
        result = {
            "name": "batched",
            "model": self.model_name,
            "compute": self.compute,
            "batch": batch,
            "language": info.language,
            "language_prob": round(info.language_probability, 3),
            "heard": heard,
            "load_s": self.load_s,
            "transcribe_s": round(took, 1),
            "realtime_x": round(duration / max(took, 0.1), 1),
            "suspicious_segments": sum(s.compression_ratio > 2.4 or s.avg_logprob < -1 for s in segments),
            "text": text,
            "segments": [
                {"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip(),
                 "avg_logprob": round(s.avg_logprob, 3), "compression_ratio": round(s.compression_ratio, 2),
                 "no_speech_prob": round(s.no_speech_prob, 3)}
                for s in segments
            ],
        }
        (out / "batched.txt").write_text(text, encoding="utf-8")
        (out / "batched.srt").write_text(
            "\n".join(f"{i}\n{srt_time(s.start)} --> {srt_time(s.end)}\n{s.text.strip()}\n"
                      for i, s in enumerate(segments, 1)), encoding="utf-8")
        tmp = result_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, result_file)
        print(f"{duration / 60:.1f} min of audio in {took:.0f} s ({result['realtime_x']}x real time)")
        print(f"Outputs in {out}")
        return result


def serve(transcriber):
    """Take jobs as JSON lines on stdin until it's closed or nothing has come for IDLE_EXIT seconds.

    A job: {"run_dir", "language", "fixed", "course_languages", "force", "batch"}. Each one ends with
    a "done <run_dir>" or "failed <run_dir>: <why>" line. A stalled GPU ends the whole process
    (exit code STALL_EXIT), because the model's memory is in a bad state by then anyway.

    Stdin is read only between jobs, never while one runs. On Windows a read left waiting on the
    pipe stops numpy's and CUDA's DLLs from loading, and the job then hangs without a word.
    """
    waiting, guard = [time.time()], threading.Lock()     # since when we've waited for a job; None in one

    def idle():
        # A read from a pipe can't time out on Windows, so this thread ends an idle process.
        while True:
            time.sleep(5)
            with guard:
                if waiting[0] is not None and time.time() - waiting[0] > IDLE_EXIT:
                    print("idle, exiting", flush=True)
                    os._exit(0)

    threading.Thread(target=idle, daemon=True).start()
    print("ready")
    while True:
        line = sys.stdin.readline()
        with guard:
            waiting[0] = None
        if not line:
            return
        try:
            serve_one(transcriber, line)
        finally:
            with guard:
                waiting[0] = time.time()


def serve_one(transcriber, line):
    if not line.strip():
        return
    try:
        job = json.loads(line)
        run_dir = job["run_dir"]
    except (ValueError, KeyError) as e:
        print(f"failed ?: bad job ({e})")
        return
    try:
        transcriber.run(run_dir, job.get("language"), bool(job.get("fixed")), job.get("course_languages"),
                        bool(job.get("force")), job.get("batch", BATCH))
        print(f"done {run_dir}")
    except Exception as e:
        print(f"failed {run_dir}: {type(e).__name__}: {e}")


def check():
    import ctranslate2

    n = ctranslate2.get_cuda_device_count()
    print("CUDA devices:", n)
    if not n:
        return
    import numpy as np
    from faster_whisper import WhisperModel

    model = WhisperModel("tiny", device="cuda", compute_type="float16")
    list(model.transcribe(np.zeros(32000, dtype=np.float32), vad_filter=False)[0])
    print("GPU inference OK (cuBLAS and cuDNN load fine)")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("source", nargs="?", help="a Panopto viewer link or a local audio/video file")
    p.add_argument("--language", help="fi, en, sv... (default: listen and decide)")
    p.add_argument("--language-fixed", action="store_true",
                   help="use --language unless the recording is very clearly in another one")
    p.add_argument("--course-languages", help="the app's table of course languages and terms")
    p.add_argument("--cookies", help="a cookies.txt export (default: read them from --browser)")
    p.add_argument("--browser", default="firefox", help="where to read cookies from, e.g. firefox or firefox:<profile>")
    p.add_argument("--out", default="runs")
    p.add_argument("--device", default="cuda", choices=["cuda", "cpu"])
    p.add_argument("--compute", default=COMPUTE, help="float16, int8_float16, ...")
    p.add_argument("--model", default=MODEL, help="a Whisper size or a CTranslate2 model folder")
    p.add_argument("--batch", type=int, default=BATCH, help="0 = unbatched")
    p.add_argument("--force", action="store_true", help="transcribe again even if there's a transcript")
    p.add_argument("--fetch-only", action="store_true", help="download, don't transcribe")
    p.add_argument("--serve", action="store_true", help="take jobs from stdin (used by the app)")
    p.add_argument("--check", action="store_true", help="check that the GPU works")
    args = p.parse_args()

    if args.check:
        return check()
    transcriber = Transcriber(args.device, args.compute, args.model)
    if args.serve:
        return serve(transcriber)
    if not args.source:
        p.error("give a Panopto link or a file")

    run_dir = run_dir_for(args.source, args.out)
    run_dir.mkdir(parents=True, exist_ok=True)
    local = Path(args.source) if Path(args.source).is_file() else None
    if not local:
        fetch(args.source, run_dir, args.cookies, args.browser)
    if args.fetch_only:
        info = run_dir / "info.json"
        if info.exists():
            print(f"title: {json.loads(info.read_text(encoding='utf-8')).get('title') or ''}")
        print(f"Downloaded to {run_dir}")
        return
    transcriber.run(run_dir, args.language, args.language_fixed, args.course_languages, args.force, args.batch, local)


if __name__ == "__main__":
    main()
