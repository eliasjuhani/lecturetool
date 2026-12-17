# Development

[← README](../README.md)

## Tests

```powershell
.\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest
```

The tests run against a throwaway data folder and a stand-in model: nothing is downloaded or paid for. With
Node installed they also check that every page's scripts parse.

## How the code is laid out

| File | What it is |
|---|---|
| `app.py`, `ui/` | the control app: FastAPI and SQLite, with a front end in plain ES modules and no build step |
| `transcribe.py` | downloading a recording and transcribing it with Whisper |
| `notes.py` | writing the pages: the prompts, the model calls, the course knowledge, the library |
| `page.html` | the study page itself: layout, figures, simulations, questions |
| `materials.py` | slides and past exams, midterms, practice exams |
| `documents.py` | documents written from a course: learning diaries and anything else, with slide pages as pictures |
| `mlite.py` | the part of MATLAB lecture code uses, run in the reader's browser (Pyodide) |
| `publish.py` | [publishing](publishing.md) over SFTP or FTPS |
| `pricing.py` | model prices and DeepSeek's cheap hours |
| `login.py` | the Panopto session |
| `setup.ps1` | Windows setup |

## Updating

After pulling a new version, restart the app. If `page.html` changed, bring the pages you already have up to
date with `notes.py --rerender --out lectures` (no model calls), then publish.
