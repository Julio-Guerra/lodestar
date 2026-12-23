"""Builds docs/style.css from src/style.css with a pinned Tailwind program. Standard library only.

Usage: python3 build.py           build the stylesheet
       python3 build.py --check   exit 1 when the committed stylesheet isn't what its sources give
The program is downloaded once from Tailwind's own GitHub releases to ~/.cache/lodestar-site, and refused unless its
SHA-256 is the one below. Set TAILWINDCSS to use a copy you already have."""
import hashlib, os, pathlib, platform, subprocess, sys, tempfile, urllib.request

VERSION = "4.3.5"
SHA256 = {
    "macos-arm64": "f3f4f5d1727e2b693b8f1c9a1492b5dd87008c86ea286bee1589cb458e6235fc",
    "linux-x64": "e47695cee3f0d90623a91f3939b08bdee610eb5ad99340adff9d4145b284d6cc",
}
HERE = pathlib.Path(__file__).resolve().parent
SOURCE, BUILT = HERE / "src" / "style.css", HERE / "docs" / "style.css"


def tailwind():
    """The path of the pinned program, downloaded and checked when it isn't there yet."""
    if os.environ.get("TAILWINDCSS"):
        return os.environ["TAILWINDCSS"]
    name = {"Darwin": "macos", "Linux": "linux"}.get(platform.system(), "?") + "-" + \
           {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64"}.get(platform.machine(), "?")
    if name not in SHA256:
        sys.exit(f"No pinned Tailwind program for {name}: add its checksum to SHA256, or set TAILWINDCSS.")
    path = pathlib.Path.home() / ".cache" / "lodestar-site" / f"tailwindcss-{VERSION}-{name}"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://github.com/tailwindlabs/tailwindcss/releases/download/v{VERSION}/tailwindcss-{name}"
        print(f"Downloading {url}", file=sys.stderr)
        partial = path.with_name(path.name + ".partial")
        urllib.request.urlretrieve(url, partial)
        partial.replace(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != SHA256[name]:
        path.unlink()
        sys.exit(f"{path.name} doesn't have the pinned checksum: removed. Run again to download it.")
    path.chmod(0o755)
    return str(path)


def build(target):
    """Compile the stylesheet to `target`; stop with Tailwind's own message when it fails."""
    done = subprocess.run([tailwind(), "--input", str(SOURCE), "--output", str(target), "--minify"], cwd=HERE,
                          capture_output=True, text=True)
    if done.returncode:
        sys.exit(done.stderr or done.stdout)


def main():
    if "--check" not in sys.argv[1:]:
        build(BUILT)
        return
    with tempfile.TemporaryDirectory() as folder:
        fresh = pathlib.Path(folder) / "style.css"
        build(fresh)
        if not BUILT.is_file() or fresh.read_bytes() != BUILT.read_bytes():
            sys.exit("docs/style.css is not what src/style.css gives: run python3 build.py and commit the result.")
    print("docs/style.css matches its sources.")


if __name__ == "__main__":
    main()
