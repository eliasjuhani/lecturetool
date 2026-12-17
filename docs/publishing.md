# Publishing to your own site

[← README](../README.md)

The pages are static HTML, so any web space works. Add yours to `.env`:

```ini
SITE_HOST=ssh.example-host.com     # the SFTP server
SITE_USER=u1234567
SITE_PASS=...                      # or SITE_KEY=C:\Users\<you>\.ssh\id_ed25519
SITE_PORT=22
SITE_PATH=/l-7f3k9x2q              # a folder under your web root
SITE_URL_HOST=example.com          # where the pages are read from
SITE_URL_PATH=/l-7f3k9x2q
```

1. Run `publish.py --test`. It connects and lists your home folder and the usual web roots: the one holding
   your site's `index.html` is the right parent for `SITE_PATH`.
2. Press **Julkaise** in the app, or run `publish.py`.

- **Only what changed** is uploaded each time. For hosts without SSH, use `SITE_PROTOCOL=ftps`.
- **`--prune`** removes pages you've deleted locally, and only files it uploaded itself.
- **Host keys.** The server's SSH key is trusted the first time and kept in `.known_hosts`. If the server ever
  answers with a different key, publishing stops instead of sending your password to whoever answered.
- **Private data stays private.** Course knowledge, slides, past exams and model replies are never uploaded.
- **Keep it unlisted.** Pick an unguessable folder name for `SITE_PATH` and don't link to it. The pages carry
  `noindex`, but an unlisted address is what actually keeps them private.
