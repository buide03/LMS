# 05 – Tool specs (chuẩn Claude API)

## 1. Quy ước chung
> Đa provider: trong code, tool được khai báo bằng `ToolSpec(name, description, input_schema)` trung lập (07-llm-providers §3). JSON dưới đây là hợp đồng schema; các trường `strict`, `eager_input_streaming` do **adapter** thêm theo provider (OpenAI: function tool `strict: true`).

- Định nghĩa tool đúng định dạng Messages API: `{name, description, input_schema, strict, eager_input_streaming}`.
- `strict: true` cho mọi tool → mọi object `additionalProperties: false`, **mọi** property nằm trong `required`; trường tuỳ chọn khai báo kiểu `[T, "null"]`.
- **Không** dùng `minimum`, `maximum`, `minLength`, `maxLength`, `pattern` phức tạp trong schema (không được hỗ trợ ở strict mode) → ràng buộc ghi trong `description` và **validate bằng Pydantic** phía server trước khi chạy.
- `eager_input_streaming: true` cho tool dùng trong request streaming (Tutor). Vì input đến dần và không được API validate, harness **luôn** validate lại bằng Pydantic; input hỏng → trả `INVALID_ARGUMENT`.
- `tool_choice` luôn `{"type":"auto"}` (Opus 5.5 không hỗ trợ `any`/`tool`).
- Định nghĩa nguồn duy nhất: `src/lms/agent/tutor/tools/definitions.py` sinh từ model Pydantic (`model_json_schema()` + hậu xử lý strict) — file JSON dưới đây là hợp đồng; test so khớp hai bên.
- Thứ tự tool trong request **cố định** (để giữ prompt cache).

## 2. Envelope `tool_result`
`content` là chuỗi JSON:
```json
{"ok": true,  "data": { }, "meta": {"source": "moodle|rag|memory|db", "as_of": "2026-12-08T10:00:00+07:00"}}
{"ok": false, "error": {"code": "ANSWER_HIDDEN_ATTEMPT_IN_PROGRESS", "message": "…", "retryable": false}}
```
- Khi `ok:false` → khối `tool_result` đặt `is_error: true`.
- Mã lỗi: `NOT_FOUND`, `FORBIDDEN_SCOPE`, `ANSWER_HIDDEN_ATTEMPT_IN_PROGRESS`, `INVALID_ARGUMENT`, `TIMEOUT`, `RATE_LIMITED`, `INTERNAL`.
- `get_practice_problem` trả `no_practice_problem` khi không có ví dụ phù hợp. Khi thành công, tool escape và bọc riêng `stem_md` và `solution_md` trong thẻ `<retrieved>` ngay trong JSON trả về.
- Nhiều tool_use trong 1 lượt → chạy song song, trả **tất cả** tool_result trong **một** user message.
- Riêng `get_uploaded_work`: `content` là mảng `[ {type:"text", text:<envelope JSON>}, {type:"image", source:{type:"base64", media_type, data}} ]`.

### Kiểu dùng chung `lesson_ref`
```json
{"kind":"section|video","cmid":340,"anchor":"c2-l5-s1","start_sec":null,"end_sec":null,"title":"1. Số thập phân…"}
```
Trong ngữ cảnh và kết quả tool Tutor, mục đọc đã xác minh có thêm `url` dạng
`lesson:{cmid}#{anchor}`. Kết quả RAG thiếu anchor hợp lệ có `url: null`.

## 3. Tool của Tutor

```json
[
{"name":"search_course_knowledge",
 "description":"Tìm kiến thức trong tài liệu khoá học (lý thuyết, ví dụ mẫu, lời giải; transcript khi có video). Dùng khi cần kiến thức ngoài mục đang đọc hoặc kiến thức nền bài trước. Trả về tối đa top_k đoạn kèm lesson_ref và chunk_id. Lời giải bài tập chỉ có cho câu học sinh đã nộp và hiện không làm lại.",
 "strict":true,"eager_input_streaming":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{
   "query":{"type":"string","description":"Truy vấn tiếng Việt, cụ thể, có thuật ngữ Toán."},
   "scope":{"type":"string","enum":["current_lesson","prior_lessons","whole_course"],"description":"prior_lessons gồm bài hiện tại và các bài đứng trước theo thứ tự trong khoá."},
   "source_types":{"type":"array","items":{"type":"string","enum":["theory","worked_example","solution","transcript"]},"description":"Liệt kê các loại nguồn được phép trả về."},
   "kc_codes":{"type":["array","null"],"items":{"type":"string"},"description":"Lọc theo KC nếu biết; null nếu không."},
   "top_k":{"type":"integer","description":"1–8, mặc định 5."}},
  "required":["query","scope","source_types","kc_codes","top_k"]}},

{"name":"get_lesson_section",
 "description":"Lấy nội dung một mục bài học (Markdown + LaTeX) theo cmid của Book và anchor của mục.",
 "strict":true,"eager_input_streaming":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{"cmid":{"type":"integer"},"anchor":{"type":"string"}},
  "required":["cmid","anchor"]}},

{"name":"find_lesson_refs_for_kc",
 "description":"Trả về danh sách lesson_ref (mục bài đọc, và đoạn video nếu có) giảng một KC, để gắn link khi giảng lại.",
 "strict":true,"eager_input_streaming":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{"kc_code":{"type":"string","description":"Mã KC, ví dụ G7.C2.L5.K1."}},
  "required":["kc_code"]}},

{"name":"get_attempt_detail",
 "description":"Lấy đề, câu trả lời của học sinh, số lần thử, KC và trạng thái của một câu trong lượt làm bài. Đáp án đúng và lời giải CHỈ được trả về khi attempt_state=finished.",
 "strict":true,"eager_input_streaming":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{"attempt_id":{"type":"integer"},"slot":{"type":"integer","description":"Số thứ tự câu trong lượt làm (bắt đầu từ 1)."}},
  "required":["attempt_id","slot"]}},

{"name":"get_uploaded_work",
 "description":"Lấy ảnh bài làm học sinh tải lên (khối ảnh) cùng đề bài liên quan để đọc từng bước và tìm bước sai đầu tiên.",
 "strict":true,"eager_input_streaming":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{"upload_id":{"type":"string"}},
  "required":["upload_id"]}},

{"name":"get_practice_problem",
 "description":"Lấy một ví dụ mẫu cùng KC từ tài liệu khoá học, kèm lời giải để hướng dẫn ở bậc 4 của thang gợi ý. Loại các mã câu đã dùng trong phiên.",
 "strict":true,"eager_input_streaming":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{
   "kc_code":{"type":"string"},
   "difficulty":{"type":"string","enum":["easier","same","harder"]},
   "exclude_question_ids":{"type":"array","items":{"type":"string"}}},
  "required":["kc_code","difficulty","exclude_question_ids"]}},

{"name":"get_student_mastery",
 "description":"Lấy mức thành thạo (0–1), số lần luyện và xu hướng 7 ngày của học sinh hiện tại theo KC.",
 "strict":true,"eager_input_streaming":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{"kc_codes":{"type":"array","items":{"type":"string"}}},
  "required":["kc_codes"]}},

{"name":"recall_student_memory",
 "description":"Đọc thêm ghi nhớ dài hạn về học sinh hiện tại ngoài phần đã có trong <student_profile>.",
 "strict":true,"eager_input_streaming":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{
   "types":{"type":"array","items":{"type":"string","enum":["misconception","preference","goal","session_summary"]}},
   "kc_codes":{"type":["array","null"],"items":{"type":"string"}},
   "include_resolved":{"type":"boolean"},
   "limit":{"type":"integer","description":"1–10."}},
  "required":["types","kc_codes","include_resolved","limit"]}},

{"name":"save_student_memory",
 "description":"Lưu một ghi nhớ dài hạn có bằng chứng rõ: hiểu lầm lặp lại, sở thích cách học, hoặc mục tiêu học sinh tự nêu. Không lưu thông tin cá nhân, điểm số, cảm xúc nhất thời.",
 "strict":true,"eager_input_streaming":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{
   "type":{"type":"string","enum":["misconception","preference","goal"]},
   "kc_code":{"type":["string","null"]},
   "content":{"type":"string","description":"≤ 300 ký tự, mô tả khách quan."},
   "evidence":{"type":"string","description":"Dẫn chứng trong phiên, ví dụ: 'sai dấu khi chuyển vế ở câu 3 và câu 5'."},
   "confidence":{"type":"string","enum":["low","medium","high"]}},
  "required":["type","kc_code","content","evidence","confidence"]}},

{"name":"resolve_misconception",
 "description":"Đánh dấu một hiểu lầm đã được khắc phục khi học sinh làm đúng lại phần đó.",
 "strict":true,"eager_input_streaming":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{"memory_id":{"type":"integer"},"evidence":{"type":"string"}},
  "required":["memory_id","evidence"]}},

{"name":"escalate_to_teacher",
 "description":"Báo ngay cho giáo viên phụ trách: dấu hiệu tâm lý/an toàn, bế tắc sau đủ 4 bậc gợi ý, hoặc phát hiện nội dung bài học có lỗi.",
 "strict":true,"eager_input_streaming":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{
   "reason":{"type":"string","enum":["wellbeing_concern","persistent_struggle","content_error","inappropriate_behavior"]},
   "urgency":{"type":"string","enum":["normal","high"]},
   "summary":{"type":"string","description":"Tóm tắt khách quan ≤ 500 ký tự."}},
  "required":["reason","urgency","summary"]}}
]
```

### 3.1 Dữ liệu trả về (`data`) của từng tool
| Tool | `data` |
|---|---|
| `search_course_knowledge` | `{results:[{chunk_id, source_type, content_md, kc_codes[], lesson_ref, score}]}` |
| `get_lesson_section` | `{lesson_ref, content_md, kc_codes[]}` |
| `find_lesson_refs_for_kc` | `{kc:{code,name}, refs:[lesson_ref]}` |
| `get_attempt_detail` | `{attempt_state, question:{question_id, type, stem_md, choices[]}, student_response, tries, kc_codes[], correct_answer?, solution_md?}` — `correct_answer`/`solution_md` **vắng mặt** khi `inprogress` |
| `get_uploaded_work` | text `{upload_id, question:{stem_md}, uploaded_at}` + khối ảnh |
| `get_practice_problem` | `{question_id, stem_md, choices:[], correct_answer:null, solution_md, kc_codes[], difficulty, lesson_ref}` — lấy từ chunk `worked_example` cùng khoá và KC. Chế độ bài tập chỉ tra bài hiện tại và các bài trước mà học sinh được xem, đồng thời loại câu hiện tại và mã bài luyện tập của lesson pack hiện tại. Thứ tự ưu tiên lần lượt là `easy → medium` cho `easier`, `medium → easy → hard` cho `same` và `hard → medium` cho `harder`. Trong mỗi mức, dùng thứ tự mã câu. |
| `get_student_mastery` | `{items:[{kc_code, p_mastery, attempts, correct, trend_7d}]}` |
| `recall_student_memory` | `{items:[{memory_id, type, kc_code, content, status, last_seen_at}]}` |
| `save_student_memory` | `{memory_id, deduplicated:boolean}` |
| `resolve_misconception` | `{memory_id, status:"resolved"}` |
| `escalate_to_teacher` | `{escalation_id, notified:boolean}` với ID Moodle khi đã có biên nhận hoặc UUID outbox khi chưa có biên nhận. `notified=false` trong kết quả thành công nghĩa là agent đã lưu yêu cầu để thử lại. |

### 3.2 Web service Moodle dùng bởi agent

- `local_aitutor_get_lesson_context(cmid)` trả `{courseid, cmid, lesson_id, title, sections:[{anchor,title}]}`.
  Mỗi anchor khác rỗng trong `lesson_map` định danh một mục của bài. Các mục được trả theo thứ tự ghi ánh xạ.
  Dòng anchor rỗng lưu tiêu đề bài. Nếu thiếu dòng này, Moodle dùng tên hoạt động khi có.
  Khi agent truyền thêm `userid` từ JWT, Moodle trả tên khoá, lớp nếu được cấu hình, loại hoạt động, các Book đã ánh xạ mà người học được xem theo thứ tự khoá và `finished_question_ids`. Danh sách này chứa mã câu của chính học sinh đủ điều kiện tra cứu lời giải theo 03 §3.3. Với Quiz đã ánh xạ, các mục lấy từ Book hiển thị cùng bài.
- `local_aitutor_get_attempt_detail(attemptid, slot, userid)` trả
  `{attempt_state, question_text, student_response, attempts_count, kc_codes, correct_answer, solution}`.
  Agent lấy `userid` từ `sub` của JWT đã xác thực. Moodle kiểm tra giá trị này với chủ lượt làm bài.
  Hai trường `correct_answer` và `solution` là `null` cho mọi trạng thái ngoài `finished`.
  Khi đã nộp, chúng lần lượt lấy từ tóm tắt đáp án của Moodle và phản hồi chung của câu hỏi, nếu có. Phản hồi nhập từ export cần tag `lms_solution_approved`.
  Agent truyền thêm `cmid` từ JWT để Moodle kiểm tra Quiz của lượt làm. Web service trả mã, loại câu hỏi và các lựa chọn trắc nghiệm theo thứ tự hiển thị. Sau khi sinh câu trả lời cho lượt chưa nộp, agent có thể gọi lại cùng phạm vi với `candidate`. Moodle trả `answer_leak` là `true`, `false` hoặc `null` khi không xác minh được. Tool của model không nhận tham số `candidate`.
  Câu tự luận, câu có nhiều đáp án Moodle chấp nhận và câu trả lời ngắn có tag `lms_leak_judge` dùng kiểm tra ngữ nghĩa cho G4.
- `local_aitutor_get_reference_solution(attemptid, slot, userid, cmid)` trả `{solution: string|null}` cho G4. Moodle yêu cầu tài khoản có quyền quản lý và được cấp quyền dùng `local_aitutor_service`. Hàm kiểm chủ lượt làm, Quiz, slot và tag `lms_solution_approved`, rồi đọc `graderinfo` của câu tự luận hoặc phản hồi chung nếu có. Guard gọi hàm này khi cờ so khớp là `false` hoặc `null` và dùng lời giải cùng với nội dung mục được dẫn để kiểm tra lộ đáp án.
- `local_aitutor_get_enrolled_teachers(courseid)` trả danh sách `{userid, fullname, email, roles}`
  của các tài khoản giáo viên còn hoạt động và có ghi danh hiệu lực trong khoá.
- `local_aitutor_notify_teachers(courseid, userid, reason, urgency, summary, excerpt)` nhận tuỳ chọn `cmid`, `requestid`, `occurredat` và `source` (`guard` hoặc `tool`). Hàm yêu cầu token của `local_aitutor_service`, xác minh học sinh ghi danh đúng khoá, chuẩn hoá `wellbeing_concern` thành `high` và lưu từng sự kiện theo `requestid`. Kết quả `{escalation_id, notified, retryat}` cho biết Moodle đã gửi sự kiện tới giáo viên hay còn chờ. `retryat` là Unix timestamp khi đợt cập nhật đủ điều kiện gửi, hoặc `0` khi Moodle đã gửi hoặc cần thử lại theo backoff. Moodle bật thông báo và email mặc định cho giáo viên đang dạy khoá.

## 4. Tool của trợ lý hỏi đáp giáo viên (giai đoạn sau, chỉ đọc trừ `record_intervention`)

```json
[
{"name":"query_class_metrics",
 "description":"Lấy chỉ số tổng hợp của lớp hoặc từng học sinh trong khoảng ngày, có thể lọc theo KC.",
 "strict":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{
   "courseid":{"type":"integer"},
   "date_from":{"type":"string","format":"date"},
   "date_to":{"type":"string","format":"date"},
   "group_by":{"type":"string","enum":["class","student","kc","student_kc"]},
   "kc_codes":{"type":["array","null"],"items":{"type":"string"}}},
  "required":["courseid","date_from","date_to","group_by","kc_codes"]}},

{"name":"list_alerts",
 "description":"Liệt kê cảnh báo của lớp theo trạng thái và mức độ.",
 "strict":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{
   "courseid":{"type":"integer"},
   "status":{"type":"array","items":{"type":"string","enum":["open","acknowledged","resolved","dismissed"]}},
   "severity":{"type":"array","items":{"type":"string","enum":["info","warning","critical"]}}},
  "required":["courseid","status","severity"]}},

{"name":"get_student_timeline",
 "description":"Dòng thời gian học tập của một học sinh: bài đã đọc, lượt làm bài, mastery, cảnh báo, can thiệp.",
 "strict":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{"courseid":{"type":"integer"},"userid":{"type":"integer"},"days":{"type":"integer","description":"1–90."}},
  "required":["courseid","userid","days"]}},

{"name":"record_intervention",
 "description":"Ghi lại một can thiệp giáo viên đã thực hiện cho học sinh để theo dõi hiệu quả.",
 "strict":true,
 "input_schema":{"type":"object","additionalProperties":false,
  "properties":{
   "alert_key":{"type":["string","null"]},
   "userid":{"type":"integer"},
   "action_type":{"type":"string","enum":["message_student","assign_review","meet","contact_parent","other"]},
   "note":{"type":"string"}},
  "required":["alert_key","userid","action_type","note"]}}
]
```
Mọi tool kiểm `courseid` ∈ các course giáo viên dạy (từ JWT) — sai → `FORBIDDEN_SCOPE`.

## 5. Structured outputs (không phải tool, cùng quy ước schema)
| Tên | Dùng ở | Định nghĩa |
|---|---|---|
| `PageBlocks` | OCR (#5) | 02-content-pipeline §4.1 |
| `KcProposal` | KC (#9) | 02-content-pipeline §4.3 |
| `QuestionItem` | Câu hỏi (#10) | 02-content-pipeline §4.4 |
| `InputGuardVerdict` `{label: on_topic\|off_topic\|wellbeing\|abuse\|injection, confidence: number, intent: concept_question\|hint_request\|answer_request\|check_work\|off_topic\|other\|null}` | G2, kiểm tra độ tin cậy từ 0 đến 1 bằng Pydantic. Giá trị `intent` ngoài enum được ghi thành `null`. | 03-tutor-harness §5, 08-agent-tracing §3 |
| `LeakVerdict` `{leaks: bool, reason: hint_only|final_answer|copyable_solution|uncertain}` | G4 | 03-tutor-harness §5 |
| `SessionOutput` `{summary, topics:[{kc_code,asked_about,understanding}], needs_teacher_attention:{flag,reason_code}, proposed_memories:[{type,kc_code,content,evidence,confidence}]}` | memory_writer | 03-tutor-harness §4.2b |
| `ClassReport` | báo cáo GV | 04-analytics-workflow §5.2 |
| `JudgeVerdict` `{score_1_5, pass, reason}` | eval | 06-evals |
