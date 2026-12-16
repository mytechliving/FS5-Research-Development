"""Check that the public index contains approved text paths and no common private artifacts."""
import argparse
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = {
    ".gitattributes", ".gitignore", "README.md",
    "docs/project-outline.md", "docs/publication.md", "docs/recording-pipeline.md", "docs/status.md",
    "scripts/check_public_tree.py", "tests/test_mxf_headers.py",
    "tools/fs5_uno_capture/fs5_uno_capture.ino",
    "tools/media/fs5_mxf_headers.py", "tools/media/requirements.txt",
    "tools/media/verify_fs5_clip_decode.py",
}
RULES = {
    "local filesystem path": re.compile(r"(?i)[A-Z]:[/\\](?:development|users|windows)[/\\]|/mnt/[a-z]/|/home/[a-z][a-z0-9_.-]*/"),
    "local endpoint": re.compile(r"(?i)https?://(?:localhost|127\.0\.0\.1)(?=[:/])"),
    "device instance identifier": re.compile(r"(?i)VID_[0-9a-f]{4}&PID_[0-9a-f]{4}\\[0-9a-z&_-]+"),
    "private key": re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE " + "KEY-----"),
    "common API token": re.compile(r"(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-(?:proj-)?[A-Za-z0-9_-]{24,}|AKIA[A-Z0-9]{16})"),
    "assigned credential": re.compile(r"""(?im)^\s*(?:export\s+)?(?:api[_-]?key|access[_-]?token|password|secret)\s*[:=]\s*['"][^\s'"]{8,}['"]"""),
    "email address": re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"),
}


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--head", action="store_true", help="check the committed tree")
    options = parser.parse_args()
    entries = git("ls-tree", "-r", "--full-tree", "-z", "HEAD") if options.head else git("ls-files", "--stage", "-z")
    errors = []
    paths = set()
    for entry in entries.decode("utf-8").split("\0"):
        if not entry:
            continue
        metadata, path = entry.split("\t", 1)
        mode, middle, last = metadata.split()
        oid = last if options.head else middle
        paths.add(path)
        if path not in ALLOWED or mode not in {"100644", "100755"} or (not options.head and last != "0"):
            errors.append(f"{path}: unexpected entry or mode")
            continue
        blob = git("cat-file", "blob", oid)
        if len(blob) > 128 * 1024 or b"\0" in blob:
            errors.append(f"{path}: oversized or binary blob")
            continue
        try:
            contents = blob.decode("utf-8")
        except UnicodeDecodeError:
            errors.append(f"{path}: invalid UTF-8")
            continue
        for label, pattern in RULES.items():
            if pattern.search(contents):
                errors.append(f"{path}: {label}")
    for missing in sorted(ALLOWED - paths):
        errors.append(f"{missing}: approved file missing")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Verified {len(paths)} approved UTF-8 files in {'HEAD' if options.head else 'the index'}.")


if __name__ == "__main__":
    main()
