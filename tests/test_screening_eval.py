"""Report-filter sample reports and the measurement command (approved by Omar 19 Nov 2026)."""

import json
import subprocess
import sys

import yaml

from cheqworld.config import PROJECT_ROOT, Settings
from cheqworld.config_files import load_screening, load_taxonomy
from cheqworld.screening.service import evaluate

FILE = PROJECT_ROOT / "tests" / "fixtures" / "screening_examples.yaml"
EXAMPLES = yaml.safe_load(FILE.read_text(encoding="utf-8"))["examples"]
CONFIG = Settings(_env_file=None).config_dir


def test_examples_file_is_balanced():
    assert len(EXAMPLES) >= 60
    assert sum(e["held"] for e in EXAMPLES) >= 25
    assert sum(not e["held"] for e in EXAMPLES) >= 25
    assert {e["lang"] for e in EXAMPLES} == {"en", "hi", "hinglish"}


def test_word_rules_on_examples_without_model():
    rules_only = [e for e in EXAMPLES if e["rules"]]
    result = evaluate(load_screening(CONFIG), load_taxonomy(CONFIG), rules_only, model=None)
    assert result["total"] == len(rules_only)
    assert result["held_wrongly"] == 0, result["wrongly_held_examples"]
    assert result["missed"] <= 6, result["missed_examples"]
    assert result["held_correctly"] + result["passed_correctly"] + result["missed"] \
        + result["held_wrongly"] == result["total"]


def test_eval_cli_runs_without_model():
    out = subprocess.run([sys.executable, "-m", "cheqworld.cli", "eval-screening", "--no-model"],
                         capture_output=True, text=True, cwd=PROJECT_ROOT, check=True)
    result = json.loads(out.stdout)
    assert result["total"] == len(EXAMPLES) and result["model"] == "off"
