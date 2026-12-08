# LMS Toán THCS – Moodle + AI Tutor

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

## Quy trình làm việc

1. Mỗi việc là một **GitHub Issue** có spec và acceptance criteria (template `.github/ISSUE_TEMPLATE/task.md`).
2. Codex làm trên branch `codex/<issue>-<slug>` và mở PR có `Closes #N`.
3. PR được review theo checklist trong `AGENTS.md`; CI phải xanh trước khi merge.
4. Tiến độ cập nhật trong `docs/TRACKER.md` và GitHub Project.

> Dữ liệu sách (PDF) và dữ liệu học sinh **không** được commit. Đặt PDF tại `data/raw/` (đã gitignore).
