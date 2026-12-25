"""A stand-in for Google's colab command: hands each call to the FakeColab of the test that runs."""

import argparse
import json
import os
import socket
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    asked = {
        "arguments": options.arguments,
        "given": sys.stdin.read(),
        "browser": os.environ.get("BROWSER"),
    }
    with (
        socket.create_connection(("127.0.0.1", options.port)) as line,
        line.makefile("rw", encoding="utf-8") as talk,
    ):
        talk.write(json.dumps(asked) + "\n")
        talk.flush()
        answer = json.loads(talk.readline())
    sys.stdout.write(answer["stdout"])
    sys.stderr.write(answer["stderr"])
    return answer["code"]


if __name__ == "__main__":
    sys.exit(main())
