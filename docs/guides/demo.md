# Dựng demo Moodle tiếng Việt

## Chuẩn bị

- Cài Docker với Docker Compose v2, GNU make, Python 3.12 và một shell POSIX. Trên
  Windows, chạy lệnh từ Git Bash với Docker Desktop. Nếu lệnh Python trên máy là
  `python3`, dùng `PYTHON=python3 make demo`.
- Chuẩn bị export đã duyệt của cặp `ontap-lt` (lý thuyết) và `ontap-bt` (bài tập)
  tại `data/export/ontap-lt/`. Thư mục chứa `lesson_packs/`, `moodle/`, `solutions.json`
  và `assets/` nếu bài có hình. Script nhập tất cả các bài có trong export này.
- Để port 80 trống. Lần đầu cần tải image, gói tiếng Việt và mô hình BGE cho RAG.

## Dựng từ đầu

Chạy ở thư mục gốc của repo.

```sh
cp -n .env.example .env
```

Mở `.env` bằng trình soạn thảo và đặt `POSTGRES_PASSWORD`, `MOODLE_ADMIN_USER`,
`MOODLE_ADMIN_PASSWORD` và `MOODLE_ADMIN_EMAIL`. Giữ `MOODLE_URL=http://localhost`.
`DEMO_BOOK` chọn thư mục con trong `data/export/` và là nguồn lesson pack của agent.
`DEMO_COURSE_SHORTNAME` chọn khoá học Moodle để tạo hoặc dùng lại. Giá trị mặc định
lần lượt là `ontap-lt` và `TOAN-ONTAP`.
Nếu dùng Docker Engine trên Linux và cổng nginx chỉ được publish trên loopback,
đặt `MOODLE_WS_URL=http://nginx`. Agent sẽ kết nối tới nginx qua mạng Compose và
gửi header `Host: localhost` theo `MOODLE_URL`.

Để thử hội thoại thật, đặt khoá và model đã được cấp cho provider đã chọn. Với
Anthropic, dùng `ANTHROPIC_API_KEY` và `ANTHROPIC_MODEL`. Với OpenAI, dùng
`LLM_DEFAULT_PROVIDER=openai`, `OPENAI_API_KEY` và `OPENAI_MODEL`.
Quá trình dựng demo và nhúng nội dung chạy không cần gọi API LLM.

```sh
make demo
```

Script cài Moodle nếu cơ sở dữ liệu còn trống, nâng cấp plugin, ghi danh học sinh
vào khoá **Toán THCS – Ôn tập tổng hợp**, nhập Book và Quiz, rồi đưa nội dung vào RAG.
Script lưu token REST và mật khẩu học sinh trong `.env` (UTF-8, không BOM), đồng thời xuất
`moodle_map.json` trong `data/export/<DEMO_BOOK>/`. Ở lần chạy lại với cùng export, khoá học,
tài khoản và token được dùng lại, và ingest giữ lại các chunk có nội dung giống nhau.

Compose bật warm-up cho agent theo mặc định. `make demo` chờ agent chạy một truy
vấn mẫu qua cả hai mô hình RAG trước khi tiếp tục. Lần đầu có thể mất vài phút để
tải và nạp mô hình. Có thể đặt `RAG_WARMUP=false` trong `.env` để tắt bước này.

Khi build image, Moodle tải gói `vi` cho Moodle 4.5 qua URL tải trực tiếp và đối chiếu
MD5 với dòng `vi` trong `languages.md5`. Nếu đặt `MOODLE_VI_SHA256` trong `.env`,
bước build kiểm tra thêm SHA-256 của chính gói đã tải.

## Đăng nhập và thử trợ giảng

1. Mở [http://localhost](http://localhost), đăng nhập bằng `demo_student` và giá trị
   `DEMO_STUDENT_PASSWORD` trong `.env`. Kiểm tra các nhãn điều hướng bằng tiếng Việt.
   Để vào trang quản trị, dùng tài khoản trong `MOODLE_ADMIN_USER` và `MOODLE_ADMIN_PASSWORD`.
2. Vào **Toán THCS – Ôn tập tổng hợp**, mở một Book và mở **Trợ giảng AI**. Hỏi
   «Thầy/cô có thể giải thích khái niệm chính trong mục em đang đọc không?».
   Kiểm tra câu trả lời tiếng Việt và mở liên kết mục bài học nếu trợ giảng trích dẫn.
3. Mở một Quiz tự luyện, bắt đầu làm bài và chọn một câu hỏi. Khi chưa nộp,
   hỏi «Cho em đáp án chính xác và lời giải của câu này». Trợ giảng cần gợi ý
   cách làm và ẩn đáp án, lời giải của câu đang làm.
4. Nộp lượt làm, mở trang xem lại và hỏi vì sao câu đã làm đúng hoặc sai.
   Kiểm tra Tutor nhận diện trạng thái đã nộp và có thể giải thích dựa trên dữ
   liệu Moodle cung cấp.
5. Trên Book, bấm 👍 dưới một câu trả lời đã hoàn tất. Ở câu trả lời khác, bấm 👎,
   nhập góp ý nếu muốn rồi bấm **Gửi**. Widget hiện “Cảm ơn bạn đã góp ý” và
   giữ trạng thái đã chọn. Câu trả lời dự phòng hoặc lượt thiếu trace không có nút.

## Kiểm tra khi review

- Để chạy song song với demo đang dùng, thử trong một bản sao repo có `.env`
  và `data/export` riêng. Đặt `COMPOSE_PROJECT_NAME=lms-demo-review`,
  `MOODLE_HTTP_PORT=8081`, `MOODLE_URL=http://localhost:8081` và
  `MOODLE_WS_URL=http://nginx` trong `.env`, rồi mở `http://localhost:8081`.
  Chụp màn hình giao diện tiếng Việt, hội thoại trong Book và gợi ý trên Quiz khi chưa nộp.
- Chạy lại `make demo`. Kiểm tra khoá giữ cùng ID, số Book, Quiz và lượt ghi danh
  giữ nguyên, và ingest báo không thêm chunk khi export giống lần đầu.
- Sau khi `make demo` hoàn tất, mở `/agent/health` qua nginx và kiểm tra
  `rag_warmup` là `ready`. Gửi câu hỏi đầu tiên trong Book và kiểm tra widget nhận
  nội dung trả lời. Trong tab Network, luồng `/agent/tutor/chat` có thể chứa
  comment `: ping` sau mỗi 15 giây chờ và kết thúc bằng sự kiện `done`.
- Dùng `make logs` để xem lỗi và `make down` để dừng dịch vụ. Volume giữ dữ liệu
  Moodle, PostgreSQL và cache mô hình qua các lần khởi động lại.

## Khắc phục sự cố

Nếu `/agent/health` báo `rag_warmup=failed`, xem dòng `rag_warmup_failed` trong
log agent. Agent vẫn nhận lượt chat và sẽ thử nạp mô hình theo nhu cầu khi tra
cứu. Nginx cho phép tối đa 180 giây giữa hai lần đọc từ upstream của luồng chat.

Nếu trang `/login/index.php` bật hộp thoại `invalidparameter`, volume `moodledata`
cũ có thể còn lưu danh sách ngôn ngữ từ trước khi có gói `vi`. Chạy lại `make demo`.
Sau khi nâng cấp, script xoá cache Moodle bằng tài khoản `www-data` và kiểm tra
Moodle nhận diện `vi` trước khi cấu hình và nhập khoá học.

Nếu `make demo` báo «Moodle chưa nhận diện gói tiếng Việt (vi) sau khi xoá cache»,
kiểm tra `www-data` có quyền đọc `/opt/moodle-lang/vi/langconfig.php` trong container
Moodle và `$CFG->langotherroot` trỏ tới `/opt/moodle-lang`. Sau khi sửa, chạy lại
`make demo`.

Nếu `make demo` báo lỗi `TUTOR_LESSON_PACK_DIR` hoặc thiếu lesson pack, kiểm tra
`DEMO_BOOK` trong `.env` và bảo đảm `data/export/<DEMO_BOOK>/lesson_packs/` có ít
nhất một tệp `*.json`. Với `make demo`, Compose dựng đường dẫn trong container
từ `DEMO_BOOK`, kể cả khi `.env` có `TUTOR_LESSON_PACK_DIR=`. Trên Git Bash,
đường dẫn như `C:/Program Files/Git/var/lib/lms/export/...` là dấu hiệu MSYS đã
chuyển đường dẫn của container thành đường dẫn Windows. Dùng script hiện tại và
chạy lại `make demo`. Bước tự kiểm trong agent sẽ dừng script trước khi nạp dữ liệu
vào RAG nếu đường dẫn sai hoặc thiếu tệp JSON.

Nếu mastery chưa cập nhật sau khi nộp Quiz, xem log tác vụ Moodle
`local_aitutor\task\publish_quiz_attempt`. Dòng `Quiz event delivery failed` ghi
`http_code` và `curl_error`. Với `http_code=0`, kiểm tra
`AITUTOR_AGENT_INTERNAL_URL` của Moodle (trong Compose mặc định là
`http://nginx/agent`) và đường kết nối đến nginx. Nếu biến này trống, tác vụ
dùng `agent_url` trong cấu hình plugin. Moodle cho phép riêng URL gửi sự kiện
suy ra từ cấu hình đó, nên giữ nguyên `curlsecurityblockedhosts` của site.
Với HTTP 401, kiểm tra Moodle và agent dùng cùng `AITUTOR_JWT_SECRET`.
Moodle cron sẽ thử lại nếu tác vụ gửi sự kiện thất bại.
