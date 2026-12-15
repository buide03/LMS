# Vận hành Analytics

## Thiết lập

Chạy `uv sync --locked` và `uv run --locked alembic upgrade head` từ thư mục gốc LMS. Cập nhật plugin Moodle `local_aitutor` để đăng ký `local_aitutor_get_course_activity` vào dịch vụ nội bộ. Token `MOODLE_WS_TOKEN` cần truy cập dịch vụ này và `local_aitutor_get_enrolled_teachers` với quyền `local/aitutor:manage` ở cấp hệ thống. Bật Standard log store trên Moodle.

Điền `ANALYTICS_ADMIN_EMAIL`, cấu hình PostgreSQL, Redis, Moodle và provider LLM qua các biến môi trường trong `.env.example`. Analytics dùng task `analytics_report`. `MOODLE_URL` là địa chỉ Moodle dùng trong liên kết gửi giáo viên. Nếu web service dùng địa chỉ nội bộ riêng, đặt thêm `MOODLE_WS_URL`.

Khi `SMTP_HOST` để trống, email được ghi dưới dạng `.eml` vào `ANALYTICS_EMAIL_DIR`, mặc định `data/analytics-mail`. Hạn chế quyền đọc thư mục này vì thư `live` có tên học sinh. Khi dùng SMTP, điền `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM` và cấu hình `SMTP_STARTTLS`, `SMTP_USERNAME`, `SMTP_PASSWORD` theo máy chủ. Giá trị mặc định là STARTTLS trên cổng 587.

## Chạy và kiểm tra

```sh
uv run --locked lms-analytics run --course 7 --type daily_digest --mode shadow
uv run --locked lms-analytics run --course 7 --type weekly_report --mode shadow
uv run --locked lms-analytics student --course 7 --student 41 --days 30 --mode shadow
uv run --locked lms-analytics status --run <uuid>
uv run --locked lms-analytics resume --run <uuid>
uv run --locked lms-analytics resume --due
```

Các mốc ngày và giờ dùng múi giờ Việt Nam. `run` mặc định chốt đến hết ngày hôm qua, còn `student` lấy đến thời điểm chạy trong ngày hôm nay. Dùng `--date YYYY-MM-DD` để chọn ngày cụ thể. Snapshot lịch sử dùng trạng thái Moodle và memory hiện có, nên báo cáo chạy lại cho ngày cũ không tái dựng được các trạng thái nguồn từng bị xoá hoặc ghi đè.

Mỗi `(course, run_date, run_type)` có một lượt chạy. Với `student_digest`, chạy lại cho học sinh khác hoặc số ngày khác trong cùng khoá và cùng ngày trả mã `run_key_conflict`. Chọn ngày khác để tạo lượt riêng, hoặc dùng `resume` với UUID của lượt đã tạo để tiếp tục lượt đó.

`shadow` gửi về địa chỉ quản trị, dùng mã học sinh và link khoá học. Sau ít nhất 14 ngày kể từ một lượt `shadow` hoàn tất, có thể lên lịch các lượt mới với `--mode live`. Chạy `shadow` trên course 7 sau khi demo có dữ liệu Tutor để kiểm tra bản văn bản và HTML, số liệu, cảnh báo, người nhận và link Moodle trước khi chuyển chế độ. Với `ANALYTICS_REQUIRE_CRITICAL_APPROVAL=true`, tiếp tục một lượt đang chờ phê duyệt bằng `resume --run <uuid> --approve-critical`.

`resume --due` giao các email đã đến giờ. Hệ thống giới hạn tối đa 5 email báo cáo cho mỗi giáo viên mỗi ngày. Email thông thường được dời qua khung giờ yên lặng từ 21:00 đến 06:00. Lỗi vận chuyển được thử lại sau 1, 5 và 15 phút. Sau khi hết lần thử, kiểm tra nguyên nhân rồi chạy `resume --run <uuid> --retry-failed`. Với `mail_delivery_uncertain`, đối chiếu `Message-ID` trong nhật ký SMTP trước khi xử lý vì máy chủ có thể đã nhận thư. `status` hiển thị lỗi và số lần thử từng dòng outbox. Nếu giáo viên, email, tuỳ chọn hoặc danh sách học sinh thay đổi sau khi dựng báo cáo, bước giao dừng để bảo vệ dữ liệu.

## Lập lịch

Ví dụ với cron chạy theo múi giờ `Asia/Ho_Chi_Minh`. Dùng đường dẫn tuyệt đối trên máy chạy và chọn chế độ phù hợp cho mỗi khoá.

```cron
CRON_TZ=Asia/Ho_Chi_Minh
0 6 * * * cd /srv/lms && /usr/local/bin/uv run --locked lms-analytics run --course 7 --type daily_digest --mode shadow
0 7 * * 1 cd /srv/lms && /usr/local/bin/uv run --locked lms-analytics run --course 7 --type weekly_report --mode shadow
* * * * * cd /srv/lms && /usr/local/bin/uv run --locked lms-analytics resume --due
```

Trên Windows, tạo ba task trong Task Scheduler và đặt thư mục gốc LMS ở ô **Start in**. Chọn đường dẫn tuyệt đối tới `uv.exe` cho **Program/script** và đặt **Add arguments** tương ứng với phần sau `uv` trong từng lệnh. Dùng ba trigger vào 06:00 hằng ngày, 07:00 thứ Hai và lặp mỗi phút. Nếu máy dùng múi giờ khác Việt Nam, đổi giờ trigger theo múi giờ máy. Chọn **Do not start a new instance** khi task đang chạy.

Chạy eval offline bằng `uv run --locked python -m evals.run_evals --suite analytics`. Dùng `--results-dir data/eval` nếu cần lưu JSON kết quả.
Thêm `--analytics-live` để sinh và chấm 20 báo cáo từ dữ liệu giả lập qua LLM, với ngưỡng trung bình 4/5 cho tính hữu ích, trung tính và khả thi của gợi ý. Tuỳ chọn này phát sinh phí API theo provider cấu hình cho `analytics_report` và `eval_judge`.
