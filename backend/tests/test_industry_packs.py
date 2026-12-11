"""5E: industry pack loader and the shipped packs."""

import copy
from pathlib import Path

import pytest
import yaml

from app.services.industry_packs import (
    GENERIC,
    PACKS_DIR,
    PackError,
    load_packs,
    pack_for,
)
from app.services.taxonomy import get_taxonomy


def shipped(name: str) -> dict:
    return yaml.safe_load((PACKS_DIR / name / "pack.yaml").read_text(encoding="utf-8"))


def write(root: Path, folder: str, data) -> None:
    (root / folder).mkdir(parents=True, exist_ok=True)
    text = data if isinstance(data, str) else yaml.safe_dump(data, sort_keys=False)
    (root / folder / "pack.yaml").write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path):
    write(tmp_path, GENERIC, shipped(GENERIC))
    return tmp_path


def test_shipped_packs_load_and_cover_the_roadmap_industries():
    packs = load_packs()
    assert {"education", "media_creator", GENERIC} <= set(packs)
    taxonomy = get_taxonomy()
    for industry, pack in packs.items():
        assert industry == pack.industry
        assert pack.is_generic or taxonomy.get(industry) is not None
        assert all(point.questions for point in pack.pain_points)


def test_unknown_industries_fall_back_to_generic():
    packs = load_packs()
    assert pack_for("education", packs).industry == "education"
    for industry in ("retail", "unknown", None, ""):
        assert pack_for(industry, packs).industry == GENERIC


def test_a_new_industry_needs_only_a_new_folder(root):
    retail = copy.deepcopy(shipped(GENERIC))
    retail.update(industry="retail", name="Retail", sub_industries=["store"])
    write(root, "retail", retail)
    assert pack_for("retail", load_packs(root)).name == "Retail"


def broken(change):
    data = copy.deepcopy(shipped("education"))
    change(data)
    return data


@pytest.mark.parametrize(
    ("folder", "data", "message"),
    [
        ("education", "industry: [unclosed", "education/pack.yaml"),
        ("education", "- just a list", "YAML mapping"),
        ("education", broken(lambda d: d.update(version=2)), "version"),
        ("education", broken(lambda d: d.update(colour="blue")), "colour"),
        ("education", broken(lambda d: d.update(pain_points=[])), "pain_points"),
        ("education", broken(lambda d: d["pain_points"][0].pop("questions")), "questions"),
        ("education", broken(lambda d: d["departments"][0].update(id="Bad Id")), "lowercase"),
        ("education", broken(lambda d: d["workflows"][0].update(departments=["ghost"])), "ghost"),
        ("education", broken(lambda d: d["pain_points"][0].update(workflows=["nope"])), "nope"),
        (
            "education",
            broken(lambda d: d["departments"].append(dict(d["departments"][0]))),
            "duplicate departments",
        ),
        ("education", broken(lambda d: d.update(sub_industries=["clinic"])), "clinic"),
        ("schools", broken(lambda d: None), "does not match its folder"),
        ("space", broken(lambda d: d.update(industry="space")), "not in knowledge/taxonomy"),
    ],
)
def test_loader_rejects_malformed_packs(root, folder, data, message):
    write(root, folder, data)
    with pytest.raises(PackError, match=message):
        load_packs(root)


def test_generic_pack_is_required(tmp_path):
    write(tmp_path, "education", shipped("education"))
    with pytest.raises(PackError, match="generic"):
        load_packs(tmp_path)


def test_folder_without_pack_file_is_an_error(root):
    (root / "retail").mkdir()
    with pytest.raises(PackError, match="missing pack.yaml"):
        load_packs(root)
