"""Validated, hashable version keys. Keep the original text for records."""

from functools import lru_cache
import re

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
_NUM = r"(?:0|[1-9][0-9]{0,8})"
_CORE = rf"{_NUM}\.{_NUM}\.{_NUM}"
_IDS = r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*"
_GRAMMAR = {
    "plain": re.compile(_CORE),
    "wren": re.compile(rf"({_CORE})(?:-({_IDS}))?(?:\+{_IDS})?"),
    "heron": re.compile(rf"(?:({_NUM})!)?({_NUM}(?:\.{_NUM}){{0,4}})"
                        rf"(?:(a|b|rc|\.post|\.dev)({_NUM}))?"),
    "crane": re.compile(rf"(?:({_NUM}):)?([0-9][a-zA-Z0-9.+~]*)"
                        r"(?:-([a-zA-Z0-9.+~]+))?"),
}
_SUFFIX = (".dev", "a", "b", "rc", None, ".post")
_RANK = {"~": -1, ".": 128, "+": 129}


def _part(text):
    # Explicit terminators compare a tilde before even an exhausted run.
    pairs = []
    for chars, digits in re.findall(r"([^0-9]*)([0-9]*)", text):
        if len(digits) > 9:
            raise ValueError("digit run too long")
        ranks = tuple(_RANK.get(c, ord(c)) for c in chars) + (0,)
        pairs.append((ranks, int(digits or "0")))
    # findall includes the final empty match, equivalent to an absent pair.
    return tuple(pairs)


def order(ecosystem, text):
    if (ecosystem not in ECOSYSTEMS or not isinstance(text, str)
            or len(text) > 64 or not text.isascii()):
        raise ValueError("invalid version")
    return _parse(ecosystem, text)


@lru_cache(maxsize=32768)
def _parse(ecosystem, text):
    match = _GRAMMAR[ecosystem].fullmatch(text)
    if not match:
        raise ValueError("invalid version")
    if ecosystem == "plain":
        return tuple(map(int, text.split(".")))
    if ecosystem == "wren":
        core, pre = match.groups()
        ids = []
        if pre:
            for item in pre.split("."):
                if item.isdigit():
                    if not re.fullmatch(_NUM, item):
                        raise ValueError("invalid numeric identifier")
                    ids.append((1, int(item)))
                else:
                    ids.append((0, item))
        return tuple(map(int, core.split("."))), pre is None, tuple(ids)
    if ecosystem == "heron":
        epoch, release, suffix, serial = match.groups()
        parts = tuple(map(int, release.split(".")))
        return int(epoch or 0), parts + (0,) * (5-len(parts)), _SUFFIX.index(suffix), int(serial or 0)
    epoch, upstream, revision = match.groups()
    return int(epoch or 0), _part(upstream), _part(revision or "0")
