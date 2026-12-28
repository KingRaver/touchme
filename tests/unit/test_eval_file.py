"""The shape of evals/td_eval.xml. Its answers are checked live by tests/integration/test_eval.py."""

import xml.etree.ElementTree as ET
from pathlib import Path

from build_fixture import ROOT, cue_rows, sensor_rows

EVAL_FILE = Path(__file__).resolve().parents[2] / "evals" / "td_eval.xml"


def pairs() -> list[tuple[str, str]]:
    root = ET.parse(EVAL_FILE).getroot()
    assert root.tag == "evaluation"
    assert all(child.tag == "qa_pair" for child in root)
    return [(p.findtext("question", ""), p.findtext("answer", "")) for p in root]


def test_ten_distinct_questions_with_short_answers():
    found = pairs()
    assert len(found) == 10
    assert len({question for question, _ in found}) == 10
    for question, answer in found:
        assert question.strip().endswith((".", "?"))
        assert answer and answer == answer.strip() and len(answer.split()) == 1


def test_no_question_names_its_own_answer():
    for question, answer in pairs():
        if len(answer) > 2:  # a bare number can appear in a question by chance
            assert answer not in question


def test_network_paths_in_questions_are_inside_the_fixture():
    for question, _ in pairs():
        for word in question.split():
            if word.startswith("/"):
                assert word.startswith(f"{ROOT}/")


def test_table_answers_match_the_generated_data():
    answers = {answer for _, answer in pairs()}
    atrium = [(int(s), cue) for cue, zone, s in cue_rows()[1:] if zone == "atrium"]
    assert max(atrium)[1] in answers
    humidity = [float(row[1]) for row in sensor_rows()[1:]]
    assert str(humidity.index(max(humidity))) in answers
