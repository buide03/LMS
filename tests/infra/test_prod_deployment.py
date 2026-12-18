import codecs
import json
import re
from io import BytesIO, TextIOWrapper
from pathlib import Path

import pytest
import yaml

from infra.prod.deploy_files import main, prepare_env, prepare_export, save_token

PROD = Path(__file__).resolve().parents[2] / "infra/prod"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("timezone", "'Asia/Ho_Chi_Minh'"),
        ("forcetimezone", "'Asia/Ho_Chi_Minh'"),
        ("lang", "'vi'"),
        ("lockoutthreshold", "10"),
        ("lockoutwindow", "1800"),
        ("lockoutduration", "1800"),
        ("passwordpolicy", "1"),
        ("minpasswordlength", "8"),
        ("minpassworddigits", "1"),
        ("minpasswordlower", "1"),
        ("minpasswordupper", "0"),
        ("minpasswordnonalphanum", "0"),
    ],
)
def test_moodle_hardening_sets_production_preferences(name, value):
    script = (PROD / "hardening.php").read_text(encoding="utf-8")
    settings = script.split("$settings = [", 1)[1].split("];", 1)[0]
    assert re.findall(rf"(?m)^\s*'{name}'\s*=>\s*([^,\n]+),", settings) == [value]


def test_moodle_hardening_limits_participant_list_to_teachers():
    script = (PROD / "hardening.php").read_text(encoding="utf-8")
    assert "'showuseridentity' => 'idnumber'," in script
    assert "set_config('participantsperpage', 100, 'moodlecourse');" in script
    assert "'moodle/course:viewparticipants', 'moodle/user:viewdetails'" in script
    assert (
        "assign_capability($capability, CAP_PREVENT, $studentroleid, $syscontext->id, true);"
        in script
    )


def test_moodle_theme_sets_friendly_brand_and_course_banner():
    theme = (PROD / "theme.php").read_text(encoding="utf-8")
    assert "set_config('brandcolor', '#4f46e5', 'theme_boost');" in theme
    assert "set_config('calendar_startwday', 0);" in theme
    assert "'fullname' => 'VCS'" in theme
    assert "'shortname' => 'VCS'" in theme
    assert "vcs-logo-compact.svg" in theme
    assert "vcs-logo.svg" in theme
    assert "vcs-favicon.svg" in theme
    assert "aitutor-course-hero" in theme
    assert "vcs-toan-ontap-cover.svg" in theme


def test_init_env_from_template_is_private_and_silent(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    template = tmp_path / "infra/prod/.env.example"
    template.parent.mkdir(parents=True)
    template.write_bytes((PROD / ".env.example").read_bytes())
    monkeypatch.setattr("sys.argv", ["deploy_files", "init-env"])

    main()
    original = Path(".env").read_bytes()
    main()

    assert Path(".env").read_bytes() == original
    assert re.search(rb"^POSTGRES_PASSWORD=[a-f0-9]{64}$", original, re.MULTILINE)
    assert re.search(
        rb"^MOODLE_ADMIN_PASSWORD=Aa7![a-f0-9]{64}$", original, re.MULTILINE
    )
    assert re.search(rb"^AITUTOR_JWT_SECRET=[a-f0-9]{64}$", original, re.MULTILINE)
    assert re.search(rb"^PHOENIX_SECRET=a7[a-f0-9]{64}$", original, re.MULTILINE)
    assert re.search(
        rb"^PHOENIX_DEFAULT_ADMIN_INITIAL_PASSWORD=Aa7![a-f0-9]{64}$",
        original,
        re.MULTILINE,
    )
    assert re.search(
        rb"^PHOENIX_POSTGRES_PASSWORD=[a-f0-9]{64}$", original, re.MULTILINE
    )
    assert b"example-replaced-by-bootstrap" not in original
    assert b"DEMO_STUDENT_PASSWORD" not in original
    assert b"OPENAI_API_KEY=\n" in original
    assert capsys.readouterr() == ("", "")


def test_env_keeps_operator_secrets_and_only_fills_blanks(tmp_path):
    path = tmp_path / ".env"
    path.write_bytes(
        codecs.BOM_UTF8
        + b"export POSTGRES_PASSWORD='keep # password' # comment\r\n"
        + b'MOODLE_ADMIN_PASSWORD="" # generate\r\n'
        + b"AITUTOR_JWT_SECRET=keep-jwt\r\nOPENAI_API_KEY=keep-openai\r\n"
        + b"SMTP_PASSWORD='keep $smtp # password'\r\nMOODLE_WS_TOKEN='keep-token'\r\n"
        + b"PHOENIX_SECRET=keep-phoenix\r\n"
    )
    prepare_env(path, tmp_path / "unused")
    contents = path.read_text(encoding="utf-8")
    assert "export POSTGRES_PASSWORD='keep # password' # comment\n" in contents
    assert "AITUTOR_JWT_SECRET=keep-jwt\n" in contents
    assert "PHOENIX_SECRET=keep-phoenix\n" in contents
    assert "OPENAI_API_KEY=keep-openai\n" in contents
    assert "SMTP_PASSWORD='keep $smtp # password'\n" in contents
    assert re.search(
        r"^MOODLE_ADMIN_PASSWORD=Aa7![a-f0-9]{64}$", contents, re.MULTILINE
    )

    response = tmp_path / "provision"
    response.write_text("12\n" + "a" * 32 + "\n", encoding="ascii")
    assert save_token(path, response) == "12"
    assert path.read_text(encoding="utf-8") == contents
    path.write_text("MOODLE_WS_TOKEN= # pending\n", encoding="ascii")
    assert save_token(path, response) == "12"
    assert path.read_text(encoding="ascii").splitlines() == [
        "MOODLE_WS_TOKEN=" + "a" * 32
    ]


@pytest.mark.parametrize(
    ("domain", "model", "pack", "message"),
    [
        ("https://lms.example.org", "example-model", "book", "LMS_DOMAIN"),
        ("lms.example.org", "", "book", "API key"),
        ("lms.example.org", "example-model", "../outside", "LMS_BOOK"),
        ("lms.example.org", "example-model", "book", "lesson pack"),
    ],
)
def test_prepare_rejects_bad_production_settings(
    tmp_path, domain, model, pack, message
):
    config = {
        "services": {
            "caddy": {"environment": {"LMS_DOMAIN": domain}},
            "agent": {
                "environment": {
                    "LLM_PROVIDER_BY_TASK": json.dumps({}),
                    "LLM_DEFAULT_PROVIDER": "openai",
                    "OPENAI_API_KEY": "private-test-key",
                    "OPENAI_MODEL": model,
                    "TUTOR_LESSON_PACK_DIR": f"/var/lib/lms/export/{pack}/lesson_packs",
                }
            },
        },
    }
    with pytest.raises(ValueError, match=message) as error:
        prepare_export(config, tmp_path / "export", tmp_path / "stage")
    assert "private-test-key" not in str(error.value)


@pytest.mark.parametrize("email", ["", "   ", "admin@example.invalid"])
def test_prepare_warns_when_guard_alert_recipient_is_blank(
    email, tmp_path, monkeypatch, capsys
):
    config = {
        "services": {
            "caddy": {"environment": {"LMS_DOMAIN": "lms.example.org"}},
            "agent": {
                "environment": {
                    "LLM_PROVIDER_BY_TASK": "{}",
                    "LLM_DEFAULT_PROVIDER": "openai",
                    "OPENAI_API_KEY": "private-test-key",
                    "OPENAI_MODEL": "example-model",
                    "TUTOR_LESSON_PACK_DIR": "/var/lib/lms/export/book/lesson_packs",
                    "ANALYTICS_ADMIN_EMAIL": email,
                }
            },
        },
    }
    monkeypatch.setattr("infra.prod.deploy_files.stage_export", lambda *_: None)
    monkeypatch.setattr("sys.argv", ["deploy_files", "prepare", str(tmp_path)])
    monkeypatch.setattr(
        "sys.stdin", TextIOWrapper(BytesIO(json.dumps(config).encode()))
    )

    main()

    stdout, stderr = capsys.readouterr()
    assert stdout == "book\n"
    if email.strip():
        assert stderr == ""
    else:
        assert "Cảnh báo: ANALYTICS_ADMIN_EMAIL" in stderr
        assert "Timer vẫn dọn trace hết hạn" in stderr


def test_bootstrap_installs_guard_alert_timer_and_prunes_first():
    bootstrap = (PROD / "bootstrap.sh").read_text(encoding="utf-8")
    install = (
        "install -m 0644 infra/prod/systemd/lms-guard-alerts@.service "
        "infra/prod/systemd/lms-guard-alerts@.timer /etc/systemd/system/"
    )
    assert (
        bootstrap.index(install)
        < bootstrap.index("systemctl daemon-reload")
        < bootstrap.index('systemctl enable --now "lms-guard-alerts@$instance.timer"')
    )
    assert 'instance=$(systemd-escape --path "$PWD")' in bootstrap

    service = (PROD / "systemd/lms-guard-alerts@.service").read_text(encoding="utf-8")
    assert "Type=oneshot\n" in service and "TimeoutStartSec=5min\n" in service
    command = (
        "ExecStart=/usr/bin/docker compose --project-name lms-prod --env-file .env "
        "-f infra/prod/docker-compose.prod.yml exec -T agent lms-agent trace "
    )
    assert [line for line in service.splitlines() if line.startswith("ExecStart=")] == [
        command + "prune",
        command + "guard-alerts --send --deliver",
    ]


def test_production_service_exposure_and_internal_urls():
    config = yaml.safe_load(
        (PROD / "docker-compose.prod.yml").read_text(encoding="utf-8")
    )
    services = config["services"]
    assert {
        name: service["ports"]
        for name, service in services.items()
        if "ports" in service
    } == {"caddy": ["80:80", "443:443"]}
    assert services["phoenix-db-init"]["restart"] == "no"
    for name, service in services.items():
        if name == "phoenix-db-init":
            continue
        assert service["restart"] == "unless-stopped"
        assert {"cpus", "mem_limit", "healthcheck", "logging"} <= service.keys()
        assert "network_mode" not in service
    assert re.fullmatch(r"caddy:\d+\.\d+\.\d+-alpine", services["caddy"]["image"])
    agent = services["agent"]
    moodle = services["moodle"]["environment"]
    assert agent["environment"]["MOODLE_WS_URL"] == "http://moodle"
    assert agent["environment"]["MOODLE_URL"] == moodle["MOODLE_URL"]
    assert moodle["MOODLE_URL"].startswith("https://${LMS_DOMAIN:")
    assert moodle["MOODLE_SSLPROXY"] == "true"
    assert moodle["AITUTOR_AGENT_INTERNAL_URL"] == "http://agent:8000"
    assert "extra_hosts" not in agent
    assert "DEMO_STUDENT_PASSWORD" not in moodle


def test_caddy_route_and_healthchecks():
    caddy = (PROD / "Caddyfile").read_text(encoding="utf-8")
    assert re.search(r"(?m)^\{\$LMS_DOMAIN\}\s*\{$", caddy)
    assert "acme-v02.api.letsencrypt.org" in caddy
    chat = caddy.split("handle /agent/tutor/chat {", 1)[1].split("@agent", 1)[0]
    assert all(
        line in chat
        for line in (
            "uri strip_prefix /agent",
            "agent:8000",
            "flush_interval -1",
            "read_timeout 180s",
        )
    )
    assert caddy.index("handle @internal") < caddy.index("handle /agent/tutor/chat")
    internal = next(
        line.split() for line in caddy.splitlines() if "@internal path" in line
    )
    assert {"/agent/events/*", "/agent/reports/*", "/webservice/*"} <= set(internal)
    assert "reverse_proxy moodle:80" in caddy
