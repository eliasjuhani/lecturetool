# User guide

[← README](../README.md)

- [The study pages](#the-study-pages)
- [The queue](#the-queue)
- [Courses](#courses)
- [Exams and practice exams](#exams-and-practice-exams)
- [Models and costs](#models-and-costs)
- [Settings](#settings)
- [Where your data lives](#where-your-data-lives)

## The study pages

Each lecture becomes a walkthrough of about 18–24 steps in sections, one idea per screen.

- **Numbered like a textbook.** Sections, figures, equations, code listings and questions are numbered: 2.3,
  Figure 2.1, (2.1). Each step opens with a line on why it comes next.
- **Figures from the lecture's own numbers:** plots, bar charts, scatter plots, flow charts and drawn diagrams
  (circuits, free-body sketches, 175 icons for real things). A section can pin one figure beside its steps
  and light up the part each step is about.
- **Each section teaches like an interactive course**: an everyday hook, then something to try before it is
  named, a question to predict the result, the term and formula, a worked example with the lecture's numbers,
  and numbers to work out yourself.
- **Simulations** run in the page with sliders: any formula as a live graph (a filter's response as N changes,
  a window, a distribution), sampling, gradient descent, or any differential equation (solved with RK4, parsed
  and never passed to `eval`). A **goal** says what to make happen, and turns green when you do. Until then
  the forward button reads **Ohita kokeilu** (skip the try) instead of **Jatka**.
- **Figures from the slides and the book** are shown as the lecturer drew them, credited with the page.
- **Code in the course's own language and libraries**, when the course programs. **Run** executes it on the
  page, in the browser of whatever device the page is open on, with nothing installed. Python runs with NumPy,
  SciPy and Matplotlib (they load on the first run; plots are shown). MATLAB runs in a MATLAB-compatible subset
  written for these pages (`mlite.py`): the language, the common numeric, text and linear-algebra functions,
  signal processing (fft, filter, conv, freqz, fir1, windows) and plots. What it lacks, such as `butter` or
  `ode45`, it names; on the computer that runs the app, a button then runs the code in that computer's MATLAB or
  GNU Octave instead. **Edit** lets you change it first,
  and a **Your turn** task has a model solution behind a button. Its **checks** run with your code, the way MATLAB
  Grader checks a submission, and show which pass (✓) and which don't (✕, with why).
- **Questions**:
  - numbers to work out (**Tarkista**): a typical wrong number gets its own explanation of the slip, and a
    second miss offers the working one step at a time;
  - multiple choice, where each wrong option explains the thinking that leads to it;
  - recall questions you answer from memory and mark yourself;
  - worked problems with hints and a solution that opens a step at a time.

  The score counts your first try, and **Retry what I missed** replays only those.
- **Fact-check.** A step the transcript doesn't support is flagged, with the time to check in the recording.
- **Paper view.** Every lecture also reads as a condensed text with the same figures, a contents rail and links
  into the recording. Printing gives a clean PDF.
- **Dark mode**, a compact text size (**Aa**), a language picker for the buttons (**Auto / FI / EN**).
- **Keys:** ← → step, 1–9 answer, **T** paper ↔ steps, **C** contents, **J/K** next or previous section in
  the paper.
- **On a phone,** figures come first and never scroll inside themselves. A laptop window down to 860 px wide
  keeps text and figure side by side.

<table>
  <tr>
    <td width="50%"><img src="images/lecture-formulas.png" alt="A worked example with numbered equations"><br>
      <sub>A worked example with numbered equations and a memory hook.</sub></td>
    <td width="50%"><img src="images/lecture-plot.png" alt="A plot and a fact-check note"><br>
      <sub>A plot from the lecture's numbers; the red note is the fact-check.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="images/lecture-paper.png" alt="The Paper view"><br><sub>The Paper view.</sub></td>
    <td width="50%"><img src="images/phone.png" alt="Three steps on a phone"><br><sub>On a phone.</sub></td>
  </tr>
</table>

**The library** (`lectures/index.html`) shows one book per course with lectures as numbered chapters.

- **Courses** are tabs along the top, named after their Panopto folders. The one you pick fills the page: its
  revisions, review and glossary, then its lectures, with a tick for each one done and the one you're in the
  middle of ringed. The library remembers the course you had open.
- **Search** lists what matches from every course at once.
- **Continue** takes you back to where you left off; each lecture shows its progress.
- A course's **Kertaa väärin menneet** (review missed questions) page collects the questions you got wrong. A question leaves it once you've
  answered it right on two different days.
- A course's **Concepts** page is a searchable glossary of everything the course has taught.
- Progress is kept in the browser, so each device and each address (this computer, the published site) has its own.

## A course's page

The app runs at <http://localhost:8000>. Each course has a tab along the top (the most active ones first, the
rest under **Muut kurssit**), and its page holds everything about it.

<img src="images/app-course.png" alt="A course page: its lectures, what has been written from it, and its material">

- **Adding lectures.** **Lisää luentoja** takes one or more Panopto links. They start downloading and
  transcribing at once, and the dialog says which ones were already added. Pick a course there, or let the app
  work it out from the Panopto folder.
- **Writing waits for you.** A transcribed lecture shows as **Kirjoittamatta** (not written) until you press
  **Kirjoita** on its course page. Add the week's slides and assignments first and they're used in the page.
  If you'd rather have every lecture written as soon as it's transcribed, switch on **Kirjoita uudet luennot
  heti** in the settings.
- **Every lecture in one table**, written ones and those on their way, each saying in words what's happening:
  *Ladataan 40 %*, *Kuunnellaan*, *Kirjoitusjonossa*, or what went wrong with a **Yritä uudelleen** link.
- **A lecture's menu (⋯):** open it, write or open its reading text (**Kirjoita lukuteksti**), translate an
  English lecture into Finnish (**Käännä suomeksi**), write it again with what the course has learned since
  (**Kirjoita uudelleen**), download and transcribe it again (**Kuuntele uudelleen**), or see its details and
  log. Peru in a rewrite's details puts the old page back exactly as it was.
- **Which course.** The course comes from the Panopto folder, the folder's name or the title, never from a
  lecture hall (`LS104`). When nothing names one, a banner asks once, and the answer is remembered for that folder.
- **A new course** opens with a setup card: add its material, say what it works in (e.g. *MATLAB* or
  *Python: NumPy*), then **Kirjoita**. Its first lectures are written once, with the material that fits each.
- **Kurssin aineisto** takes PDFs with a text layer: slides, the course book, exercises, assignments, past
  exams and cheat sheets.
  - The file name says what it is (*kalvot/slides*, *kurssikirja/textbook*, *tentti/exam*, *harjoitus/exercise*);
    the **⋯** menu changes it.
  - Slides are linked to their lectures by the words they share. **Mihin luentoihin kalvot kuuluvat** corrects the
    links with page ranges. A lecture's slides give its page the exact formulas and terms, and their pages can be
    used as pictures in anything written from the course.
  - The book, exercises and other material aren't linked: when a lecture is written, their pages most like it go
    to the model with it, and it uses what fits.
- **Kurssin asetukset:** the name, what the course works in, the language its lectures are spoken in, its
  Panopto folders, and the actions for every lecture at once (write all again, find the slides' lectures again,
  rebuild the course knowledge).
- **Duplicates.** A lecture already added or already in the library is skipped, even under another link. A
  recording with the same title and length as another waits as a duplicate before it costs anything.
- **Language.** The transcriber listens at eight spots across the recording, so a Finnish question at the start
  can't turn an English lecture Finnish. Pages are always in the lecture's own language.
- **Limits.** A usage, rate or credit limit isn't a failure: the job waits for the reset (or a growing pause) and
  carries on by itself while the app runs, and a banner says when.
- **Disk.** A lecture's video and audio are deleted once its page is written, unless you keep them in the settings.

## Writing from a course

**Kirjoita kurssista** on the course page writes something new from the course: pick what, from which lectures
(**luennot X–Y**, a midterm's lectures, the newest one or all of them), with which material and instructions.

<img src="images/app-write.png" alt="Kirjoita kurssista: a midterm revision from chosen lectures">

- **Oppimispäiväkirja** (learning diary) and **Jotain muuta** (anything else) become documents. Paste the
  teacher's instructions or describe what you need ("a one-page summary of lectures 3–5", "answers to exercise
  4"), and tick the material to use. Where the instructions ask for your own experience, the draft leaves a
  bracketed spot for you instead of making something up.
- **Liitä tiedostoja** under the instructions attaches files to them: the assignment, the teacher's guidelines,
  a Word template (tyylipohja, .docx or .dotx), as PDF, Word or text, several at once. You can also drag them
  onto the box or paste them into it. They stay files, listed under the box; their text goes to the model
  beside your instructions, a template's headings and lists included, so the draft follows its structure.
  This works for revisions and practice exams too.

  <img src="images/app-doc.png" alt="A learning diary draft with the slide picker open">

  - **Muokkaa:** describe a change in your own words and it's made to the draft. **Kumoa viimeisin muutos**
    brings back the version before.
  - **Pictures** are slide pages from the chosen lectures. **Vaihda kuva** shows the slides as a row of
    thumbnails to pick from; **Poista kuva** takes it out. Neither asks the model.
  - **Valmis** opens the finished text as a clean page to copy, print or save as PDF.

## Exams and practice exams

- **Kertaus välikokeeseen** writes a revision page for a midterm (or, with every lecture ticked, the whole course).
  Pick the exam it's for (an existing midterm is updated; **Uusi koe** starts a new one), its lectures, its date,
  the past exams and cheat sheet to use, and how far it goes: **Tiivis** (about 10 steps and a two-page summary),
  **Normaali** (20–30 steps) or **Laaja** (32–40 steps, with derivations and a second worked example for each
  method).
  - **Ohjeet:** what you know about the exam, in your own words, e.g. *"Question 1 is always the derivation of
    the sampling theorem. Four calculations and one essay, 6 points each. The formula sheet is allowed."* A
    question you say will be asked is treated as certain: everything it needs is taught, and it (or one just like
    it) is worked through.
- **A cheat sheet or formula sheet** (upload it in **Materiaalit**; it is recognised by names like *lunttilappu*,
  *kaavakokoelma* or *formula sheet*, or set it to **Lunttilappu** by hand) changes how a revision is written: each
  formula in the sheet's own notation with where on the sheet it is, practice in using the sheet, and a list of
  what is *not* on it and has to be memorised.
- A midterm whose lectures were rewritten since it was written shows as *vanhentunut* (out of date).
- **Revision pages** put foundations first, work past exam problems through step by step, and add new ones.
  Each comes with a printable summary: formulas, concepts, an *I can…* checklist, pitfalls and practice
  problems with answers.
- **Harjoituskoe** writes a practice exam with model solutions, for the whole course or one midterm.
  - **Question types:** multiple choice, true/false, calculations, derivations, explain-and-compare and figure
    problems. The ones the course's past exams ask come ticked, and each option says where it was seen.
  - **Programming** is offered only in a language the course's own settings, exercises, exams or lectures name.
  - **Length:** **Lyhyt** (about 45 min), **Normaali** (2 h) or **Pitkä** (3 h).
  - **Ohjeet**, as above; the exam's own notes come along too.

<table>
  <tr>
    <td width="50%"><img src="images/revision-problem.png" alt="A past exam problem with its worked solution"><br>
      <sub>A past exam problem, with a hint and the worked solution open.</sub></td>
    <td width="50%"><img src="images/revision-summary.png" alt="A printable summary"><br>
      <sub>The printable summary.</sub></td>
  </tr>
</table>

## Models and costs

| Provider | Pick in **Asetukset** | Paid from | Notes |
|---|---|---|---|
| DeepSeek (default) | `deepseek-flash` (V4.1 Flash) or `deepseek-v4-pro` | API credit | Half price outside Mon–Fri 01:00–04:00 and 06:00–10:00 UTC. |
| Claude Code | **claude-code · sonnet** or **· opus** | Your Pro/Max subscription | Runs through the Claude Code CLI you're signed in to, so it shows as $0. Sonnet goes much further on the usage limits than Opus. |
| Anthropic API | `claude-sonnet-5-5`, `claude-opus-5-5`, `claude-fable-5-2`, `claude-haiku-5-5` | API credit | No cheap hours. Haiku costs more once a prompt passes 100k tokens. |

- **Calls.** A lecture takes three model calls: the page, the fact-check and the course knowledge update. Its
  reading text and a Finnish translation are one more each, written when you ask for them. A revision takes two
  (the page and its summary); a practice exam and a document take one.
- **Costs are kept.** Every call's cost goes into a ledger per stage that never shrinks. The top of
  **Asetukset** shows this month and all time. Prices are in `pricing.py`.
- **Lean Claude Code calls.** Each call has its own short system prompt, no tools, no MCP servers and capped
  thinking: a small call went from about 28,700 input tokens to under 1,000.
- **No paid reply is lost.** Each reply is saved to `lectures/raw/` before it's read. The reader repairs what
  breaks JSON in a long reply (LaTeX backslashes, a reply cut off part way). **Yritä** (retry) reuses the
  reply the last run got instead of paying again.
- **Long replies.** A reply has room for 300,000 tokens (128,000 with Claude Code).

## Settings

Keys and publishing settings go in `.env` beside the scripts. The app writes the keys there itself, and edits
you make by hand are picked up without a restart.

| Variable | For |
|---|---|
| `PANOPTO_HOST` | your university's Panopto server, e.g. `yourschool.cloud.panopto.eu`; taken from the first link you paste if unset |
| `DEEPSEEK_API_KEY`, `ANTHROPIC_API_KEY` | the model providers |
| `SITE_HOST`, `SITE_USER`, `SITE_PASS` or `SITE_KEY`, `SITE_PORT`, `SITE_PATH` | [publishing](publishing.md) |
| `SITE_PROTOCOL` | `sftp` (default) or `ftps` |
| `SITE_TLS_VERIFY` | `0` to accept an FTPS certificate that doesn't match the host name |
| `SITE_URL_HOST`, `SITE_URL_PATH` | where the published pages are read from |
| `LUENNOT_HOME` | where the data goes (default: beside the scripts) |
| `LUENNOT_PORT` | the app's port (default 8000) |
| `NOTES_PARALLEL` | model calls at once within one lecture (default 4) |

Everything else is in **Asetukset**: what has been spent sits at the top, and a list on the left picks the section:

- **Tekoäly & avaimet**: the model (● marks the ones whose key or login is ready), the cheap-hours setting
  (DeepSeek only), how many lectures are written at once (**Rinnakkaisuus**, 1–4), the keys, and these switches:
  **Tarkista sivu tallenteesta** (the fact-check, about a third of a lecture's tokens), **Kirjoita lukuteksti heti**
  (otherwise it's written from the lecture's menu when you want it), **Kirjoita uudet luennot heti** (otherwise
  lectures wait for Kirjoita) and **Pysäytä kaikki** (nothing downloads or gets written until you continue);
- **Julkaisu & tallennus**: publishing on its own, the site, and whether to keep the videos;
- **Panopto-kansiot**: which course each Panopto folder holds.

**Aloita alusta** (start over) deletes every lecture, transcript and page. It keeps your settings, keys, course
names, the folder → course map, the spend history and (unless you choose otherwise) the slides and past exams.

## Where your data lives

Everything stays on your machine unless you publish it, and git ignores all of it.

| Where | What |
|---|---|
| `queue.db` | the queue, settings and the spend ledger |
| `runs/<id>/` | each recording's transcripts (the video and audio go once the page is written) |
| `lectures/` | the pages, the library and `vendor/`: what gets published |
| `lectures/courses/` | each course's knowledge base, slides and past exams; never published |
| `lectures/raw/` | every model reply as it came; never published |
| `logs/` | each job's log |
| `.env`, `cookies.txt`, `.browser/`, `.known_hosts` | keys, your Panopto session, the server's key |

Panopto logins expire. When a download is turned away, the queue holds the other downloads (writing goes
on) and shows **Kirjaudu uudelleen**: it opens a browser window on the lecture that failed, which closes by
itself as soon as Panopto lets that lecture play (at once, when the saved session still works). The held downloads then go on by themselves. Running
`login.py` by hand works too (`--refresh` renews it without a window while the saved session still works).
