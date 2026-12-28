# Instructions for coding agents: Lodestar's website

This branch, `gh-pages`, is the website and nothing else. It shares no history with `dev` and `main`, where the plugin lives: never merge one into the other. `README.md` says where things are and how to build and test them; this file says what to know before you change them.

## Rules

- **What reaches this branch is online a minute later.** Work on a branch, open a pull request with `gh pr create --base gh-pages`, and never push here or merge without the maintainer's explicit go-ahead.
- **Describe released features only:** a visitor installs from `main`. Check a claim against the README there and `docs/limitations.md`, and promise no more than they do.
- **The plugin's publishing rules hold here** (`git show origin/dev:AGENTS.md`, sections 1 and 5): English only, no personal data, commits from a noreply address. No test checks that on this branch, so read your diff.
- **The words and the look are the maintainer's.** Show them the rendered page, on a laptop and a phone, before you polish or test it. Passing tests say nothing about whether it is beautiful.
- **Keep it light:** no web font service, no statistics, nothing loaded from elsewhere, no build when publishing, 500 KB at most for a visit. The landing page has no JavaScript library; the documentation has its template's own script and nothing more.

## How the landing page works

- `docs/index.html` holds every word, the session's lines and buttons included. `docs/site.js` moves what is there, and only adds a copy button's two answers.
- The night is one canvas behind the page. `draw()` depends on the scroll position alone, so scrolling back shows the same picture. `measure()` reads the layout, and runs again when the fonts arrive or the window changes size: a new measure belongs there.
- `js:` and `nojs:` in the classes are the page with and without its script. Without JavaScript, or in an older browser, everything must still read well.
- The rule for `wide` is written twice, in `src/style.css` and `docs/site.js`. Change both.
- **The logo is drawn in four places:** the header in `docs/index.html`, which the star of "How it works" reuses, the star in `docs/site.js`, `docs/icon.svg`, and its copy `src/docs/logo.svg`. Change all four, then run `python3 preview.py` and `python3 docs.py`.
- "How it works" (`#how`) is laid out by the room it has, counted in letters (`ring` and `beside` in `src/style.css`), so larger text gets the layout of a smaller screen.
- **Its figures are the study's:** `test_static.py` compares each with the table in `docs/research/behaviour-intents.md` on `main`. A new figure needs its row in `FIGURES`.
- The page names its own full address, for the picture that chats show: `og:url` and `og:image` in the `<head>`.

## How the documentation works

- **It looks like Zensical's template on purpose:** readers know it from other projects. Change as little of it as you can, in `src/docs/extra.css`.
- `docs/docs/` is built. Change `src/docs/` or `docs.py`, run `python3 docs.py`, and commit both.
- **The Guide and the Reference are the released documents, word for word.** Fix their words on `dev`: they reach the site after a release. `docs.py` stops at Markdown that GitHub and Zensical may not read the same way.
- The Overview and the Limitations are written by hand. `test_docs.py` compares their commands, hooks, spinner messages and sources with `main`.
- A diagram is Mermaid text in `src/docs/index.md`, with its name and its description in words. `docs.py` draws it as two images, one for each theme: Mermaid itself never reaches a reader.
- To renew Zensical, follow the first line of `src/requirements.txt`, then look at every page: its class names are not promised to stay.

## Tests

- `python3 tests/test_browser.py Sizes.test_a_phone` runs one test, `python3 tests/test_browser.py Contrast` one class. Run what you touch as you go, and everything before the pull request.
- They check what holds for everyone: any width from 320 to 2560 pixels and any height from 360 (the documentation, from 568), longer words, reduced motion, a keyboard alone, no JavaScript, enough contrast behind every text. When you find a fault, test the general rule it breaks at every size, not that one case.
- See a new test fail before you trust it: put the fault in a copy of the page.
- **Fingers:** use `Page.finger`. Chrome's `Input.synthesizeTapGesture` and `synthesizeScrollGesture` with touch do nothing on Linux, so a test can pass on a Mac and fail on GitHub.
- **Long walks:** each command to Chrome has a minute to answer, and GitHub's machines are slow. Split a loop over the page into short calls, as `Contrast.walk` does.

## Look at it yourself

- Look at screenshots while you work: open one with `tests/chrome.py` at any size, then `page.call("Page.captureScreenshot")`.
- Chrome isn't enough. Open the page in Safari on an iPhone, or in its simulator, play the session and turn the phone. Safari cuts `position: fixed` boxes above its own bar, which is why the sky is sticky, and tells the new size before it changes layout.
