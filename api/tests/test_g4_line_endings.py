"""G4: the palette check passes in a Windows checkout and in any system encoding."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def git(*args, cwd: Path) -> None:
    subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True)


def check_palette(root: Path, **environment) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, 'scripts/sync_palette.py', '--check'],
        cwd=root, env={**os.environ, **environment}, capture_output=True, text=True,
    )


@pytest.mark.skipif(shutil.which('git') is None, reason='needs git')
def test_palette_files_survive_a_checkout_that_converts_line_endings(tmp_path):
    source, checkout = tmp_path / 'source', tmp_path / 'checkout'
    for part in ('.gitattributes', 'scripts', 'frontend/brand', 'frontend/src/palette.css', 'frontend/src/ui-palette.css'):
        target = source / part
        target.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if (ROOT / part).is_dir() else shutil.copy)(ROOT / part, target)
    git('init', '-q', cwd=source)
    git('add', '-A', cwd=source)
    git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false', 'commit', '-qm', 't', cwd=source)
    git('clone', '-q', '-c', 'core.autocrlf=true', str(source), str(checkout), cwd=tmp_path)
    assert b'\r\n' in (checkout / 'scripts' / 'sync_palette.py').read_bytes()  # the conversion is on
    result = check_palette(checkout)
    assert result.returncode == 0, result.stderr


def test_palette_check_does_not_depend_on_the_system_encoding():
    result = check_palette(ROOT, LC_ALL='C', PYTHONCOERCECLOCALE='0', PYTHONUTF8='0')
    assert result.returncode == 0, result.stderr
