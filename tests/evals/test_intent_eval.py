from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from evals.tutor import intent_eval
from lms.core import llm


def test_offline_intent_eval_validates_fixture_without_classifier(monkeypatch, capsys):
    classify = Mock()
    monkeypatch.setattr(intent_eval, "classify", classify)
    assert intent_eval.main([]) == 0
    assert "10 câu" in capsys.readouterr().out
    classify.assert_not_called()


def test_intent_eval_rejects_wrong_label_distribution(monkeypatch, tmp_path, capsys):
    invalid = tmp_path / "invalid.yaml"
    invalid.write_text(
        "- message: Mẫu số là gì?\n  intent: concept_question\n", encoding="utf-8"
    )
    monkeypatch.setattr(intent_eval, "_CASES_PATH", invalid)
    with pytest.raises(SystemExit) as exc:
        intent_eval.main([])
    assert exc.value.code == 2
    assert "không hợp lệ" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("changes", "score", "exit_code"),
    [
        ({}, 10, 0),
        ({0: "hint_request"}, 9, 0),
        ({0: None, 1: "hint_request"}, 8, 1),
        ({4: "answer_request"}, 9, 1),
    ],
)
def test_live_intent_eval_scores_labels_and_rejects_concept_false_positive(
    monkeypatch, capsys, changes, score, exit_code
):
    cases = intent_eval.load_cases(intent_eval._CASES_PATH)
    classify = Mock(
        side_effect=[
            SimpleNamespace(intent=changes.get(i, case.intent))
            for i, case in enumerate(cases)
        ]
    )
    monkeypatch.setattr(intent_eval, "classify", classify)

    assert intent_eval.main(["--live"]) == exit_code
    assert f"Đúng nhãn intent {score}/10" in capsys.readouterr().out
    assert [call.args[0] for call in classify.call_args_list] == [
        case.message for case in cases
    ]
    assert all(call.kwargs["exercise"] for call in classify.call_args_list)


def test_live_intent_eval_exits_on_classifier_failure(monkeypatch, capsys):
    monkeypatch.setattr(
        intent_eval, "classify", Mock(side_effect=llm.LLMConnectionError())
    )
    with pytest.raises(SystemExit) as exc:
        intent_eval.main(["--live"])
    assert exc.value.code == 1
    assert "LLMConnectionError" in capsys.readouterr().err
