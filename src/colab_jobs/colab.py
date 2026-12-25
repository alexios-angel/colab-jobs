"""Colab machines, reached through `colab`, Google's own command line (google-colab-cli).

Only what that command documents is used. Its Python modules promise nothing to other programs.
"""

import json
import logging
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

from colab_jobs.backend import Backend, Hardware
from colab_jobs.errors import CodeFailed, ColabJobsError, ConnectionLost

COMMAND = "COLAB_JOBS_COMMAND"
DRIVE = "/content/drive"
CONSENT = 300
CONNECTING = 30  # seconds. Google's command has no limit of its own for this, and it can hang
PAUSE = 5.0

# Google's command ends with the same exit code when the code fails and when the connection does.
# So the code itself says how it ended. Without that word, the connection was lost.
BEGIN, END = "<colab-jobs begin>", "<colab-jobs end>"
CELL = """\
def _colab_jobs_cell(code):
    import json, traceback
    print({begin!r})
    try:
        exec(compile(code, "<code>", "exec"), globals())
    except BaseException as error:
        what = [f"{{type(error).__name__}}: {{error}}", traceback.format_exc()]
        print({end!r} + json.dumps(what))
    else:
        print({end!r} + "null")
_colab_jobs_cell({code})
"""

log = logging.getLogger(__name__)


def command() -> list[str]:
    """How Google's command is started: as the environment says, or the one installed with us."""
    if given := os.environ.get(COMMAND):
        return shlex.split(given)
    beside = Path(sys.executable).with_name("colab")
    return [str(beside) if beside.exists() else "colab"]


def sign_in() -> int:
    """Let Google's command ask for what it needs, here at the terminal. Return its exit code."""
    return subprocess.run([*command(), "sessions"], check=False).returncode


class Colab(Backend):
    """A machine at Google Colab, which calls it a session."""

    home = "/content"

    def start(self, hardware: Hardware) -> None:
        """Ask Colab for a machine, unless one with this name is running."""
        try:
            is_there = self.running()
        except ConnectionLost as error:
            raise ColabJobsError(
                f"{error}\nIf you have not signed in on this computer yet, run: colab-jobs sign-in"
            ) from error
        if is_there:
            log.info("%s is running already", self.name)
            return
        options = ["--gpu", hardware.gpu] if hardware.gpu else []
        options += ["--tpu", hardware.tpu] if hardware.tpu else []
        options += ["--high-mem"] if hardware.high_mem else []
        self._colab("new", *options, limit=900)

    def running(self) -> bool:
        """Whether Colab lists the machine."""
        done = self._run("sessions", limit=120)
        if done.returncode:
            raise ConnectionLost(f"colab sessions failed: {_reason(done)}")
        return f"[{self.name}] " in done.stdout

    def stop(self) -> None:
        """Give the machine back."""
        done = self._run("stop", *self._me, limit=300)
        if done.returncode and self.running():
            raise ConnectionLost(f"colab stop failed: {_reason(done)}")
        if done.returncode:
            log.warning("%s was not there to be stopped: %s", self.name, _reason(done))

    def execute(self, code: str, limit: float) -> str:
        """Run code in the machine's notebook, which keeps what earlier code defined."""
        cell = CELL.format(begin=BEGIN, end=END, code=ascii(code))
        options = [*self._me, "--timeout", f"{limit:g}"]
        done = self._run("exec", *options, given=cell, limit=limit + CONNECTING)
        _, begun, printed = done.stdout.partition(BEGIN + "\n")
        printed, ended, error = printed.rpartition(END)
        if not begun or not ended:
            raise ConnectionLost(f"the machine did not answer: {_reason(done)}")
        if wrong := json.loads(error.splitlines()[0]):
            raise CodeFailed(*wrong)
        return printed

    def upload(self, source: Path, target: str) -> None:
        """Send a file. Only folders under /content take files."""
        self._colab("upload", str(source.absolute()), target, limit=3600)

    def download(self, source: str, target: Path) -> None:
        """Fetch a file."""
        self._colab("download", source, str(target.absolute()), limit=3600)

    def mount_drive(self) -> str:
        """Mount Google Drive. Google asks the user once for each machine, on a page."""
        end = time.monotonic() + CONSENT
        quiet: dict[str, str] = {}
        while not self._has_drive():
            if time.monotonic() > end:
                raise ColabJobsError(
                    "Google Drive is not there: nobody allowed it on the page that Google opened "
                    f"within {CONSENT // 60} minutes"
                )
            done = self._run("drivemount", *self._me, DRIVE, limit=300, environment=quiet)
            if not quiet and (page := re.search(r"https://\S+", done.stdout + done.stderr)):
                log.warning("allow the machine to use your Google Drive on this page: %s", page[0])
            quiet = {"BROWSER": "true"}  # the page is open: the program `true` opens no second one
            time.sleep(PAUSE)
        return f"{DRIVE}/MyDrive"

    def _has_drive(self) -> bool:
        asked = f"import os; print(os.path.isdir({DRIVE + '/MyDrive'!r}))"
        return self.execute(asked, limit=60).strip() == "True"

    def release_drive(self) -> None:
        """Wait for the Drive: a machine that stops too early loses what is on its way."""
        self.execute("from google.colab import drive; drive.flush_and_unmount()", limit=1800)

    @property
    def _me(self) -> list[str]:
        return ["--session", self.name]

    def _colab(self, job: str, *arguments: str, limit: float) -> None:
        """Run one of the commands that only say whether they worked."""
        done = self._run(job, *self._me, *arguments, limit=limit)
        if done.returncode:
            raise ConnectionLost(f"colab {job} failed: {_reason(done)}")

    def _run(
        self,
        *arguments: str,
        limit: float,
        given: str = "",
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run Google's command to its end.

        It gets no terminal: it would wait there for somebody to press Enter.
        """
        try:
            return subprocess.run(
                [*command(), *arguments],
                input=given,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=limit,
                env={**os.environ, "PYTHONUTF8": "1", "COLUMNS": "999", **(environment or {})},
                start_new_session=True,
            )
        except subprocess.TimeoutExpired:
            raise ConnectionLost(f"colab {arguments[0]} took more than {limit:g} seconds") from None
        except OSError as error:
            raise ColabJobsError(f"Google's command does not start: {error}") from None


def _reason(done: subprocess.CompletedProcess[str]) -> str:
    """The last thing that Google's command said, without the frame it draws around an error."""
    lines = [line.strip("│╭╰╮╯─ ") for line in f"{done.stdout}\n{done.stderr}".splitlines()]
    said = [line.removeprefix("[colab] ") for line in lines if line]
    return said[-1] if said else f"exit code {done.returncode}"
