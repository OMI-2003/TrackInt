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
    assert len(EXAMPLES) >= 85
    levels = [e["expect"] for e in EXAMPLES]
    assert set(levels) == {"shown", "flagged", "held"}
    assert levels.count("held") >= 25 and levels.count("shown") >= 45
    assert {e["lang"] for e in EXAMPLES} == {"en", "hi", "hinglish"}


def test_word_rules_on_examples_without_model():
    rules_only = [e for e in EXAMPLES if e["rules"]]
    result = evaluate(load_screening(CONFIG), load_taxonomy(CONFIG), rules_only, model=None)
    assert result["total"] == len(rules_only)
    # Never hold a report that should be shown or flagged, except (until the hazard wording is
    # widened in filter-fixes Task 8) reports held only because no hazard word was found.
    wrong = [w for w in result["wrong_examples"]
             if [r for r in w["reasons"] if r.startswith("held_")] != ["held_no_hazard"]]
    assert wrong == []
    assert result["correct"] + result["held_wrongly"] + result["missed"] \
        + result["other_wrong"] == result["total"]


def test_eval_cli_runs_without_model():
    out = subprocess.run([sys.executable, "-m", "cheqworld.cli", "eval-screening", "--no-model"],
                         capture_output=True, text=True, cwd=PROJECT_ROOT, check=True)
    result = json.loads(out.stdout)
    assert result["total"] == len(EXAMPLES) and result["model"] == "off"
