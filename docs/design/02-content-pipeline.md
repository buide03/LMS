# 02 – Content pipeline: PDF scan → bài học có cấu trúc

## 1. Mục tiêu
Biến tài liệu Toán THCS dạng PDF, gồm SGK và cặp lý thuyết – bài tập, thành:
1. Cây **Chương → Bài → Mục**, mỗi bài là `lesson.md` (Markdown + LaTeX) có anchor cho từng mục.
2. **Knowledge Components (KC)** cho mỗi bài, quan hệ tiên quyết, map KC → mục.
3. **Ngân hàng câu hỏi** (ví dụ + bài tập) kèm đáp án, lời giải, KC, độ khó.
4. Sau khi giáo viên duyệt: **lesson pack JSON** (cho Tutor/RAG) và **Moodle XML** (cho Question bank).

Nguyên tắc: mọi bước **idempotent, resume được**, cache theo hash; chi phí LLM được ghi vào `llm_usage`; **chỉ nội dung đã `approved` mới được export**.

### Trace khi chạy pipeline

`lms-content ocr|structure|kc|questions` tạo một trace `content` cho mỗi lần gọi
được lấy mẫu, với `fields.book`, `fields.step` và một span của bước. Mỗi batch
có một span chứa số request, số kết quả thành công/lỗi, số mục lấy từ cache
và số `custom_id` phân biệt. Khi dùng hoàn toàn cache, span bước vẫn có
`skipped_cached` và lệnh tiếp tục dùng đầu ra đã lưu. Usage chỉ phát sinh khi
xử lý lời gọi LLM và giữ liên kết đến trace đã ghi usage khi tiếp tục batch.
Các span, bộ đếm và việc giới hạn số span không tham gia quyết định cache
hoặc checkpoint. Xem [danh mục span và cảnh báo](08-agent-tracing.md#5d-trace-của-import-quiz-pipeline-nội-dung-và-rag-ingest).

## 2. CLI & thư mục dữ liệu

```
uv run lms-content pages     --book <book_id>          # B1
uv run lms-content ocr       --book <book_id> [--pages 1-20,25] [--sync] [--retry-failed] [--force]  # B2
uv run lms-content figures   --book <book_id>          # B3
uv run lms-content qa        --book <book_id>          # B4
uv run lms-content structure --book <book_id>          # B5
uv run lms-content kc        --book <book_id> [--lesson <id>] [--sync]  # B6
uv run lms-content questions --book <book_id> [--lesson <id>] [--sync] [--cross-check]  # B7
uv run lms-content repair-latex --book <book_id>      # sửa JSON đã lưu của B6 và B7
uv run --group review lms-content review              # B8: mở Streamlit
uv run lms-content review-backfill --book <book_id> [--dry-run]  # B8: gắn hash cho bản duyệt cũ
uv run lms-content export    --book <book_id> [--lesson <id>]           # B9
uv run lms-content status    --book <book_id>          # tiến độ từng bước, chi phí
```

```
data/
├── raw/<book_id>.pdf                       # bản gốc (người dùng đặt vào)
├── raw/books.yaml                          # khai báo sách: book_id, grade, title, file, answer_key_pages
├── work/<book_id>/
│   ├── manifest.json                       # trạng thái từng trang/bước
│   ├── latex_warnings.json                 # mục cần kiểm tra sau repair-latex, nếu có
│   ├── pages/p0001.png                     # B1
│   ├── ocr/p0001.json                      # B2: OCRArtifact (PageBlocks + hash)
│   ├── ocr/p0001.assets.json               # B3: tài sản hình và cảnh báo bbox
│   ├── figures/p0012-b03.png               # B3
│   ├── qa/report.json                      # B4
│   ├── structure/{tree,decisions,glossary}.json  # B5
│   ├── lessons/<lesson_id>/lesson.md       # B5
│   ├── kc/<lesson_id>.json                 # B6: KcProposal
│   └── questions/
│       ├── <lesson_id>.json                # B7: list[QuestionItem]
│       └── <lesson_id>.check.json          # B7: kiểm chéo khi được yêu cầu
├── review/review.sqlite                    # B8: trạng thái duyệt + bản sửa
└── export/<book_id>/
    ├── lesson_packs/<lesson_id>.json       # B9
    ├── solutions.json                     # B9: lời giải ngoài ví dụ cho RAG
    ├── moodle/<lesson_id>.xml              # B9
    └── assets/                             # hình đã duyệt
```

`books.yaml` (sách thật đầu tiên của dự án):
```yaml
- book_id: toan9-t1
  grade: 9
  title: "Toán 9 – Tập một (Kết nối tri thức với cuộc sống)"
  file: "09-sgk-toan-9-tap-mot (1).pdf"
  page_offset: 1               # trang PDF = trang in + page_offset
  toc_pages: [5]               # trang mục lục (1-based, theo PDF)
  glossary_pages: [119, 120]   # bảng tra cứu từ ngữ, bảng giải thích thuật ngữ
  answer_key_pages: null       # sách KHÔNG có phần đáp số
  skip_pages: [1, 2, 3, 4, 121, 122]   # bìa, hướng dẫn sử dụng, lời nói đầu, trang bản quyền, bìa sau
  pilot_chapter: 1
```

### 2.1 Đặc điểm sách Kết nối tri thức (khảo sát `toan9-t1`)
- **Bản scan thuần**: mỗi trang 1 ảnh, không có lớp text, không có outline PDF → bắt buộc OCR bằng vision.
- **Đơn vị trong mục lục** không chỉ có "Bài": còn *Luyện tập chung*, *Bài tập cuối chương*, *Hoạt động thực hành trải nghiệm* → `lesson_type` (xem §4.2).
- **Khung đầu bài** "Khái niệm, thuật ngữ" và "Kiến thức, kĩ năng" → nguồn chính cho KC (B6).
- **Yếu tố sư phạm có nhãn**: `HĐ1, HĐ2…` (hoạt động khám phá), `Ví dụ n` (có phần **Giải**), `Luyện tập n`, `Vận dụng`, `Tranh luận`, `Thử thách nhỏ`, `?` (câu hỏi), `Chú ý`, `Em có biết?`, khung định nghĩa/định lí tô màu → `block.kind` mở rộng (§4.1).
- **Bài tập cuối bài** đánh số `chương.số` (vd `1.1`, `1.2`); bài tập cuối chương có phần trắc nghiệm A–D và tự luận.
- **Không có đáp số cuối sách** → mọi bài tập (trừ Ví dụ có Giải) là `ai_generated` + `needs_verification`; khối lượng duyệt đáp án của giáo viên lớn → công cụ review cần ưu tiên màn câu hỏi.
- Header trang ghi phân môn "Đại số"/"Hình học" → lưu `strand` ở cấp chương.

### 2.2 Cặp lý thuyết – bài tập (#47)

- Danh mục hỗ trợ `kind: textbook | theory | exercises`. Mặc định là `textbook`. Mỗi mục `exercises` có `pair` trỏ đến một mục `theory`. Một sách lý thuyết có thể ghép với một sách bài tập.
- `ontap-lt` (`theory`) dùng `Tong_hop_kien_thuc_Toan.pdf`. `ontap-bt` (`exercises`, `pair: ontap-lt`) dùng `Bai_tap_Luyện_tập.pdf`. Cả hai có `grade: 9`, `toc_pages: []`, `skip_pages: []`, `page_offset: 0`.
- Tách ảnh, OCR và dựng cây riêng cho từng tài liệu. Lớp text PDF có thể làm mất số mũ hoặc ngắt phân số, nên B2 lấy ảnh trang làm nguồn. Prompt OCR của cặp tài liệu giữ nhãn bài `Bài c.l.`, các nhóm bài tập, số câu và phần lời giải in trong ví dụ.
- Chạy `kc --book ontap-lt`, rồi `questions --book ontap-bt --cross-check` sau khi có cấu trúc của cả hai. Lệnh `questions` cũng nhận `--book ontap-lt`. Cả hai cách ghi một bộ câu hỏi dưới `work/ontap-lt/questions/`. Duyệt câu hỏi và xuất bài từ `ontap-lt`.
- `repair-latex` dùng cùng thư mục làm việc của sách lý thuyết khi nhận mã sách bài tập ghép cặp.

## 3. Các bước

### B1 – `pages` (issue #4)
- PyMuPDF render mỗi trang PNG **300 dpi**; ngoài ra sinh bản gửi Claude có cạnh dài **≤ 1568 px** (tiết kiệm token).
- B1 giữ số trang vật lý của PDF, kể cả trang trong `skip_pages`. Dùng `LMS_DATA_DIR` để đặt thư mục dữ liệu, mặc định `./data`.
- `manifest.json`: `{book_id, page_count, pages:[{page_no, file, sha256, width, height, steps:{ocr:"pending|done|failed", ...}}]}`. `file` là đường dẫn tương đối từ thư mục làm việc của sách. `sha256` là hash của PNG 300 dpi.
- Ghi manifest nguyên tử sau mỗi trang. `source_sha256` ở cấp manifest xác định phiên bản PDF đang xử lý, còn `source_sha256` và `llm_sha256` từng trang xác nhận phiên bản và ảnh nhỏ trong cache. Trang hợp lệ của cùng phiên bản được bỏ qua. Nếu PNG 300 dpi còn nguyên và ảnh nhỏ bị thiếu, tạo lại ảnh nhỏ từ PNG đã lưu.

### B2 – `ocr` (issue #5)
- Mỗi trang 1 request với task `ocr`: `ImagePart` chứa `pNNNN.llm.png` (kiểm hash `llm_sha256` trước khi gửi) và prompt `src/lms/content/prompts/ocr_vi.md`; **structured output** theo `PageBlocks` (§4.1). Router chọn provider/effort; effort mặc định `medium`. Mặc định bỏ qua `skip_pages`; `--pages` chọn trang PDF vật lý, kể cả trang bỏ qua nếu chỉ định rõ.
- Mặc định gửi batch qua `lms.core.llm.batch_submit` / `batch_results` / `parse_batch_result`; chờ kết quả theo `custom_id`. Dùng `--timeout` (mặc định 86400 giây) và `--poll-interval` (mặc định 30 giây) để điều chỉnh thời gian chờ; `--sync` gọi đồng bộ từng trang.
- **Ràng buộc `custom_id` của API: `^[a-zA-Z0-9_-]{1,64}$`** (không có `:` hay `.`). Quy ước chung cho mọi bước dùng batch (B2, B5, B6, B7): `custom_id = <task>_<sha1(ref)[:16]>`, còn ID thật (vd `toan9-t1:p0012:<sha12>`, `toan9-t1.C1.L1`) đặt vào `BatchRequest.ref` — `lms.core.llm` lưu `ref` theo `custom_id` trong `aitutor.llm_batches`.
- Batch **không có server-side fallback**: item `refusal` / `max_tokens` / `errored` / `expired` → đánh dấu `failed` và cho phép `--retry-failed` chạy lại bằng lời gọi đồng bộ (có fallback).
- `manifest.batch` lưu nguyên tử `batch_id`, danh sách `pages` (`page_no`, `custom_id`, `source_sha256` của ảnh OCR), `prompt_sha`, `schema_sha` và `results_saved`. Khi chạy lại mà còn batch, lệnh chỉ tiếp tục batch đó, kể cả khi có tùy chọn mới; áp dụng lựa chọn mới ở lần gọi sau. Chỉ cleanup sau khi đã ghi nguyên tử tất cả đầu ra thành công, trạng thái trang và `results_saved`. Nếu việc dọn bị gián đoạn, lần chạy sau chỉ dọn lại, không tải lại kết quả. Không áp dụng kết quả cũ lên trang đã đổi ảnh.
- Cache theo bộ `source_sha256` (hash của ảnh OCR đã gửi), `prompt_sha` (hash byte UTF-8 của prompt), `schema_sha` (hash JSON Schema của `PageBlocks` đã sắp khóa). Cả ba trường được ghi ở cấp gốc của `ocr/pNNNN.json`, bên cạnh dữ liệu `PageBlocks`. Bản cache theo khóa nằm trong `ocr/cache/<key>/pNNNN.json`; `--force` bỏ qua cache và không xóa bản cache của khóa khác. Trang lỗi/refusal → `steps.ocr = failed` + `error`, không chặn trang khác; `--retry-failed` chỉ gọi lại trang lỗi, kể cả trang từng được chọn ngoài danh sách mặc định.
- `status` hiển thị số trang OCR hoàn tất/lỗi và tổng `cost_usd_est` của task `ocr` cho sách đó từ `llm_usage` (tất cả lượt đã ghi, kể cả chạy lại).
- Prompt OCR (tóm tắt các yêu cầu bắt buộc):
  - Chép **nguyên văn** tiếng Việt có dấu; không sửa, không giải bài.
  - Công thức → LaTeX (`$...$` inline, `$$...$$` khối); phân số `\frac`, căn `\sqrt`, góc `\widehat{ABC}`, độ `^\circ`.
  - Giữ thứ tự đọc; nhận diện heading (Chương/Bài/mục 1., 2.…), ví dụ, "?" / hoạt động, bài tập, đáp số.
  - Hình vẽ → block `figure` với `bbox` chuẩn hoá [0..1] và mô tả ngắn `alt_text`.
  - Bảng → Markdown table.
  - Mỗi block có `confidence`; chỗ mờ/không chắc ghi `[?]` trong text và đặt `confidence: low`.

### B3 – `figures` (issue #6)
- Đọc `ocr/pNNNN.json` (`OCRArtifact`), chỉ xét block `kind = figure` có `bbox`. Kiểm tra hash của `pages/pNNNN.png` 300 dpi với `manifest.pages[].sha256` trước khi crop; nếu có `llm_sha256`, đối chiếu với hash ảnh nguồn của OCR để tránh dùng kết quả cũ.
- Nới mỗi mép 2% theo chiều rộng/cao của bbox, làm tròn ra ngoài tới pixel rồi kẹp vào biên ảnh. Lưu `figures/<block_id>.png` và ghi sidecar `ocr/pNNNN.assets.json` độc lập, không sửa JSON OCR. `source_sha256` trong sidecar là hash byte của **JSON OCR**; mỗi mục `figures` có `{block_id, asset, bbox_used, sha256}`. `asset` tương đối theo thư mục làm việc của sách, `bbox_used` là tọa độ chuẩn hoá của vùng crop thực tế.
- Sidecar ghi `issues: [{block_id, code, message}]` để B4 đọc. Bbox sai định dạng, cạnh không dương (`invalid_bbox`) hoặc tọa độ ngoài [0,1] (`bbox_out_of_bounds`) không được crop. Bbox có diện tích < 0,5% trang (`bbox_too_small`) hoặc tỉ lệ cạnh theo pixel > 20 (`bbox_aspect_ratio`) vẫn được crop nhưng cần review.
- Ghi nguyên tử từng tệp. Sidecar hợp lệ có hash JSON OCR khớp thì bỏ qua; nếu OCR đổi, tính lại crop nhưng chỉ ghi PNG khi nội dung đổi. `steps.figures`: `pending` nếu chưa có OCR, `failed` nếu thiếu đầu vào đã đánh dấu hoàn tất hoặc không xử lý được trang, `done` khi đã có sidecar tương ứng (kể cả trang có cảnh báo).

### B4 – `qa` (issue #7)
Kiểm tra ngoại tuyến, không sửa OCR. Đọc `OCRArtifact` từ `ocr/pNNNN.json` cho các trang `ocr: done` của PDF hiện tại. Nếu có `ocr/pNNNN.assets.json`, đọc `issues[]` (`{block_id, code, message}`) để chuyển thành cảnh báo `figure_issues`; bỏ qua nếu không có sidecar.
- Kiểm tra cặp dấu `$`/`$$` trên toàn block và ngoặc `{}`, `()`, `[]` không escape trong từng đoạn toán. Dùng `pylatexenc` kiểm tra cú pháp, gồm cặp `\begin{X}` và `\end{X}`. Thông báo nêu rõ lệnh đóng môi trường còn thiếu. Chấp nhận `1{,}5`, `\dfrac`, `\ `, `\begin{cases}...\end{cases}`, `\widehat{}` và `^\circ`.
- Báo lỗi khi có ký tự `�` hoặc ký tự điều khiển ngoài tab và xuống dòng, hoặc khi trang `content` không có block. Cảnh báo block `confidence: low` và trang có số dấu `[?]` trên tổng số ký tự `text_md` > 2%. Trong block `exercise`/`example`/`practice`, `math_signal` tìm biểu thức ngoài các đoạn toán có toán tử giữa hai toán hạng hoặc tích viết liền kiểu `3x`. `latex_suspicious` cảnh báo công thức có chữ tiếng Việt có dấu ngoài `\text{}`.
- Ghi danh sách phẳng `qa/report.json` (`[{page_no, block_id, check, severity: info|warn|error, message}]`, `block_id: null` cho phát hiện cấp trang). Phát hiện có ngữ cảnh văn bản OCR kèm trích đoạn tối đa 80 ký tự trong `message`. Gom theo trang, xếp theo tổng điểm giảm dần (`error=3`, `warn=2`, `info=1`), cùng điểm thì trang nhỏ trước. CLI in tóm tắt theo thứ tự này cho hàng chờ duyệt (B8).
- Kiểm tra `bad_chars` trong giá trị chuỗi ở `questions/*.json` (gồm tệp kiểm chéo) và `kc/*.json`. Phát hiện cả tab, CR hoặc xuống dòng nếu chúng tạo thành dấu hiệu của lệnh LaTeX bị giải mã sai. Báo cáo và CLI nêu đường dẫn `artifact` cùng vị trí trường JSON. Các mục này có `page_no: null` và không tính vào điểm duyệt trang OCR.
- `repair-latex` xử lý tại chỗ ba loại tệp JSON trên. Lệnh khôi phục các mẫu đã biết, xóa ký tự điều khiển còn lại và giữ tab, CR, xuống dòng dùng để định dạng. Lệnh ghi nguyên tử từng tệp thay đổi và in số lệnh khôi phục, ký tự xóa và mục được đánh dấu. Khi chạy lại trên cùng dữ liệu, các số này về 0.
- Trường hợp phải xóa ký tự được ghi vào `latex_warnings.json` theo đường dẫn tệp và mã mục, với `reason: latex_unrecoverable` và `needs_verification: true`. Câu hỏi có lỗi trong đề, lời giải hoặc kiểm chéo được đặt `needs_verification: true`. Nếu có kết quả kiểm chéo của câu đó, đặt `agree: null` để giáo viên xác minh lại.
- `steps.qa`: `pending` nếu chưa có OCR hoàn tất, `done` nếu đã kiểm (kể cả khi có phát hiện), `failed` nếu không xử lý được đầu vào hoặc không lưu được báo cáo. `status` đếm số trang phân biệt có `error` và có `warn`; một trang có thể thuộc cả hai nhóm.

### B5 – `structure` (issue #8)
- Đọc `ocr/pNNNN.json` (`OCRArtifact`) và các trang mục lục khai báo trong `books.yaml`. Ưu tiên tiêu đề mục lục sau khi bỏ số trang in, dấu dẫn (`—`, `–`, `-`, `.`, `…`) và khoảng trắng cuối dòng. Dùng heading OCR khi thiếu tiêu đề mục lục. Có thể dựng từng phần: chưa có trang nội dung tại vị trí dự kiến thì không coi heading chưa thấy là mâu thuẫn.
- Số trang in ↔ PDF: ưu tiên `printed_page_label` số, duy nhất; thiếu hoặc trùng thì dùng `page_offset`. Lệch offset hoặc trùng nhãn → cảnh báo. `page_start`, `page_end` và `glossary.json.page` là số trang vật lý PDF, 1-based.
- Ưu tiên quy tắc (regex "Chương", "Bài", "§", số mục). Nếu thiếu heading trên trang đã OCR hoặc lệch mục lục quá một trang, gọi `lms.core.llm.parse(task="structure_resolve", ...)`; effort lấy từ router (mặc định `medium`). Resolver chỉ chọn vị trí từ OCR, không sinh nội dung sách. `structure/decisions.json` lưu `decisions` (gồm lý do) và `warnings`. Lưu cache phân xử đã kiểm tra theo dữ liệu phân xử, prompt và schema để có thể chạy lại.
- Nhận diện ranh giới Chương, Bài, Luyện tập chung, Bài tập cuối chương và Hoạt động trải nghiệm theo tiêu đề ở mọi cấp OCR. Trong một bài, heading có nhãn số hoặc mở đầu bằng số theo sau bởi khoảng trắng hoặc dấu chấm tạo mục chính. Heading không số cấp 3 hoặc 4 thuộc mục chính đang mở. Giữ `Luyện tập n` như nhãn nội dung. Heading `Bài tập` ở mọi cấp tạo mục riêng, và các heading `A.`, `B.` trong bài tập cuối chương tạo mục riêng.
- Ghép heading không số liền trước hoặc sau `fun_fact` thành mục `Em có biết? / <tiêu đề>`. Trong khung, dùng heading không số ở cấp sâu hơn và heading có số liên tiếp từ `1` ở cùng cấp hoặc sâu hơn làm tiểu mục. Kết thúc khung khi gặp heading ngoài nhóm này, khung kế tiếp, khoảng trống OCR hoặc ranh giới bài. Đặt các khung có tiêu đề sau các mục chính. Giữ `fun_fact` không có heading liền kề tại vị trí đọc.
- Gộp block theo thứ tự trang thành `lessons/<lesson_id>/lesson.md`. Ghép block văn bản đầu trang có `continues_from_previous` với block tương thích cuối trang PDF liền trước trong cùng bài. Mục dùng `## <tiêu đề> {#<anchor>}` và tiểu mục dùng `###`. Đổi tiêu đề mục/tiểu mục viết toàn chữ hoa từ OCR sang kiểu câu, giữ nguyên công thức `$...$`. Nếu không có mục chính, dùng tiêu đề bài cho mục mặc định `s1`. Dùng mục mặc định cho phần dẫn trước `Bài tập` khi đây là mục chính đầu tiên, kể cả khi Luyện tập chung mở đầu bằng heading `Bài tập`. Với các mục chính khác, gán block mở đầu vào mục đầu tiên.
- Nếu có `ocr/pNNNN.assets.json` và `figures/<block_id>.png`, copy PNG vào thư mục `assets/` của bài; nếu thiếu, xuất `![alt]()` và ghi cảnh báo.
- Bỏ qua `skip_pages`; không đưa trang mục lục, đáp số và tra cứu vào bài. `glossary_pages` sinh `structure/glossary.json` (`[{term, definition_md, page}]`) dùng cho RAG.
- ID: `<book_id>.C<chương>.L<bài>` cho bài thường, `.C<chương>.P<n>` cho luyện tập (đánh số trong chương), `.C<chương>.R` cho cuối chương và `.X<n>` cho trải nghiệm (đánh số toàn sách, nhóm trong chương trải nghiệm). Anchor theo ID bài bỏ tiền tố sách, ví dụ `c2-l5-s1`, `c2-l5-s1-1`, `c2-p1-s1`, `x1-s1`. Mảng `sections` dùng cùng thứ tự với Markdown. Phân môn lấy từ heading Đại số/Hình học nếu có; mặc định Đại số nếu không thấy.
- `toc_pages: []` dựng cây chỉ từ heading OCR và bỏ qua resolver. `Bài c.l.` tạo `<book_id>.C<c>.L<l>` với `lesson_no = l`, bỏ đuôi `(trang N)` khỏi tiêu đề. Hỗ trợ `CHƯƠNG n.` và `CHƯƠNG n /`. Với `exercises`, lấy chương theo `c`, lấy tên từ heading chương đi trước, và ghi `chapter_heading_mismatch` khi số chương in khác `c`. Trong `theory`, nhận “Kiến thức cần nhớ” và “Ví dụ” làm mục chính.

### B6 – `kc` (issue #9)
- Đọc `structure/tree.json` và `lessons/<lesson_id>/lesson.md` từ B5. Chỉ sinh KC cho `lesson_type = lesson`, theo thứ tự số chương rồi số bài. Mỗi bài nhận mã và tên KC đã kiểm tra của các bài trước trong sách. Với `--lesson`, lệnh dùng cache hợp lệ của các bài trước và xử lý bài đích sau khi hoàn tất batch đang dở, kể cả lượt thử lại nếu cần. Khi một bài thất bại, bài sau vẫn dùng các KC hợp lệ hiện có.
- Task `kc_extract` có effort mặc định `high` và trả `KcProposal` (§4.3). Mặc định gửi một request mỗi batch để bài sau có thể dùng kết quả bài trước. Dùng `kc_<sha1(ref)[:16]>` làm `custom_id`, mã bài làm `ref`. `--sync` dùng `lms.core.llm.parse`. Batch đang chờ trong `manifest.kc_batch` được tiếp tục trước khi gửi request mới. Chỉ cleanup sau khi ghi kết quả và checkpoint. Kết quả batch chỉ áp dụng khi hash đầu vào còn khớp.
- B6 và B7 khôi phục các lệnh LaTeX đã biết như `\frac`, `\times`, `\neq` và `\right` nếu chữ cái đầu bị giải mã thành ký tự điều khiển. Áp dụng sau parse đồng bộ hoặc batch và khi đọc lại cache. Trước khi ghi đầu ra, xóa ký tự điều khiển không thể khôi phục chắc chắn. B6 ghi mã KC cần kiểm trong `manifest.lessons[lesson_id].kc_latex_warnings`. B7 ghi `latex_unrecoverable` trong `manifest.questions[lesson_id].warnings`, yêu cầu xác minh câu và để `agree: null` khi đề, đáp án hay lời giải kiểm chéo còn cần sửa tay.
- Trích gạch đầu dòng của cột “Kiến thức, kĩ năng” trong bảng đầu bài bằng code. Khi thiếu nguồn đó, lấy mỗi gạch đầu dòng hoặc hàng dữ liệu trong “Kiến thức cần nhớ” làm một mục tiêu. Nếu vượt quá 8 mục tiêu thì ghép các mục liền nhau thành 8 nhóm, giữ đủ nội dung. `goal_coverage` phải có đúng một mục cho mỗi `goal_index` (đánh số từ 1), mỗi mục chứa ít nhất một mã KC của bài. Khi không có mục tiêu, dùng `[]`.
- Kiểm tra 3–8 KC, mã duy nhất theo `G<grade>.C<chapter_no>.L<lesson_no>.K<n>` (lớp lấy từ `books.yaml`, `n` từ 1 đến số KC), ít nhất một anchor của bài, và `example_block_ids` thuộc các mục của bài trong cây. Tiên quyết chỉ trỏ tới mã được cung cấp của bài trước hoặc mã có trong đề xuất hiện tại. Quan hệ tiên quyết phải là đồ thị không vòng lặp. Mỗi KC có tên ngắn, mô tả tối đa hai câu và lỗi sai cụ thể của học sinh THCS.
- Nếu lỗi kiểm tra, gửi lại một lần kèm danh sách lỗi. Nếu lần thử lại vẫn lỗi, item batch hoặc lời gọi đồng bộ trả lỗi LLM, ghi `manifest.lessons[lesson_id].steps.kc = failed` cùng `error`. Lưu trạng thái chờ thử lại để có thể tiếp tục sau khi gián đoạn. Đề xuất hợp lệ được ghi nguyên tử vào `kc/<lesson_id>.json` và cache theo hash của Markdown, ngữ cảnh KC trước, dữ liệu mục, prompt, schema và effort.

### B7 – `questions` (issue #10)
- Đọc `structure/tree.json` và các block OCR được mục của bài tham chiếu. Tách câu từ `example`, `practice`, `application`, `question`, `exercise`; bỏ `activity`. Lấy đường dẫn hình liên quan từ `ocr/pNNNN.assets.json` có hash khớp OCR, ghi vào `figure_assets`. Khi giải, gửi ảnh có hash khớp sidecar nếu có.
- Task `question_extract` (effort `medium`) nhận một đơn vị mỗi request và tách các ý a), b), c) cùng dòng hoặc khác dòng. Khi đề hỏi các đại lượng độc lập, tách mỗi đại lượng thành một ý có đủ dữ kiện và một đáp án số hoặc biểu thức. Yêu cầu giải thích, kiểm tra hoặc nêu lí do đi kèm là một ý chấm tay riêng trong nhóm. Cấp ID `<lesson_id>.Q<NNN>` theo thứ tự xuất hiện và `<lesson_id>.G<NNN>` cho nhóm nhiều ý. Chọn KC đã có của bài. Với `practice` và `chapter_review`, dùng hợp KC của các bài thường trong cùng chương. Thiếu KC thì cảnh báo và tiếp tục với danh sách hiện có.
- Với cặp tài liệu, ghép bài tập với bài lý thuyết theo `(c, l)` và lấy mã KC từ bài lý thuyết. Mỗi số in có một đề gốc trong kết quả trích xuất. `subquestions` mô tả các ý có thể tách và ý chấm tay đi kèm. Bỏ dòng điền họ tên, lớp và các dòng chấm trước khi gửi LLM. Code gán độ khó theo tiêu đề nhóm gần nhất phía trước trong thứ tự đọc OCR, kể cả khi bài toán có tên in đậm hoặc sang trang mới. CƠ BẢN là `easy`, VẬN DỤNG là `medium`, THỬ THÁCH, LẬP LUẬN và tiêu đề ghép THỬ THÁCH / LẬP LUẬN là `hard`. Chuẩn hoá chữ hoa/thường và khoảng trắng khi nhận diện nhóm. Kiểm tra đầu ra có đủ từng đề gốc nhận diện từ OCR.
- Dùng ID bài lý thuyết để đánh số đề gốc theo thứ tự xuất hiện, sau đó đến các ví dụ in trong tài liệu lý thuyết. Khi tách một đề gốc của tài liệu bài tập, dùng cùng `group_id` cho các ý, thêm chữ cái vào ID và nhãn theo thứ tự đề, như `Q001a`, `Q001b` tương ứng `01a`, `01b`. Mỗi đề gốc chiếm đúng một số thứ tự trong bài. `source.book_id`, `page_no` và `block_ids` chỉ tài liệu và vị trí OCR gốc. Với hình từ tài liệu bài tập, `figure_assets` dùng `figures/<book_id>/<block_id>.png`. Ví dụ có lời giải in dùng `book_solution`. Câu bài tập dùng `question_solve` và yêu cầu xác nhận của giáo viên.
- `--cross-check` dùng task `question_solve_check` với effort mặc định `high` và prompt riêng. Lượt này nhận đề, lựa chọn và hình giống lượt giải ban đầu. Với câu chấm tự động có đủ hai đáp án, so chuỗi nguyên văn (`method: exact`), rồi chuẩn hoá LaTeX, ký hiệu độ, dạng khoa học, câu dẫn thường gặp và dấu phân cách rõ nghĩa (`method: normalized`). So các danh sách số theo yêu cầu của đề, giữ nhãn, đơn vị và thứ tự khi có ý nghĩa. Nếu vẫn khác, gọi đồng bộ `lms.core.llm.parse` với task `answer_equivalence`, effort mặc định `low` và schema `{equivalent: bool, reason: str}` (`method: llm`).
- Với câu chấm tay có lời giải AI, lượt giải độc lập trả kết luận cuối và lập luận kiểm tra. `answer_equivalence` so các giá trị, biểu thức then chốt hoặc kết luận của hai lời giải (`method: llm`). Với chứng minh, lượt xét cũng kiểm tra từng lập luận theo giả thiết. Hai cách giải cùng chứng minh đúng mệnh đề được ghi `agree: true`.
- `questions/<lesson_id>.check.json` lưu `question_id`, `agree`, `second_answer` và `method`. `agree` là `null` khi thiếu đáp án thứ hai hoặc khi lượt xét tương đương lỗi. `method` là `null` nếu chưa thực hiện so sánh. Tệp được cập nhật khi chạy kiểm chéo và bị loại bỏ nếu câu hỏi của bài thay đổi. Lần chạy tiếp dùng lại cache của cả lượt giải độc lập và kết quả xét tương đương hợp lệ.
- B7 lấy `grading` từ lượt trích xuất và kiểm tra bằng code dựa vào đề và dạng đáp án. Dùng `manual` và `essay` cho chứng minh, giải thích, vẽ, dựng hình, tình huống yêu cầu lập luận hoặc chọn một nhóm phần tử trong nhiều nhóm hợp lệ. Dùng `auto` cho một lựa chọn (`mcq`), một số hữu hạn (`numeric`), hoặc một cặp nghiệm, biểu thức, tập hay dãy có thể so khớp (`short`). Mỗi ý tính riêng trong `subquestions` chỉ được chấm tự động khi có một số hoặc một biểu thức so khớp được. Câu thiếu đáp án sau khi thử lại hoặc có kết quả không so khớp được chuyển sang `manual`. Với “Liệt kê các ước của 36” hoặc “Sắp xếp theo thứ tự”, lưu `answer.kind = text` với các phần tử phân cách bằng `; `. Sắp tập số theo thứ tự tăng dần và giữ thứ tự được yêu cầu cho dãy. Kiểm tra block, hình, mã KC, khóa đáp án MCQ và định dạng số như ở các bước trích xuất.
- Ưu tiên `book_solution` từ phần sau dòng “Giải” trong block `example`, hoặc từ các block theo sau nếu block liền sau bắt đầu bằng “Giải”. Phần theo sau kết thúc trước block câu hỏi hoặc heading kế tiếp. Tiếp đến dùng đáp số OCR khớp nhãn và ý (ví dụ “Bài 2.18” và “2.18”, `book_answer_key`). Giữ đề riêng trong `stem_md`.
- Nếu còn thiếu đáp án, gửi từng câu cho `question_solve` (effort `high`) để giải từng bước bằng tiếng Việt và LaTeX. Dùng dấu chấm phẩy trong cặp số và dấu phẩy thập phân. Dùng `expression` cho cặp số hoặc biểu thức và `text` cho danh sách đã chuẩn hoá hoặc kết luận bằng lời. Code đặt `answer_source=ai_generated` và `needs_verification=true`. Khi dạng đáp án làm thay đổi loại đã gửi cho lượt giải, B7 ghi cảnh báo. Câu thiếu đáp án cần được bổ sung trước khi duyệt để chấm tự động.
- Cả hai task dùng API trung lập của `lms.core.llm`. Mặc định gửi batch với `custom_id = <task>_<sha1(ref)[:16]>`. Chế độ `--sync` dùng `parse`. `manifest.questions_batch` ghi batch đang chờ và đánh dấu đã lưu kết quả trước khi dọn batch. Cache từng request theo hash dữ liệu gửi, prompt, schema và effort. Kết quả sai schema hoặc sai kiểm tra nội dung được thử lại một lần kèm phản hồi. Nếu `question_solve` vẫn trả kết quả không hợp lệ, giữ câu để duyệt với `answer.kind=none`, `answer_source=none`, `needs_verification=true` và ghi cảnh báo. Lưu kết quả này trong cache để lần chạy cùng đầu vào cho cùng kết quả. Có thể chạy lại bằng `--sync` để xử lý lỗi provider của một request sau khi batch đang chờ đã được tiếp tục.
- Mỗi đơn vị hoàn tất ghi nguyên tử một danh sách `QuestionItem` vào `questions/<lesson_id>.json` và có trạng thái `done` kể cả khi có cảnh báo riêng cho câu hỏi. `manifest.questions[lesson_id]` lưu trạng thái, `warnings` gồm `question_id` và `reason`, cùng số câu theo `type`, `answer_source` và `grading`. CLI in các số đếm, số cảnh báo và tỉ lệ `auto`/`manual` trên tổng số item của mỗi bài.

### B8 – `review` (issue #11) — Streamlit
- Cài Streamlit bằng nhóm tùy chọn `review`. CLI chạy Streamlit qua subprocess, bind `127.0.0.1`, ở chế độ headless. Giáo viên nhập tên người duyệt một lần mỗi phiên.
- Màn **Trang** đặt ảnh `pages/pNNNN.png` cạnh bản OCR. `st.markdown` hiển thị Markdown và LaTeX qua KaTeX. Giáo viên sửa nội dung và loại block. Hàng đợi dùng điểm QA của B4 và hiển thị trích đoạn theo báo cáo.
- Màn **Cấu trúc** cho đổi tiêu đề bài và mục, gộp hai mục liền nhau hoặc tách trước một block, và sửa ranh giới trang PDF. Khi đổi ranh giới, bỏ tham chiếu block ngoài khoảng mới và đưa block của các trang nội dung mới vào mép tương ứng. Bản sửa là một `BookTree` đã được Pydantic kiểm tra. Mỗi bản ghi theo mã bài chỉ áp dụng phần bài tương ứng.
- Màn **KC** cho thêm, sửa, xóa KC và cập nhật mục, tiên quyết, lỗi thường gặp. Màn **Câu hỏi** đếm `auto/manual` trên dữ liệu hiệu lực của toàn sách, lọc theo bài, `grading`, `needs_verification` và `answer_source`, cho sửa cách chấm, loại câu, đề, đáp án, lời giải, mã KC và độ khó. Đáp án giáo viên bổ sung cho câu còn trống có nguồn `teacher_review` trong dữ liệu review.
- Màn **Câu hỏi** có cột “Kiểm chéo”, hiển thị đáp án lần hai và có bộ lọc chỉ lấy `agree=false`. Kiểm chéo so hai kết quả AI ban đầu. Giáo viên có thể sửa hoặc xác nhận lời giải AI để ghi nguồn `teacher_review` và đánh dấu đã kiểm đáp án khi duyệt.
- `review/loader.py` đọc đầu ra đã sinh theo schema, gồm các mã câu có hậu tố tách ý như `Q001a`. `review/store.py` lưu bản sửa, quyết định `draft | approved | rejected` và `source_hash` vào `review_item` trong `review/review.sqlite`. `source_hash` là SHA-256 của JSON UTF-8 đã sắp xếp khóa từ payload sinh tự động tại thời điểm lưu, hoặc của `null` cho bộ KC do giáo viên tạo khi chưa có đề xuất. Store thêm cột này vào SQLite cũ khi mở. Mỗi quyết định lưu cùng hash vào `review_history` trong cùng giao dịch.
- Khi hash nguồn hiện tại khác hash đã lưu hoặc bản ghi cũ chưa có hash, trạng thái hiệu lực là `stale` và không còn xác nhận đã kiểm đáp án. `effective()` trả dữ liệu sinh hiện tại, giao diện hiển thị “Nội dung nguồn đã thay đổi – cần duyệt lại” và lịch sử giữ quyết định cũ. Readiness chỉ tính các phê duyệt có hash còn khớp. Các tệp trong `work/` chỉ đọc.
- `review-backfill --book <book_id>` gắn hash của nguồn sinh hiện tại cho các bản duyệt trước #56 còn `source_hash IS NULL` của sách đã chọn. Lệnh giữ nguyên trạng thái, nội dung đã sửa, người duyệt và xác nhận đáp án. Mỗi dòng cập nhật có thêm một mục lịch sử với người ghi `system:backfill` và ghi chú “Gắn hash nguồn cho bản duyệt trước #56”.
- Lệnh đếm số dòng cập nhật theo loại, số dòng thiếu nguồn và số dòng đã có hash. Các dòng thiếu nguồn giữ nguyên. Cập nhật và ghi lịch sử cùng một giao dịch `BEGIN IMMEDIATE`, hoàn tác toàn bộ khi có lỗi. Chạy lại trên cùng dữ liệu cập nhật 0 dòng. `--dry-run` chỉ đọc và in thống kê dự kiến.
- Mã mục duyệt là `<book_id>:pNNNN` cho `page`, mã bài cho `lesson_tree` và `kc_set`, mã câu cho `question`. Store yêu cầu tên người duyệt cho mọi phê duyệt và yêu cầu `answer_checked=true` cho câu `ai_generated` hoặc `needs_verification=true`.
- Màn **Tổng quan** hiển thị tiến độ từng chương và bài cùng lý do còn chờ. `review/readiness.py` dùng ranh giới hiệu lực của bài. Bài sẵn sàng export khi mọi trang trong khoảng, cấu trúc bài và bộ KC đã duyệt và có ít nhất một câu được duyệt. `practice` và `chapter_review` được miễn duyệt bộ KC. Độ tin cậy của từng lời giải được kiểm tra khi xuất.

### B9 – `export` (issue #12)
- Chỉ xuất bài sẵn sàng theo B8. CLI liệt kê bài bị bỏ qua và lý do. Dùng cùng một snapshot duyệt để dựng cả `LessonPack` (mục 4.5), `solutions.json` và Moodle XML. Ghi nguyên tử từng tệp khi byte thay đổi. Bài trong phạm vi lệnh mà mất trạng thái sẵn sàng sẽ được gỡ khỏi đầu ra lesson pack, Moodle XML và danh sách lời giải. Với `--lesson`, giữ các mục đã xuất của bài khác.
- Loại các câu `stale` khỏi lesson pack, Moodle XML và `solutions.json`, kể cả khi các phê duyệt còn hiệu lực đủ để bài vẫn sẵn sàng export.
- `sections[].content_md` lấy từ `lesson.md` theo anchor. Khi giáo viên sửa khối OCR hoặc đổi cách chia mục, dựng lại mục bị ảnh hưởng từ các khối hiệu lực đã duyệt. Lấy `kc_codes` theo `section_anchors` của bộ KC đã duyệt. Hình dùng trong đầu ra trỏ tới `assets/<file>` hoặc nhúng trong Moodle XML. `approved_by` và `approved_at` lấy từ lần duyệt gần nhất của cấu trúc bài, bộ KC hoặc các câu hỏi được xuất.
- `content_hash` là SHA-256 của JSON UTF-8 đã sắp xếp khoá và bỏ trường `content_hash`, dạng `sha256:<hex>`.
- Với `ontap-lt`, `practice_question_ids` và `solutions.json` dùng câu bài tập đã duyệt của `ontap-bt`. Ví dụ được đưa vào `worked_examples`. Moodle XML dùng các câu đã duyệt của bài. Tên ảnh khi xuất có tiền tố mã tài liệu bài tập để phân biệt hai ảnh có cùng mã block.
- Với lời giải, ưu tiên anchor của mục có `block_ids` khớp `question.source.block_ids` trong cùng sách. Nếu không khớp hoặc câu đến từ sách khác, chọn mục của bài có nhiều mã KC trùng với câu nhất. Khi bằng nhau, chọn mục đứng trước. Khi không có KC trùng, lưu `anchor: null`.
- Mapping Moodle XML như sau.

| `type` | Moodle question type |
|---|---|
| mcq | `multichoice` (`single=true`, `shuffleanswers=false`, fraction 100/0) |
| numeric | `numerical` (dấu chấm thập phân, tolerance mặc định 0) |
| short | `shortanswer` (`usecase=0`, mỗi dạng đáp án tương đương có fraction 100) |
| essay | `essay` (`responseformat=editor`, `attachments=1`, lời giải trong `graderinfo` dành cho giáo viên) |

- Category là `$course$/<book_id>/<lesson_id>`. Mỗi câu có `idnumber` là `question_id` và các tag `kc:<kc_code>`, `lms_qid:<question_id>`, `lms_difficulty:<easy|medium|hard>`. Lời giải đáng tin được gắn tag `lms_solution_approved` và đưa vào `generalfeedback` cho câu chấm tự động hoặc `graderinfo` cho câu tự luận. Hình đính kèm dưới dạng `<file encoding="base64">`.
- Lời giải nguồn `ai_generated` cần `agree=true` trong tệp kiểm chéo của đúng câu với nội dung đã kiểm chéo. Lời giải giáo viên sửa hoặc xác nhận cần `answer_source=teacher_review` và `answer_checked=true`. Câu đã duyệt có nguồn đáp án chưa đủ tin cậy vẫn xuất dạng `essay`, giữ nguyên nội dung đề và các lựa chọn dưới dạng văn bản. Moodle và RAG chỉ nhận lời giải đạt điều kiện.
- Cặp số và danh sách có các đáp án thay thế dùng dấu chấm phẩy hoặc dấu phẩy, có hoặc không có khoảng trắng khi cách viết rõ nghĩa. Đề yêu cầu nhập các phần tử của tập số theo thứ tự tăng dần.
- Câu dạng `short` có nguồn `ai_generated` hoặc `teacher_review` mang tag `lms_leak_judge`. G4 kiểm tra ngữ nghĩa vì một đáp án mẫu có thể chỉ là một trong nhiều cách trả lời hợp lệ.
- Đổi `$…$` và `$$…$$` thành `\(…\)` và `\[…\]` cho MathJax. Giữ `\$` và nội dung LaTeX bên trong.
- Dùng `xml.etree` để parse và so cấu trúc XML với fixture của bốn loại câu. Kiểm thử import ở M2 (#15).
- Importer tính SHA-256 của XML chuẩn hoá cho từng câu, gồm đề, đáp án, điểm, sai số, phản hồi và tệp nhúng. Tag độ khó dùng để xếp slot và được loại khỏi hash. Bảng `local_aitutor_question_src` lưu hash theo `questionid` của từng phiên bản đã nhập. Khi nhập lại cùng `idnumber`, hash trùng với phiên bản sẵn sàng hiện tại thì dùng lại phiên bản đó. Nếu hash khác hoặc chưa có hash sau khi nâng cấp, importer tạo phiên bản mới trong cùng mục ngân hàng và cập nhật slot. Nếu loại câu đổi, importer chuyển `idnumber` sang mục ngân hàng mới và cập nhật tham chiếu của slot tương ứng khi quiz chưa có lượt làm.

## 4. Schema dữ liệu (Pydantic, `src/lms/content/schemas.py`)

> Dùng làm structured output cho Claude → mọi object `additionalProperties: false`, mọi trường trong `required`, trường tuỳ chọn kiểu `[T, null]`. Ràng buộc số/độ dài kiểm bằng Pydantic sau khi nhận.

### 4.1 `PageBlocks` (đầu ra OCR mỗi trang)
```json
{
  "page_no": 12,
  "page_type": "content",                 // toc | content | answer_key | cover | blank | other
  "printed_page_label": "45",             // số trang in trên sách, null nếu không thấy
  "continues_from_previous": false,       // block đầu trang nối tiếp trang trước
  "blocks": [
    {
      "id": "p0012-b03",
      "kind": "exercise",                 // heading | paragraph | formula | figure | table | definition_box | lesson_goals
                                          // | activity (HĐ) | example (Ví dụ + Giải) | practice (Luyện tập) | application (Vận dụng,
                                          // Tranh luận, Thử thách nhỏ) | question (?) | exercise (bài tập 1.1…) | note (Chú ý)
                                          // | fun_fact (Em có biết?) | glossary | answer_key
      "heading_level": null,              // 1=Chương, 2=Bài, 3=Mục, 4=tiểu mục; null nếu không phải heading
      "label": "Bài 3",                   // "Ví dụ 2", "?1", "Bài 3", null
      "text_md": "Tính: a) $\\frac{1}{2}+\\frac{1}{3}$; b) ...",
      "alt_text": null,                   // mô tả hình (chỉ kind=figure)
      "bbox": [0.08, 0.41, 0.92, 0.55],   // [x0,y0,x1,y1] chuẩn hoá 0..1; null nếu không cần
      "confidence": "high"                // high | medium | low
    }
  ],
  "notes": null
}
```

### 4.2 `BookTree` (`structure/tree.json`)
```json
{
  "book_id": "toan7-t1", "grade": 7, "title": "Toán 7 – Tập 1",
  "chapters": [{
    "chapter_no": 2, "title": "Số thực", "strand": "algebra",          // algebra | geometry | experiential
    "lessons": [{
      "lesson_id": "toan7-t1.C2.L5", "lesson_no": 5, "title": "Làm quen với số thập phân vô hạn tuần hoàn",
      "lesson_type": "lesson",                // lesson | practice (Luyện tập chung) | chapter_review (Bài tập cuối chương) | experiential
      // lesson_id cho đơn vị không phải "Bài": <book>.C<ch>.P<n> (luyện tập chung), <book>.C<ch>.R (cuối chương), <book>.X<n> (trải nghiệm)
      "page_start": 31, "page_end": 35,
      "sections": [{"anchor": "c2-l5-s1", "title": "1. Số thập phân hữu hạn và vô hạn tuần hoàn", "block_ids": ["p0031-b02", "p0031-b03"]}]
    }]
  }]
}
```

### 4.3 `KcProposal` (`kc/<lesson_id>.json`)

Ví dụ dưới đây trích một KC và một mục tiêu từ đề xuất.

```json
{
  "lesson_id": "toan7-t1.C2.L5",
  "kcs": [{
    "code": "G7.C2.L5.K1",
    "name": "Nhận biết số thập phân vô hạn tuần hoàn",
    "description": "Phân biệt số thập phân hữu hạn và vô hạn tuần hoàn; xác định chu kì.",
    "section_anchors": ["c2-l5-s1"],
    "prerequisites": [],
    "common_mistakes": ["Nhầm chu kì khi phần lặp bắt đầu sau vài chữ số"],
    "example_block_ids": ["p0031-b03"]
  }],
  "goal_coverage": [{"goal_index": 1, "kc_codes": ["G7.C2.L5.K1"]}]
}
```
Mã KC: `G<lớp>.C<chương>.L<bài>.K<n>`.

### 4.4 `QuestionItem` (`questions/<lesson_id>.json` là `list[QuestionItem]`)
```json
{
  "question_id": "toan7-t1.C2.L5.Q007",
  "group_id": "toan7-t1.C2.L5.G003",       // các ý a,b,c cùng một bài; null nếu đơn
  "lesson_id": "toan7-t1.C2.L5",
  "source": {"book_id": "toan7-t1", "kind": "exercise", "page_no": 34, "block_ids": ["p0034-b06"], "label": "Bài 2.18a"},
  "type": "short",                         // mcq | numeric | short | essay
  "grading": "auto",                       // auto | manual. Dữ liệu cũ suy từ type
  "stem_md": "Viết phân số $\\frac{1}{3}$ dưới dạng số thập phân.",
  "choices": [],                           // mcq: [{"key":"A","text_md":"..."}]
  "answer": {"kind": "text", "value": "0,(3)", "tolerance": null},   // kind: choice | numeric | expression | text | none
  "solution_md": "Ta có $1:3=0,333\\ldots=0,(3)$.",
  "answer_source": "book_answer_key",      // book_solution | book_answer_key | ai_generated | none | teacher_review (B8)
  "needs_verification": false,
  "kc_codes": ["G7.C2.L5.K1"],
  "difficulty": "easy",                    // easy | medium | hard
  "figure_assets": []
}
```

### 4.5 `LessonPack` (`export/<book_id>/lesson_packs/<lesson_id>.json`)
```json
{
  "schema_version": "1.0",
  "lesson_id": "toan7-t1.C2.L5", "book_id": "toan7-t1", "grade": 7,
  "chapter": {"no": 2, "title": "Số thực"},
  "title": "Làm quen với số thập phân vô hạn tuần hoàn",
  "sections": [{"anchor": "c2-l5-s1", "title": "...", "content_md": "...", "kc_codes": ["G7.C2.L5.K1"], "assets": []}],
  "kcs": [ /* KcProposal.kcs đã duyệt */ ],
  "worked_examples": [{"question_id": "...", "stem_md": "...", "solution_md": "...", "kc_codes": [], "anchor": "c2-l5-s1", "difficulty": "easy", "label": "Ví dụ 2"}],
  "practice_question_ids": ["toan7-t1.C2.L5.Q001", "..."],
  "approved_by": "gv_nguyenvana", "approved_at": "2026-12-20T09:00:00+07:00",
  "content_hash": "sha256:..."
}
```
`worked_examples` chỉ lấy câu đã duyệt có `source.kind = example`. `label` lấy từ `question.source.label` và mặc định `null` khi đọc gói cũ. Lesson pack chỉ ghi mã của các câu tự luyện đã duyệt.

`solutions.json` cấp sách chứa các lời giải đạt điều kiện ngoài ví dụ theo schema `list[SolutionItem]`, với `quiz_cmids: []` để importer M2 điền. Mỗi lời giải có `anchor` theo quy tắc B9, `difficulty` từ `question.difficulty` và `approval` gồm `answer_source`, `answer_checked` và `cross_check_agree`. `anchor` và `difficulty` mặc định `null` khi đọc tệp cũ. Ingest có thể suy ra anchor từ KC trong lesson pack và kiểm tra `approval` trước khi gắn `answer_bearing=true` và `solution_approved=true`. Gói thiếu bằng chứng duyệt cần được xuất lại trước khi ingest (xem 03-tutor-harness).

## 5. Chi phí & giám sát
- Mọi lời gọi ghi `llm_usage(task, book_id, page_no|lesson_id, model, input, output, cache_read, cache_write, batch_id, cost_usd_est)`.
- `lms-content status` in tổng chi phí theo bước. Issue #5 phải báo cáo chi phí thực đo trên 20 trang mẫu.

## 6. Đánh giá (chi tiết ở 06-evals)
- OCR: 30 trang chuẩn do giáo viên gõ lại → **CER ≤ 3%**, **công thức đúng ≥ 95%**, heading/nhãn bài đúng ≥ 98%.
- Structure: so cây với mục lục thật → 100% bài đúng ranh giới trang sau review.
- Questions: tỉ lệ `ai_generated` đúng (giáo viên chấm) ≥ 90%; 100% câu `ai_generated` bị đánh `needs_verification`.

## 7. Nhập export vào Moodle

- CLI `local/aitutor/cli/import_course.php` đọc `lesson_packs/`, `moodle/` và `assets/` từ export #12. Mỗi bài có một section, một Book và một Quiz tự luyện trong khoá học có sẵn. Section trong lesson pack tương ứng với chapter, có anchor và hình lưu trong file area của Book.
- Importer dùng mã bài và mã câu hỏi để dùng lại các bản ghi. Quiz chứa cả câu tự luận và được xếp Cơ bản → Vận dụng → Thử thách, giữ thứ tự xuất hiện trong từng nhóm. XML cũ thiếu tag độ khó giữ thứ tự sẵn có. Importer đồng bộ phiên bản câu hỏi theo B9 và chỉ đổi danh sách hoặc thứ tự slot khi quiz chưa có lượt làm. Lời giải tự luận trong XML cũ được chuyển sang `graderinfo` khi nhập. Mỗi lời gọi xử lý một khoá học và một thư mục export. `moodle_map.json` có các mục `"<lesson_id>": {"book_cmid": ..., "quiz_cmid": ...}` và `"<question_id>": <questionid Moodle>`. Tệp chứa ID của khoá học đích và được ghi sau khi cập nhật Moodle thành công. RAG dùng ánh xạ này cùng lesson pack và `solutions.json`.
- `make demo` nhập tất cả lesson pack và các tệp XML tương ứng từ export của `DEMO_BOOK`.
  Script chép `moodle_map.json` về thư mục export và truyền ID khoá, lesson pack cùng
  `solutions.json` cho `lms-rag ingest`. Khi trả lời, Tutor lấy ánh xạ hoạt động từ Moodle qua REST.
- PHPUnit của plugin kiểm bốn loại câu hỏi đọc bằng `qformat_xml`, phiên bản hiển thị qua slot quiz, thay loại câu, chạy lại importer và cập nhật chapter.
