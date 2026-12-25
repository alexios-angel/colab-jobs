"""A small notebook kernel: runs the code that comes in and answers with what it printed.

Each line that comes in, and each answer, is one JSON value. A question has a number, and its answer
has the same one. It is a program of its own, started by the local backend.
"""

import contextlib
import io
import json
import os
import traceback


def run(code: str, space: dict) -> dict:
    """Run code in a namespace that is kept from one call to the next."""
    printed, error = io.StringIO(), None
    with contextlib.redirect_stdout(printed):
        try:
            exec(compile(code, "<code>", "exec"), space)
        except BaseException as raised:
            error = [f"{type(raised).__name__}: {raised}", traceback.format_exc()]
    return {"printed": printed.getvalue(), "error": error}


def main() -> None:
    """Answer until the other side closes the pipe."""
    questions = os.fdopen(os.dup(0), encoding="utf-8")
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)  # the code, and what it starts, get neither:
    os.dup2(2, 1)  # they would read a question, or write between the answers
    space = {"__name__": "__main__"}
    for line in questions:
        number, code = json.loads(line)
        print(json.dumps([number, run(code, space)]), file=answers, flush=True)


if __name__ == "__main__":
    main()
