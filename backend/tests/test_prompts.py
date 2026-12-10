"""Prompt registry (3C): convention, variable checks, hashing and golden renders."""

from pathlib import Path

import pytest

from app.core.prompts import PromptError, PromptRegistry, default_registry, get_prompt

GOLDEN = Path(__file__).parent / "golden" / "prompts"
EXAMPLE_VALUES = {
    "organization": {"name": "Sunrise Public School", "city": "Patna"},
    "focus_areas": ["admissions", "fee collection"],
    "max_sentences": 3,
}


def write(root: Path, name: str, version: int, text: str) -> Path:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"v{version}.md"
    path.write_text(text, encoding="utf-8")
    return path


SIMPLE = """---
description: Test prompt.
variables: who
---
Say hello to {{ who }}.
"""


def test_every_prompt_in_the_repo_loads_and_declares_its_variables():
    prompts = default_registry().load_all()
    assert prompts, "expected at least the example prompt"
    for prompt in prompts:
        assert prompt.description and len(prompt.hash) == 64


@pytest.mark.parametrize(
    ("golden", "values"),
    [
        ("example_v1.txt", EXAMPLE_VALUES),
        (
            "example_v1_minimal.txt",
            {
                "organization": {"name": "Lotus Clinic", "city": None},
                "focus_areas": [],
                "max_sentences": 1,
            },
        ),
    ],
)
def test_golden_renders(golden, values):
    """If this fails after an intended change, the prompt needs a new version file, not an edit."""
    rendered = get_prompt("example", 1).render(**values)
    actual = f"[system]\n{rendered.system}\n[user]\n{rendered.user}\n"
    assert actual == (GOLDEN / golden).read_text(encoding="utf-8")


def test_rendered_prompt_becomes_messages():
    rendered = get_prompt("example", 1).render(**EXAMPLE_VALUES)
    system, user = rendered.messages()
    assert (system.role, user.role) == ("system", "user")
    assert (rendered.name, rendered.version) == ("example", 1)
    assert rendered.hash == get_prompt("example", 1).hash


def test_missing_variable_raises():
    with pytest.raises(PromptError, match="missing focus_areas, max_sentences"):
        get_prompt("example", 1).render(organization={"name": "X"})


def test_extra_variable_raises():
    values = {**EXAMPLE_VALUES, "tone": "friendly"}
    with pytest.raises(PromptError, match="unexpected tone"):
        get_prompt("example", 1).render(**values)


def test_missing_attribute_inside_a_variable_raises():
    values = {**EXAMPLE_VALUES, "organization": {"city": "Patna"}}
    with pytest.raises(PromptError, match="name"):
        get_prompt("example", 1).render(**values)


def test_changing_a_prompt_file_changes_its_hash(tmp_path):
    path = write(tmp_path, "greet", 1, SIMPLE)
    before = PromptRegistry(tmp_path).get("greet", 1).hash
    path.write_text(SIMPLE.replace("hello", "hi"), encoding="utf-8")
    after = PromptRegistry(tmp_path).get("greet", 1).hash
    assert before != after

    # Line endings alone do not change it.
    path.write_bytes(SIMPLE.replace("\n", "\r\n").encode())
    assert PromptRegistry(tmp_path).get("greet", 1).hash == before


def test_versions_are_pinned_and_listed(tmp_path):
    write(tmp_path, "greet", 1, SIMPLE)
    write(tmp_path, "greet", 2, SIMPLE.replace("hello", "good morning"))
    (tmp_path / "greet" / "notes.txt").write_text("ignored")
    registry = PromptRegistry(tmp_path)

    assert registry.versions("greet") == [1, 2] and registry.latest_version("greet") == 2
    assert registry.get("greet", 1).render(who="Asha").user == "Say hello to Asha."
    assert registry.get("greet", 2).render(who="Asha").user == "Say good morning to Asha."
    assert registry.get("greet", 1).system_source is None
    assert registry.names() == ["greet"]

    for bad in (0, -1, "1", True):
        with pytest.raises(PromptError, match="positive integer"):
            registry.get("greet", bad)
    with pytest.raises(PromptError, match="does not exist"):
        registry.get("greet", 3)
    with pytest.raises(PromptError, match="No prompt named"):
        registry.latest_version("missing")


@pytest.mark.parametrize("name", ["../secrets", "Greet", "greet-v1", "", "1greet"])
def test_names_cannot_escape_the_prompt_folder(tmp_path, name):
    with pytest.raises(PromptError, match="Invalid prompt name"):
        PromptRegistry(tmp_path).get(name, 1)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("Say hello to {{ who }}.\n", "must start with front matter"),
        (SIMPLE.replace("variables: who", "variables: who, extra"), "declared but not used: extra"),
        (SIMPLE.replace("variables: who", "variables:"), "used but not declared: who"),
        (SIMPLE.replace("description: Test prompt.\n", ""), "needs a description"),
        (SIMPLE.replace("variables: who\n", ""), "needs a variables line"),
        (SIMPLE.replace("variables: who", "variables: who\nmodel: x"), "unknown front matter"),
        (SIMPLE.replace("{{ who }}", "{{ who }"), "template error"),
        (SIMPLE + "--- user ---\nA\n--- user ---\nB\n", "only once"),
        (
            SIMPLE.replace("Say hello to {{ who }}.", "Sys {{ who }}\n--- user ---\n"),
            "user part is empty",
        ),
    ],
)
def test_malformed_files_fail_on_load(tmp_path, text, message):
    write(tmp_path, "bad", 1, text)
    with pytest.raises(PromptError, match=message):
        PromptRegistry(tmp_path).get("bad", 1)


def test_templates_are_sandboxed(tmp_path):
    write(
        tmp_path,
        "evil",
        1,
        "---\ndescription: x\nvariables: who\n---\n{{ who.__class__.__mro__ }}\n",
    )
    with pytest.raises(Exception):  # noqa: B017 - the sandbox raises SecurityError
        PromptRegistry(tmp_path).get("evil", 1).render(who="x")
