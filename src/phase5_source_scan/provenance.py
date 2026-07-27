"""Phase 5 — per-root git provenance (README §515, §558 quality gate).

Every source conclusion must be anchored to a commit hash + dirty state + scan time.
This module probes those for a source root by shelling out to ``git``. It degrades
gracefully: a missing path, a non-git directory, or an absent ``git`` binary all yield
``detected: False`` with a reason instead of raising, so the scan never hard-fails.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from phase3_knowledge.utils import utc_now

_TIMEOUT = 30  # seconds; a status over a large kernel tree can be slow but bounded.


def _git(root: Path, *args: str) -> tuple[int, str]:
    """Run ``git -C <root> <args>``; return (returncode, stripped stdout)."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT,
        )
        return proc.returncode, (proc.stdout or "").strip()
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        # git not installed, hung, or unusable — treat as undetectable, never crash.
        return 127, ""


def probe(root: Path | None) -> dict[str, Any]:
    """Return provenance for one source root.

    Keys: detected, git_commit, git_branch, git_toplevel, git_dirty, scanned_at
    (+ reason when not detected). ``git_dirty`` is None when it could not be determined.
    """
    scanned_at = utc_now()
    if root is None:
        return _undetected(scanned_at, "no_root")
    if not root.exists():
        return _undetected(scanned_at, "path_missing")

    rc, commit = _git(root, "rev-parse", "HEAD")
    if rc != 0 or not commit:
        return _undetected(scanned_at, "not_a_git_repo_or_git_unavailable")

    rc_top, toplevel = _git(root, "rev-parse", "--show-toplevel")
    rc_branch, branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    rc_status, status = _git(root, "status", "--porcelain")

    return {
        "detected": True,
        "git_commit": commit,
        "git_branch": branch if rc_branch == 0 and branch else None,
        "git_toplevel": toplevel if rc_top == 0 and toplevel else None,
        "git_dirty": bool(status) if rc_status == 0 else None,
        "scanned_at": scanned_at,
    }


def _undetected(scanned_at: str, reason: str) -> dict[str, Any]:
    return {
        "detected": False,
        "git_commit": None,
        "git_branch": None,
        "git_toplevel": None,
        "git_dirty": None,
        "scanned_at": scanned_at,
        "reason": reason,
    }
