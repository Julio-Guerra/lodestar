"""Lodestar's file-integrity check: is this file what Lodestar, or the agent it belongs to, last wrote?

One manifest in the working folder, `.integrity.json`: {name in that folder: sha256}. `write` writes one of Lodestar's
own records and vouches for it; `record` vouches for a report its agent just wrote through the edit tools; `state`
compares. It notices a change, it doesn't prevent one: whoever can write a file here can write the manifest too. What
a change means (a verdict that no longer counts, an intent to approve again) is the caller's business.
"""
import hashlib, json, os
from pathlib import Path

NAME = ".integrity.json"
SAME, CHANGED, MISSING, UNRECORDED = "same", "changed", "missing", "unrecorded"


class FolderLock:
    """An exclusive lock around a read-modify-write in `folder` (three reviewers may finish at once), held on the
    folder itself so that no lock file is left behind. Without fcntl (or on any error) the write goes ahead unlocked
    rather than failing."""
    def __init__(self, folder):
        self.folder, self.fd = str(folder), None

    def __enter__(self):
        try:
            import fcntl
            self.fd = os.open(self.folder, os.O_RDONLY)
            fcntl.flock(self.fd, fcntl.LOCK_EX)
        except Exception:
            self.__exit__()
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)   # closing releases the lock
            self.fd = None
        return False


def fingerprint(path):
    """sha256 of a file's bytes, or None when it is missing or can't be read."""
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def write_whole(path, data):
    """Writes `data` (bytes) to `path`, whole or not at all (temp file, then os.replace). Raises OSError."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}")
    try:
        tmp.write_bytes(data)
        os.replace(str(tmp), str(path))
    finally:
        if tmp.exists():
            tmp.unlink()


def read(work):
    """The manifest, {} when there is none, or None when it can't be read (it then vouches for nothing)."""
    path = Path(work) / NAME
    if not path.exists() and not path.is_symlink():
        return {}
    try:
        manifest = json.loads(path.read_text())
    except Exception:   # not only OSError and ValueError: a text nested too deep raises RecursionError
        return None
    ok = isinstance(manifest, dict) and all(isinstance(v, str) for v in manifest.values())
    return manifest if ok else None


def _save(work, manifest):
    write_whole(work / NAME, (json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode())


def record(work, *names):
    """Vouches for these files as they are on disk now; one that is gone leaves the manifest. An unreadable manifest
    is started again, so only what is recorded from now on is vouched for. Raises OSError."""
    work = Path(work)
    with FolderLock(work):
        manifest = read(work) or {}
        for name in names:
            fp = fingerprint(work / name)
            if fp is None:
                manifest.pop(name, None)
            else:
                manifest[name] = fp
        _save(work, manifest)


def expect(work, name):
    """Notes that `name` should be here although it couldn't be written, so that `state` says missing (or changed) where
    a file nobody ever wrote is unrecorded. Raises OSError."""
    with FolderLock(work):
        _save(Path(work), dict(read(work) or {}, **{name: ""}))


def write(work, name, text):
    """Writes `text` to a file of the folder and vouches for it at every moment: until the file is replaced, the
    manifest accepts both the old and the new text. So neither a reader in between, nor a kill or a full disk halfway
    through, makes the file look changed from outside. Raises OSError, with the old text still vouched for."""
    work, data = Path(work), text.encode()
    new = hashlib.sha256(data).hexdigest()
    with FolderLock(work):
        before = read(work) or {}
        _save(work, dict(before, **{name: f"{before.get(name, '')} {new}".strip()}))
        try:
            write_whole(work / name, data)
        except OSError:
            _save(work, before)
            raise
        _save(work, dict(before, **{name: new}))


def _compare(work, name):
    manifest = read(work)
    if manifest is None:
        return CHANGED
    if name not in manifest:
        return UNRECORDED
    if not (Path(work) / name).exists():
        return MISSING
    return SAME if fingerprint(Path(work) / name) in manifest[name].split() else CHANGED


def state(work, name):
    """SAME, CHANGED, MISSING (recorded, then deleted) or UNRECORDED. With an unreadable manifest: CHANGED."""
    found = _compare(work, name)
    return found if found == SAME else _compare(work, name)   # again: a write may have come between its two reads


def changed(work):
    """The recorded files that aren't as recorded any more; the manifest itself when it can't be read."""
    manifest = read(work)
    return [NAME] if manifest is None else [n for n in sorted(manifest) if state(work, n) != SAME]
