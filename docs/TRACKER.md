# TRACKER — Tiến độ dự án

_Cập nhật lần cuối: 2026-12-08 · người cập nhật: Claude_

## 1. Tổng quan milestone

| Milestone | Mục tiêu | Issues | Trạng thái | % |
|---|---|---|---|---|
| M0 – Hạ tầng | Repo, Docker, CI, khung agent-service + `llm.py` | #1–#3 | ✅ Done (PR #14, #15, #16) | 100% |
| M1 – Content pipeline | PDF scan → bài, KC, câu hỏi; review; export; đa provider | #4–#13, #17 | In progress (#4, #5, #17 xong; #6, #8 đang làm) | 30% |
| M2 – Moodle & plugin | Plugin, importer, web services, widget | #14–#18 | Chưa tạo issue | 0% |
| M3 – RAG & Memory | Hybrid retrieval, memory học sinh | #19–#21 | Chưa tạo issue | 0% |
| M4 – Tutor | Harness, guardrails, mode bài tập, eval | #22–#25 | Chưa tạo issue | 0% |
| M5 – Thống kê & thông báo | Workflow 14 bước, Email/Telegram/Zalo | #26–#31 | Chưa tạo issue | 0% |
| M6 – Video | Chờ quyết định cách sản xuất | #32 | Hoãn | – |

## 2. Đang làm / chờ review
| Issue | Người làm | PR | Trạng thái | Ghi chú |
|---|---|---|---|---|
| #6 figure_extract | Codex (worktree `LMS-wt6`) | – | In progress | Spec làm rõ trong comment issue |
| #8 structure_detect | Codex (worktree `LMS-wt8`) | – | In progress | Spec làm rõ trong comment issue; TOC trang 5 đã OCR |
| #5 page_ocr | Codex | #20 | ✅ Merged 2026-12-08 | Chạy thật 20 trang `gpt-6-luna`: 20/20, ~$0,0013/trang sync, CER sơ bộ ~4,6% (chủ yếu khác quy ước) |
| #17 đa provider LLM | Codex | #19 | ✅ Merged 2026-12-08 | Thêm `batch_cleanup()`; OpenAI ảnh `detail=high` |
| #4 pdf_to_images | Codex | #18 | ✅ Merged 2026-12-08 | Chạy thật 122 trang/58 s |
| #1 Monorepo skeleton | Codex | #14 | ✅ Merged 2026-12-08 | Follow-up: agent depends_on/healthcheck (#3), Moodle cron (M2) |

## 3. Bị chặn / chờ người dùng
| Việc | Chờ ai | Từ ngày |
|---|---|---|
| Key OpenAI trong `.env` (`OPENAI_API_KEY`, `OPENAI_MODEL`, `LLM_DEFAULT_PROVIDER=openai`, giá OpenAI trong `LLM_PRICING`) — cần cho chạy thật #5 | Người dùng | 2026-12-08 |
| Bổ sung ~9 trang gold (ngoài Chương I) cho đủ 30 trang eval OCR (#13) | Claude chép → GV duyệt | 2026-12-08 |
| (Tuỳ chọn) `gh auth refresh -s project` để mình tạo GitHub Project board | Người dùng | 2026-12-08 |

## 4. Nhật ký quyết định
| Ngày | Quyết định | Lý do |
|---|---|---|
| 2026-12-08 | Agent service: Python + FastAPI; một project Python (`src/lms/{core,content,agent}`) | Hệ sinh thái AI/RAG; pipeline và agent dùng chung `llm.py` |
| 2026-12-08 | Bài học giai đoạn đầu là Moodle Book (bài đọc); video để M6 | Chưa có video; chỉ có PDF scan |
| 2026-12-08 | Claude lập kế hoạch/spec/review/theo dõi; Codex viết code qua Issues + PR | Phân vai do người dùng chọn |
| 2026-12-08 | LLM: `claude-opus-5-5`, adaptive thinking, effort theo tác vụ, server-side fallback | Mặc định chất lượng cao; tinh chỉnh chi phí sau khi có số đo |
| 2026-12-08 | Thông báo GV: Email + Telegram trước, Zalo ZNS sau (P2) | ZNS cần OA và duyệt template |
| 2026-12-08 | Workflow thống kê do code điều khiển, fail-closed, LLM chỉ diễn giải + grounding check | Tránh bỏ sót bước và thông báo nhầm |

| 2026-12-08 | Sách đầu tiên: `toan9-t1` (Toán 9 Tập một, KNTT, 122 trang scan); chương thí điểm: Chương I (PDF 6–26) | Sách người dùng cung cấp |
| 2026-12-08 | **Hỗ trợ 2 provider LLM: Claude + OpenAI**, chọn theo task, interface trung lập `lms.core.llm` (07-llm-providers) | Người dùng có key OpenAI; muốn linh hoạt và so sánh bằng eval |
| 2026-12-08 | Batch không dùng server-side fallback; item lỗi → retry đồng bộ | Batches API không nhận `fallbacks` (PR #16) |
| 2026-12-08 | Codex CLI chạy qua 9router (`combo-woker`: Codex trước, Antigravity khi hết quota); Claude commit/push thay Codex vì sandbox không ghi được `.git` | Cấu hình máy người dùng |
| 2026-12-09 | Chương I được AI duyệt thay GV để làm demo; giáo viên cần xác nhận lại trước khi dùng cho học sinh thật | Người dùng yêu cầu |
| 2026-12-09 | Claude tự merge PR sau khi review, chạy test ngoài sandbox, chạy thật và CI xanh | Người dùng yêu cầu |
| 2026-12-08 | Phân việc: việc cần suy luận trên dữ liệu thật → Codex hoặc Claude (Antigravity); Gemini chỉ nhận việc spec rõ | Gemini đọc lan man, không sửa code ở #8 |
| 2026-12-08 | Issue phụ thuộc PR chưa merge thì tạo nhánh từ nhánh PR đó (vd #9 từ #8) | Không phải chờ merge |
| 2026-12-08 | OCR dùng OpenAI `gpt-6-luna` (~$0,08/sách qua batch); quyết định cuối theo eval #13 | Chạy thật 20 trang đạt |
| 2026-12-08 | Docker Desktop cài ở `D:\Docker` (dữ liệu WSL trên D); Postgres local mở 127.0.0.1:5432 qua override không commit | Ổ C đầy |
| 2026-12-08 | 21 trang gold Chương I (PDF 6–26) được GV duyệt, không sửa → `status: verified` | Chuẩn cho eval OCR #13 |
| 2026-12-08 | Người dùng xác nhận đã có quyền sử dụng nội dung SGK `toan9-t1` trên LMS | Gỡ rủi ro bản quyền |
| 2026-12-08 | Mở rộng schema: `lesson_type`, block kinds theo cấu trúc sách KNTT, `glossary`, `page_offset`, `skip_pages` | Khảo sát sách thật (02-content-pipeline §2.1) |

## 4b. Thông tin sách
| book_id | Trang | Cấu trúc | Ghi chú |
|---|---|---|---|
| toan9-t1 | 122 (scan, không lớp text) | 5 chương, 17 bài, 6 luyện tập chung, 5 bài tập cuối chương, 2 hoạt động trải nghiệm | Không có đáp số cuối sách → mọi bài tập cần GV kiểm đáp án AI |

## 5. Rủi ro
| Rủi ro | Mức | Giảm thiểu |
|---|---|---|
| Bản quyền sách giáo khoa scan | ✅ Đã xử lý | Người dùng xác nhận quyền sử dụng (2026-12-08) |
| Scan độ phân giải thấp (~100 dpi, ảnh gốc 1094×1536 px) → OCR chỉ số/phân số nhỏ dễ sai | Trung bình | Đo ở #13; nếu không đạt, tìm bản PDF chất lượng cao hơn |
| OCR công thức Toán sai | Trung bình | Eval OCR (#13), QA tự động (#7), giáo viên duyệt (#11) |
| Đáp án AI tự giải sai — sách không có đáp số nên áp dụng cho ~mọi bài tập | Cao | `needs_verification`, chỉ export câu đã duyệt; ưu tiên UX màn duyệt câu hỏi (#11) |
| Tutor lộ đáp án | Cao | Chặn ở web service + RAG filter + leak_checker + eval 0 lần lộ |
| Báo cáo GV sai số liệu / sai người | Cao | Grounding validator, recipients từ Moodle, shadow mode 2 tuần |
| Repo public chứa tài liệu nội bộ | Thấp | Khuyến nghị chuyển repo sang private |

## 6. Nhật ký phiên làm việc
- **2026-12-09 (8)** — Theo yêu cầu người dùng, Claude duyệt Chương I qua API review store (người duyệt ghi `Claude (AI) - cần GV xác nhận`): 21 trang (sửa 4 lỗi OCR do QA tìm), 5 cây bài, 3 bộ KC, 97 câu hỏi (tự giải lại toàn bộ 81 câu AI; sửa 1 đáp án sai C1.L1.Q004 và 1 lỗi ký tự `rac` C1.L3.Q002). Cả 5 đơn vị sẵn sàng export. Backup DB trước khi duyệt ở `data/review/review.backup-*.sqlite`.
- **2026-12-09 (7)** — Claude tự review + merge theo yêu cầu người dùng: #24/#33 (RAG retrieve, 0 lời giải lọt), #22/#34 (chat widget, PHPUnit 58 test), #11/#35 (review tool, đã chạy thật và chụp màn hình, guardrail «Đã kiểm đáp án» chặn trên UI). Mở review tool trên Chương I thật cho giáo viên. Giao #12 export cho Codex.
- **2026-12-08 (6)** — Merge #6/#25, #13/#26, #23/#27, #8/#28, #7/#29, #21/#30, #9/#31, #10/#32. Chương I chạy thật end-to-end: 22 trang OCR, 12 hình, cây 5 đơn vị bài, 13 KC, 97 câu hỏi (81 AI giải, cần GV kiểm), tổng chi phí LLM < $0,08. Giao #11 (review tool) và #22 (chat widget) cho Codex. Antigravity đang lỗi 403 trên 9router.
- **2026-12-08 (5)** — Merge #20 (#5 OCR). Cài Docker lên D, bật Postgres, migrate. Giao song song #6 và #8 cho Codex (2 worktree).
- **2026-12-08 (4)** — Merge #18 (#4) và #19 (#17, đa provider; review 2 vòng: sửa lượt assistant `output_text`, batch failed, `batch_cleanup`). Claude chép 21 trang gold nháp Chương I cho #13. Bắt đầu #5.
- **2026-12-08** — Chốt kế hoạch tổng thể; khởi tạo repo với tài liệu thiết kế, `AGENTS.md`, template issue/PR, tracker. Tiếp theo: tạo labels/milestones/issues M0–M1 khi `gh` đã đăng nhập.
- **2026-12-08 (3)** — Codex hoàn thành #1, mở PR #14 (22 file, Moodle 4.5.17, pgvector pg16, uv). Review: đạt, không lỗi chặn. Máy local thiếu `uv` trên PATH nên reviewer chưa chạy lại test.
- **2026-12-08 (2)** — Đã tạo labels, 7 milestones, issues #1–#13. Khảo sát PDF `toan9-t1`, cập nhật spec content pipeline theo cấu trúc sách KNTT; tạo `data/raw/books.yaml` (local). Tiếp theo: giao #1 cho Codex.
