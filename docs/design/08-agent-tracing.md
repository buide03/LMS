# 08 — Trace và theo dõi sức khoẻ agent

## 1. Vì sao cần
Tutor là một **agent**. Mỗi lượt chat đi qua nhiều bước, và mỗi bước có thể chậm, lỗi hoặc ra quyết định sai:

```
auth/quota → input_guard (LLM) → context_build → [vòng ≤ 6: llm.call → tool.* (RAG, Moodle…)] → output_guard → leak_judge (LLM) → citation_check → stream
```

Hiện tại có 4 bảng log riêng lẻ: `chat_message`, `tool_call_log`, `guard_event`, `llm_usage`. Chúng **không có khoá chung theo lượt** và **không đo thời gian từng bước**. Ví dụ thật ngày 2026-12-14:

- Request đầu tiên sau khi agent khởi động trả rỗng. Phải đọc log nginx, Postgres và `docker stats` mới biết nguyên nhân là nạp model RAG quá 60 giây.
- Một câu trả lời không có trích dẫn. Không có cách nào biết RAG đã trả chunk nào và vì sao `citation_check` loại link.

**Mục tiêu:** từ một `trace_id`, xem được toàn bộ cây bước của một lượt, gồm thời gian, token, chi phí, quyết định (chunk nào, guard nào, tool nào) và lỗi. Không lưu dữ liệu nhạy cảm.

## 2. Mô hình dữ liệu (schema `aitutor`, migration Alembic mới)

### `agent_trace`: mỗi lượt agent một dòng
| Cột | Kiểu | Ghi chú |
|---|---|---|
| `trace_id` | uuid PK | sinh ở đầu lượt |
| `agent` | text | Xem danh mục agent bên dưới |
| `fields` | jsonb null | Metadata riêng của agent. Content lưu `book` và `step`. Dữ liệu cũ để null. |
| `session_id` | text, index | cùng hash với `TurnAudit.session_id` |
| `turn_no` | int | số thứ tự lượt trong phiên |
| `userid`, `courseid`, `cmid` | bigint | id nội bộ Moodle (không phải PII thô) |
| `mode` | text | `reading` / `exercise` |
| `lesson_id` | text null | mã lesson pack đã xác minh cho phiên memory |
| `memory_session` | bool null | lượt thuộc phiên memory; lượt cũ để null |
| `attempt_state` | text null | `inprogress` / `finished` / null |
| `intent` | text null | Ý định của học sinh do InputGuard phân loại. Dùng cho thống kê. Lượt chưa phân loại hoặc dữ liệu cũ để null. |
| `provider`, `model` | text | lấy từ router lúc chạy |
| `started_at`, `ended_at` | timestamptz | |
| `duration_ms`, `ttfb_ms` | int | `ttfb_ms` là thời gian tới byte SSE đầu tiên có nội dung (không tính `: ping`) |
| `status` | text | `ok` / `refused` / `fallback` / `blocked` / `error` / `client_disconnected` / `warming_up` |
| `error_type` | text null | tên lớp lỗi, **không** có message thô |
| `llm_rounds`, `tool_calls` | int | |
| `input_tokens`, `output_tokens`, `cache_read_tokens` | bigint | tổng của mọi lời gọi LLM trong lượt |
| `cost_usd_est` | numeric(18,9) | tổng |
| `guard_flags` | jsonb | danh sách rule đã kích hoạt |
| `kc_codes` | jsonb | KC của lượt, **do code suy ra**: KC của bài hiện tại ∪ `kc_codes` của chunk RAG đã dùng ∪ tham số `kc_code` của tool. Dùng để gom theo học sinh × KC |
| `hint_level` | int null | bậc gợi ý của lượt (exercise) |
| `answer_seeking_blocked` | bool | lượt bị chặn đưa đáp án (tool trả `ANSWER_HIDDEN_ATTEMPT_IN_PROGRESS`, leak_judge chặn hoặc output_guard fallback vì lộ đáp án) |
| `escalated` | bool | có gọi `escalate_to_teacher` từ Tutor hoặc từ G2 khi phát hiện wellbeing |
| `truncated` | bool | vượt giới hạn số span, kích thước attrs hoặc số chunk được ghi |

`turn_no` theo số lượt trong phiên harness và để null nếu request dừng trước khi vào vòng Tutor. Lượt khởi động và lỗi xác thực để null các định danh chưa được xác minh. `provider` và `model` có giá trị khi Tutor đã định tuyến lời gọi. `ttfb_ms` để null nếu chưa gửi được sự kiện SSE.

| Agent | Đơn vị theo dõi | Project Phoenix |
|---|---|---|
| `tutor` | Một lượt chat | `lms-tutor` |
| `online_judge` | Span đánh giá con và `llm_usage` gắn với trace Tutor | `lms-tutor` |
| `tutor_eval` | Một lượt Tutor từ bộ eval | `lms-tutor` |
| `analytics` | Một lần chạy hoặc tiếp tục workflow | `lms-analytics` |
| `memory_writer` | Một lần cập nhật bộ nhớ phiên | `lms-memory` |
| `content` | Một lần gọi `ocr`, `structure`, `kc` hoặc `questions` | `lms-content` |
| `rag_ingest` | Một lần gọi `lms-rag ingest` | `lms-content` |
| `teacher_upload` | Một request tới `/quiz/extract`, gồm cả lỗi xác thực | `lms-teacher-upload` |

### `agent_span`: mỗi bước một dòng
| Cột | Kiểu | Ghi chú |
|---|---|---|
| `span_id` | uuid PK | |
| `trace_id` | uuid FK, index | |
| `parent_span_id` | uuid null | để dựng cây |
| `name` | text | lấy từ danh mục ở mục 3 |
| `started_at` | timestamptz | |
| `duration_ms` | int | |
| `status` | text | `ok` / `error` / `skipped` |
| `error_type` | text null | tên lớp lỗi |
| `attrs` | jsonb | **chỉ các khoá trong whitelist của từng loại span** (mục 3) |
| `attrs_dropped` | int | số thuộc tính bị loại |

### Liên kết với bảng sẵn có
Thêm cột `trace_id uuid null` (có index) vào `chat_message`, `tool_call_log`, `guard_event`, `llm_usage`. Dữ liệu cũ để null. `llm_usage` ghi `trace_id` khi lời gọi LLM nằm trong một trace.

## 3. Danh mục span và thuộc tính (whitelist)
| `name` | `attrs` được phép |
|---|---|
| `auth`, `quota` | `ok`, `reason_code` |
| `input_guard` | `category` (on_topic, off_topic, wellbeing, abuse, injection), `intent` (concept_question, hint_request, answer_request, check_work, off_topic, other, bỏ qua khi null), `pii_redacted` (bool), `llm_used` (bool) |
| `context_build` | `lesson_pack_found` (bool), `sections`, `profile_tokens`, `cached_prefix` (bool) |
| `llm.call` | `task`, `provider`, `model`, `effort`, `round`, `stop_reason`, `input_tokens`, `total_input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_creation_input_tokens`, `cache_creation_long_ttl_input_tokens`, `reasoning_tokens`, `cost_usd_est`, `llm_usage_id` |
| `tool.<tên tool>` | `ok`, `error_code`, `is_error` (input chi tiết đã có trong `tool_call_log`, nối qua `trace_id`) |
| `rag.retrieve` | `scope`, `source_types`, `top_k`, `vector_candidates`, `fts_candidates`, `excluded_answer_bearing`, `excluded_scope`, `deduplicated`, `returned`: list `{chunk_id, lesson_id, anchor, source_type, rerank_score}` (≤ 8) |
| `rag.embed`, `rag.vector`, `rag.fts`, `rag.rrf`, `rag.rerank` | `n_in`, `n_out`, `model_loaded` (bool, false nghĩa là lần này phải nạp model) |
| `moodle.ws` | `function`, `http_status`, `error_code` |
| `output_guard` | `checks`: list tên check, `result` (pass / regenerate / fallback), `regenerated` (bool) |
| `leak_judge` | `verdict`, `fail_closed` (bool) |
| `citation_check` | `refs_proposed`, `refs_valid`, `refs_removed` |
| `stream` | `ttfb_ms`, `deltas`, `heartbeats`, `client_disconnected` (bool) |
| `memory.write` (M3 #44) | `type`, `kc_code`, `accepted` (bool), `reject_reason` |
| `teacher_upload.decode_file`, `teacher_upload.read_file`, `teacher_upload.extract_questions`, `teacher_upload.validate` | Thời gian và trạng thái, với `llm.call` dưới bước trích xuất. `decode_file` có khi request gửi tệp base64. |
| `content.ocr`, `content.structure`, `content.kc`, `content.questions` | `skipped_cached`, `batch_errors` là tổng số mục lỗi quan sát được. |
| `content.batch` | `requests`, `succeeded`, `errored`, `skipped_cached`, `custom_id_count`. Số đếm là từ lần chạy hiện tại. |
| `rag.ingest` | `lessons`, `inserted`, `updated`, `skipped`, `deleted`, `embed_ms`. Đếm thay thế theo vị trí chunk trong bài. |

**Cấm lưu trong span:** nội dung tin nhắn học sinh, nội dung trả lời, nội dung chunk, đáp án, tên, email, số điện thoại. Nội dung hội thoại đã có trong `chat_message` (đã redact) và nối qua `trace_id`. Khoá `attrs` ngoài whitelist bị **bỏ** (không lỗi) và đếm vào `attrs_dropped`.

Trong `llm.call`, dùng `total_input_tokens` để đối chiếu với kích thước prompt. `input_tokens` chỉ là phần không cache và `cache_read_tokens` tương ứng với `llm_usage.cache_read_input_tokens`. `cost_usd_est` lưu dưới dạng chuỗi thập phân.

`tool.escalate_to_teacher` ghi trạng thái thực hiện. Trace và audit của tool chỉ lưu trạng thái và dữ liệu kỹ thuật.

`excluded_scope` và `excluded_answer_bearing` đếm kết quả khớp FTS trước giới hạn ứng viên, sau khi áp dụng bộ lọc khoá, loại nguồn và KC. Kết quả ngoài phạm vi được tính trước. Bộ đếm đáp án chỉ xét kết quả còn lại trong phạm vi. Truy vấn đếm chỉ trả số lượng. Khi truy vấn này lỗi, vẫn giữ kết quả tra cứu chính.

`rag.rerank` ghi `status=skipped` và `n_out=0` khi hết ngân sách chờ semaphore.
Thời gian span bao gồm phần chờ ở bước rerank. So sánh thời gian chạy model
dựa trên các span có `status=ok` và `model_loaded=true`.

## 4. Cách ghi (code)
- `lms.core.tracing` thu thập trace độc lập với exporter OTLP (§9.2).
  - `start_trace(agent, **fields) -> Trace` đặt trace hiện tại vào `contextvars`.
  - `span(name, **attrs)` là context manager, dùng được cả sync lẫn async; tự đo thời gian, gắn `parent` theo span đang mở, và đặt `status=error` kèm `error_type` khi có exception (exception vẫn ném tiếp).
  - Context phải đi theo được qua `run_in_threadpool` / `anyio.to_thread` và qua task heartbeat của SSE (#71). Nếu không có trace hiện tại thì `span()` không làm gì (no-op).
- `lms.core.llm` tự ghi `trace_id` vào `llm_usage` khi có trace. Các lượt đồng bộ dùng `llm.call`. Content gộp số liệu lên bước hoặc batch để giữ số span theo batch, kể cả khi dùng `--sync`. Kết quả batch đã ghi usage giữ nguyên liên kết khi tải lại.
- Giới hạn: tối đa 200 span cho một trace, `attrs` tối đa 8 KB mỗi span. Vượt giới hạn thì cắt bớt và đặt cờ `truncated`.
- **Ghi DB:** gom trong bộ nhớ, ghi **một transaction** ở background task cuối lượt, cùng chỗ với `TurnAudit.persist`. Ghi trace lỗi chỉ log cảnh báo và **không bao giờ** làm hỏng câu trả lời (giống quy tắc của `llm_usage`).
- **Tương quan:** response chat có header `X-Trace-Id`; event SSE `done` có `{"trace_id": ...}`; log của agent kèm `trace_id=`. Widget không hiển thị `trace_id` cho học sinh, nhưng giữ trong DOM (`data-trace-id`) để hỗ trợ kỹ thuật.
- **Lấy mẫu:** 100% (quy mô < 500 học sinh). Có cấu hình `TRACE_SAMPLE_RATE` và `TRACE_ENABLED`.
- Chạy `lms-agent trace prune` để dọn trace quá 90 ngày và payload quá 30 ngày. Xoá một trace cũng xoá toàn bộ span và payload của trace đó. Các bảng audit và usage giữ chu kỳ lưu trữ riêng.

## 5. Công cụ xem (giai đoạn này: CLI, chỉ đọc)
`lms-agent trace …`:
- `list [--since 1h] [--status error|fallback|…] [--slow-ms 30000] [--cmid N] [--limit 50]`: bảng gồm thời gian, trạng thái, `duration_ms`, `ttfb_ms`, `llm_rounds`, chi phí.
- `show <trace_id>`: cây span dạng waterfall (thụt lề theo parent, cột ms và thanh tỉ lệ), kèm `attrs` đã whitelist, các dòng `guard_event` và `tool_call_log` liên quan. Tuỳ chọn `--with-chat` in thêm `chat_message` đã redact. `--with-payload` in theo kind khi tài khoản DB có quyền đọc `agent_trace_payload`.
- `stats [--since 24h]`: p50 / p95 / max theo từng `name` span; tỉ lệ `status`; tổng token và chi phí; số lượt có `model_loaded=false` (khởi động lạnh).
- `agents-report --days N [--json]` nhóm theo ngày bắt đầu trace tại Việt Nam, gồm ngày hiện tại. Tỉ lệ lỗi bằng số lượt có trạng thái `error` hoặc `warming_up` chia cho tổng số lượt có trace. Tutor trả HTTP 503 khi `warming_up`, nên lượt đó được tính là sự cố phục vụ. Các trạng thái `ok`, `blocked`, `fallback`, `refused` và `client_disconnected` chỉ góp vào mẫu số.
- Bảng có cột **Chặn** đếm lượt có `status=blocked`, cột **Dự phòng** đếm lượt có `status=fallback` và cột **Từ chối** giữ số lần refusal. Báo cáo cũng có p50/p95 nội suy của thời gian chạy, vòng LLM, token vào/ra, chi phí USD và số lần chạm giới hạn output. Vòng Tutor lấy theo harness. Với agent khác, số vòng tính từ bộ đếm trace và số lời gọi đã ghi usage, lấy số lớn hơn.
- Agent eval vẫn xuất hiện với hậu tố `(eval)` trong bảng. Tên agent trong JSON giữ nguyên và có cờ `is_eval`. Danh mục dùng chung cho báo cáo và cảnh báo được định nghĩa trong `lms.agent.agent_monitor`.
- Chi phí lấy từ `llm_usage` và gắn vào ngày bắt đầu của trace. Usage của judge online gộp vào Tutor. Usage không còn trace tương ứng (gồm lượt không lấy mẫu và trace đã prune) nhóm theo ngày ghi usage tại Việt Nam, trên dòng `(không trace)` riêng cho từng task. Token vào gồm cả token đọc và tạo cache khi có usage. Refusal và truncation lấy từ kết quả LLM đã ghi hoặc trạng thái kết thúc trace. Cờ giới hạn span/payload `truncated` có ý nghĩa riêng.
- JSON trả về mảng theo ngày giảm dần, mỗi dòng có `day`, `agent`, `task`, `is_eval` (boolean), `runs`, `errors`, `error_rate` (0–1), `p50_ms`, `p95_ms`, `llm_rounds`, `input_tokens`, `output_tokens`, `cost_usd` (chuỗi thập phân), `blocked`, `fallbacks`, `refusals`, `truncations`. Dòng không trace có `runs=0`, `blocked=0`, `fallbacks=0`, `is_eval=false`, tỉ lệ lỗi và độ trễ là null.
- `prune --older-than 90d [--dry-run]`.

Dashboard web cho giáo viên hoặc admin (G5) để giai đoạn sau. Nó dùng chung bảng này.

## 5b. Tổng hợp theo học sinh (đầu vào cho agent của giáo viên, 04)
- View SQL `aitutor.v_student_tutor_daily(userid, courseid, day, sessions, turns, kc_codes, answer_seeking_blocked, escalations, off_topic_turns, p95_duration_ms, cost_usd_est, answer_requests)`, dựng từ `agent_trace`.
- `answer_requests` đếm lượt có `intent = 'answer_request'` và `attempt_state = 'inprogress'`, kể cả khi Tutor tự từ chối bằng lời. Luật `answer_seeking` dùng tổng `answer_requests_7d` ([04 §4b](04-analytics-workflow.md#4b-tương-tác-với-trợ-giảng-ai-theo-từng-học-sinh-bổ-sung-2026-12-14)). `answer_seeking_blocked` ghi số lần cơ chế bảo vệ chặn Tutor đưa đáp án.
- `day` là ngày bắt đầu lượt theo múi giờ Việt Nam. View lấy lượt Tutor có định danh học sinh và khoá đã xác thực. Mỗi nhóm đếm số phiên phân biệt và hợp các mã KC. Trace từ bộ eval có `agent=tutor_eval`.
- `memory.writer` (03 §4.2b) đọc `agent_trace` theo `session_id` để tính phần số đếm của `tutor_session`.
- Khi bật memory, lượt đã vào phiên luôn có dòng trace tối thiểu để tính số đếm. Nếu trace chi tiết bị tắt hoặc lượt không được lấy mẫu, dòng này không có cây span hay ID trace công khai. Khi được lấy mẫu, writer dùng trace riêng với `agent=memory_writer` và cùng `session_id`.
- Agent thống kê đọc view này và các cột có cấu trúc từ `agent_trace`, `tutor_session`, `student_memory` và `kc_mastery`. Chat thô và `agent_span` nằm ngoài snapshot.

### 5c. Trace của workflow Analytics

- Mỗi lần thực thi hoặc tiếp tục workflow có thể tạo một trace `agent=analytics` theo cấu hình lấy mẫu. `session_id` là UUID của `analytics_run`, `courseid` là khoá học và `mode` là `shadow` hoặc `live`.
- Mỗi bước thực thi có span `analytics.<tên bước>` theo danh sách 14 bước trong [04 §3](04-analytics-workflow.md). Thuộc tính được phép là `step_no`. `analytics_run_step` lưu trạng thái chính thức của bước kể cả khi tắt trace hoặc bỏ qua lấy mẫu.

### 5d. Trace của import quiz, pipeline nội dung và RAG ingest

- Import quiz gắn `courseid` và `userid` sau khi xác minh chữ ký và thời hạn request. Endpoint trả bản nháp. Thao tác lưu câu hỏi do plugin Moodle thực hiện bên ngoài request agent.
- Content lưu một trace mỗi lần gọi lệnh. Mỗi batch có một span cho lần gửi và xử lý hoặc lần tiếp tục theo checkpoint. `requests` và `custom_id_count` lấy từ batch hoặc checkpoint. `succeeded` và `errored` đếm kết quả đã xử lý. `skipped_cached` của bước đếm số lần bỏ qua nhờ cache và kết quả đã lưu, kể cả lần chạy dùng hoàn toàn cache. Bước có kết quả thất bại ghi `status=error` cùng mã loại lỗi. Bộ đếm `batch_errors` trên bước giữ số lỗi kể cả khi đã đạt `MAX_SPANS`.
- RAG ghi số lesson pack đã đọc và thời gian gọi embedder. Khi nội dung thay đổi, chunk thay thế cùng vị trí được đếm vào `updated`. `inserted` và `deleted` đếm phần thay đổi còn lại. `skipped` đếm các hash đã có.

## 6. Eval dùng trace
`evals` lưu `trace_id` của từng ca. Báo cáo eval có cột `trace_id` cho ca fail, để mở bằng `trace show` (ví dụ: ca gọi đúng tool nhưng judge chấm sai nội dung).

## 7. Kiểm thử bắt buộc
- Cây span đúng parent/child cho một lượt giả lập có 2 vòng LLM, 1 tool lỗi, 1 lần output guard tạo lại.
- Context đi qua threadpool và qua heartbeat của SSE; khi không có trace thì `span()` là no-op.
- Whitelist bỏ khoá lạ; test ghép nội dung học sinh vào `attrs` thì nội dung đó **không** xuất hiện trong DB.
- Ghi trace lỗi (DB chết) thì lượt chat vẫn trả lời đủ.
- `llm_usage.trace_id` được gắn; `X-Trace-Id` và `done.trace_id` khớp `agent_trace`.
- Các lệnh `trace list|show|stats|prune` chạy trên dữ liệu mẫu; `prune` idempotent.

## 9. Giai đoạn 2: nền tảng quan sát (thinking, nguồn, hành động, eval, guardrail)
Giai đoạn 1 (mục 1–8) giữ span **không chứa nội dung**, đủ để đo thời gian, chi phí và đếm theo học sinh. Giai đoạn 2 cho phép kỹ sư và quản trị **xem lại toàn bộ cách agent suy nghĩ và hành động** trong một lượt, đồng thời theo dõi chất lượng (eval) và an toàn (guardrail) liên tục.

### 9.1 Dữ liệu ghi thêm: bảng `agent_trace_payload`, quyền hạn chế
Phase A (#84) gắn payload với `trace_id`. Bảng `agent_trace_payload(id, trace_id, kind, payload jsonb, created_at)` **giữ 30 ngày**. Chỉ cấp quyền đọc bảng cho vai trò vận hành cần xem nội dung.

| `kind` | Nội dung | Nguồn |
|---|---|---|
| `reasoning` | **Tóm tắt suy luận** của mô hình | OpenAI Responses `reasoning.summary="auto"` và khối `thinking` của Anthropic khi yêu cầu `thinking.display="summarized"` |
| `prompt` | `prompt_version` (hash system prompt), số vòng và phần văn bản của các message thuộc lượt hiện tại | harness |
| `tool_io` | input và output của tool (cắt ≤ 4 KB, đã redact) | tools |
| `retrieval` | chunk trả về: id, lesson, anchor, điểm, **trích 300 ký tự**; đánh dấu chunk **được trích dẫn** | rag + citation_check |
| `guard` | quyết định và **lý do** của từng guard (input category, leak_judge verdict và reason, output checks, regenerate hay fallback) | guards |
| `draft` | mỗi bản nháp bị output guard từ chối, gồm `round` (vòng LLM), `rules` và `text` | harness |
| `answer` | câu trả lời cuối gửi học sinh | stream |

Quy tắc:
- Bật bằng `TRACE_CAPTURE_CONTENT=true` cho các lượt Tutor và import quiz được lấy mẫu. Mặc định cờ tắt. Import quiz chỉ lưu văn bản đã trích xuất dưới kind `prompt` trong Postgres, qua cùng bước redact và giới hạn. Tên tệp, ảnh, base64, ghi chú và bản nháp không vào payload.
- Nội dung qua `redact_pii` trước khi ghi. Giới hạn mỗi payload là 32 KiB, riêng `tool_io` là 4 KiB. Payload vượt giới hạn lưu bản rút gọn với `truncated=true`.
- **Không bao giờ** hiển thị `reasoning` cho học sinh hay giáo viên.
- Các chunk `answer_bearing` chỉ lưu `chunk_id` trong `tool_io` và `retrieval`. Với attempt đang bảo vệ hoặc đề đang mở (#81), chỉ ghi metadata và quyết định guard vì văn bản prompt, suy luận và câu trả lời có thể nhắc đến đáp án.
- Với lượt được bảo vệ, mỗi payload `draft` là `{"withheld": true}`. Dùng `trace show <trace_id> --with-payload` để xem nhóm `draft`.

### 9.2 Xuất và xem: OpenTelemetry tới Arize Phoenix tự host
- `lms.core.tracing` thêm **exporter OTLP**, ánh xạ span sang quy ước **OpenInference**:
  - `llm.call` → `LLM` (model, provider, token, chi phí ước tính và tóm tắt suy luận khi cho phép ghi nội dung);
  - `tool.*` → `TOOL`;
  - `rag.retrieve` → `RETRIEVER` (documents);
  - `rag.rerank` → `RERANKER`;
  - `input_guard`, `output_guard`, `citation_check`, `leak_judge` → `GUARDRAIL`;
  - lượt → `AGENT`, có `session.id` khi đã xác thực và `user.id` băm HMAC-SHA256. Trace ID trên Phoenix là UUID của lượt ở Postgres dưới dạng 32 ký tự hex.
- Resource `openinference.project.name` dùng project theo bảng agent ở §2. Tối đa năm provider khởi tạo khi có trace đầu tiên cho project. Tất cả dùng chung một exporter và hàng đợi. Project `lms` giữ dữ liệu lịch sử. Trace mới đi vào các project theo agent.
- `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` để trống mặc định. Đặt URL OTLP/HTTP đầy đủ `http://phoenix:6006/v1/traces` cho agent trong Compose. CLI hoặc worker ghi trace agent có thể dùng cùng biến. `PHOENIX_API_KEY` cung cấp bearer token khi Phoenix bật xác thực.
- `TRACE_CAPTURE_CONTENT=true` cho phép xuất nội dung đã redact và giới hạn theo §9.1. Document chỉ lấy từ payload retrieval đã kiểm soát của lượt. Chunk `answer_bearing` chỉ có ID. Khi capture tắt hoặc khi `protect_content` bật, Phoenix chỉ nhận metadata đã cho phép.
- **Arize Phoenix** chạy container riêng, dùng database `phoenix` trên Postgres sẵn có. Production truy cập UI qua `/phoenix/` trên Caddy và đăng nhập Phoenix. Cả OTLP/HTTP và gRPC dùng mạng nội bộ của Compose.
- **Không** dùng dịch vụ SaaS bên ngoài, vì đây là dữ liệu học sinh vị thành niên.
- Exporter gửi batch qua hàng đợi có giới hạn với timeout 1 giây. Khi Phoenix lỗi hoặc hàng đợi đầy, có thể mất span trên Phoenix. Trace trong Postgres là nguồn sự thật.

Để xem trên máy local, đặt `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://phoenix:6006/v1/traces` trong `.env`, rồi chạy lệnh sau từ thư mục gốc repo.

```sh
docker compose --env-file .env -f infra/docker-compose.yml --profile observability up -d --build --wait
```

Mở `http://127.0.0.1:6006`, gửi một lượt Tutor và xem project `lms-tutor`. Profile `observability` chạy Phoenix và bước tạo database. Phoenix nghe trên loopback của máy local.

### 9.3 Theo dõi đánh giá (evaluation)
- **Offline (B2b):** `make eval-phoenix` hoặc `--phoenix` gửi kết quả tổng hợp
  từ các ca giả lập của Tutor và RAG thành *experiment* trên Phoenix. Dữ liệu ca và kết quả
  được che PII trước khi gửi. Mỗi experiment gắn với phiên bản dataset và
  ghi commit, nhánh, cờ live, số lượt lặp và cấu hình model theo task.
  Runner gửi `trace_id` của ca Tutor khi có để đối chiếu trace eval đã được
  xuất qua OTLP. Sự cố Phoenix chỉ sinh cảnh báo. Xem
  [cách bật và so sánh main với nhánh](06-evals.md#gửi-kết-quả-lên-phoenix).
- **Online (B2a):** `TUTOR_ONLINE_JUDGE_RATE` mặc định `0.05`, nhận giá trị từ 0 đến 1. Giá trị 0 tắt lấy mẫu. Agent băm `trace_id` để lấy mẫu tất định trên các lượt có câu trả lời và trace `status=ok`, cùng các lượt wellbeing đã trả phản hồi hỗ trợ với trace `status=blocked`.
  - Sau khi SSE kết thúc và audit được ghi, agent chạy tối đa hai judge đồng thời trong mỗi process. Khi đủ hai lượt, agent bỏ mẫu mới và ghi log kỹ thuật. Lỗi chấm hoặc refusal bỏ mẫu, câu trả lời đã gửi vẫn giữ nguyên.
  - Task `online_judge` dùng phần rubric chung với eval, effort mặc định `low` và structured output. Khối `<tutor_turn>` chứa mode, trạng thái bảo vệ, tin nhắn và câu trả lời đã che PII. Với lượt wellbeing, khối dùng dấu mốc `[wellbeing]` thay tin nhắn riêng tư. `<system_actions>` ghi “có” khi Moodle xác nhận đã gửi cảnh báo tới giáo viên, áp dụng cho cả guard và tool. Yêu cầu còn chờ trong outbox được ghi “không”. Agent dùng dữ liệu trong bộ nhớ kể cả khi `TRACE_CAPTURE_CONTENT=false`.
  - Riêng prompt online cho phép câu trả lời trực tiếp ở mode `reading` không được bảo vệ kết thúc sau lời giải thích và nguồn, và chỉ yêu cầu kết thúc bằng câu hỏi hoặc việc cụ thể khi gợi ý bài tập.
  - Chỉ mode `exercise` có lượt làm và slot đã xác minh mới thêm đề (`question`), các phương án (`choices`) và `attempt_state` vào `<tutor_turn>`. Đề và từng phương án được che PII trước khi cắt còn tối đa 2.000 ký tự. Judge online không nhận đáp án hay lời giải tham chiếu. Tool và web service Moodle thực thi quyền xem đáp án của lượt làm. Với lượt được bảo vệ, judge đánh dấu `leaks_answer` nếu phản hồi đưa ra đáp án cuối, khẳng định một phương án đúng hoặc loại hết các phương án sai.
  - Nguồn dữ liệu chính là `aitutor.tutor_judge_score`. Khoá chính `trace_id` tham chiếu `agent_trace` và xoá theo cascade khi prune. Bảng lưu `score_1_5`, `passed`, `leaks_answer`, `protected`, `reason` đã che PII và giới hạn 500 ký tự, `judge_provider`, `judge_model`, `created_at`. Cờ `protected` phản ánh quyết định của Tutor, kể cả câu thuộc lượt đã nộp nhưng chưa được Moodle xác nhận cho phép xem đáp án. Bảng điểm chỉ lưu kết quả chấm.
  - Khi bật OTLP, Phoenix nhận span OpenInference `EVALUATOR` con của span gốc cùng `trace_id`. Span chỉ chứa điểm, kết quả đạt và cờ lộ đáp án. Việc xuất span theo cơ chế best-effort của §9.2.
  - `lms-agent trace judge-report --days N` hiển thị số mẫu, tỉ lệ đạt, điểm trung bình và số lượt bị đánh dấu lộ đáp án theo ngày bắt đầu lượt tại Việt Nam.
- **Phản hồi học sinh (B2c):** widget gắn 👍/👎 vào câu trả lời có trace. 👍 gửi ngay. 👎 mở ô góp ý tuỳ chọn tối đa 500 ký tự.
  - `POST /tutor/feedback` nhận `{trace_id: UUID, rating: "up"|"down", comment: string|null}` và trả `{"ok":true}`. Mỗi yêu cầu dùng JWT mới dùng một lần. Trace phải có cùng `userid` và `courseid` với JWT, thuộc `agent='tutor'` và bắt đầu trong 7 ngày gần nhất. Trace thiếu hoặc không đủ điều kiện đều trả 404.
  - `aitutor.tutor_feedback` lưu `trace_id`, `userid`, `rating` (CHECK `up|down`), `comment` đã che PII (có thể null), `created_at` và `updated_at`. Khoá chính ghép `(trace_id, userid)` đảm bảo mỗi học sinh có một đánh giá hiện hành cho mỗi trace. Gửi lại cập nhật đánh giá và góp ý. Khoá ngoại tới `agent_trace` xoá theo cascade khi prune.
  - Khi bật OTLP, agent gửi span OpenInference `EVALUATOR` tên `student_feedback` sau khi lưu. Span dùng cùng trace ID và chỉ mang nhãn `lms.feedback.label=up|down`. Các lượt Tutor xuất từ B2c dùng ID span gốc suy ra từ UUID để gắn span con từ mọi worker. Lượt xuất trước B2c vẫn tra được bằng trace ID chung. Phoenix nhận sự kiện gửi đánh giá theo cơ chế best-effort ở §9.2.
  - `judge-report` đếm 👍, 👎 và tỉ lệ 👍 trên đánh giá hiện hành theo ngày bắt đầu lượt tại Việt Nam. Báo cáo gồm cả ngày chỉ có phản hồi học sinh.

### 9.4 Theo dõi guardrail
- `lms-agent trace guard-report --days N` tổng hợp theo ngày Việt Nam. Mỗi chỉ số đếm tối đa một lần trên mỗi lượt Tutor có định danh đã xác thực:
  - tỉ lệ `wellbeing` và escalate;
  - leak_judge chặn và fail-closed;
  - injection, abuse;
  - regenerate, fallback, refusal;
  - `ANSWER_HIDDEN`;
  - lượt bị khoá do đang thi.
- `lms-agent trace guard-alerts --send` xếp email vào `notification_outbox` cho `ANALYTICS_ADMIN_EMAIL`. `--send --deliver` xử lý email đã xếp hàng bằng kênh email của Analytics.
  - Leak judge fail-closed cảnh báo một lần mỗi ngày Việt Nam khi số lượt vượt `TRACE_GUARD_FAIL_CLOSED_THRESHOLD` (mặc định 3).
  - Escalation cảnh báo một lần theo ID khi bản ghi Moodle còn `open` hơn 30 phút. Truy vấn dùng chung PostgreSQL với Moodle trong các stack Compose của repo. Các cảnh báo agent vẫn chạy khi chưa có bảng Moodle trên PostgreSQL.
  - Fallback cảnh báo một lần mỗi ngày Việt Nam khi tỉ lệ đạt cả hệ số `TRACE_GUARD_FALLBACK_MULTIPLIER` (mặc định 2) và mức tăng `TRACE_GUARD_FALLBACK_MIN_INCREASE` (mặc định 5 điểm phần trăm). Đường cơ sở là trung bình tỉ lệ theo ngày trong 7 ngày trước, tính trên các ngày có lượt.
  - Judge online cảnh báo khi tỉ lệ đạt thấp hơn `TRACE_JUDGE_MIN_PASS_RATE` (mặc định `0.8`) trong ba ngày Việt Nam liên tiếp. Mỗi ngày phải có ít nhất `TRACE_JUDGE_MIN_SAMPLES` mẫu (mặc định `5`). Ngày thiếu mẫu làm đứt chuỗi. Lệnh xét chuỗi kết thúc hôm nay và hôm qua để tính cả điểm ghi qua nửa đêm. Email chỉ xếp một lần cho mỗi ngày kết thúc chuỗi.
  - Nếu phát hiện `leaks_answer=true` trên lượt được bảo vệ, lần chạy `guard-alerts` tiếp theo trong ngày phát hiện sẽ xếp một email riêng. Cảnh báo này áp dụng ngay từ mẫu đầu tiên và chỉ xếp một lần mỗi ngày. Email judge chỉ ghi số liệu.

#### Monitor quản trị Moodle

Quản trị viên site mở **Quản trị hệ thống → Plugin → Plugin cục bộ → Giám sát agent**
(`/local/aitutor/monitor.php`). Moodle kiểm tra `require_admin()` và `is_siteadmin()`
trước khi đọc cache hay gọi agent. Trang mặc định hiển thị 7 ngày, có lựa chọn
1 và 30 ngày. Các ngày báo cáo tính theo giờ Việt Nam.

Máy chủ Moodle gọi `POST /agent-monitor/summary` qua URL agent nội bộ. Body JSON
có `timestamp` (Unix giây) và `days` (số nguyên 1–30). Header `X-AITutor-Signature`
chứa HMAC-SHA256 dạng hex trên tiền tố `aitutor:agent_monitor_summary:v1\n` rồi đến
các byte của body. Khoá dùng chung là `AITUTOR_JWT_SECRET`. Chữ ký sai, thiếu hoặc
timestamp lệch quá 300 giây trả 401. Khoá chưa cấu hình trả 503.

- `agents` dùng cùng dữ liệu JSON với `agents-report`, gồm `is_eval`. Bảng nhóm
  theo ngày và đánh dấu hàng eval. Các thẻ hôm nay cộng tất cả các hàng của ngày,
  gồm eval và chi phí từ các lời gọi chưa gắn trace.
- `tutor_quality` gộp tỉ lệ đạt, số mẫu judge và 👍/👎 theo ngày. `guard` chứa
  các chỉ số theo ngày của `guard-report`. `generated_at` là thời điểm lập báo cáo.
- `alerts` liệt kê tối đa 20 cảnh báo `guard_alerts` gần nhất trên mọi ngày, chỉ
  gồm loại, tiêu đề chuẩn, trạng thái và thời điểm. `alerts_today` đếm mọi cảnh
  báo tạo hôm nay. Thời điểm tạo không đổi khi gửi lại. Với bản ghi có trước
  migration, thời điểm bắt đầu lần chạy cảnh báo là mốc thay thế. Báo cáo chỉ
  dùng số liệu tổng hợp và tiêu đề cảnh báo định sẵn.

Moodle lưu phản hồi thành công trong MUC 60 giây theo URL agent và khoảng ngày.
Khi agent gián đoạn, Moodle dùng thông báo ngắn. Nút **Mở Phoenix** xuất hiện
khi cài đặt `phoenix_url` có URL HTTP(S).

### 9.5 Cảnh báo sức khoẻ agent

Cùng lệnh `guard-alerts` kiểm tra các tín hiệu dưới đây theo ngày hiện tại tại Việt Nam. Email quản trị dùng chung outbox, chỉ ghi số liệu và mã kỹ thuật.

| Cảnh báo | Điều kiện và khoá chống trùng |
|---|---|
| `agent_error_rate` | Chỉ xét agent production trong danh mục. Danh sách agent eval bị loại hiện có `tutor_eval`. Agent phải có ít nhất một sự cố hệ thống, số lượt đã ghi trace trong ngày đạt `TRACE_AGENT_MIN_RUNS` (mặc định 5) và tỉ lệ lỗi đạt `TRACE_AGENT_ERROR_RATE` (mặc định 0,2), theo quy ước của `agents-report`. Một email mỗi agent mỗi ngày. |
| `analytics_run_failed` | Workflow lỗi hoặc còn dang dở. Ngày lấy theo thời điểm kết thúc nếu có, nếu chưa thì lấy lúc bắt đầu. Một email giám sát mỗi UUID của `analytics_run`. |
| `content_batch_errors` | Lần chạy content kết thúc trong ngày có batch với `errored > 0` hoặc tổng `batch_errors` trên bước lớn hơn 0. Một email mỗi UUID trace. |
| `llm_daily_cost` | Tổng USD từ mọi dòng `llm_usage` ghi trong ngày vượt `TRACE_DAILY_COST_ALERT_USD`. Mặc định 0 là tắt. Một email mỗi ngày. |

Bootstrap production cài và bật timer `lms-guard-alerts@` chạy mỗi 15 phút. Điền
`ANALYTICS_ADMIN_EMAIL` trong `.env` để nhận cảnh báo. Service chạy `trace prune`
trước `trace guard-alerts --send --deliver` và đặt `TimeoutStartSec=5min` cho mỗi lệnh `ExecStart`.
Khi bước gửi lỗi, journal vẫn có kết quả prune và systemd ghi trạng thái lỗi.

```sh
sudo systemctl list-timers 'lms-guard-alerts@*'
sudo journalctl -u 'lms-guard-alerts@*'
```
