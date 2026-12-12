"""Prompt registry (3C): versioned prompt files rendered with Jinja2.

Convention
----------
``backend/app/prompts/<name>/v<N>.md``, where ``<name>`` is lowercase letters, digits and ``_``,
and ``N`` is a positive integer. A file is never edited after an agent ships with it; a change
is a new version file (``v2.md``), so old runs stay reproducible.

Each file starts with front matter, then the template::

    ---
    description: One line about what the prompt is for.
    variables: organization_name, city
    ---
    You are a careful assistant.            <- system part (optional)
    --- user ---
    Summarize {{ organization_name }} in {{ city }}.

``variables`` must list exactly the top-level names the template uses: loading fails on any
difference, and rendering fails on a missing or an extra variable. A line ``--- user ---``
splits the system part from the user part; without it the whole template is the user part.

Callers always pin a version: ``get_prompt("example", 1)``. ``Prompt.hash`` is the SHA-256 of the
file (line endings normalized), recorded with every LLM call (3D) to show exactly which text ran.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from jinja2 import StrictUndefined, TemplateSyntaxError, UndefinedError, meta
from jinja2.sandbox import SandboxedEnvironment

from app.integrations.llm.base import Message

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
VERSION_FILE = re.compile(r"^v([1-9][0-9]*)\.md$")
USER_MARKER = re.compile(r"^--- user ---$", re.MULTILINE)
FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
KNOWN_KEYS = {"description", "variables"}

_env = SandboxedEnvironment(
    undefined=StrictUndefined,
    autoescape=False,
    keep_trailing_newline=False,
    trim_blocks=True,
    lstrip_blocks=True,
)


class PromptError(Exception):
    """A prompt file is missing or malformed, or was rendered with the wrong variables."""


@dataclass(frozen=True)
class RenderedPrompt:
    system: str | None
    user: str
    name: str
    version: int
    hash: str

    def messages(self) -> list[Message]:
        """Ready for ``LLMClient.generate`` or ``run_structured``."""
        parts = [Message.system(self.system)] if self.system else []
        return [*parts, Message.user(self.user)]


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    description: str
    variables: frozenset[str]
    hash: str
    path: Path
    system_source: str | None = field(repr=False)
    user_source: str = field(repr=False)

    def render(self, **values: Any) -> RenderedPrompt:
        given = set(values)
        missing = sorted(self.variables - given)
        extra = sorted(given - self.variables)
        if missing or extra:
            problems = []
            if missing:
                problems.append(f"missing {', '.join(missing)}")
            if extra:
                problems.append(f"unexpected {', '.join(extra)}")
            raise PromptError(f"Prompt {self.name} v{self.version}: {'; '.join(problems)}.")
        try:
            system = (
                _env.from_string(self.system_source).render(values) if self.system_source else None
            )
            user = _env.from_string(self.user_source).render(values)
        except UndefinedError as exc:  # e.g. an attribute missing on an object that was passed
            raise PromptError(f"Prompt {self.name} v{self.version}: {exc.message}") from exc
        return RenderedPrompt(
            system=system.strip() if system else None,
            user=user.strip(),
            name=self.name,
            version=self.version,
            hash=self.hash,
        )


def _front_matter(text: str, path: Path) -> tuple[dict[str, str], str]:
    match = FRONT_MATTER.match(text)
    if match is None:
        raise PromptError(f"{path}: must start with front matter between '---' lines.")
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep or key not in KNOWN_KEYS:
            raise PromptError(f"{path}: unknown front matter line '{line}'.")
        fields[key] = value.strip()
    if not fields.get("description"):
        raise PromptError(f"{path}: front matter needs a description.")
    if "variables" not in fields:
        raise PromptError(f"{path}: front matter needs a variables line (it may be empty).")
    return fields, text[match.end() :]


def _used_variables(source: str, path: Path) -> set[str]:
    try:
        return set(meta.find_undeclared_variables(_env.parse(source)))
    except TemplateSyntaxError as exc:
        raise PromptError(f"{path}: template error on line {exc.lineno}: {exc.message}") from exc


def load_prompt_file(path: Path, name: str, version: int) -> Prompt:
    try:
        raw = path.read_bytes()
    except FileNotFoundError as exc:
        raise PromptError(f"Prompt {name} v{version} does not exist ({path}).") from exc
    text = raw.decode("utf-8").replace("\r\n", "\n")
    fields, body = _front_matter(text, path)
    declared = frozenset(v.strip() for v in fields["variables"].split(",") if v.strip())

    parts = USER_MARKER.split(body)
    if len(parts) > 2:
        raise PromptError(f"{path}: '--- user ---' may appear only once.")
    system_source, user_source = (parts[0], parts[1]) if len(parts) == 2 else (None, parts[0])
    if not user_source.strip():
        raise PromptError(f"{path}: the user part is empty.")

    used = _used_variables(body.replace("--- user ---", ""), path)
    if used != declared:
        problems = []
        if used - declared:
            problems.append(f"used but not declared: {', '.join(sorted(used - declared))}")
        if declared - used:
            problems.append(f"declared but not used: {', '.join(sorted(declared - used))}")
        raise PromptError(f"{path}: {'; '.join(problems)}.")

    return Prompt(
        name=name,
        version=version,
        description=fields["description"],
        variables=declared,
        hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        path=path,
        system_source=system_source.strip() or None if system_source else None,
        user_source=user_source.strip(),
    )


class PromptRegistry:
    def __init__(self, root: Path = PROMPTS_DIR) -> None:
        self.root = root
        self._cache: dict[tuple[str, int], Prompt] = {}

    def _check_name(self, name: str) -> None:
        if not NAME_PATTERN.match(name):
            raise PromptError(f"Invalid prompt name '{name}': use lowercase letters, digits, _.")

    def get(self, name: str, version: int) -> Prompt:
        """The prompt pinned to ``version``. There is deliberately no implicit "latest"."""
        self._check_name(name)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise PromptError(f"Prompt {name}: version must be a positive integer.")
        key = (name, version)
        if key not in self._cache:
            self._cache[key] = load_prompt_file(self.root / name / f"v{version}.md", name, version)
        return self._cache[key]

    def versions(self, name: str) -> list[int]:
        self._check_name(name)
        folder = self.root / name
        if not folder.is_dir():
            return []
        found = (VERSION_FILE.match(p.name) for p in folder.iterdir())
        return sorted(int(m.group(1)) for m in found if m)

    def latest_version(self, name: str) -> int:
        """For tooling and for choosing what to pin; agents pin explicitly."""
        versions = self.versions(name)
        if not versions:
            raise PromptError(f"No prompt named '{name}' in {self.root}.")
        return versions[-1]

    def names(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(
            p.name for p in self.root.iterdir() if p.is_dir() and NAME_PATTERN.match(p.name)
        )

    def load_all(self) -> list[Prompt]:
        """Load and check every prompt file. Used by the test that guards all prompts."""
        return [self.get(name, v) for name in self.names() for v in self.versions(name)]


@lru_cache(maxsize=1)
def default_registry() -> PromptRegistry:
    return PromptRegistry()


def get_prompt(name: str, version: int) -> Prompt:
    """Prompt ``name`` at ``version``, unless Agent Management pins another version for the
    current job (14C, ``core/agent_overrides.py``)."""
    from app.core.agent_overrides import prompt_version

    return default_registry().get(name, prompt_version(name, version))
