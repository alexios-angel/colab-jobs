"""What gives us a machine: the contract that every backend keeps, and how one is found by name."""

from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib.metadata import entry_points
from pathlib import Path

from colab_jobs.errors import ColabJobsError

GROUP = "colab_jobs.backends"

INSTALL = """\
import shutil, subprocess, sys
uv = shutil.which("uv")
pip = [sys.executable, "-m", "pip", "install"]
tool = [uv, "pip", "install", "--python", sys.executable] if uv else pip
done = subprocess.run([*tool, *{packages!r}], capture_output=True, text=True)
if done.returncode:
    sys.exit((done.stderr or done.stdout)[-2000:])
"""


@dataclass(frozen=True)
class Hardware:
    """What the machine should have. The names of GPUs and TPUs are the backend's own."""

    gpu: str | None = None
    tpu: str | None = None
    high_mem: bool = False


class Backend(ABC):
    """One machine that runs Python. The object is made with the machine's name.

    A call that gets no answer raises ConnectionLost. It is made again then, so a backend does not
    have to try twice itself. Any other failure is a ColabJobsError that says what to do.
    """

    home: str
    """A folder on the machine that the backend has made. It is set once start() has returned."""

    def __init__(self, name: str) -> None:
        """Remember the name. Nothing is started yet."""
        self.name = name

    @abstractmethod
    def start(self, hardware: Hardware) -> None:
        """Get the machine. One that is running under this name already is used as it is."""

    @abstractmethod
    def running(self) -> bool:
        """Whether the machine exists now."""

    @abstractmethod
    def stop(self) -> None:
        """Give the machine back, with everything on it. One that has ended already is fine."""

    @abstractmethod
    def execute(self, code: str, limit: float) -> str:
        """Run Python code on the machine and return what it printed.

        Code that raises is a CodeFailed. Code that takes more than `limit` seconds is a
        ConnectionLost. Each call may be a new Python: this package does not need what an earlier
        call defined.
        """

    @abstractmethod
    def upload(self, source: Path, target: str) -> None:
        """Copy a file from here to a path on the machine. Its folder there exists."""

    @abstractmethod
    def download(self, source: str, target: Path) -> None:
        """Copy a file from the machine to a path here."""

    def install(self, packages: Sequence[str]) -> None:
        """Add packages to the Python that runs the scripts."""
        self.execute(INSTALL.format(packages=list(packages)), limit=1800)

    def mount_drive(self) -> str:
        """Make the user's Google Drive a folder on the machine, and return its path."""
        raise ColabJobsError(f"{type(self).__name__} has no Google Drive")

    def release_drive(self) -> None:  # noqa: B027  without a Drive there is nothing to wait for
        """Wait until everything that was written to the Drive folder is in the Drive."""


def names() -> list[str]:
    """The names of the backends that are installed."""
    return sorted(entry_points(group=GROUP).names)


def load(name: str) -> Callable[[str], Backend]:
    """The backend that is installed under a name."""
    found = entry_points(group=GROUP, name=name)
    if not found:
        raise ColabJobsError(f"no backend is called {name!r}: there is {', '.join(names())}")
    try:
        return next(iter(found)).load()
    except Exception as error:  # a plug-in can fail in any way
        raise ColabJobsError(f"the backend {name!r} does not load: {error}") from error
