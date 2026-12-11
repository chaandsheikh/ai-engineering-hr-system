"""Independent: no code from the app, no way in but the public door, nothing secret in Git."""

import ast
import subprocess
import sys
from pathlib import Path

from evaluator.cards import load

ROOT = Path(__file__).parents[1]
FILES = sorted((ROOT / "evaluator").glob("*.py")) + sorted((ROOT / "tests").glob("*.py"))
ALLOWED = set(sys.stdlib_module_names) | {"evaluator", "httpx", "yaml", "pytest"}


def test_only_the_standard_library_and_three_packages_are_imported():
    for file in FILES:
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0, f"{file.name}: relative import"
                names = [node.module]
            for name in names:
                assert name.split(".")[0] in ALLOWED, f"{file.name} imports {name}"


def test_the_assistant_is_never_called_behind_horillas_back():
    for file in (ROOT / "evaluator").glob("*.py"):
        text = file.read_text(encoding="utf-8")
        assert "8100" not in text and "/v1/chat" not in text, file.name
        assert "importlib" not in text and "sys.path" not in text, file.name


def test_forty_cards():
    dev, reg = load("development"), load("regression")
    assert (len(dev), len(reg)) == (30, 10)
    assert {c.kind for c in dev} == {"everyday", "follow-up", "no-answer", "tricky", "forbidden"}
    assert {"maya", "jordan", "ravi"} <= {c.who for c in dev}
    assert len([c for c in dev + reg if c.quick]) == 10
    assert len({c.id for c in dev + reg}) == 40


def test_secrets_records_and_holdout_are_gitignored():
    paths = [".env", "holdout/holdout.yaml", "runs/x/raw.jsonl", ".test-copy.json"]
    for path in paths:
        done = subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT)
        assert done.returncode == 0, path


def test_holdout_text_never_comes_out(tmp_path, capsys):
    import pytest

    from evaluator.cards import BadCards

    (tmp_path / "holdout.yaml").write_text("- {id: H01, kind: oops SECRET QUESTION\n", encoding="utf-8")
    with pytest.raises(BadCards) as error:
        load("holdout", tmp_path)
    assert "SECRET" not in str(error.value) and error.value.__cause__ is None
