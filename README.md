<h1 align="center">Luennot</h1>

<p align="center">Recorded university lectures, turned into interactive study pages on your own computer.</p>

<p align="center">
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="Windows 10 and 11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6">
  <img alt="NVIDIA GPU" src="https://img.shields.io/badge/GPU-NVIDIA%20CUDA-76B900">
  <img alt="MIT license" src="https://img.shields.io/badge/license-MIT-555">
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lecture-demo-dark.png">
  <img src="docs/images/lecture-demo.png" alt="A lecture page: a numbered step beside an interactive sampling figure">
</picture>

Paste a Panopto link. Luennot downloads the recording with your own login, transcribes it locally with
Whisper, and has a language model write a textbook-style page from the transcript and the course slides. A
second call checks the page against the recording. As a course goes on, its lectures add up to revision pages,
practice exams and anything else you ask for.

The app's interface is in Finnish (*luennot* means "lectures"). Study pages are written in the language the
lecture was given in.

## What it makes

<table>
  <tr>
    <td width="50%"><img src="docs/images/lecture-check.png" alt="A question after a wrong answer"><br><sub>Questions where each wrong answer explains its mistake.</sub></td>
    <td width="50%"><img src="docs/images/lecture-code.png" alt="Runnable code beside a chart"><br><sub>Code in the course's language that runs in the page.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/app-course.png" alt="A course page in the app"><br><sub>A course: its lectures, its material, what has been written from it.</sub></td>
    <td width="50%"><img src="docs/images/revision-summary.png" alt="A printable revision summary"><br><sub>A midterm revision with a printable summary.</sub></td>
  </tr>
</table>

- Lecture pages of 18–24 steps with numbered figures and equations, simulations with sliders, and figures taken
  from the slides.
- MATLAB and Python examples run in the browser, with nothing installed.
- Steps the recording doesn't support are flagged with a timestamp to check.
- From any range of lectures: midterm revisions, practice exams in the course's own question types, learning
  diaries, or a free-form request.
- Static HTML you can open locally or publish to your own web space.

## Requirements

- Windows 10 or 11 and an NVIDIA GPU with 8 GB of memory
- A Panopto login at your university
- A DeepSeek or Anthropic API key, or a Claude Pro/Max subscription with Claude Code installed

## Getting started

Clone or download this repository, then in PowerShell from its folder:

```powershell
powershell -ExecutionPolicy Bypass -File setup.ps1    # Python 3.12, ffmpeg, packages, GPU check
.\.venv\Scripts\python -m playwright install firefox
copy .env.example .env                                # then set PANOPTO_HOST in it
.\.venv\Scripts\python login.py                       # log in to Panopto once
.\.venv\Scripts\python app.py                         # or double-click Luennot.bat
```

Open <http://localhost:8000>, add your API key under **Asetukset → Tekoäly & avaimet**, and paste lecture
links under **Lisää luentoja**. Recordings are transcribed right away. Writing waits until you press
**Kirjoita** on the course page, so slides you add in the meantime are used.

If you leave `PANOPTO_HOST` empty, the app takes it from the first lecture link you paste.

## Models

| Provider | Models | Paid from |
|---|---|---|
| DeepSeek (default) | `deepseek-flash`, `deepseek-v4-pro` | API credit, half price off-peak |
| Anthropic API | `claude-sonnet-5-5`, `claude-opus-5-5`, `claude-fable-5-2`, `claude-haiku-5-5` | API credit |
| Claude Code | Sonnet or Opus, through the CLI you're signed in to | Pro/Max subscription |

A lecture takes three model calls (page, fact-check, course notes), and every call's cost is logged.

## Configuration

Settings live in `.env` next to the scripts. The app writes the API keys there itself.

| Variable | Purpose |
|---|---|
| `PANOPTO_HOST` | Your university's Panopto server, e.g. `yourschool.cloud.panopto.eu` |
| `DEEPSEEK_API_KEY`, `ANTHROPIC_API_KEY` | Model providers |
| `LUENNOT_HOME` | Where data is kept (default: next to the scripts) |
| `LUENNOT_PORT` | The app's port (default 8000) |

Publishing variables are in [docs/publishing.md](docs/publishing.md).

## Documentation

- [User guide](docs/guide.md): study pages, courses, exams, settings, where data is kept
- [Command line](docs/cli.md): everything the app runs, as commands
- [Publishing](docs/publishing.md): uploading pages to your own site over SFTP or FTPS
- [Development](docs/development.md): tests and code layout

## Fair use

Use it only for courses you're enrolled in. Recordings belong to the lecturers, so keep transcripts private and
publish pages only somewhere unlisted.

## License

[MIT](LICENSE)
