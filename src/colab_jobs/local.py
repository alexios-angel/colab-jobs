"""This computer in place of a Colab machine, to try a job before it costs anything."""

import json
import logging
import select
import shutil
import subprocess
import sys
import tempfile
import time
import venv
from collections.abc import Sequence
from pathlib import Path

from colab_jobs.backend import Backend, Hardware
from colab_jobs.errors import CodeFailed, ColabJobsError, ConnectionLost, MachineGone

KERNEL = Path(__file__).with_name("kernel.py")
log = logging.getLogger(__name__)


class Local(Backend):
    """A temporary folder and a Python of its own. Both are gone when the machine stops."""

    _folder: tempfile.TemporaryDirectory | None = None
    _kernel: subprocess.Popen | None = None
    _asked = 0

    def start(self, hardware: Hardware) -> None:
        """Make the folder and start Python."""
        if self.running():
            return
        if hardware != Hardware():
            log.info("this is a local try: the script gets what this computer has")
        self._folder = tempfile.TemporaryDirectory(prefix="colab-jobs-")
        self.home = str(Path(self._folder.name).resolve())
        self._start_kernel(sys.executable)

    def _start_kernel(self, python: str) -> None:
        self._stop_kernel()
        self._kernel = subprocess.Popen(
            [python, str(KERNEL)],
            cwd=self.home,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=0,  # so that select() sees every answer that has not been read
            start_new_session=True,  # Ctrl+C is for us. We end what runs there in good order
        )

    def running(self) -> bool:
        """Whether Python is still there."""
        return self._kernel is not None and self._kernel.poll() is None

    def stop(self) -> None:
        """End Python and delete the folder."""
        self._stop_kernel()
        if self._folder is not None:
            self._folder.cleanup()
            self._folder = None

    def _stop_kernel(self) -> None:
        if self._kernel is not None:
            with self._kernel:  # closes the pipes and waits
                self._kernel.kill()
            self._kernel = None

    def execute(self, code: str, limit: float) -> str:
        """Run code in one Python that keeps what earlier code defined, as a notebook does.

        Code that does not end in time is stopped, and the machine with it.
        """
        kernel = self._kernel
        if kernel is None or kernel.stdin is None or kernel.stdout is None or not self.running():
            raise MachineGone(f"the machine {self.name} has ended")
        self._asked += 1
        number, end = 0, time.monotonic() + limit
        kernel.stdin.write(json.dumps([self._asked, code]).encode() + b"\n")
        while number != self._asked:  # an answer nobody waited for, because of Ctrl+C, comes first
            if not select.select([kernel.stdout], [], [], max(0, end - time.monotonic()))[0]:
                self._stop_kernel()
                raise ConnectionLost(f"no answer in {limit:g} seconds")
            line = kernel.stdout.readline()
            if not line:
                raise ConnectionLost("Python ended before it answered")
            number, answer = json.loads(line)
        if answer["error"]:
            raise CodeFailed(*answer["error"])
        return answer["printed"]

    def upload(self, source: Path, target: str) -> None:
        """Copy a file into the folder."""
        shutil.copyfile(source, target)

    def download(self, source: str, target: Path) -> None:
        """Copy a file out of the folder."""
        shutil.copyfile(source, target)

    def install(self, packages: Sequence[str]) -> None:
        """Install into an environment inside the folder, so that this computer stays as it is."""
        place = Path(self.home, "venv")
        try:
            venv.create(place, system_site_packages=True, with_pip=True)
        except subprocess.CalledProcessError:
            raise ColabJobsError(
                "the Python here cannot make an environment to install into. On Debian and "
                "Ubuntu, this adds what is missing: sudo apt install python3-venv"
            ) from None
        self._start_kernel(str(place / "bin/python"))
        super().install(packages)

    def mount_drive(self) -> str:
        """An empty folder in place of the Drive."""
        return str(Path(self.home, "drive"))
