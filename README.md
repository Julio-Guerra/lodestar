# Lodestar's website

What GitHub Pages publishes for this repository: the landing page, and the documentation under `docs/`. It lives on the `gh-pages` branch, apart from the plugin (`dev` and `main`), so installing the plugin doesn't copy it.

**What reaches `gh-pages` is online a minute later.** Open a pull request against it, let the checks pass, then merge. Describe only features that are already released.

| Where | What |
| --- | --- |
| `docs/index.html` | Every word of the landing page, the example session's included |
| `docs/site.js` | The sky and the session's playback, no text but a copy button's answers |
| `src/style.css` | Colours, sizes and type, compiled by Tailwind into `docs/style.css` |
| `docs/fonts/` | Mona Sans and Geist Mono, with their licences |
| `docs/preview.jpg`, `docs/icon.png` | What a chat shows beside a shared link, drawn by `preview.py` |
| `src/docs/` | The documentation's two hand-written pages, Overview and Limitations, with their diagrams as text |
| `src/zensical.toml`, `src/theme/`, `src/docs/extra.css` | The documentation's settings, and the little it changes in [Zensical](https://zensical.org)'s template |
| `docs/docs/` | The documentation, built by `docs.py`: never edit it by hand |
| `tests/` | What the site must keep doing |

## Change something

```bash
python3 -m http.server --directory docs   # see it at http://localhost:8000
python3 build.py                          # after a change of classes or of src/style.css
python3 docs.py                           # after a release, or a change of src/docs, src/theme or src/zensical.toml
python3 preview.py                        # after a change of the headline, the logo, the sky or the font
python3 tests/test_static.py              # the landing page's files
python3 tests/test_docs.py                # the documentation's words and files
python3 tests/test_browser.py             # plays the site in Chrome: about 13 minutes on a recent Mac, much longer on GitHub
```

You need Python 3.12 or later, and Google Chrome for `preview.py`, for the last test, and for `docs.py` when a diagram changes. `build.py` and `docs.py` download what they need once, checked against pinned checksums, to `~/.cache/lodestar-site`: Tailwind's own program (about 80 MB), Zensical (about 100 MB once installed) and Mermaid.

The documentation's Guide and Reference are `docs/guide.md` and `docs/reference.md` of `main`. After a release, run `git fetch origin main`, then `python3 docs.py`, and open a pull request with the result: until then, the checks fail.

The plugin's publishing rules hold here too: everything in English, no personal data (see `CONTRIBUTING.md` on `dev`). `AGENTS.md` says what to know before you change the site, for coding agents and people alike.
