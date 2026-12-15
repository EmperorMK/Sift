"""Fetch RFC text documents into a corpus directory."""
import os
import urllib.request

RFC_URL = "https://www.rfc-editor.org/rfc/rfc{n}.txt"


def rfc_path(corpus_dir, n):
    return os.path.join(corpus_dir, f"rfc{n}.txt")


def fetch_rfc(corpus_dir, n, force=False):
    """Download RFC n; returns the path. Skips an existing file unless force."""
    os.makedirs(corpus_dir, exist_ok=True)
    path = rfc_path(corpus_dir, n)
    if os.path.exists(path) and not force:
        return path
    with urllib.request.urlopen(RFC_URL.format(n=n), timeout=60) as resp:
        data = resp.read()
    with open(path, "wb") as f:
        f.write(data)
    return path


def fetch_many(corpus_dir, numbers, force=False):
    return [fetch_rfc(corpus_dir, n, force) for n in numbers]
