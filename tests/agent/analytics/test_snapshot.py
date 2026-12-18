from datetime import timedelta
from unittest.mock import MagicMock
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy.dialects.postgresql import dialect

from evals.analytics.fixtures import NOW, snapshot
from lms.agent.analytics.domain import GateError
from lms.agent.analytics.snapshot import AnalyticsMoodle, read_tutor, validate_quality


@pytest.mark.asyncio
async def test_moodle_snapshot_uses_read_only_course_scoped_functions():
    moodle = snapshot()["moodle"]

    def serve(request):
        assert request.url.path == "/moodle/webservice/rest/server.php"
        assert request.method == "POST"
        fields = parse_qs(request.content.decode())
        assert fields["courseid"] == ["7"] and fields["wstoken"] == ["test-token"]
        if fields["wsfunction"] == ["local_aitutor_get_course_activity"]:
            return httpx.Response(200, json=moodle)
        assert fields["wsfunction"] == ["local_aitutor_get_enrolled_teachers"]
        return httpx.Response(
            200,
            json=[{"userid": 50, "email": "t@example.invalid", "roles": ["teacher"]}],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as http:
        client = AnalyticsMoodle(http, "https://demo.invalid/moodle", "test-token")
        result = await client.course_activity(7, moodle["since"])
        assert (result.enrolled_count, len(result.quiz_attempts)) == (2, 4)
        [teacher] = await client.teachers(7)
        assert teacher.userid == 50
        with pytest.raises(GateError, match="moodle_scope"):
            await client.course_activity(7, moodle["since"] + 1)


def test_read_tutor_queries_structured_columns_only():
    db = MagicMock()
    db.execute.return_value.mappings.side_effect = [
        [
            {
                "userid": 41,
                "day": NOW.date(),
                "turns": 2,
                "answer_seeking_blocked": 1,
                "answer_requests": 2,
            }
        ],
        [{"userid": 41, "session_id": "test"}],
        [{"userid": 41, "topics": []}],
        [{"userid": 41, "content": "Nhầm dấu"}],
        [{"userid": 41, "p_mastery": 0.4}],
    ]
    start = NOW - timedelta(days=14)
    result = read_tutor(db, 7, start, NOW)
    assert result["daily"][0]["day"] == NOW.date().isoformat()
    assert result["daily"][0]["answer_requests"] == 2
    assert result["sessions"] == [{"userid": 41, "topics": []}]
    queries = db.execute.call_args_list
    assert "FROM aitutor.v_student_tutor_daily" in str(queries[0].args[0])
    assert "answer_requests" in str(queries[0].args[0])
    assert "agent_trace.intent" in str(queries[1].args[0])
    assert "agent_trace.attempt_state" in str(queries[1].args[0])
    assert queries[0].args[1] == {
        "course": 7,
        "first": start.date(),
        "last": NOW.date(),
    }
    for call, table in zip(
        queries[1:],
        ("agent_trace", "tutor_session", "student_memory", "kc_mastery"),
        strict=True,
    ):
        compiled = call.args[0].compile(dialect=dialect())
        sql = str(compiled)
        assert f"FROM aitutor.{table}" in sql
        assert compiled.params["courseid_1"] == 7
        assert all(
            field not in sql
            for field in ("chat_message", "agent_span", ".evidence", ".summary")
        )
    assert queries[3].args[0].compile(dialect=dialect()).params["status_1"] == "open"


@pytest.mark.parametrize(
    "damage,error",
    [
        (lambda data: data.update(enrolled_count=3), "enrolment_coverage"),
        (lambda data: data["modules"].append(data["modules"][0]), "duplicate_module"),
        (
            lambda data: data["quiz_attempts"].append(data["quiz_attempts"][0]),
            "duplicate_attempt",
        ),
        (lambda data: data["quiz_attempts"][0].update(userid=999), "orphan_activity"),
        (
            lambda data: data["quiz_attempts"][0].update(at=data["since"] - 1),
            "activity_timestamp",
        ),
        (
            lambda data: data["enrolments"][0].update(
                last_access=data["observed_at"] + 121
            ),
            "activity_timestamp",
        ),
    ],
)
def test_quality_rejects_missing_or_inconsistent_rows(damage, error):
    source = snapshot()
    damage(source["moodle"])
    with pytest.raises(GateError, match=error):
        validate_quality(source, 7, checked_at=NOW)
