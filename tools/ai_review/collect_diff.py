"""Step 1 of the AI review pipeline: work out what a merged PR changed.

Given the commit a PR produced on develop, print a JSON report with:
  - every changed file worth reviewing, its unified diff, and the line
    numbers it added or changed (used later to filter analyser output);
  - every changed file we skipped, and why.

Usage:  python tools/ai_review/collect_diff.py [SHA]     (default: HEAD)
"""

import json
import re
import subprocess
import sys
from fnmatch import fnmatch

# Files that cost tokens but tell a reviewer nothing: build output, vendored
# libraries, binaries, machine-written logs and lockfiles.
SKIP_PATTERNS = [
    "dist/*", "build/*", "lib/*", "lib_*/*", "__pycache__/*",
    "*.lock", "package-lock.json", "poetry.lock", "*.log",
    "*.ico", "*.png", "*.jpg", "*.dll", "*.exe", "*.pyd",
]

# "@@ -12,3 +12,9 @@": the new side starts at line 12 and spans 9 lines.
HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    ).stdout


def changed_lines(patch: str) -> list[int]:
    """Line numbers, on the new side, of every line the patch added."""
    lines, new_line = [], 0
    for row in patch.splitlines():
        header = HUNK_HEADER.match(row)
        if header:
            new_line = int(header.group(1))
        elif row.startswith("+") and not row.startswith("+++"):
            lines.append(new_line)
            new_line += 1
        elif not row.startswith("-"):
            new_line += 1  # a context line exists on both sides
    return lines


def collect(sha: str) -> dict:
    head = git("rev-parse", sha).strip()
    # The first parent is develop as it was just before the merge. That holds
    # for a merge commit (parents: develop, PR branch) and for a squash
    # commit (one parent), so "first parent -> head" is exactly what landed.
    base = git("rev-parse", f"{head}^1").strip()

    report = {"base": base, "head": head, "files": [], "skipped": []}
    # --numstat prints "-  -  path" for binary files, so we can skip those.
    # --no-renames: a moved file shows as one delete plus one add, which keeps
    # the path column a plain path.
    for row in git("diff", "--numstat", "--no-renames", base, head).splitlines():
        added, deleted, path = row.split("\t", 2)
        if added == "-":
            report["skipped"].append({"path": path, "reason": "binary"})
            continue
        if any(fnmatch(path, p) for p in SKIP_PATTERNS):
            report["skipped"].append({"path": path, "reason": "generated or vendored"})
            continue
        # -U5: five lines of context around each change, so the model sees
        # enough of the surrounding code without reading the whole file.
        patch = git("diff", "-U5", "--no-renames", base, head, "--", path)
        report["files"].append({
            "path": path,
            "added": int(added),
            "deleted": int(deleted),
            "changed_lines": changed_lines(patch),
            "patch": patch,
        })
    return report


if __name__ == "__main__":
    print(json.dumps(collect(sys.argv[1] if len(sys.argv) > 1 else "HEAD"), indent=2))
