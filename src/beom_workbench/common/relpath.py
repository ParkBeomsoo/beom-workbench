"""Relative paths as the toolkit compares them — forward slashes, no leading './' or '/'.

`str.lstrip("./")` strips every leading '.' and '/' character, so '.github/ci.yml' became 'github/ci.yml' and '../x' became 'x';
this removes only whole './' segments (and leading slashes).
"""
from __future__ import annotations

import re

_LEAD = re.compile(r"^(?:\./|/)+")


def clean(path) -> str:
    return _LEAD.sub("", str(path or "").replace("\\", "/"))
