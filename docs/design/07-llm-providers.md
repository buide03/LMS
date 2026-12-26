# 07 – Đa provider LLM: Claude (Anthropic) + OpenAI

## 1. Mục tiêu
- Hệ thống gọi được **cả Claude và OpenAI** qua **một interface trung lập** `lms.core.llm`.
- Chọn provider **theo tác vụ** bằng cấu hình (vd OCR dùng provider A, Tutor dùng provider B), và so sánh chất lượng/chi phí bằng cùng bộ eval.
- Code nghiệp vụ (content pipeline, Tutor, analytics, eval) **không import SDK của provider** và không dùng kiểu dữ liệu riêng của provider.

## 2. Cấu trúc module

```
src/lms/core/llm/
├── __init__.py          # API công khai (giữ tên hàm hiện có): create, stream, parse,
│                        # batch_submit, batch_results, batch_cleanup,
│                        # unwrap_batch_result, parse_batch_result,
│                        # các lỗi LLM*, các kiểu trung lập
├── types.py             # kiểu trung lập (mục 3)
├── errors.py            # LLMError, LLMRefusal, LLMTruncated, LLMAPIError, ... (giữ nguyên tên)
├── router.py            # chọn provider + model + effort theo task
├── usage.py             # ghi aitutor.llm_usage (lỗi DB không làm hỏng lời gọi)
└── providers/
    ├── base.py          # Protocol Provider
    ├── anthropic.py     # refactor từ llm.py hiện tại, giữ nguyên hành vi đã review (PR #16)
    └── openai.py        # adapter mới
```

`Provider` nhận request đã được router xác định model và effort. Adapter cung cấp `create(req)`, `stream(req)`, `batch_submit(requests_by_id)`, `batch_results(batch_id)` và `batch_cleanup(batch_id)`. Router trả `dict[custom_id, BatchItemResult]` từ API công khai và dùng metadata đã lưu để khôi phục trạng thái cho các ID vắng mặt khi OpenAI kết thúc batch ở trạng thái `expired` hoặc `cancelled`. Batch hoàn thành phải có đủ ID. [OpenAI Batch API](https://developers.openai.com/api/docs/guides/batch)

Batch OpenAI `failed` trả mọi ID đã lưu thành item `errored` với `LLMBatchItemError` (mã lỗi từ `batch.errors`, mặc định `batch_failed`). `batch_results` raise `LLMBatchPending` (một kiểu con của `LLMBatchError`) khi batch chưa xong, như `validating`, `in_progress`, `finalizing`, `cancelling` ở OpenAI và `in_progress`, `canceling` ở Anthropic. Caller chỉ poll tiếp với lỗi này; các lỗi khác không được coi là trạng thái chờ. `batch_results` không xoá file, nên có thể đọc lại nếu bước ghi usage hoặc lưu kết quả bị gián đoạn.

Caller chỉ gọi `lms.core.llm.batch_cleanup(batch_id)` sau khi đã lưu kết quả thành công. Router chọn provider từ metadata đã lưu. Với OpenAI, chỉ batch `completed`, `failed`, `expired` hoặc `cancelled` mới được dọn; trạng thái khác raise `LLMBatchError`. Adapter xoá mỗi file input/output/error hiện có đúng một lần trong mỗi lượt dọn (kể cả file input của batch `failed`). Lỗi xoá từng file chỉ ghi warning, không ghi nội dung và không chặn việc xoá các file còn lại. Với Anthropic, thao tác này không làm gì vì kết quả Message Batches tự hết hạn phía provider.

## 3. Kiểu trung lập (`types.py`)

| Kiểu | Trường | Ghi chú |
|---|---|---|
| `TextPart` | `text`, `cache: bool = False` | `cache=True` đánh dấu **cuối phần tiền tố tĩnh** cần cache (Anthropic → `cache_control`; OpenAI → caching tự động, bỏ qua cờ) |
| `ImagePart` | `media_type`, `data_b64` | Ảnh trang sách, ảnh bài làm |
| `ToolCallPart` | `id`, `name`, `arguments: dict` | Do model sinh |
| `ToolResultPart` | `tool_call_id`, `content: str \| list[TextPart \| ImagePart]`, `is_error` | Envelope JSON theo 05-tool-specs §2 |
| `Message` | `role: user \| assistant \| system`, `parts`, `provider_state: dict \| None` | `system` trong `messages` = chỉ dẫn vận hành giữa hội thoại (Anthropic: mid-conversation system message; OpenAI: message role developer). `provider_state` giữ nguyên dữ liệu riêng provider của lượt assistant (khối thinking của Claude, reasoning item của OpenAI) để gửi lại **không sửa đổi** |
| `ToolSpec` | `name`, `description`, `input_schema` | Schema theo 05-tool-specs; adapter tự thêm `strict`, `eager_input_streaming` (Anthropic khi stream), định dạng function tool (OpenAI) |
| `LLMRequest` | `task`, `system: str \| list[TextPart]`, `messages`, `tools`, `output_model: type[BaseModel] \| None`, `effort`, `max_tokens`, `ref`, `include_reasoning: bool` | Harness bật `include_reasoning` khi thu payload. |
| `Usage` | `input_tokens`, `total_input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, `reasoning_tokens` | `input_tokens` đếm phần đầu vào không cache. `total_input_tokens` cộng thêm token đọc và ghi cache |
| `LLMResponse` | `provider`, `model`, `request_id`, `text`, `tool_calls`, `stop: end_turn \| tool_use`, `usage`, `assistant_message: Message`, `reasoning: str \| None` | `assistant_message` dùng để nối vào lịch sử (đã kèm `provider_state`). `reasoning` chứa phần suy luận provider trả về cho trace nội bộ (§9.1 của 08). |
| `BatchItemResult` | `status: succeeded \| errored \| canceled \| expired`, `response \| error` | `unwrap_batch_result` / `parse_batch_result` hoạt động trên kiểu này |

Refusal và cắt cụt **không** là giá trị `stop` mà luôn raise `LLMRefusal` / `LLMTruncated` (giữ hành vi hiện tại).
Trong batch, provider có thể xử lý request thành công nhưng model từ chối hoặc hết token. Item giữ trạng thái `succeeded` cùng lỗi trung lập, và `unwrap_batch_result` / `parse_batch_result` raise lỗi đó khi đọc item.

## 4. Routing & cấu hình

```
LLM_DEFAULT_PROVIDER=anthropic            # anthropic | openai
LLM_PROVIDER_BY_TASK={"ocr":"openai"}     # JSON, tuỳ chọn, ghi đè theo task
ANTHROPIC_API_KEY=...   ANTHROPIC_MODEL=claude-opus-5-5
OPENAI_API_KEY=...      OPENAI_MODEL=     # bắt buộc khi dùng openai; không hard-code trong code
LLM_EFFORT_BY_TASK={...}                  # low | medium | high, dùng chung cho 2 provider
LLM_PRICING={"anthropic":{...},"openai":{...}}   # giá/MTok + batch multiplier theo provider
```
- Router trả `(provider, model, effort)` cho mỗi task; thiếu key của provider được chọn → `LLMError` rõ ràng ngay khi gọi.
- **Một hội thoại gắn với một provider** (Tutor session lưu `provider` khi mở phiên). Không đổi provider giữa hội thoại vì `provider_state` không chuyển được.
- **Fallback chéo provider**: mặc định **tắt**. Có thể bật cho task không trạng thái (`ocr`, `question_extraction`, `kc`, `eval_judge`) qua `LLM_CROSS_PROVIDER_FALLBACK=true`: khi refusal hoặc lỗi 5xx sau retry của SDK → gọi lại 1 lần bằng provider còn lại, ghi `llm_usage` cả hai lượt.
- Fallback chéo áp dụng cho lời gọi có một lượt user gồm văn bản hoặc ảnh, không khai báo tool và không chỉ định `provider=`. Với stream, fallback chỉ diễn ra trước khi caller nhận event đầu tiên. Batch dùng một provider đã lưu lúc submit. Nếu lỗi HTTP không có usage, bản ghi cho lượt fallback tương ứng có số token bằng 0.

| Task | Effort mặc định | Cách gọi |
|---|---|---|
| `eval_judge` | `medium` | Structured output cho eval |
| `online_judge` | `low` | Structured output trong worker Tutor sau SSE. Mỗi refusal kết thúc lần chấm. Usage liên kết với `trace_id` của lượt. |

## 5. Ánh xạ hành vi theo provider

| Khái niệm trung lập | Anthropic (giữ như PR #16) | OpenAI (xác minh với tài liệu chính thức trước khi code) |
|---|---|---|
| SDK | `anthropic` | `openai` (SDK chính thức), **Responses API** |
| effort | `output_config.effort` + `thinking: adaptive` | `reasoning.effort` |
| `include_reasoning=true` | `thinking.display: summarized` | `reasoning.summary: auto` |
| system | `system` | `instructions` (hoặc message developer đầu tiên) |
| system giữa hội thoại | `role: system` trong `messages` | message `developer` |
| Structured output | `output_config.format` json_schema | `text.format` json_schema, `strict: true` |
| Tool | `strict: true`, `tool_choice: auto`, `eager_input_streaming` khi stream | function tool `strict: true`, `tool_choice: auto` |
| Kết quả tool | khối `tool_result` (tất cả trong 1 user message) | item `function_call_output` theo `call_id` |
| Refusal | `stop_reason: refusal` → `LLMRefusal` | nội dung loại refusal → `LLMRefusal` |
| Cắt cụt | `stop_reason: max_tokens` → `LLMTruncated` | response `incomplete` do giới hạn output → `LLMTruncated` |
| Caching | `cache_control` tại `TextPart(cache=True)` | tự động theo tiền tố; có thể đặt `prompt_cache_key` ổn định theo (task, lesson) |
| Fallback | server-side `fallbacks: "default"` (không dùng trong batch) | không có; dùng fallback chéo (mục 4) nếu bật |
| Batch | Message Batches API | Batch API (file JSONL, `custom_id`, endpoint Responses) |
| Lưu dữ liệu phía provider | – | `store=false` cho mọi request; nhận `reasoning.encrypted_content` và gửi lại các item trong `response.output` cùng lịch sử ở lượt kế tiếp. [Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create) |
| Ảnh | khối `image` base64 | `input_image` (data URL), `detail: high` để đọc chỉ số/phân số nhỏ trong sách scan |

Ràng buộc schema tool/structured output trong 05-tool-specs (`additionalProperties: false`, mọi trường trong `required`, tuỳ chọn = `[T, "null"]`, không ràng buộc số/độ dài) **tương thích strict mode của cả hai provider** — giữ nguyên.
Adapter Claude lưu nguyên lượt assistant. Khi có server-side fallback giữa lượt, adapter giữ vị trí khối `fallback` và loại các khối mà Claude không cho phép gửi lại trước điểm chuyển model. Tool call của model cũ bị loại khỏi `tool_calls`. [Claude refusals and fallback](https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback#continuing-the-conversation)

## 6. Usage & chi phí
- Migration thêm cột `provider` (NOT NULL, mặc định `anthropic` cho dữ liệu cũ) và `reasoning_tokens` vào `aitutor.llm_usage`; `llm_batches` thêm `provider`.
- Ước tính chi phí theo bảng giá cấu hình của provider đó; batch nhân `batch_multiplier` của provider.
- OpenAI Responses báo tổng đầu vào trong `usage.input_tokens`. Adapter tách `input_tokens_details.cached_tokens` và `cache_write_tokens` khỏi tổng. Với stream, lấy usage từ response trong sự kiện kết thúc, thường là `response.completed`. Anthropic Messages báo ba nhóm đầu vào riêng. Với stream, SDK ghép `message_start` và số đếm tích luỹ trong `message_delta`. Mỗi vòng tool của ứng dụng tính usage của response tương ứng. [OpenAI Responses](https://developers.openai.com/api/reference/resources/responses/methods/create) · [OpenAI streaming](https://developers.openai.com/api/reference/resources/responses/streaming-events) · [Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create) · [Anthropic streaming](https://platform.claude.com/docs/en/build-with-claude/streaming)
- `reasoning_tokens` là một phần của `output_tokens`. Ước tính chi phí áp giá đầu ra một lần và áp giá đầu vào riêng cho từng nhóm, gồm TTL ngắn và dài khi provider báo chi tiết. Điền `LLM_PRICING.openai` theo model triển khai. Khi thiếu giá ghi cache OpenAI cho một TTL, lượt ghi đó dùng giá input thường. Mức giá 0 được cấu hình tường minh vẫn có hiệu lực. [OpenAI Prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching) · [Anthropic Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)

## 7. Kiểm thử & đánh giá
- Unit test mỗi adapter bằng mock transport của SDK tương ứng: request gửi đi đúng ánh xạ ở mục 5; refusal/cắt cụt/lỗi map đúng lỗi trung lập; tool loop 2 lượt; ảnh; structured output; batch khớp `custom_id`.
- **Bộ test hợp đồng chung** (`tests/core/llm/test_contract.py`) chạy cùng kịch bản trên cả hai adapter (mock) → cùng kiểu kết quả.
- Test live theo provider: `@pytest.mark.live` + `@pytest.mark.provider("openai"|"anthropic")`, skip khi thiếu key.
- `evals/run_evals.py --provider anthropic|openai|all` để so sánh; quyết định provider cho từng task dựa trên kết quả eval + chi phí, ghi vào TRACKER.

## 8. Riêng tư
- Dữ liệu học sinh gửi tới provider nào cũng phải qua cùng guardrail (ẩn danh cho analytics, redact PII cho chat).
- Ghi rõ trong chính sách quyền riêng tư của trường: dữ liệu học tập được xử lý bởi Anthropic và/hoặc OpenAI.
