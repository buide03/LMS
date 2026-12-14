# LMS Toán THCS – Moodle + AI Tutor

[![Python CI](https://github.com/buide03/LMS/actions/workflows/python.yml/badge.svg?branch=main)](https://github.com/buide03/LMS/actions/workflows/python.yml)

Hệ thống học tập Toán THCS xây trên Moodle, gồm:

- **Content pipeline**: số hoá sách giáo khoa PDF scan thành bài học có cấu trúc (chương → bài → mục), Knowledge Components (KC) và ngân hàng câu hỏi; giáo viên duyệt trước khi xuất bản.
- **Tutor Agent**: trợ giảng AI đồng hành khi học sinh đọc bài và giảng lại khi làm sai bài tập (RAG, long-term memory, guardrails, evaluation).
- **Agent thống kê**: workflow hằng ngày/tuần tổng hợp tiến độ và tình trạng ôn luyện, gửi báo cáo/cảnh báo cho giáo viên qua Email, Telegram, Zalo.

## Tài liệu

| Tài liệu | Nội dung |
|---|---|
| [AGENTS.md](AGENTS.md) | Quy ước bắt buộc cho coding agent (Codex) |
| [docs/TRACKER.md](docs/TRACKER.md) | Tiến độ, quyết định, rủi ro |
| [docs/design/01-architecture.md](docs/design/01-architecture.md) | Kiến trúc tổng thể, cấu trúc repo |
| [docs/design/02-content-pipeline.md](docs/design/02-content-pipeline.md) | PDF → bài học, KC, câu hỏi; schema dữ liệu |
| [docs/design/03-tutor-harness.md](docs/design/03-tutor-harness.md) | Harness Tutor: prompt, RAG, memory, guardrails |
| [docs/design/04-analytics-workflow.md](docs/design/04-analytics-workflow.md) | Workflow thống kê 14 bước, memory, guardrails |
| [docs/design/05-tool-specs.md](docs/design/05-tool-specs.md) | Định nghĩa tool chuẩn Claude API |
| [docs/design/06-evals.md](docs/design/06-evals.md) | Bộ đánh giá và ngưỡng nghiệm thu |
| [docs/design/07-llm-providers.md](docs/design/07-llm-providers.md) | Đa provider LLM: Claude + OpenAI |

## Quy trình làm việc

1. Mỗi việc là một **GitHub Issue** có spec và acceptance criteria (template `.github/ISSUE_TEMPLATE/task.md`).
2. Codex làm trên branch `codex/<issue>-<slug>` và mở PR có `Closes #N`.
3. PR được review theo checklist trong `AGENTS.md`; CI phải xanh trước khi merge.
4. Tiến độ cập nhật trong `docs/TRACKER.md` và GitHub Project.

> Dữ liệu sách (PDF) và dữ liệu học sinh **không** được commit. Đặt PDF tại `data/raw/` (đã gitignore).

## Chạy local

Để dựng Moodle tiếng Việt với khoá Toán THCS – Ôn tập tổng hợp và Trợ giảng AI, xem
[hướng dẫn `make demo`](docs/guides/demo.md).

Cần Python 3.12, `uv` và GNU make. Để chạy đủ 5 dịch vụ, cần thêm Docker với plugin Docker Compose.
Chạy từ thư mục gốc của repo. Dùng `cp .env.example .env` trên Linux hoặc Git Bash, hoặc
`Copy-Item .env.example .env` trên PowerShell. Đổi các giá trị mẫu trong `.env` nếu cần.

```sh
uv sync
make lint test
make up
curl http://localhost/agent/health
```

Trên Windows PowerShell, dùng `curl.exe` thay cho `curl`. Agent trả về
`{"status":"ok","db":"ok","redis":"ok"}` khi PostgreSQL và Redis sẵn sàng. Mở
[http://localhost/](http://localhost/) và làm theo trình cài đặt
Moodle 4.5 LTS. Kết nối PostgreSQL đã được cấu hình. Khi trình cài đặt hỏi tài khoản
quản trị, nhập thông tin `MOODLE_ADMIN_*` trong `.env`.

Chạy migration trước khi dùng các chức năng gọi Claude của agent.

```sh
docker compose --env-file .env -f infra/docker-compose.yml exec -T agent alembic upgrade head
```

Kiểm tra extension `vector`, `unaccent` và schema `aitutor` (thay `-U lms -d lms`
nếu đã đổi user hoặc tên DB trong `.env`).

```sh
docker compose --env-file .env -f infra/docker-compose.yml exec -T postgres psql -U lms -d lms -c "\dx" -c "\dn"
```

Dùng `make logs` để xem log và `make down` để dừng stack. PostgreSQL và dữ liệu Moodle
được lưu trong Docker volume qua các lần dừng và khởi động lại.
