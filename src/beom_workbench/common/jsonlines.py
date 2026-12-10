"""Split JSON Lines output (one JSON value per line) into its lines.

JSON Lines records end with "\\n" only. str.splitlines() also breaks on U+2028, U+2029, U+0085 and a few control
characters, which JSON writers leave unescaped inside strings (Python with ensure_ascii=False, Node's JSON.stringify).
A web page or agent message that carries one of them cut its record in two, and the record was lost: a screen capture
of such a page failed as a whole, and an agent's result line went missing.
"""


def split(text: str) -> list[str]:
    """The records of a JSON Lines text, in order (a trailing "\\r" is left to json.loads, which treats it as space)."""
    return (text or "").split("\n")
