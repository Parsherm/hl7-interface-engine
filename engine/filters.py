"""Inbound filters written in Tcl, like Cloverleaf TPS procs.

Cloverleaf lets you run custom Tcl code on each message (a "TPS proc") that
returns a disposition such as CONTINUE or KILL. This module does the same:
each filter is a .tcl file that defines `proc filter_message {msg}`.

Two ways to run Tcl, picked automatically:
  tkinter  Python's built-in Tcl interpreter (standard on Windows/macOS Python)
  tclsh    the standalone Tcl shell (installed in the Docker image)
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
from pathlib import Path

log = logging.getLogger(__name__)

RUNNER = Path(__file__).resolve().parent / "tcl_runner.tcl"
DISPOSITIONS = {"CONTINUE", "KILL"}


class FilterError(Exception):
    """A filter could not run or returned something other than a disposition."""


def _tkinter_available() -> bool:
    try:
        import tkinter
        tkinter.Tcl()
        return True
    except Exception:          # ImportError, or Tcl libraries missing
        return False


class TclFilter:
    def __init__(self, path: str | Path, backend: str = "auto") -> None:
        self.path = Path(path).resolve()
        self.name = self.path.name
        if not self.path.is_file():
            raise FilterError(f"Filter script not found: {self.path}")
        if backend == "auto":
            if _tkinter_available():
                backend = "tkinter"
            elif shutil.which("tclsh"):
                backend = "tclsh"
            else:
                raise FilterError("No Tcl interpreter found: install Tcl (tclsh) "
                                  "or use a Python build that includes tkinter")
        self.backend = backend
        self._local = threading.local()   # a Tcl interpreter belongs to one thread

    def __call__(self, raw: str) -> str:
        """Run the filter on one message and return CONTINUE or KILL."""
        result = self._run_tkinter(raw) if self.backend == "tkinter" else self._run_tclsh(raw)
        result = str(result).strip().upper()
        if result not in DISPOSITIONS:
            raise FilterError(f"{self.name} returned {result!r}, expected CONTINUE or KILL")
        return result

    def _run_tkinter(self, raw: str) -> str:
        import tkinter
        interp = getattr(self._local, "interp", None)
        if interp is None:
            interp = tkinter.Tcl()
            try:
                interp.eval(f"source {{{self.path.as_posix()}}}")
            except tkinter.TclError as exc:
                raise FilterError(f"{self.name} failed to load: {exc}") from exc
            self._local.interp = interp
        try:
            return interp.call("filter_message", raw)
        except tkinter.TclError as exc:
            raise FilterError(f"{self.name} failed: {exc}") from exc

    def _run_tclsh(self, raw: str) -> str:
        try:
            done = subprocess.run(
                ["tclsh", str(RUNNER), str(self.path)],
                input=raw.encode("utf-8"), capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FilterError(f"{self.name} could not run: {exc}") from exc
        if done.returncode != 0:
            raise FilterError(f"{self.name} failed: {done.stderr.decode(errors='replace').strip()}")
        return done.stdout.decode("utf-8", errors="replace")
