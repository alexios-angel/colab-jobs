"""Where the files of a job are kept on the machine."""

import logging
from typing import Protocol

from colab_jobs.backend import Backend

log = logging.getLogger(__name__)


class Storage(Protocol):
    """A folder on the machine: what a script finds there, and what it writes, is kept in it.

    A call that raises ConnectionLost is made again, so both must be safe to do twice.
    """

    def open(self, backend: Backend) -> str:
        """Get the storage ready, and return the path of its folder on the machine."""
        ...

    def close(self, backend: Backend) -> None:
        """Return when everything is safe. The machine stops after this."""
        ...


class Disk:
    """The machine's own disk. It is gone when the machine stops."""

    def open(self, backend: Backend) -> str:
        """A folder of its own, so that nothing of the machine's is in it."""
        return f"{backend.home}/work"

    def close(self, backend: Backend) -> None:
        """There is nothing to wait for."""


class Drive:
    """A folder in Google Drive. What a script writes there outlives the machine."""

    def __init__(self, folder: str) -> None:
        """Name the folder by its path in My Drive. It is made when it is not there."""
        self.folder = folder.strip("/")

    def open(self, backend: Backend) -> str:
        """Mount the Drive."""
        return f"{backend.mount_drive()}/{self.folder}"

    def close(self, backend: Backend) -> None:
        """Wait until the Drive has everything."""
        log.info("waiting until Google Drive has everything")
        backend.release_drive()
