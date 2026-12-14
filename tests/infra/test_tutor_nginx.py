import re
from pathlib import Path

NGINX_CONFIG = Path(__file__).resolve().parents[2] / "infra/nginx/default.conf"


def test_tutor_chat_proxy_settings() -> None:
    config = NGINX_CONFIG.read_text(encoding="utf-8")
    location = re.search(r"location\s+=\s+/agent/tutor/chat\s*\{([^}]*)\}", config)
    assert location is not None
    directives = {line.strip() for line in location[1].splitlines()}
    assert {
        "proxy_pass http://agent:8000/tutor/chat;",
        "proxy_read_timeout 180s;",
        "proxy_buffering off;",
    } <= directives
