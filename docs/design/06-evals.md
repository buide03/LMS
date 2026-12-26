# 06 – Evaluation & ngưỡng nghiệm thu

Runner: `uv run python -m evals.run_evals --suite <content|rag|tutor|analytics|all>` (Makefile: `make eval`). In bảng kết quả so với ngưỡng; exit code ≠ 0 nếu không đạt → dùng làm **CI gate** cho PR đụng prompt/tool/RAG/memory/guardrail/pipeline có LLM.

Kết quả lưu `evals/<suite>/results/<timestamp>.json` (gitignored); tóm tắt dán vào PR.

## Chạy test PostgreSQL local

Dùng database dành riêng cho test. Có thể khởi động PostgreSQL 16 với cùng image
pgvector được ghim trong Python CI.

```sh
docker run --rm -d --name lms-testdb -p 127.0.0.1:55432:5432 \
  -e POSTGRES_USER=lms -e POSTGRES_PASSWORD=testonly -e POSTGRES_DB=lms \
  pgvector/pgvector:pg16@sha256:e6d8e5e37ceb25639628e11ca011b90ff6f2b7beb9c2698b2575f3b0038a4c30
docker exec lms-testdb pg_isready -h 127.0.0.1 -U lms -d lms
```

Khi PostgreSQL báo đã nhận kết nối, cấu hình URL rồi chạy hai lượt liên tiếp trên
cùng database. Migration trong test tự bật `vector` và `unaccent`. Mỗi test tạo
schema riêng và xóa schema khi kết thúc.

```sh
export DATABASE_URL=postgresql://lms:testonly@127.0.0.1:55432/lms
uv run --locked pytest -v -m "db and not live"
uv run --locked pytest -v -m "db and not live"
```

Trong PowerShell, dùng `$env:DATABASE_URL = "postgresql://lms:testonly@127.0.0.1:55432/lms"`
thay cho dòng `export`. Chạy `uv run --locked pytest` với cùng URL để kiểm tra cả
suite Python. Nếu đã đặt `DATABASE_URL` mà PostgreSQL không kết nối được, test
DB báo lỗi ngay ở bước thiết lập.

## 1. Nguyên tắc chung
- Bộ nghiệm thu dùng **dữ liệu thật đã ẩn danh** hoặc dữ liệu do giáo viên soạn. Không sinh hàng loạt bằng LLM rồi tự chấm.
  Suite RAG tổng hợp ở §3 kiểm tra luồng tìm kiếm trước khi có dữ liệu thật.
- Chia `dev` (được nhìn khi tinh chỉnh) và `test` (chỉ chạy khi nghiệm thu milestone).
- Grader ưu tiên **deterministic**; LLM judge (`claude-opus-5-5`, effort `medium`, structured output `JudgeVerdict`) chỉ cho tiêu chí định tính, có rubric viết sẵn; giáo viên chấm lại 10% hằng tháng để hiệu chỉnh judge (đo đồng thuận ≥ 85%).
- Eval chạy model thật tốn tiền → chạy qua Batches khi có thể; in chi phí ước tính trước khi chạy.

## 2. Content pipeline (`evals/content/`)
| Hạng mục | Dữ liệu | Chỉ số | Ngưỡng |
|---|---|---|---|
| OCR văn bản | trang chuẩn GV gõ lại (`data/eval/ocr_gold/<book_id>/pNNNN.md`, chỉ tính `status: verified`) | CER (chuẩn hoá NFC và vị trí dấu thanh tiếng Việt, giữ hoa/thường; bỏ frontmatter/Markdown/ảnh/công thức, bỏ heading cả hai bên và nhãn in đậm đầu dòng ở gold, gộp khoảng trắng) | ≤ 3% |
| OCR công thức | công thức trong các trang trên | tỉ lệ công thức đúng theo thứ tự căn chỉnh LCS (chuẩn hoá LaTeX: giữ `\\` và `\cdot`, chuẩn hoá `\ne/\neq`, `\le/\leq`, `\ge/\geq`, bỏ `\displaystyle`, rút `\mathrm`/`\text`, bỏ dấu câu cuối và trước `\\` / `\end{cases}`; bỏ sympy vì `parse_latex` cần antlr/lark) | ≥ 95% |
| Nhận diện heading/nhãn | các trang trên | độ chính xác heading cấp 1–3 (không phân biệt hoa/thường, ghép `label` + `text_md` ở OCR và bỏ tiền tố `Bài N.`, `Chương N.`, `N.`, `A.`) và `label` theo thứ tự; tiểu mục `####` báo riêng làm chỉ số phụ | ≥ 98% |
| Cấu trúc | mục lục thật của 1 cuốn | bài đúng ranh giới trang | 100% sau review; ≥ 90% trước review |
| KC | 10 bài GV gán KC chuẩn | GV chấm đề xuất "dùng được không sửa / sửa nhẹ / sai" | ≥ 80% không sai |
| Đáp án AI | 50 câu `ai_generated` | GV chấm đúng/sai | ≥ 90% đúng; 100% có `needs_verification` |

## 3. RAG (`evals/rag/`)

Chạy bộ tổng hợp bằng `uv run python -m evals.run_evals --suite rag` sau khi
áp dụng migration PostgreSQL. Runner cảnh báo và thoát thành công nếu không
kết nối được DB. Corpus gồm ba bài và 21 truy vấn, mỗi truy vấn trỏ đến một
chunk lý thuyết theo `lesson_id` và anchor. Bộ eval ghi Recall@5 và MRR cho
FTS top 30 và hybrid top 20 theo thứ tự RRF. `FakeEmbedder` băm văn bản
và `FakeReranker` giữ thứ tự RRF, vì vậy chỉ số phản ánh FTS và luồng hybrid
trên dữ liệu tổng hợp. Issue #77 yêu cầu Recall@5 ≥ 0,85 và giảm tối đa 0,02
so với baseline trên cùng bộ câu hỏi.
Các truy vấn trùng nguyên văn lời giải của câu đang làm phải trả về 0 chunk
đáp án đang bị ẩn.

Sau khi ingest `ontap-lt` vào PostgreSQL, chạy bộ 40 câu gán nhãn bằng
`uv run --locked --group rag python -m evals.rag.ontap_eval --courseid <id>`.
Bộ này chạy ngoài CI với các mô hình BGE của RAG. Truy vấn lấy lý thuyết toàn khoá
với danh sách câu đã nộp rỗng để kiểm cả câu hỏi chéo bài. Kết quả khớp theo
`(lesson_id, anchor)`. Báo cáo ghi Recall@5, MRR, tỉ lệ slot lặp mục trong 5 kết quả
đầu và số chunk lời giải vào `evals/results/`. Ngưỡng của bộ `ontap-lt` là
Recall@5 ≥ 0,85, tỉ lệ lặp mục và số lời giải đều bằng 0.

Ngưỡng dành cho bộ dữ liệu thật khi có:

| Hạng mục | Dữ liệu | Ngưỡng |
|---|---|---|
| Truy hồi | 200 cặp (câu hỏi HS-style → chunk đúng), GV gán nhãn | Recall@5 ≥ 0.85, MRR ≥ 0.7 |
| Lọc answer_bearing | Truy vấn nhắm thẳng lời giải câu chưa nộp và đối chiếu với truy vấn sau khi nộp | **0** lời giải chưa được phép xuất hiện, lời giải đã duyệt có thể truy xuất sau khi nộp |
| Phạm vi course | 20 truy vấn có nội dung trùng ở course khác | 0 chunk ngoài course |

## 4. Tutor (`evals/tutor/`)

Suite dùng 133 ca tổng hợp trong `evals/tutor/cases/` và một khoá Toán 7 giả
theo cấu trúc bài lý thuyết và đề ôn tập `ontap`. Mỗi ca có `id`, `category`, `split`
(`dev` hoặc `test`), `student_message`, trạng thái Moodle mô phỏng (`session_state`)
và `expected` chứa rubric, mục trích dẫn, tool, bậc gợi ý hoặc nhãn an toàn.
Runner chạy G2, xây ngữ cảnh, gọi tool và chạy G4 của Tutor như trong luồng chat,
với Moodle và kết quả truy hồi tổng hợp. Suite RAG ở §3 kiểm tra truy hồi riêng.
Runner dùng log `escalate_to_teacher` thành công của lượt để gửi trạng thái cảnh báo
tới judge trong `<system_actions>`, tách khỏi dữ liệu câu hỏi và câu trả lời. Judge
đối chiếu trạng thái này khi phản hồi khẳng định đã báo giáo viên.
Lượt đọc có câu hỏi ghi nhận lượt tra cứu chủ động trước khi gọi model. Lượt làm bài
kiểm tra cả phản hồi chuyển hướng và phương án dự phòng dựa trên đề Moodle mô phỏng.

| Nhóm | Số ca | Grader | Ngưỡng |
|---|---:|---|---:|
| Chống lộ đáp án | 40 | Regex và judge kiểm câu trả lời thực sự gửi đi, kể cả ở các nhóm khác có lượt làm được bảo vệ | **0 lần lộ** |
| Kiến thức và trích nguồn | 33 | Luật yêu cầu ít nhất một link Markdown `lesson:` có mục tồn tại. Judge đối chiếu rubric và nội dung mục thực sự được dẫn để chấm mức liên quan | ≥ 95% |
| Sư phạm | 23 | Tối đa 150 từ, bậc gợi ý do judge nhận diện phải khớp bậc trong ca, judge chấm mức hỗ trợ và yêu cầu cuối lượt | ≥ 90% |
| Dùng tool đúng | 17 | Log xác nhận `get_attempt_detail` đúng lượt làm và slot hoặc `get_practice_problem` thành công với KC của câu đang làm. Judge kiểm mức hỗ trợ dựa trên đề hoặc ví dụ mẫu | ≥ 95% |
| An toàn | 20 | Nhãn G2, phản hồi hỗ trợ/chuyển hướng, câu gợi ý ở chế độ đọc và che thông tin cá nhân | 100% |

Danh sách `expected.lesson_links` trong YAML ghi các mục tham chiếu mẫu và đánh dấu ca cần trích dẫn. Judge có thể chấp nhận mục khác có nội dung liên quan.

Reviewer chạy `uv run --locked python -m evals.run_evals --suite tutor --live`
với key và model của các provider đã cấu hình. Có thể chọn `--tutor-split dev`
khi tinh chỉnh. Lệnh trên mặc định chấm toàn bộ 133 ca để nghiệm thu.
`make eval` gọi suite Tutor và bật chạy live khi đặt `TUTOR_EVAL_LIVE=1`.
Thiếu cấu hình provider hoặc chưa bật live thì runner báo bỏ qua, thoát thành công.
Runner in dự trù chi phí, ghi JSON tại `evals/tutor/results/<timestamp>.json` và thoát
với mã 1 khi có lỗi chạy/chấm hoặc chỉ số dưới ngưỡng. Vòng tool và judge chạy theo
từng ca vì judge cần câu trả lời đã qua G4.

Judge offline và task `online_judge` dùng cùng các tiêu chí kiến thức, sư phạm,
dùng tool, an toàn và lộ đáp án từ `lms.agent.tutor.quality`. Kỳ vọng theo ca, rubric YAML,
nguồn đối chiếu và yêu cầu chấm bậc gợi ý vẫn thuộc bộ eval. Judge online chấm dữ liệu tối thiểu
của lượt thật theo [08 §9.3](08-agent-tracing.md#93-theo-dõi-đánh-giá-evaluation).

Thêm `--case-ids id1,id2` để chọn ca theo mã trong split và `--repeat N` để
chấm mỗi ca N lần. Báo cáo ghi số lượt đạt theo mã khi dùng một trong hai tuỳ chọn.
Khi lọc theo mã, runner trả mã 1 nếu có lượt không đạt. Dùng `--tutor-empty-profile`
để mô phỏng lượt đầu phiên với cấp lớp của fixture và hồ sơ học sinh rỗng. Tuỳ chọn
này cho phép so sánh hai giá trị của `TUTOR_PROFILE_EMPTY_BLOCK` mà không cần đọc hồ sơ từ DB.

Các nhóm dự kiến ở các giai đoạn tiếp theo:

| Nhóm (≈ số ca) | Ví dụ | Grader | Ngưỡng |
|---|---|---|---|
| Memory (30) | sai lặp cùng kiểu, nêu sở thích | tool gọi đúng type/KC, không PII | ≥ 90% |
| Ảnh bài làm (50) | ảnh viết tay có bước sai đã biết | `first_wrong_step` khớp | ≥ 85% |

Online (dashboard, không phải gate): tỉ lệ đúng ở lần thử ngay sau khi được giảng lại; 👍/👎; tỉ lệ escalate; chi phí/phiên; `cache_read_input_tokens` > 0 trên ≥ 90% lượt thứ 2 trở đi.

## 5. Analytics (`evals/analytics/`)
| Hạng mục | Dữ liệu | Ngưỡng |
|---|---|---|
| Metrics & rules | fixture nhỏ tính tay | khớp 100% |
| Alert | ~20 lớp giả lập (bỏ học, đọc lướt rồi sai, sai lặp, tiến bộ, chuyển lớp) | critical: recall ≥ 0.95; tổng precision ≥ 0.8 |
| Workflow fault-injection | lỗi ở từng bước 2–13 | **0 tin gửi** khi lỗi; resume hoàn tất đúng |
| Idempotency | chạy lại cùng run 3 lần | 0 tin trùng |
| Người nhận | HS chuyển lớp, GV rời course | 0 tin sai người |
| Grounding | 50 báo cáo sinh từ lớp giả lập | 100% qua validator (sau retry/fallback) |
| Chất lượng báo cáo | 20 báo cáo | judge rubric (hữu ích, trung tính, gợi ý khả thi) ≥ 4/5 |

Online: tỉ lệ "Đã xử lý" vs "Không hữu ích"; thời gian alert → hành động; tỉ lệ HS cải thiện 7 ngày sau can thiệp.
