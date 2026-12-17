# Command line

[← README](../README.md)

The app runs all of these for you; each also works on its own. On Windows run them as
`.\.venv\Scripts\python …`. The `notes.py` commands take `--out lectures`.

## Pages

| Command | What it does |
|---|---|
| `notes.py "runs\<id>\full"` | Write one lecture's page from its transcript. |
| `notes.py --rerender` | Rebuild every page's HTML from its saved JSON, e.g. after updating `page.html`. No model calls. |
| `notes.py --respread` | The same, and deal the right answers out across the options again. |
| `notes.py --reindex` | Rebuild the library, review and glossary pages. |
| `notes.py --paper` | Write reading texts for lectures without one. `--redo-paper` rewrites them all. |
| `notes.py --vendor` | Copy KaTeX and the fonts next to the pages, so they work offline. |

Options for writing a lecture:

| Option | Does |
|---|---|
| `--model` | Pick the model, e.g. `deepseek-flash`, `claude-code-sonnet` or `claude-opus-5-5`. |
| `--offpeak-only` | Wait for DeepSeek's cheap hours before each call. |
| `--no-verify` | Skip the fact-check. |
| `--no-paper` | Skip the reading text. |
| `--no-course` | Leave the course knowledge alone. |
| `--course-key CODE` | File the lecture under a course by hand. |

## Exams

| Command | What it does |
|---|---|
| `notes.py --exam CODE` | Write the course's revision. `--depth short\|normal\|deep` sets how far it goes. |
| `notes.py --exam CODE --lectures 1-6 --name "Välitentti 1"` | Save and write a midterm revision (`--date 2026-10-15` optional). |
| `notes.py --exam CODE --assessment vt1` | Rebuild a saved midterm. |
| `notes.py --exam CODE --practice new --types mcq,calc,code:matlab` | Write a practice exam. `--length short\|normal\|long`, and `--assessment vt1` for a midterm's. |
| `notes.py --exam CODE --practice k1` | Rebuild a practice exam made in the app. |

Question types: `mcq`, `truefalse`, `calc`, `derive`, `explain`, `figure`, and `code:<language>` (`matlab`,
`python`, `r`, `julia`, `c`, `cpp`, `java`, `javascript`, `sql`).

## Courses and materials

| Command | What it does |
|---|---|
| `notes.py --add-material CODE file.pdf` | Add a PDF to a course (`--kind exam` when the name doesn't say what it is). |
| `notes.py --materials CODE` | List a course's materials, their slide links and midterms. |
| `notes.py --link-slides CODE` | Suggest again which slides belong to which lecture. |
| `notes.py --courses` | List what each course knows. |
| `notes.py --refile` | Show where every page would be filed by today's rules. `--apply` saves it. |
| `notes.py --map-folder "<folder>" CODE` | Say which course a Panopto folder holds. |
| `notes.py --rebuild-course CODE` | Build a course's knowledge again from its own lectures. |

## Other tools

| Command | What it does |
|---|---|
| `publish.py` | [Publish](publishing.md) the pages. `--test` checks the connection, `--prune` removes deleted pages. |
| `transcribe.py <link or file>` | Download and transcribe one recording. `--fetch-only` just downloads; `--check` tests the GPU. |
| `login.py` | Log in to Panopto and save the session. `--refresh` renews it without a window; `--auto --check <lecture link>` (what the app's **Kirjaudu uudelleen** runs) opens a window that closes by itself as soon as Panopto hands that lecture over. |
