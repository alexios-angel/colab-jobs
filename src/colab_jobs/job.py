"""A script that runs on a machine as a process of its own."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

from colab_jobs.errors import JobFailed
from colab_jobs.remote import KILLED

if TYPE_CHECKING:
    from colab_jobs.machine import Machine

EVERY = 15.0


class Job:
    """A script that was started with Machine.start()."""

    def __init__(self, machine: Machine, place: str, name: str) -> None:
        """Remember where the job's own files are on the machine."""
        self.place = place
        self.name = name
        self.exit_code: int | None = None
        self.is_over = False
        self._machine = machine
        self._offset = 0

    def follow(self, every: float | None = None) -> Iterator[str]:
        """Give each line the script writes, until it ends.

        The machine is asked every so many seconds, 15 unless you say something else. The script
        does not notice when the connection is lost: what it wrote meanwhile comes with the next
        answer.
        """
        every = every or EVERY
        while not self.is_over:
            seen = self._machine.ask("look", self.place, self._offset, every, limit=every + 30)
            self._offset = seen["offset"]
            yield from _lines(seen["text"])
            if seen["exit"] is not None:
                self._end(seen["exit"])

    def check(self) -> None:
        """Raise JobFailed when the script ended with an error."""
        if self.is_over and self.exit_code != 0:
            how = "was killed" if self.exit_code is None else f"ended with code {self.exit_code}"
            hint = ". A script that needs too much memory is killed" if self._is_killed else ""
            raise JobFailed(f"{self.name} {how}{hint}", self.exit_code)

    def stop(self, grace: float = 5.0) -> None:
        """End the script and what it started, when it still runs.

        They are asked to end, and after `grace` seconds they are made to.
        """
        if not self.is_over:
            self._end(self._machine.ask("stop", self.place, grace, limit=2 * grace + 60))

    @property
    def _is_killed(self) -> bool:
        return self.exit_code in (None, 128 + 9)

    def _end(self, code: int | None) -> None:
        self.is_over = True
        self.exit_code = None if code == KILLED else code


def _lines(text: str) -> Iterator[str]:
    """The lines of a log. Of a progress bar that was drawn many times, the last state."""
    for line in text.removesuffix("\n").split("\n") if text else ():
        yield next((part for part in reversed(line.split("\r")) if part), "")
