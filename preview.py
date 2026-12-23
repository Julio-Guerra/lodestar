"""Draws what a chat shows beside a shared link: docs/preview.jpg, and docs/icon.png for services that can't show an SVG.

Usage: python3 preview.py, after a change of the headline, the logo, the sky or the font. Needs Google Chrome, like the
browser tests. Everything comes from the page: its headline, its font, its sky, drawn by its own script."""
import base64, pathlib, re, shutil, struct, sys, tempfile, time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "tests"))
import chrome

DOCS, WIDTH, HEIGHT = HERE / "docs", 1200, 630
SIZE, LEFT, TOP = 1.7, 905, 300      # the star: its scale, and where the sky turns around it
# In the copy of site.js used here: a way in to its drawing, and stars as bright as in the night though the sky is still the evening's.
CHANGES = [("/* p: the night so far", "window.inside = code => eval(code);\n/* p: the night so far"), ("0.28 * (1 - smooth(0, 0.1, p))", "0.75")]
WORDS = """(() => {
  const title = document.querySelector("h1").cloneNode(true), name = document.createElement("p"), box = document.createElement("div"), text = e => e.innerText.replace(/\\s+/g, " ").trim();
  name.textContent = text(document.querySelector("#head a"));
  for (const id of ["head", "hero"]) document.getElementById(id).style.display = "none";
  name.style = "font-size: 46px; font-weight: 650; font-stretch: 110%; line-height: 1; margin-bottom: 44px";
  title.style = "font-size: 94px; font-weight: 700; font-stretch: 112%; line-height: 1.04; letter-spacing: -0.035em; max-width: 760px; text-wrap: wrap";
  box.style = "position: fixed; inset: 0; z-index: 50; padding: 62px 64px; color: #fff"; box.append(name, title); document.body.append(box);
  return text(name) + "\\n" + text(title);
})()"""


def picture(browser, logo=SIZE, hide=None):
    """The preview as a JPEG, its comment being the words written on it: the name, then the headline. The tests change the star's size, or hide some of the words."""
    with tempfile.TemporaryDirectory(prefix="lodestar-preview-") as folder:
        copy = pathlib.Path(folder, "docs")
        shutil.copytree(DOCS, copy)
        script = (copy / "site.js").read_text(encoding="utf-8")
        for old, new in CHANGES:
            if script.count(old) != 1:
                raise RuntimeError(f"site.js no longer has {old!r} once: adapt CHANGES in preview.py.")
            script = script.replace(old, new)
        (copy / "site.js").write_text(script, encoding="utf-8")
        url, stop = chrome.serve(copy)
        try:
            page = browser.open(url, width=WIDTH, height=HEIGHT)
            page.settle()
            words = page.js(WORDS)
            page.js(f"inside('size = {logo}; poleX = {LEFT}; poleY = {TOP}; wordsRight = 700; reach = 900; pole = 1; draw(0, 0, 1.6, 0)'); 1")
            if hide:
                page.js(f"document.querySelector('body > div:last-child > {hide}').style.visibility = 'hidden'; 1")
            time.sleep(0.3)
            image = base64.b64decode(page.call("Page.captureScreenshot", format="jpeg", quality=88)["data"])
            page.close()
        finally:
            stop()
    comment = words.encode("utf-8")
    return image[:2] + b"\xff\xfe" + struct.pack(">H", len(comment) + 2) + comment + image[2:]


def icon(browser):
    """The logo as a PNG of 180 by 180 pixels, square to its corners: phones round them themselves."""
    drawing = (DOCS / "icon.svg").read_text(encoding="utf-8")
    ground = re.search(r'<rect[^>]* fill="([^"]+)"', drawing)[1]
    page = browser.open("about:blank", width=180, height=180)
    page.js(f"document.body.style = 'margin: 0; background: {ground}'; document.body.innerHTML = {drawing!r}; document.querySelector('svg').style.display = 'block'; 1")
    time.sleep(0.3)
    image = base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"])
    page.close()
    return image


def main():
    browser = chrome.Browser()
    try:
        (DOCS / "preview.jpg").write_bytes(picture(browser))
        (DOCS / "icon.png").write_bytes(icon(browser))
    finally:
        browser.close()
    print("docs/preview.jpg and docs/icon.png are drawn. Look at them before you commit.")


if __name__ == "__main__":
    main()
