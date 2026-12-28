"""Drives an installed Chrome for the site's tests: serves docs/, opens pages, scrolls, presses keys. Standard library only."""
import base64, functools, http.server, json, math, os, pathlib, shutil, socket, struct, subprocess, tempfile, threading, time
import urllib.request

DOCS = pathlib.Path(__file__).resolve().parent.parent / "docs"
INSTALLED = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
             shutil.which("google-chrome"), shutil.which("google-chrome-stable"), shutil.which("chromium")]

# What a visitor sees of the night, in short: when it stops changing, the picture has caught up with the scroll.
PICTURE = """(() => {
  const styles = [...document.querySelectorAll(".moment, #hero, #morning, #head")].map(e => e.style.cssText).join(), sky = document.getElementById("sky");
  if (!sky || !sky.width) return styles;
  let sum = 0;
  for (const n of sky.getContext("2d").getImageData(sky.width >> 2, 0, 1, sky.height).data) sum = (sum * 31 + n) | 0;
  return styles + sum;
})()"""


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(docs=DOCS):
    """Serve docs/, or a copy of it, on a free local port; returns (url, stop)."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(docs)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/", server.shutdown


def installed_chrome():
    """The Chrome to use. A missing one is an error, never a skip, and a wrong CHROME is not quietly replaced."""
    chosen = os.environ.get("CHROME")
    if chosen:
        if not os.path.exists(chosen):
            raise RuntimeError(f"CHROME points to {chosen}, which doesn't exist.")
        return chosen
    program = next((c for c in INSTALLED if c and os.path.exists(c)), None)
    if not program:
        raise RuntimeError("These tests need Google Chrome. Install it, or set CHROME to its path.")
    return program


class Socket:
    """The part of WebSocket the DevTools protocol needs."""
    def __init__(self, url):
        host, path = url[5:].split("/", 1)
        name, port = host.split(":")
        self.sock, self.data = socket.create_connection((name, int(port)), timeout=60), b""
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET /{path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        while b"\r\n\r\n" not in self.data:
            self.more()
        self.data = self.data.split(b"\r\n\r\n", 1)[1]

    def more(self):
        chunk = self.sock.recv(1 << 20)
        if not chunk:
            raise ConnectionError("Chrome closed the connection")
        self.data += chunk

    def take(self, count):
        while len(self.data) < count:
            self.more()
        out, self.data = self.data[:count], self.data[count:]
        return out

    def send(self, text):
        body, mask, size = text.encode(), os.urandom(4), len(text.encode())
        head = b"\x81" + (bytes([0x80 | size]) if size < 126 else
                          b"\xfe" + struct.pack(">H", size) if size < 65536 else b"\xff" + struct.pack(">Q", size))
        self.sock.sendall(head + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(body)))

    def receive(self):
        text = b""
        while True:
            first, second = self.take(2)
            size = second & 127
            size = struct.unpack(">H", self.take(2))[0] if size == 126 else struct.unpack(">Q", self.take(8))[0] if size == 127 else size
            text += self.take(size)
            if first & 0x80:
                return text.decode("utf-8", "replace")


class Browser:
    """One headless Chrome with a throwaway profile."""
    def __init__(self):
        program = installed_chrome()
        self.profile = tempfile.mkdtemp(prefix="lodestar-site-")
        self.process = subprocess.Popen(
            [program, "--headless=new", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check", "--remote-debugging-port=0",
             "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", f"--user-data-dir={self.profile}",
             *(["--no-sandbox"] if os.environ.get("CI") else []), "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port = pathlib.Path(self.profile, "DevToolsActivePort")
        for _ in range(600):
            if port.is_file() and port.read_text().strip():
                self.base = f"http://127.0.0.1:{port.read_text().split()[0]}"
                return
            time.sleep(0.05)
        self.close()
        raise RuntimeError("Chrome didn't start within 30 s.")

    def open(self, url, **options):
        """A loaded page; see Page for the options."""
        request = urllib.request.Request(self.base + "/json/new?about:blank", method="PUT")
        return Page(json.load(urllib.request.urlopen(request))["webSocketDebuggerUrl"], url, **options)

    def close(self):
        self.process.terminate()
        self.process.wait()
        shutil.rmtree(self.profile, ignore_errors=True)


class Page:
    """A page of that size and pixel density, on its first visit. `before` is JavaScript run before the page's own.
    Whatever the machine's own settings, motion is reduced only when `reduced` is true, and the system is dark only when `dark` is."""
    def __init__(self, socket_url, url, width=1440, height=900, density=1, touch=False, reduced=False, scripts=True, before="", dark=False):
        self.socket, self.calls, self.events, self.density, self.scripts = Socket(socket_url), 0, [], density, scripts
        for domain in ("Page", "Runtime", "Network"):
            self.call(domain + ".enable")
        self.resize(width, height, touch)
        self.call("Emulation.setFocusEmulationEnabled", enabled=True)
        self.call("Network.setCacheDisabled", cacheDisabled=True)
        self.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce" if reduced else "no-preference"},
                                                            {"name": "prefers-color-scheme", "value": "dark" if dark else "light"}])
        if url.startswith("http"):
            self.call("Storage.clearDataForOrigin", origin="/".join(url.split("/")[:3]), storageTypes="local_storage")      # another page may have left a choice there
        if not scripts:
            self.call("Emulation.setScriptExecutionDisabled", value=True)
        if before:
            self.call("Page.addScriptToEvaluateOnNewDocument", source=before)
        failed = self.call("Page.navigate", url=url).get("errorText")
        if failed:
            raise RuntimeError(f"{url} didn't load: {failed}")
        self.until(f"location.href.startsWith({url.split('#')[0]!r}) && document.readyState === 'complete' && document.fonts.status === 'loaded'")
        time.sleep(0.3)

    def call(self, method, **params):
        self.calls += 1
        self.socket.send(json.dumps({"id": self.calls, "method": method, "params": params}))
        while True:
            message = json.loads(self.socket.receive())
            if message.get("id") == self.calls:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message["result"]
            self.events.append(message)

    def seen(self, method):
        """Every event of that kind so far. Asking Chrome something first brings in those still on their way."""
        self.js("0")
        return [e["params"] for e in self.events if e["method"] == method]

    def trouble(self):
        """The page's uncaught errors and failed loads."""
        errors = [e["exceptionDetails"].get("exception", {}).get("description") or e["exceptionDetails"]["text"] for e in self.seen("Runtime.exceptionThrown")]
        return errors + [f"{r['response']['status']} {r['response']['url']}" for r in self.seen("Network.responseReceived") if r["response"]["status"] >= 400]

    def js(self, expression):
        result = self.call("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"].get("exception", {}).get("description", "JavaScript error"))
        return result["result"].get("value")

    def until(self, condition, seconds=40):
        """Wait for a JavaScript condition; fail with its text when it never comes."""
        limit = time.time() + seconds
        while not self.js(f"!!({condition})"):
            if time.time() > limit:
                raise AssertionError(f"never happened in {seconds} s: {condition}")
            time.sleep(0.05)

    def resize(self, width, height, touch=False):
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=self.density, mobile=touch)
        self.call("Emulation.setTouchEmulationEnabled", enabled=touch)

    def scroll(self, y):
        """Scroll there and wait for the picture, which follows the scroll with a short glide."""
        start = self.js("scrollY")
        self.js(f"scrollTo({{top: {y}, behavior: 'instant'}})")
        glide = abs(self.js("scrollY") - start)
        if self.scripts:                         # the glide, counted in images: a slow machine draws fewer in a second
            images = 6 + (math.ceil(math.log(max(glide, 1) / 0.4) / 0.139) if glide else 0)
            self.js(f"new Promise(done => {{ let left = {images}; const next = () => left-- ? requestAnimationFrame(next) : done(); next(); }})")
        else:                                    # nothing glides, and Chrome counts no image
            time.sleep(0.1)
        self.settle()

    def settle(self):
        """Wait until the picture has stopped changing: three looks in a row are the same."""
        last, same, limit = None, 0, time.time() + 20
        while same < 2:
            now = self.js(PICTURE)
            same, last = same + 1 if now == last else 0, now
            if time.time() > limit:
                raise AssertionError("the picture never settles")
            time.sleep(0.05)

    def finger(self, x, y, by=0, across=0):
        """Put a finger down there, drag it by that many pixels, down or across, and lift it; without a drag, it's a tap. Input.synthesizeScrollGesture and
        synthesizeTapGesture only work on macOS: on Linux, Chrome gives their touches to the page and makes no scroll or tap of them."""
        self.call("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": x, "y": y}])
        steps = math.ceil(max(abs(by), abs(across)) / 50)          # 3000 pixels a second, at 60 images a second
        for step in range(1, steps + 1):
            self.call("Input.dispatchTouchEvent", type="touchMove", touchPoints=[{"x": x + across * step / steps, "y": y + by * step / steps}])
            time.sleep(1 / 60)
        if steps:
            time.sleep(0.1)                      # it stops before it leaves, so the page isn't thrown further
        self.call("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])

    def press(self, key):
        code = {"Tab": 9, "Enter": 13, "ArrowRight": 39, "ArrowDown": 40}[key]
        text = {"text": "\r"} if key == "Enter" else {}
        self.call("Input.dispatchKeyEvent", type="keyDown", key=key, code=key, windowsVirtualKeyCode=code, **text)
        self.call("Input.dispatchKeyEvent", type="keyUp", key=key, code=key, windowsVirtualKeyCode=code)
        time.sleep(0.05)

    def close(self):
        """Close the page, and fail the test when the page had an error nobody looked at."""
        trouble = self.trouble()
        self.call("Page.close")
        self.socket.sock.close()
        if trouble:
            raise AssertionError(f"the page had errors: {trouble}")
