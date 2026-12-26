"""The addresses that a project's own code uses when a variable is not set, and those no variable can change (#406).

``liveserver.py`` decides which of them are a server elsewhere that the app would work on. This only reads text. A form
is here when public repositories have it often: ``process.env.X || "https://..."``, a default in a zod schema, NestJS's
``configService.get``, pydantic's settings, ``env("X", "...")`` of PHP and Django, and Ruby's ``ENV.fetch``.

A project nobody has read yet must not keep a command busy: no pattern here grows with the square of a line, and a file is
left after ``_MOST`` matches.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import NamedTuple

from contexer.workflow.repomap import own_files

_CODE = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte", ".astro", ".py", ".rb", ".php")
# Code the running app does not use, by the folder it is in. So is any other folder that begins with a dot, and `vendor`
# at the top or in PHP and Ruby: elsewhere that can be a page of a shop.
_NOT_THE_APP = frozenset(
    "test tests __tests__ __mocks__ e2e spec cypress playwright docs examples example fixtures site-packages".split()
)
_OF_THE_APP = (".server", ".client")  # where React Router and Remix keep code of the app itself
_NOT_THE_APP_NAME = re.compile(r"\.(?:test|spec|stories|d)\.\w+$|^(?:playwright|vitest|jest)\.config\.|^test_|_test\.py$|^conftest\.py$")
_MAX_FILES = 4000
_MAX_BYTES = 150_000
_MOST = 100

_NAME = (
    r"""(?:(?:process\.env|import\.meta\.env|os\.environ|(?<![\w.])ENV)(?:\??\.(?!get\b|fetch\b)\w+|(?:\?\.)?\[\s*["']\w+["']\s*\])"""
    r"""|\$_(?:ENV|SERVER)\[\s*["']\w+["']\s*\])"""
)
_CALL = (
    r"""(?:(?:environ\.get|env\.(?:get|str|url|db|db_url|cache)|ENV\.fetch|\b\w{0,40}[eE]nv\w{0,40})\(\s*["']\w+["']"""
    r"""|\b\w{0,40}[cC]onfig\w{0,40}\.get(?:OrThrow)?(?:<[^<>()\n]{0,60}>)?\(\s*["'][A-Z][A-Z0-9_]*["']"""
    r"""|\bconfig\(\s*["']\w+["'](?=\s*,\s*default\s*=))"""
)
# What may stand between a variable and its fallback: a bracket, a type, `.trim()`.
_AFTER = r"""(?:\s*(?:!(?!=)|\)|as\s+string\b|\.presence\b|\??\.(?:trim|toString|replace)\([^()\n]{0,60}\)))*"""
_OR = r"""\s*(?:\|\||\?\?|\?:|\bor\b)\s*\(?\s*"""
_ADDRESS = r"""["'`](?P<address>[a-z][a-z0-9+]*://[^\s"'`]+)["'`]"""
_VARIABLE = rf"(?:{_NAME}|{_CALL}){_AFTER}"
_ONE_OF_THEM = rf"(?P<names>{_VARIABLE}(?:{_OR}{_VARIABLE}){{0,4}}){_OR}"
_IN_CODE = (
    re.compile(_ONE_OF_THEM + _ADDRESS),
    # Not after DEV nor `!PROD`: Vite sets both, so what follows the `:` is not used in development.
    re.compile(rf"(?<!!)(?P<names>{_VARIABLE})(?<!\.DEV)(?<!\.DEV\))\s*\?\s*[^;:?{{}}]{{1,120}}:\s*{_ADDRESS}"),
    re.compile(rf"(?P<names>{_CALL})\s*,\s*(?:default\s*=\s*)?{_ADDRESS}"),
    re.compile(rf"""(?P<names>\bENV\.fetch\(\s*["']\w+["'])\s*\)\s*\{{\s*{_ADDRESS}"""),
    # `API_URL: z.string().url().default("https://...")`, as env schemas are written.
    re.compile(
        r"\b(?P<names>[A-Z][A-Z0-9_]*)\s*:\s*z\s*(?:\.\s*\w+\((?:[^()]|\([^()]{0,60}\)){0,120}\)\s*){0,8}\.\s*default\(\s*" + _ADDRESS
    ),
)
# `const { API_URL = "https://..." } = process.env`
_TAKEN_APART = re.compile(r"\{([^{}]{1,2000})\}\s*=\s*(?:process|import\.meta)\.env\b")
_DEFAULT = re.compile(rf"(?P<names>\b\w+)\s*(?::\s*\w+\s*)?=\s*{_ADDRESS}")
# `process.env.API_URL || DEFAULT_API`, where the file says above what that is.
_NAMED_FALLBACK = re.compile(rf"{_ONE_OF_THEM}(?P<constant>[A-Za-z_]\w{{0,60}})\b(?!\s*[.(\[])")
_CONSTANT = re.compile(rf"\b(?P<name>[A-Za-z_]\w{{0,60}})\s*(?::\s*\w+\s*)?=\s*{_ADDRESS}")
# `api_url: str = "https://..."` in a class of pydantic-settings, which reads API_URL.
_PYDANTIC = re.compile(rf"^[ \t]+(?P<names>[A-Za-z]\w*)[ \t]*:[^=\n]{{1,80}}=[ \t]*(?:Field\(\s*(?:default\s*=\s*)?)?{_ADDRESS}", re.MULTILINE)
_PREFIX = re.compile(r"""\benv_prefix\s*=\s*["'](\w+)["']""")
# No variable decides these: one project's own database, as Supabase's tools write it into the client's file, and the
# proxy of Vite's development server, which makes the calls itself.
_SUPABASE = re.compile(r"""["'`](?P<address>https://[a-z]{20}\.supabase\.co)\b(?!/storage/v1/object/public/)""")
_PROXY = re.compile(rf"""(?:\btarget|["'`][/^][^"'`\s]{{0,80}}["'`])\s*:\s*{_ADDRESS}""")

_A_NAME = re.compile(r"""(?:\benv\??\.|ENV\??\.|\[\s*["']|(?<!replace)\(\s*["'])(?!get\b|fetch\b|str\b|url\b|db\b|db_url\b|cache\b|trim\b)([A-Za-z_]\w*)""")
_A_COMMENT_LINE = ("//", "*", "/*", "<!--")


class InCode(NamedTuple):
    """An address in the code: the variables it stands for (none: whatever is set), and where it is (``src/api.ts:12``)."""

    names: tuple[str, ...]
    address: str
    where: str


def in_the_code(project: Path) -> Iterator[InCode]:
    """Each address in the project's own code that is used when a variable is not set, or always."""
    for path in [path for path in own_files(project) if path.lower().endswith(_CODE) and not of_a_test(path)][:_MAX_FILES]:
        text = text_of(project / path)
        if text is None or "://" not in text:
            continue
        used = (found for found in islice(_found(text, path), 10 * _MOST) if not _in_a_comment(text, found[2], path))
        for names, address, at in islice(used, _MOST):
            yield InCode(names, address, f"{path}:{text.count(chr(10), 0, at) + 1}")


def _found(text: str, path: str) -> Iterator[tuple[tuple[str, ...], str, int]]:
    """The names, the address, and where the first of them begins."""
    taken: set[int] = set()  # where an address stands that a variable can replace
    if re.search(r"env|config|\bz\b", text, re.IGNORECASE):
        for match, base in _matches(text):
            taken.add(base + match.start("address"))
            yield _names_in(match["names"]), match["address"], base + match.start()
        constants: dict[str, re.Match[str]] = {}
        for match in _CONSTANT.finditer(text):  # once for the file: a search for each match would grow with the square
            if not text[text.rfind("\n", 0, match.start()) + 1 : match.start()].lstrip().startswith((*_A_COMMENT_LINE, "#")):
                constants.setdefault(match["name"], match)
        for match in _NAMED_FALLBACK.finditer(text) if constants else ():
            if (said := constants.get(match["constant"])) is not None:
                taken.add(said.start("address"))
                yield _names_in(match["names"]), said["address"], match.start()
    if path.endswith(".py") and "BaseSettings" in text:
        prefix = found[1] if (found := _PREFIX.search(text)) else ""
        for match in _PYDANTIC.finditer(text):
            of_class = text[text.rfind("\nclass ", 0, match.start()) + 1 : match.start()].partition("\n")[0]
            if "Settings" in of_class:
                yield (f"{prefix}{match['names']}".upper(),), match["address"], match.start("names")
    of_vite = path.rsplit("/", 1)[-1].startswith("vite.config.")
    for pattern in (_SUPABASE, *([_PROXY] if of_vite else [])):
        for match in pattern.finditer(text):
            if match.start("address") not in taken:
                taken.add(match.start("address"))
                yield (), match["address"], match.start()


def _matches(text: str) -> Iterator[tuple[re.Match[str], int]]:
    for pattern in _IN_CODE:
        for match in pattern.finditer(text):
            yield match, 0
    for group in _TAKEN_APART.finditer(text):
        for match in _DEFAULT.finditer(group[1]):
            yield match, group.start(1)


def _names_in(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_A_NAME.findall(text) or [text]))


def _in_a_comment(text: str, at: int, path: str) -> bool:
    before = text[text.rfind("\n", 0, at) + 1 : at]
    if path.endswith((".py", ".rb", ".php")) and re.search(r"(?:^|\s)#(?!\{)", before):
        return True
    if path.endswith(".py"):
        return any(text.count(quotes, 0, at) % 2 for quotes in ('"""', "'''"))
    if path.endswith((".vue", ".svelte", ".astro")) and text.rfind("<!--", 0, at) > text.rfind("-->", 0, at):
        return True
    before = before.rpartition("*/")[2]  # `/** @type {string} */ const API = ...`
    if before.lstrip().startswith(_A_COMMENT_LINE) or re.search(r"(?:^|\s)//", before):
        return True
    begun = text.rfind("/*", 0, at)
    while begun > 0 and text[begun - 1] not in " \t\n{(;,":  # "src/*" is a pattern for files
        begun = text.rfind("/*", 0, begun)
    return begun >= 0 and text.find("*/", begun) >= at


def text_of(file: Path) -> str | None:
    """What stands in ``file``; None when it is no text file of a common size, nor a file at all (a link to a device)."""
    try:
        return file.read_text(encoding="utf-8") if file.is_file() and file.stat().st_size <= _MAX_BYTES else None
    except (OSError, UnicodeDecodeError):
        return None


def of_a_test(path: str) -> bool:
    """Whether the running app does not use the file: a test, a story, a type, an example, or what a tool made."""
    *folders, name = path.lower().split("/")
    if "vendor" in (folders if name.endswith((".php", ".rb")) else folders[:1]) or _NOT_THE_APP_NAME.search(name):
        return True
    return any(folder in _NOT_THE_APP or (folder.startswith(".") and folder not in _OF_THE_APP) for folder in folders)


def named_in(project: Path, names: set[str]) -> set[str]:
    """Those of ``names`` that stand in a file of the project the app may use: its code, a schema, a configuration."""
    found: set[str] = set()
    for path in own_files(project)[:_MAX_FILES] if names else ():
        name = path.rsplit("/", 1)[-1].lower()
        if found == names:
            break
        if not name.startswith(".env") and not name.endswith((".md", ".mdx", ".txt")) and not of_a_test(path):
            text = text_of(project / path) or ""
            words = set(re.findall(r"\w+", text))
            if "BaseSettings" in text:  # pydantic reads API_URL for `api_url`
                words |= {word.upper() for word in words}
            found |= {each for each in names - found if each in words or (not each.isidentifier() and each in text)}
    return found
