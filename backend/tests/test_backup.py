"""Backup and restore (15H)."""

import json
import shutil

import pytest

from scripts import restore_drill
from scripts.backup import libpq_url

needs_pg_tools = pytest.mark.skipif(
    not (shutil.which("pg_dump") and shutil.which("pg_restore")), reason="needs pg_dump"
)


def test_libpq_url_drops_the_driver():
    assert libpq_url("postgresql+asyncpg://u:p@h:5432/db") == "postgresql://u:p@h:5432/db"


def test_only_known_version_skew_errors_are_tolerated():
    harmless = (
        "pg_restore: error: could not execute query: ERROR:  unrecognized configuration "
        'parameter "transaction_timeout"\nCommand was: SET transaction_timeout = 0;\n'
        "pg_restore: warning: errors ignored on restore: 1"
    )
    assert restore_drill.restore_errors(harmless) == []
    real = harmless + '\npg_restore: error: could not execute query: ERROR:  relation "x" exists'
    assert len(restore_drill.restore_errors(real)) == 1


@needs_pg_tools
async def test_restore_drill_recovers_a_known_record_set():
    assert await restore_drill.self_test() == 0


@needs_pg_tools
async def test_restore_drill_catches_a_damaged_backup(tmp_path, monkeypatch):
    """A manifest promising rows the dump lacks (a truncated or wrong backup) fails the drill."""
    real_drill = restore_drill.drill

    async def tampered(folder, keep=False, content_check=False):
        manifest = json.loads((folder / "manifest.json").read_text())
        manifest["tables"]["organizations"] += 1
        (folder / "manifest.json").write_text(json.dumps(manifest))
        return await real_drill(folder, keep=keep, content_check=content_check)

    monkeypatch.setattr(restore_drill, "drill", tampered)
    assert await restore_drill.self_test() == 1
