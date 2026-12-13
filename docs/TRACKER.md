# TRACKER — Tiến độ dự án

_Cập nhật lần cuối: 2026-12-09 · người cập nhật: Claude_

## 1. Tổng quan milestone

| Milestone | Mục tiêu | Issues | Trạng thái | % |
|---|---|---|---|---|
| M0 – Hạ tầng | Repo, Docker, CI, khung agent-service + `llm.py` | #1–#3 | ✅ Done | 100% |
| M1 – Content pipeline | PDF scan → bài, KC, câu hỏi; review; export; đa provider | #4–#13, #17 | ✅ Done (Chương I `toan9-t1` chạy thật end-to-end) | 100% |
| M2 – Moodle & plugin | Plugin, widget, importer, tiếng Việt + `make demo` | #21, #22, #36, #46 | #21, #22, #36 xong (+ fix #42); #46 đang làm | 80% |
| M3 – RAG & Memory | Ingest, retrieve, chất lượng RAG, memory học sinh | #23, #24, #39, #44 | #23, #24 xong; #39, #44 chưa làm | 50% |
| M4 – Tutor | Tutor core, guardrails đầy đủ, eval Tutor | #37, #43 | #37 xong (demo chạy); #43 đang làm | 60% |
| M5 – Thống kê & thông báo | Workflow 14 bước, Email/Telegram | #45 | Chưa làm | 0% |
| M6 – Video | Chờ quyết định cách sản xuất | – | Hoãn | – |

**Demo end-to-end (2026-12-09):** học sinh đăng nhập Moodle (Docker, `http://localhost`) → đọc Chương I → hỏi Tutor (RAG bge-m3 + `gpt-6-luna`) → làm quiz, Tutor từ chối lộ đáp án (kiểm tra phía Moodle) và gợi ý từng bước.

## 2. Đang làm / chờ review
| Issue | Người làm | PR | Trạng thái | Ghi chú |
|---|---|---|---|---|
| #46 Moodle tiếng Việt + `make demo` | Codex (`LMS-wt46`) | – | In progress | Đưa cấu hình demo đã kiểm thật vào compose chính |
| #43 Tutor guardrails G1/G2/G4/G5 | Codex (`LMS-wt43`) | – | In progress | Rate limit, PII redact, input/output guard, logging |
| #44 Memory + kc_mastery | – | – | Chờ #43 | |
| #45 Agent thống kê (M5) | – | – | Chờ #43, #44 | |
| #39 Chất lượng RAG | – | – | Chờ Antigravity (403) hoặc Codex | Khử trùng chunk, anchor lời giải |

Đã merge hôm 2026-12-08/09: #14–#16, #18–#20, #25–#35, #38, #40–#42 (xem lịch sử GitHub).

## 3. Bị chặn / chờ người dùng
| Việc | Chờ ai | Từ ngày |
|---|---|---|
| Giáo viên xác nhận lại Chương I (đang là "AI duyệt – cần GV xác nhận") trước khi dùng cho học sinh thật | Giáo viên | 2026-12-09 |
| Antigravity trên 9router trả HTTP 403 (có thể tài khoản bị hạn chế); hiện chỉ dùng Codex | Người dùng | 2026-12-08 |
| Bổ sung ~9 trang gold (ngoài Chương I) cho đủ 30 trang eval OCR (#13) | Claude chép → GV duyệt | 2026-12-08 |
| Chọn cách đưa demo lên mạng (VPS hay tunnel) nếu cần cho người khác xem | Người dùng | 2026-12-09 |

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
- **2026-12-13 (10)** — Đổi nguồn nội dung sang cặp tài liệu `ontap-lt` (lý thuyết, 29 tr) + `ontap-bt` (bài tập, 43 tr). Gỡ toàn bộ SGK cũ khỏi Moodle và RAG; tạo course TOAN-ONTAP. Merge #48 (#47 cặp tài liệu), #49 (#43 guardrails), #52 (#51 phân loại chấm), #53 (#50 judge + lời giải đáng tin), #55 (#54 kiểm chéo tự luận, tách ý, sửa LaTeX). Đã import đợt 1 (29 bài, 196 câu). Chạy thật #54: 780 ý, auto 63%, kiểm chéo khớp 95%/91%, 0 lỗi ký tự. Chốt phát hiện: #56 (bản duyệt cũ + importer không cập nhật), #57 (ID ý con Q001a). Vai trò: Codex làm, Claude lập kế hoạch + chốt kiểm soát. Gemini (Antigravity) mất kết nối.
- **2026-12-09 (9)** — Merge #12/#38, #37/#40, #36/#41, #42. Chạy demo end-to-end trên Docker: Moodle 4.5 + plugin + import Chương I (5 Book/21 chương/5 quiz/97 câu) + RAG (157 chunk) + Tutor. Chạy thật tìm ra 3 lỗi test không bắt được (section cache, Moodle chỉ trả lời `wwwroot`, quiz thiếu trong lesson_map) — đã sửa. Tạo #43–#46; giao #43, #46 cho Codex.
- **2026-12-09 (8)** — Theo yêu cầu người dùng, Claude duyệt Chương I qua API review store (người duyệt ghi `Claude (AI) - cần GV xác nhận`): 21 trang (sửa 4 lỗi OCR do QA tìm), 5 cây bài, 3 bộ KC, 97 câu hỏi (tự giải lại toàn bộ 81 câu AI; sửa 1 đáp án sai C1.L1.Q004 và 1 lỗi ký tự `rac` C1.L3.Q002). Cả 5 đơn vị sẵn sàng export. Backup DB trước khi duyệt ở `data/review/review.backup-*.sqlite`.
- **2026-12-09 (7)** — Claude tự review + merge theo yêu cầu người dùng: #24/#33 (RAG retrieve, 0 lời giải lọt), #22/#34 (chat widget, PHPUnit 58 test), #11/#35 (review tool, đã chạy thật và chụp màn hình, guardrail «Đã kiểm đáp án» chặn trên UI). Mở review tool trên Chương I thật cho giáo viên. Giao #12 export cho Codex.
- **2026-12-08 (6)** — Merge #6/#25, #13/#26, #23/#27, #8/#28, #7/#29, #21/#30, #9/#31, #10/#32. Chương I chạy thật end-to-end: 22 trang OCR, 12 hình, cây 5 đơn vị bài, 13 KC, 97 câu hỏi (81 AI giải, cần GV kiểm), tổng chi phí LLM < $0,08. Giao #11 (review tool) và #22 (chat widget) cho Codex. Antigravity đang lỗi 403 trên 9router.
- **2026-12-08 (5)** — Merge #20 (#5 OCR). Cài Docker lên D, bật Postgres, migrate. Giao song song #6 và #8 cho Codex (2 worktree).
- **2026-12-08 (4)** — Merge #18 (#4) và #19 (#17, đa provider; review 2 vòng: sửa lượt assistant `output_text`, batch failed, `batch_cleanup`). Claude chép 21 trang gold nháp Chương I cho #13. Bắt đầu #5.
- **2026-12-08** — Chốt kế hoạch tổng thể; khởi tạo repo với tài liệu thiết kế, `AGENTS.md`, template issue/PR, tracker. Tiếp theo: tạo labels/milestones/issues M0–M1 khi `gh` đã đăng nhập.
- **2026-12-08 (3)** — Codex hoàn thành #1, mở PR #14 (22 file, Moodle 4.5.17, pgvector pg16, uv). Review: đạt, không lỗi chặn. Máy local thiếu `uv` trên PATH nên reviewer chưa chạy lại test.
- **2026-12-08 (2)** — Đã tạo labels, 7 milestones, issues #1–#13. Khảo sát PDF `toan9-t1`, cập nhật spec content pipeline theo cấu trúc sách KNTT; tạo `data/raw/books.yaml` (local). Tiếp theo: giao #1 cho Codex.
