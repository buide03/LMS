# 01 – Kiến trúc tổng thể

## 1. Bối cảnh
- Nội dung gốc: sách giáo khoa **Toán THCS dạng PDF scan**, chưa chia bài. Chưa có video (để milestone M6).
- Quy mô: < 500 học sinh, tự host trên 1 VM.
- Bài học giai đoạn đầu là **bài đọc** (Moodle Book) + **quiz tự luyện**; Tutor tham chiếu tới **mục bài học** (anchor). Thiết kế `lesson_ref` đã chừa chỗ cho video.

## 2. Sơ đồ

```
PDF scan ─► src/lms/content (pages → OCR → QA → structure → KC → questions)
                 │
                 ▼
        Công cụ review GV (Streamlit) ── duyệt ──► export: lesson pack JSON + Moodle XML
                                                          │
                                                          ▼  importer (CLI plugin)
┌──────────────────── Moodle 4.5 ─────────────────────┐        ┌──────────── src/lms/agent (FastAPI) ────────────┐
│ Course (1 lớp) → Section = 1 bài                    │  JWT   │ tutor/     harness chat (SSE)                   │
│   ├─ Book: bài đọc, mỗi mục = 1 chapter (anchor)    │ ─────► │ rag/       hybrid retrieval (pgvector + FTS)    │
│   ├─ Quiz tự luyện (MathJax)                        │        │ memory/    long-term memory học sinh            │
│   └─ (M6) Video                                     │ ◄───── │ guards/    input / tool / output guardrails     │
│ local_aitutor:                                      │  REST  │ analytics/ workflow 14 bước (state machine)     │
│   • chat widget (AMD) trên Book & Quiz              │  (WS)  │ notify/    outbox → Email / Telegram / Zalo     │
│   • web services đọc dữ liệu và báo giáo viên      │        └──────────────────────────────────────────────────┘
│   • observers: attempt_submitted, module_updated    │                     │
└─────────────────────────────────────────────────────┘     PostgreSQL 16 (pgvector, unaccent) · Redis · worker
                                                              src/lms/core/llm.py ─► Claude API (claude-opus-5-5)
```

## 3. Thành phần

| Thành phần | Công nghệ | Vai trò |
|---|---|---|
| Moodle | 4.5 LTS, PHP 8.2, PostgreSQL | LMS, bài đọc (Book), quiz, người dùng, vai trò |
| `local_aitutor` | Moodle local plugin | Widget chat, web services, observers, bảng KC/mastery và ánh xạ bài học |
| `lms.content` | Python CLI + Streamlit | Số hoá sách, sinh cấu trúc/KC/câu hỏi, review, export |
| `lms.agent` | FastAPI + worker (APScheduler) | Tutor, RAG, memory, guardrails, analytics, notify |
| `lms.core` | Python | Config, `llm.py` (Claude SDK), DB session, logging |
| PostgreSQL | 16 + pgvector + unaccent | DB chung: Moodle (schema `public`), agent (schema `aitutor`) |
| Redis | 7 | Rate limit, ngân sách token, khoá phân tán, cache phiên |
| Caddy / Nginx | | Caddy kết thúc TLS cho production. Nginx chuyển tiếp Moodle và agent ở demo. |
| Embedding/rerank | bge-m3, bge-reranker-v2-m3 (tự host, CPU-only) | RAG tiếng Việt |

## 4. Cấu trúc repo

```
.
├── AGENTS.md, README.md, Makefile, pyproject.toml, uv.lock, .env.example
├── src/lms/
│   ├── core/        config.py, llm.py, db.py, logging.py, models/ (SQLAlchemy), migrations/ (Alembic)
│   ├── content/     cli.py, pages.py, ocr.py, figures.py, qa.py, structure.py, kc.py, questions.py,
│   │                export/{lesson_pack.py, moodle_xml.py}, review/app.py, schemas.py
│   └── agent/       main.py, auth.py, moodle_client.py,
│                    tutor/, rag/, memory/, guards/, analytics/, notify/
├── moodle/local/aitutor/   version.php, db/, classes/, amd/, lang/, tests/
├── tests/                   (pytest, phản chiếu src/lms)
├── evals/                   content/, rag/, tutor/, analytics/, run_evals.py
├── infra/                   docker-compose.yml, nginx/, postgres/init.sql, scripts/
└── data/                    (gitignored) raw/, work/, review/, export/
```

## 5. Luồng dữ liệu chính
1. **Xuất bản nội dung** đi từ PDF qua pipeline, review và export. Importer đưa bài đọc, quiz, câu hỏi và KC vào một khoá học Moodle có sẵn. Tutor lấy ánh xạ hoạt động qua REST. RAG lập chỉ mục lesson pack và lời giải theo ID khoá và mã bài.
2. **Học sinh học**: mở trang đọc Book hoặc trang làm/xem lại Quiz → Moodle chèn widget nếu plugin đã bật, có URL agent và người dùng có `local/aitutor:use` ở hoạt động đó. Widget lấy JWT qua AJAX rồi gửi yêu cầu SSE đến `POST /tutor/chat`. Agent dùng token dịch vụ Moodle để lấy dữ liệu bài/attempt và báo giáo viên khi có cảnh báo.
3. **Sự kiện**: observer Moodle → webhook agent (`/events`) → cập nhật mastery, re-index RAG.
4. **Thống kê**: worker chạy workflow theo lịch → đọc dữ liệu Moodle + agent → báo cáo → outbox → kênh thông báo.

## 6. Xác thực & phân quyền
- Widget → agent: JWT HS256 (secret chung `AITUTOR_JWT_SECRET`), claims `sub(userid), courseid, cmid, role, exp(5 phút), jti`.
- Moodle lưu secret dùng chung ở cấu hình plugin `local_aitutor/jwt_secret`.
- `local_aitutor_get_token(cmid)` kiểm tra phiên đăng nhập, quyền truy cập hoạt động và capability `local/aitutor:use`. Widget lấy JWT dùng một lần cho mỗi tin nhắn và lấy JWT mới để thử lại một lần khi agent trả HTTP 401. JWT được gửi qua header `Authorization`.
- Agent gọi Moodle bằng REST token của tài khoản dịch vụ trong danh sách người dùng được phép của `local_aitutor_service`.
  Vai trò dịch vụ cần `webservice/rest:use` và `local/aitutor:manage` ở context hệ thống. Service công bố bốn hàm đọc và hàm báo giáo viên `local_aitutor_notify_teachers`.
- Giáo viên xem trang thống kê kết quả từng học sinh (`/local/aitutor/reports.php`, xuất CSV) trong Moodle theo capability `local/aitutor:viewreports` (context course). Moodle đọc thêm số liệu tổng hợp Trợ giảng AI và KC mastery từ endpoint nội bộ `POST /reports/course_summary` của agent, ký HMAC-SHA256 bằng `AITUTOR_JWT_SECRET`.

## 7. Mô hình LLM
> Hệ thống hỗ trợ **Claude và OpenAI**, chọn provider theo task — xem [07-llm-providers.md](07-llm-providers.md). Bảng dưới là effort mặc định (dùng chung cho cả hai provider).

- Tất cả gọi qua `lms.core.llm`. Model mặc định là `claude-opus-5-5`, dùng adaptive thinking và effort theo tác vụ.

| Tác vụ | Khoá cấu hình | effort | Chế độ |
|---|---|---|---|
| OCR trang, trích câu hỏi | `ocr`, `question_extraction` | medium | Batches API |
| Đề xuất KC | `kc` | high | Batches API |
| Tutor chat thường | `tutor_chat` | low | streaming |
| Tutor giảng lại / đọc ảnh bài làm | `tutor_explain` | medium | streaming |
| Phân loại input guard, tóm tắt memory | `input_guard`, `memory_summary` | low | đồng bộ |
| Báo cáo giáo viên | `teacher_report` | medium | Batches (digest) / đồng bộ (alert) |
| LLM judge trong eval | `eval_judge` | medium | Batches |
| LLM judge lấy mẫu lượt Tutor | `online_judge` | low | Structured output, chạy nền sau SSE |

Lời gọi Messages trực tiếp dùng server-side fallback. Anthropic trả lỗi cho batch item có
`fallbacks`, nên các batch chỉ dùng model đã cấu hình. Kết quả batch giữ nguyên trạng thái
từng item theo `custom_id` để bên gọi xử lý độc lập. [Tài liệu Anthropic](https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback#server-side-fallback)

Bên gọi dùng `unwrap_batch_result()` để kiểm trạng thái và `stop_reason` của item, hoặc
`parse_batch_result()` để kiểm thêm schema Pydantic. Item đã huỷ hoặc hết hạn có lỗi riêng
để bên gọi quyết định có gửi lại hay không.

`aitutor.llm_usage` lưu token của mỗi message, kể cả khi Claude từ chối hoặc dừng ở giới hạn
token. Chi phí dùng số token cấp cao nhất và bảng giá cấu hình, nên lượt fallback chỉ có
trong `usage.iterations` không được cộng vào ước tính. `aitutor.llm_batches` giữ mã tác vụ
và tham chiếu của từng `custom_id` để tải kết quả sau khi tiến trình gửi batch đã kết thúc.
Nếu ghi usage cho `create()` hoặc `stream()` gặp lỗi SQLAlchemy, agent ghi log ERROR với
mã tác vụ, tham chiếu kỹ thuật, mã request và số token, rồi tiếp tục xử lý phản hồi.

## 8. Triển khai
- Production chạy trên VPS Ubuntu 24.04 (8 vCPU, 16–32 GB RAM). Caddy cấp chứng
  chỉ HTTPS cho tên miền LMS và giữ SSE của Tutor với timeout đọc 180 giây.
  Agent gọi REST qua DNS Docker `moodle` với header `Host` trùng `wwwroot`.
  Moodle cron chạy mỗi phút và gửi sự kiện trực tiếp tới `agent:8000`.
- Production lưu phiên Moodle và cache ứng dụng trên Redis. Timer hằng đêm
  sao lưu PostgreSQL, `moodledata` và `data/export`, giữ 14 bản đã xác minh.
  Xem [runbook go-live](../guides/go-live.md).
- Stack demo dùng Moodle 4.5 với gói tiếng Việt trong image. `make demo` cài hoặc nâng cấp Moodle,
  cấu hình tài khoản dịch vụ REST và nhập export của `DEMO_BOOK` vào khoá `DEMO_COURSE_SHORTNAME`.
  Mặc định là export `ontap-lt` của cặp lý thuyết và bài tập, với khoá `TOAN-ONTAP`.
- Image agent cài nhóm phụ thuộc `rag`. Ingest và truy xuất dùng cùng volume cache Hugging Face.
  Agent đọc lesson pack của `DEMO_BOOK` từ mount chỉ đọc của `data/export`. Mặc định, agent gọi REST qua nginx
  tại `http://localhost` bằng ánh xạ `localhost:host-gateway` để giữ đúng `wwwroot` của Moodle.
  Xem [hướng dẫn dựng demo](../guides/demo.md).
- Agent chạy CPU-only với PyTorch 2.15.0 từ index `pytorch-cpu`. Docker cài nhóm `rag`
  vào lớp dependency trước khi chép `src/` để tái sử dụng lớp này khi chỉ sửa mã nguồn.
  Để chạy trên GPU NVIDIA, trỏ nguồn `torch` sang index CUDA chính thức tương thích với
  driver của máy chủ, chạy lại `uv lock`, build lại image và cấp GPU cho service `agent`
  trong Compose. Cấu hình `device="cuda"` cho embedder và reranker ở các điểm khởi tạo
  dùng để ingest và truy xuất. [Hướng dẫn PyTorch của uv](https://docs.astral.sh/uv/guides/integration/pytorch/)

