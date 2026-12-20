"""Pre-publish secret scan. Run from the repo root:  .venv/bin/python scripts/secret_scan.py
Inside a git repo it checks exactly the files git would publish (tracked + staged); otherwise every file outside
.venv/ and data/. Exit code 1 if anything secret-looking is found. Prints file:line only, never the value."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BAD_NAMES = re.compile(r"^data/|(^|/)(\.env$|\.env\.(?!example$)|.*secrets?[^/]*\.json$|app_secret\.key$|LOCAL_ADMIN\.txt$|"
                       r".*\.(db|db-wal|db-shm|sqlite3?|pkl|pem|p12|key|log)$)")
PATTERNS = [
    re.compile(r'(?i)(?<![-\w])(api[_-]?key|totp[_-]?secret|mpin|password|passwd|secret|access[_-]?token|bearer)\s*["\']?\s*[:=]\s*["\'][A-Za-z0-9+/_\-]{16,}["\']'),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b|\bghp_[A-Za-z0-9]{30,}|\bsk-[A-Za-z0-9]{20,}|\bxox[bp]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{30,}\b"),                     # Telegram bot token
]
ALLOW = {"tests/py/test_marketlab.py"}                                    # obvious dummy test credentials


def files():
    try:
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.split("\n")
        return [f for f in out if f]
    except Exception:
        return [str(p.relative_to(ROOT)) for p in ROOT.rglob("*")
                if p.is_file() and not {".venv", "data", "__pycache__", ".pytest_cache"} & set(p.relative_to(ROOT).parts)]


def main():
    bad = 0
    for f in files():
        if BAD_NAMES.search(f):
            print(f"NOT FOR GIT (file type): {f}")
            bad += 1
            continue
        if f in ALLOW:
            continue
        try:
            text = (ROOT / f).read_text(errors="ignore")
        except Exception:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if any(p.search(line) for p in PATTERNS):
                print(f"secret-looking: {f}:{i}")
                bad += 1
    print("secret scan:", "CLEAN" if not bad else f"{bad} finding(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
