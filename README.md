# Lodestar's website

The page GitHub Pages publishes for this repository. It lives on the `gh-pages` branch, apart from the plugin (`dev` and `main`), so installing the plugin doesn't copy it.

**What reaches `gh-pages` is online a minute later.** Open a pull request against it, let the checks pass, then merge. Describe only features that are already released.

| Where | What |
| --- | --- |
| `docs/index.html` | Every word of the page, the example session's included |
| `docs/site.js` | The sky and the session's playback, no text |
| `src/style.css` | Colours, sizes and type, compiled by Tailwind into `docs/style.css` |
| `docs/fonts/` | Mona Sans and Geist Mono, with their licences |
| `tests/` | What the page must keep doing |

## Change something

```bash
python3 -m http.server --directory docs   # see it at http://localhost:8000
python3 build.py                          # after a change of classes or of src/style.css
python3 tests/test_static.py              # the files
python3 tests/test_browser.py             # plays the page in Chrome, five to ten minutes
```

You need Python 3.9 or later, and Google Chrome for the last one. `build.py` downloads Tailwind's own program once (about 80 MB, checked against a pinned checksum) to `~/.cache/lodestar-site`.

The plugin's publishing rules hold here too: everything in English, no personal data (see `CONTRIBUTING.md` on `dev`).
