"""The examples in the documents, for the tests that run them."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]


def blocks(path, language):
    """The blocks of code in a document that are marked with a language."""
    text = (ROOT / path).read_text("utf-8")
    return re.findall(rf"^```{language}\n(.*?)^```$", text, re.DOTALL | re.MULTILINE)


def example(path, number):
    """What the Python in one block defines."""
    space = {}
    exec(blocks(path, "python")[number], space)
    return space
