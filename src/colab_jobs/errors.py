"""What can go wrong. Every error of this package is a ColabJobsError with a message to act on."""


class ColabJobsError(Exception):
    """Something failed that the user can do something about."""


class ConnectionLost(ColabJobsError):
    """The machine did not answer. What it was asked to do may have been done or not."""


class MachineGone(ColabJobsError):
    """The machine does not exist any more."""


class CodeFailed(ColabJobsError):
    """Code that was run in the machine's notebook raised an exception."""

    def __init__(self, error: str, traceback: str = "") -> None:
        """Keep the error in one line, and the whole traceback as the machine printed it."""
        super().__init__(error)
        self.traceback = traceback


class JobFailed(ColabJobsError):
    """A script ended with an error."""

    def __init__(self, message: str, exit_code: int | None) -> None:
        """Keep the script's exit code: None when it was killed before it could end."""
        super().__init__(message)
        self.exit_code = exit_code
