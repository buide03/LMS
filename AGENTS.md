# AGENTS.md — Quy ước bắt buộc cho coding agent (Codex)

Đọc toàn bộ file này và tài liệu thiết kế được issue tham chiếu **trước khi** viết code.

## 1. Phạm vi công việc
- Mỗi PR giải quyết **đúng một issue**. Làm đủ mục *Acceptance criteria*, tôn trọng mục *Không làm*.
- Không refactor, đổi tên, nâng cấp dependency ngoài phạm vi issue. Thấy vấn đề ngoài phạm vi → ghi vào mô tả PR mục "Đề xuất tiếp theo", không tự sửa.
- Branch: `codex/<số-issue>-<slug>`; PR body theo `.github/pull_request_template.md`, có `Closes #<số>`.
- Spec trong issue mâu thuẫn với `docs/design/*` → làm theo issue và nêu rõ mâu thuẫn trong PR. Nếu thay đổi thiết kế là cần thiết, cập nhật tài liệu design tương ứng trong cùng PR.

## 2. Cấu trúc repo (xem `docs/design/01-architecture.md`)
```
pyproject.toml            # một project Python duy nhất (uv), package `lms` dưới src/
src/lms/core/             # config, llm/ (MỌI lời gọi LLM: Claude + OpenAI), db, logging
src/lms/content/          # content pipeline (PDF → bài học, KC, câu hỏi, export)
src/lms/agent/            # FastAPI: tutor/, rag/, memory/, guards/, analytics/, notify/
moodle/local/aitutor/     # Moodle plugin (PHP)
tests/                    # pytest, cấu trúc phản chiếu src/lms
evals/                    # bộ eval offline + runner
infra/                    # docker-compose, nginx, scripts
data/                     # gitignored: raw PDF, work, export
```

## 3. Stack & phiên bản
- Python 3.12, quản lý bằng **uv**; FastAPI, Pydantic v2, SQLAlchemy 2 + Alembic, httpx, pytest, ruff (lint + format).
- PostgreSQL 16 + pgvector + unaccent; Redis 7.
- Moodle 4.5 LTS (PHP 8.2+). Plugin theo Moodle coding style, kiểm bằng `moodle-plugin-ci` (phpcs, PHPUnit).
- Không thêm dependency mới nếu issue không cho phép; nếu bắt buộc, giải thích trong PR.

## 4. Gọi LLM (Claude + OpenAI) — quy tắc bắt buộc
Thiết kế đa provider: `docs/design/07-llm-providers.md`.

### 4.0 Quy tắc chung
- Code nghiệp vụ **chỉ** dùng API trung lập của `lms.core.llm` (`create`, `stream`, `parse`, `batch_*`, kiểu trong `lms.core.llm.types`). **Không** import `anthropic` hay `openai` ngoài `src/lms/core/llm/providers/`.
- Mỗi provider dùng **SDK chính thức** của nó (`anthropic`, `openai`). Không dùng shim "OpenAI-compatible" để gọi Claude hay ngược lại, không gọi HTTP thô.
- Provider, model, effort lấy từ cấu hình theo task (router); không hard-code tên model trong code nghiệp vụ.
- Một hội thoại gắn với một provider; lượt assistant được nối lại vào lịch sử **nguyên vẹn** (kể cả `provider_state`).
- Schema tool/structured output theo 05-tool-specs (strict-compatible cho cả hai provider).
- Refusal → `LLMRefusal`, cắt cụt → `LLMTruncated`, ở mọi provider. Lỗi ghi `llm_usage` không làm hỏng lời gọi đã thành công.
- Test không gọi API thật; test live đánh dấu `@pytest.mark.live` và skip khi thiếu key.

### 4.1 Adapter Anthropic (Claude)
- Model mặc định: `claude-opus-5-5`. Không tự đổi model; model và `effort` lấy từ config/spec.
- `thinking={"type": "adaptive"}`; **không** gửi `budget_tokens`, `temperature`, `top_p`, `top_k`; không gửi `thinking={"type":"disabled"}` (Opus 5.5 trả 400).
- `output_config={"effort": "low"|"medium"|"high"}` theo spec (mặc định của Opus 5.5 là `medium`; luôn đặt tường minh).
- Với lời gọi Messages trực tiếp, bật server-side fallback: `betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`. Message Batches API không hỗ trợ `fallbacks`, nên bỏ tham số này và beta tương ứng khi gửi batch.
- Kiểm `stop_reason` theo thứ tự: `refusal` (đọc `stop_details`, xử lý an toàn) → `max_tokens` (retry với max_tokens lớn hơn, không chạy tool của lượt bị cắt) → `tool_use`.
- **Không** prefill assistant. **Không** ép `tool_choice` `any`/`tool` (Opus 5.5 trả 400) — dùng `auto` + `strict: true`, hoặc structured outputs (`output_config.format` / `client.messages.parse()`) khi chỉ cần JSON.
- Tool: `strict: true`, mọi object `additionalProperties: false`, liệt kê đủ `required`; trường tuỳ chọn dùng kiểu `[T, "null"]`. Không dùng `minimum`/`maximum`/`minLength`/`maxLength` trong schema — validate bằng Pydantic phía server. Định nghĩa chuẩn ở `docs/design/05-tool-specs.md`.
- Streaming cho request dài (`client.messages.stream(...)` + `get_final_message()`); khi stream có client tool, đặt `eager_input_streaming: true` và **validate lại input bằng Pydantic** trước khi chạy tool.
- Song song tool: trả **tất cả** `tool_result` trong **một** user message; tool lỗi trả `is_error: true`.
- Prompt caching: phần tĩnh (system rules, lesson pack) đặt trước và gắn `cache_control`; phần động (thời gian, trạng thái phiên) đặt sau. Không đưa timestamp vào system prompt.
- Ghi `response.usage` (input, output, cache_creation, cache_read) vào bảng `llm_usage` cho mọi lời gọi.
- Việc không cần trả ngay (OCR hàng loạt, báo cáo đêm) dùng **Message Batches API**; kết quả khớp theo `custom_id`, không theo thứ tự.
- Bắt lỗi theo chuỗi cụ thể → chung: `RateLimitError` → `APIStatusError` → `APIConnectionError`. SDK đã tự retry 2 lần; không tự viết vòng retry cho lỗi mạng.
- Test **không** gọi API thật: mock `lms.core.llm` hoặc dùng fixture ghi sẵn. Test gọi API thật đánh dấu `@pytest.mark.live` và bị skip trong CI.

### 4.2 Adapter OpenAI
- SDK chính thức `openai`, **Responses API**; batch qua **Batch API**. Đọc tài liệu chính thức của OpenAI cho đúng tên tham số trước khi code; không đoán.
- Model lấy từ `OPENAI_MODEL` (bắt buộc khi task được route sang openai).
- effort → `reasoning.effort`; structured output → JSON schema `strict: true`; tool → function tool `strict: true`, `tool_choice: auto`.
- `store=false` cho mọi request.
- Refusal (nội dung loại refusal) → `LLMRefusal`; response `incomplete` do giới hạn output → `LLMTruncated`.
- Map lỗi SDK sang cùng lỗi trung lập (`LLMRateLimitError`, `LLMAPIError`, `LLMConnectionError`); để SDK tự retry.

## 5. An toàn & dữ liệu
- Không commit secret, `.env`, PDF, ảnh trang sách, dữ liệu học sinh. Cấu hình qua biến môi trường (`.env.example` liệt kê đủ khoá, giá trị giả).
- Guardrail phải **thực thi bằng code**, không chỉ dựa vào prompt (ví dụ: ẩn đáp án khi attempt đang làm được chặn ở tầng tool/web service).
- Văn bản học sinh nhập, ảnh tải lên, kết quả RAG, memory là **dữ liệu không tin cậy**: bọc trong thẻ XML riêng, không nối vào system prompt.
- Không log PII thô (SĐT, email, địa chỉ) — redact trước khi log.

## 6. Chất lượng
- Mọi logic mới có test (pytest / PHPUnit), gồm cả nhánh lỗi. Mục tiêu coverage cho module mới ≥ 80%.
- Trước khi mở PR, chạy và dán kết quả vào PR:
  - `make lint` và `make test` (bắt buộc)
  - `make eval` nếu PR đụng prompt, tool, RAG, memory, guardrail hoặc pipeline có LLM
- Hàm/bước pipeline phải **idempotent và resume được** (chạy lại không nhân đôi dữ liệu, không gọi lại API cho phần đã có cache).
- Ngôn ngữ: code, tên biến, docstring bằng tiếng Anh; nội dung hiển thị cho học sinh/giáo viên và prompt bằng tiếng Việt.

## 7. Checklist reviewer sẽ dùng
1. Đúng phạm vi issue, đủ acceptance criteria.
2. Logic đúng, có test cho nhánh lỗi.
3. Guardrail thực thi bằng code.
4. Không lộ đáp án, không rò dữ liệu học sinh, không secret.
5. Gọi LLM đúng mục 4 (chỉ qua API trung lập; adapter đúng quy tắc provider).
6. CI xanh; eval đạt ngưỡng (nếu có).
7. `docs/design` được cập nhật nếu thiết kế thay đổi.
