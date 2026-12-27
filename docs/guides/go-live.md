# Triển khai LMS production trên VPS

## 1. Chuẩn bị VPS và DNS

1. Chọn VPS Ubuntu 24.04 LTS, 8 vCPU, 16–32 GB RAM. Để đủ chỗ cho image Docker,
   cache mô hình RAG, dữ liệu và 14 bản sao lưu đầy đủ. Dùng SSD và giữ một phiên
   SSH mở khi bật tường lửa.
2. Tạo bản ghi DNS `A` cho tên miền LMS trỏ vào IPv4 của VPS. Nếu có bản ghi
   `AAAA`, kiểm tra IPv6 đến chính VPS đó. Mở TCP 22, 80 và 443 trên tường lửa
   của nhà cung cấp. Dùng SSH bằng khoá trên cổng 22. Để DNS trỏ trực tiếp tới VPS
   khi Caddy cấp chứng chỉ.
3. Checkout revision đã duyệt vào thư mục cố định do quản trị viên kiểm soát,
   chẳng hạn `/opt/lms`. Dùng checkout và volume riêng cho production. Chuyển
   export đã duyệt qua SSH vào `data/export/ontap-lt/`, gồm `lesson_packs/`,
   `moodle/`, `solutions.json` và `assets/` nếu có. Sửa `LMS_BOOK` khi dùng
   tên thư mục khác.

## 2. Cấu hình và bootstrap

Chạy các lệnh trên VPS từ thư mục gốc của repo.

```sh
sudo bash infra/prod/bootstrap.sh --init-env
sudoedit .env
```

- Đặt `LMS_DOMAIN` thành tên miền viết thường, ví dụ `lms.example.org`.
  Điền `ACME_EMAIL` và `MOODLE_ADMIN_EMAIL`. Chọn mã khoá qua `LMS_COURSE_SHORTNAME`,
  mặc định `TOAN-ONTAP`.
- Điền `ANALYTICS_ADMIN_EMAIL` trong `.env` để nhận cảnh báo guardrail. Khi bỏ trống,
  bootstrap in cảnh báo và vẫn cài timer dọn trace.
- Với OpenAI, điền `OPENAI_API_KEY` và `OPENAI_MODEL` đã được cấp. Với Anthropic,
  đặt `LLM_DEFAULT_PROVIDER=anthropic`, điền `ANTHROPIC_API_KEY` và chọn model
  qua `ANTHROPIC_MODEL` nếu cần. Có thể dùng `LLM_PROVIDER_BY_TASK` nếu khoá của
  các provider tương ứng đã sẵn sàng. Đặt hạn mức chi tiêu tại provider và điều
  chỉnh `TUTOR_DAILY_TOKEN_BUDGET` theo kế hoạch buổi học.
- Với SMTP, điền `SMTP_HOSTS` dạng `smtp.example.org:587`, `SMTP_SECURITY=tls`
  (hoặc `ssl` cho TLS ngầm định), `SMTP_FROM` là địa chỉ gửi đã xác minh và
  `SMTP_USER` / `SMTP_PASSWORD` nếu relay yêu cầu xác thực. Để trống
  `SMTP_HOSTS` khi chưa bật gửi mail. Đặt các giá trị literal có ký tự đặc biệt
  trong cặp nháy đơn theo cú pháp Compose dotenv.
- Giữ `.env` ở quyền `600`. Bootstrap sinh mật khẩu PostgreSQL, mật khẩu quản
  trị Moodle và JWT khi còn thiếu. Moodle tự cấp `MOODLE_WS_TOKEN` cho dịch vụ
  REST giới hạn quyền. Lưu bản `.env` riêng trong kho bí mật để dựng lại VPS.

```sh
sudo bash infra/prod/bootstrap.sh
sudo bash infra/prod/compose.sh ps
```

Bootstrap cài Docker và UFW, cho phép 22/80/443, tạo swap 4 GB nếu VPS chưa có
swap, cài hoặc nâng cấp Moodle, nhập khoá bằng importer hiện có, chạy Alembic
và ingest RAG. Caddy mở cổng sau khi Moodle, cron và agent khởi động. Lần đầu
cần thời gian để build image, tải gói `vi` và mô hình RAG. Image agent dùng
PyTorch CPU-only. Khi chỉ sửa `src/`, Docker có thể dùng lại lớp đã cài nhóm
`rag` nếu cache build còn sẵn.

Bootstrap bật timer `lms-guard-alerts@` mỗi 15 phút. Xem lịch và kết quả từng lần chạy.

```sh
sudo systemctl list-timers 'lms-guard-alerts@*'
sudo journalctl -u 'lms-guard-alerts@*'
```

Timer chạy `trace prune` trước khi gửi cảnh báo. Khi bước gửi lỗi, journal ghi
kết quả dọn trace và lỗi gửi. Nếu bổ sung địa chỉ email sau khi triển khai,
chạy `sudo bash infra/prod/compose.sh up -d --wait agent` để áp dụng cấu hình.

Các ngưỡng trong `.env` áp dụng theo ngày Việt Nam.

| Biến | Mặc định | Tác dụng |
|---|---:|---|
| `TRACE_AGENT_ERROR_RATE` | `0.2` | Cảnh báo khi tỉ lệ lỗi agent đạt 20%. |
| `TRACE_AGENT_MIN_RUNS` | `5` | Số lượt có trace tối thiểu để xét tỉ lệ lỗi. |
| `TRACE_DAILY_COST_ALERT_USD` | `0` | Cảnh báo khi tổng USD trong `llm_usage` vượt ngưỡng. Đặt 0 để tắt. Cấu hình `LLM_PRICING` để tính chi phí theo provider. |

Xem số lượt và chi phí bằng `sudo bash infra/prod/compose.sh exec -T agent lms-agent trace agents-report --days 7`.

Lên lịch bảo trì trước khi chạy lại bootstrap để cập nhật image hoặc export.
Giữ cùng tên miền, mã khoá và secret đã cấp. Nếu bootstrap dừng giữa chừng,
xử lý lỗi rồi chạy lại từ đầu. Với lỗi token, xác nhận token trong `.env` thuộc
đúng cơ sở dữ liệu và dịch vụ hạn chế quyền của Moodle.

### Phoenix tự host

Bootstrap tạo database `phoenix` và role riêng trên PostgreSQL hiện có. Các secret
`PHOENIX_POSTGRES_PASSWORD`, `PHOENIX_SECRET` và `PHOENIX_DEFAULT_ADMIN_INITIAL_PASSWORD`
được sinh khi thiếu hoặc còn giá trị mẫu. Bootstrap khởi động Phoenix sau khi LMS
sẵn sàng. Nếu Phoenix lỗi, LMS vẫn phục vụ và tiếp tục ghi trace vào Postgres.

1. Mở `https://<LMS_DOMAIN>/phoenix/` và đăng nhập `admin@localhost` bằng mật khẩu
   khởi tạo trong `.env`. Chỉ cấp tài khoản Phoenix cho quản trị viên được phép xem
   trace. Mật khẩu khởi tạo chỉ dùng khi tạo tài khoản hoặc thay mật khẩu mặc định.
2. Tạo **system API key** trong phần cài đặt Phoenix, rồi lưu vào `PHOENIX_API_KEY`
   trong `.env`. Đặt `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://phoenix:6006/v1/traces`.
3. Chạy `sudo bash infra/prod/compose.sh up -d --wait agent` để áp dụng. Gửi một
   lượt Tutor và kiểm tra trace trong project `lms-tutor` ở Phoenix. Các project
   còn lại là `lms-analytics`, `lms-memory`, `lms-content` và `lms-teacher-upload`. Giữ
   `TRACE_CAPTURE_CONTENT=false` để chỉ gửi metadata. Phoenix dọn trace sau 30 ngày
   theo chính sách mặc định của project.

OTLP/HTTP dùng cổng `6006` trong mạng Compose. Caddy chặn đường nhận OTLP từ ngoài,
và Compose không publish cổng `4317` hay `6006`. Kiểm tra `/phoenix/` bằng cửa sổ
ẩn danh để xác nhận yêu cầu đăng nhập, rồi kiểm tra đường nhận trace qua Caddy.

```sh
DOMAIN=lms.example.org
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "https://$DOMAIN/phoenix/v1/traces"
sudo bash infra/prod/compose.sh logs --tail=100 phoenix phoenix-db-init
```

Đường nhận trace qua Caddy phải trả `404`. Khi cần tắt export, để trống
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` và tạo lại container agent bằng lệnh ở bước 3.

Khi chủ động gửi kết quả eval tổng hợp vào Phoenix production, đặt
`PHOENIX_BASE_URL=https://<LMS_DOMAIN>/phoenix` và dùng lại `PHOENIX_API_KEY`
của bước 2 trong môi trường chạy eval. Xem
[cách chạy eval với Phoenix](../design/06-evals.md#gửi-kết-quả-lên-phoenix).

## 3. Kiểm tra từ mạng bên ngoài

```sh
DOMAIN=lms.example.org
curl -fsSI "http://$DOMAIN"
curl -fsSI "https://$DOMAIN/login/index.php"
curl -fsS "https://$DOMAIN/agent/health"
curl -sS -o /dev/null -w '%{http_code}\n' "https://$DOMAIN/webservice/rest/server.php"
curl -sS -o /dev/null -w '%{http_code}\n' "https://$DOMAIN/agent/events/quiz_attempt"
```

HTTP phải chuyển sang HTTPS trên cùng tên miền. Trình duyệt phải chấp nhận chứng
chỉ. Health phải báo `status=ok`, `db=ok`, `redis=ok` và `rag_warmup=ready`
khi bật warm-up. Hai endpoint nội bộ phải trả `404` qua Caddy.

Caddy xử lý TLS, giữ `Host` của Moodle và chuyển ngay từng phần của SSE
`/agent/tutor/chat` với timeout đọc upstream 180 giây. Moodle dùng `wwwroot`
HTTPS và `sslproxy=true`. Agent gửi REST qua `http://moodle` với header
`Host` của tên miền công khai. Moodle cron gửi sự kiện đã ký tới
`http://agent:8000/events/quiz_attempt` qua mạng Docker.

Kiểm tra **Quản trị hệ thống** bằng tài khoản quản trị được cấp. Xác nhận cache
ứng dụng mặc định là `lmsredis`, cron đã chạy gần đây, và cấu hình bảo mật đã
bật yêu cầu đăng nhập, khoá tự đăng ký, khoá khách và chính sách mật khẩu.
Xác nhận ngôn ngữ mặc định là tiếng Việt (`vi`) và cả múi giờ site lẫn múi giờ
cho mọi tài khoản đều là `Asia/Ho_Chi_Minh` (UTC+7). Các mốc giờ Moodle hiển
thị cho giáo viên và học sinh, gồm giờ trên thông báo chuyển tiếp cho giáo
viên, cần khớp giờ Việt Nam.
Nếu bật SMTP, gửi email thử từ trang cấu hình thư đi của Moodle tới hộp thư
quản trị.

## 4. Cấp tài khoản và chạy thử

Mật khẩu tự đặt phải có ít nhất 8 ký tự, gồm ít nhất một chữ thường và một
chữ số. Chữ hoa và ký tự đặc biệt là tuỳ chọn để học sinh THCS có thể tự đổi
mật khẩu ở lần đăng nhập đầu. Để bù cho yêu cầu ít phức tạp hơn, Moodle khoá
tài khoản 30 phút sau 10 lần đăng nhập sai trong cửa sổ theo dõi 30 phút,
giới hạn số lần dò mật khẩu qua trang đăng nhập.

Script sinh mật khẩu tạm ngẫu nhiên dài 16 ký tự bằng chữ thường và chữ số,
bỏ các ký tự dễ nhầm như `0/O` và `1/l/I`. Moodle yêu cầu đổi mật khẩu tạm
khi đăng nhập lần đầu.

Đặt roster UTF-8 (có hoặc không có BOM) ở thư mục riêng. Chuẩn bị CSV giáo
viên tương tự. Nếu có email thật, thêm cột `email`. Với giáo viên,
nên dùng email công việc để có thể đặt lại mật khẩu qua SMTP.

```csv
họ,tên,lớp
Nguyễn Văn,An,8A
Phạm Thị,Bình,8B
```

```sh
sudo install -d -m 0700 data/private
sudo bash infra/prod/accounts.sh student TOAN-ONTAP data/private/hoc-sinh.csv data/private/tai-khoan-hs.csv
sudo bash infra/prod/accounts.sh teacher TOAN-ONTAP data/private/giao-vien.csv data/private/tai-khoan-gv.csv
sudo stat -c '%a %n' data/private/tai-khoan-*.csv
```

Đầu ra có quyền `600`. Chuyển thông tin từng tài khoản qua kênh riêng đã được
nhà trường duyệt. Tài khoản có email giữ chỗ cần nhờ quản trị viên đặt lại mật
khẩu khi quên. Dùng cùng CSV và đường dẫn đầu ra nếu phải chạy lại, kể cả sau
khi lệnh bị gián đoạn. Giữ tệp `.pending` riêng tư cho đến khi chạy lại thành
công. Ô trống ở cột mật khẩu tạm nghĩa là mật khẩu tạm hiện có không còn
dùng được hoặc bản nhập không có mật khẩu ban đầu. Chỉnh tên, lớp hoặc tài
khoản đã tồn tại qua Moodle. Cùng họ, tên và lớp được phân biệt theo số lần
xuất hiện trong CSV. Với trường hợp trùng hoàn toàn, giữ nguyên thứ tự và
đối chiếu username đã cấp trước khi cập nhật roster.

1. Dùng một tài khoản thử do script tạo, đăng nhập từ mạng gia đình hoặc 4G
   và đặt mật khẩu mới 8 ký tự chỉ gồm chữ thường và chữ số khi Moodle yêu
   cầu. Xác nhận tài khoản vào đúng khoá.
   Mở cửa sổ riêng tư để kiểm tra không có lựa chọn khách hoặc tự đăng ký.
2. Mở một Book, đặt câu hỏi về mục đang đọc và kiểm tra trích dẫn mở đúng mục.
   Trong Network, kiểm tra `/agent/tutor/chat` đi qua HTTPS, nhận nội dung
   trước sự kiện `done` và có `X-Trace-Id`. Trong trace, span `moodle.ws`
   phải thành công. Đây là phép thử chiều agent gọi Moodle qua REST.
3. Bắt đầu Quiz và hỏi đáp án của câu đang làm. Xác nhận Tutor chỉ đưa gợi ý.
   Nộp bài, kiểm tra trang xem lại và hỏi vì sao bài làm đúng hoặc sai.
   Trong Moodle, kiểm tra tác vụ `local_aitutor\task\publish_quiz_attempt` đã chạy.
   Log agent phải có phản hồi 2xx từ `POST /events/quiz_attempt`. Đây là phép
   thử chiều Moodle gọi agent.
4. Đăng nhập bằng tài khoản giáo viên, mở mục **Thống kê kết quả học sinh** trong điều hướng khoá học (`/local/aitutor/reports.php?id=<course_id>`) để kiểm tra bảng thống kê từng học sinh (đọc lý thuyết, bài tập tự luyện, điểm bài kiểm tra tổng hợp cuối giờ, số lượt hỏi Trợ giảng AI, mức độ nắm vững KC và nút tải CSV).
   Để tạo đề kiểm tra tổng hợp cuối buổi học (tự động khoá Trợ giảng AI khi học sinh đang thi), chạy:
   ```sh
   sudo bash infra/prod/compose.sh exec -T --user www-data moodle \
     php /var/www/html/local/aitutor/cli/create_exam.php \
     --courseid=COURSE_ID --name="Kiểm tra tổng hợp cuối buổi" --per-chapter=2 --timelimit=20
   ```
   Thử vài lượt Tutor đồng thời bằng tài khoản thử và quan sát thời gian phản
   hồi, RAM, CPU và mức dùng API.

### Giám sát agent trong Moodle

Quản trị viên site mở **Quản trị hệ thống → Plugin → Plugin cục bộ → Giám sát agent**.
Trang hiển thị số liệu hôm nay, hoạt động agent, chất lượng Tutor và cảnh báo gần đây.
Chọn 1, 7 hoặc 30 ngày để xem các bảng theo giờ Việt Nam.

Trong **Quản trị hệ thống → Plugin → Plugin cục bộ → Trợ giảng AI**, đặt **URL Phoenix**
(`local_aitutor/phoenix_url`) thành URL đầy đủ mà trình duyệt quản trị viên mở được,
ví dụ `https://<LMS_DOMAIN>/phoenix/` trên VPS hoặc `http://127.0.0.1:6006` trên máy local.
Để trống để ẩn nút **Mở Phoenix**. Sau khi triển khai, tải trang monitor để kiểm tra
kết nối từ Moodle tới `AITUTOR_AGENT_INTERNAL_URL` với khoá JWT dùng chung.

## 5. Sao lưu và diễn tập khôi phục

Timer chạy mỗi đêm lúc 02:30 giờ Việt Nam. Trong lúc chụp nhất quán PostgreSQL,
`moodledata` và `data/export`, script tạm dừng Caddy, Moodle, cron và agent.
Các dịch vụ đang chạy được khởi động lại sau khi chụp. Bản sao được công bố
sau khi kiểm tra dump, tar và SHA-256. Thư mục `data/backups/` giữ 14 bản
gần nhất.

```sh
instance=$(systemd-escape --path "$PWD")
sudo systemctl list-timers "lms-backup@$instance.timer"
sudo systemctl start "lms-backup@$instance.service"
sudo journalctl -u "lms-backup@$instance.service" -n 30 --no-pager
sudo ls -lt data/backups
```

Sao chép một bản đã xác minh ra kho lưu trữ ngoài VPS có mã hoá và giới hạn
quyền đọc. Giữ bản `.env` riêng, cùng revision dùng khi tạo backup. Bản sao
có dữ liệu học sinh. Diễn tập trên VPS cô lập với dữ liệu thử, dùng checkout
cùng revision và secret tương ứng. Nếu dùng tên miền thử, sửa `LMS_DOMAIN`
và `ACME_EMAIL` trong `.env` của VPS thử và để trống `SMTP_HOSTS`.

```sh
SNAPSHOT=data/backups/20261216T193000123456Z # thay bằng tên bản sao thực tế
sudo bash infra/prod/backup.sh verify "$SNAPSHOT"
# Trên VPS mới, chuẩn bị Docker Compose rồi build image trước khi restore.
sudo bash infra/prod/compose.sh build moodle agent
sudo bash infra/prod/backup.sh restore --replace "$SNAPSHOT"
```

`restore --replace` thay thế database, `moodledata` và `data/export` của
stack đích. Lệnh đọc toàn bộ dump bằng công cụ PostgreSQL trước khi dừng
dịch vụ, xoá phiên Moodle trong Redis và purge cache sau khi nạp dữ liệu.
Người dùng phải đăng nhập lại. Nếu đổi tên miền khi diễn tập, đặt lại URL
agent thành `https://<tên-miền-thử>/agent` trong cài đặt plugin **Trợ giảng AI**
trước khi thử Tutor.

Sau khi khôi phục, đối chiếu số người ghi danh, mở một Book, kiểm tra hình
đính kèm, xem lại một Quiz đã nộp và gửi một lượt Tutor. Ghi lại thời điểm
bản sao, thời gian khôi phục và kết quả. Nếu khôi phục lỗi sau khi đã dừng
stack, kiểm tra nguyên nhân rồi chạy lại từ bản sao đã xác minh trong cửa sổ
bảo trì.

## 6. Chẩn đoán và checklist

```sh
sudo bash infra/prod/compose.sh ps
sudo bash infra/prod/compose.sh logs --tail=100 caddy agent moodle moodle-cron
sudo bash infra/prod/compose.sh exec -T agent lms-agent trace list --since 1h
sudo bash infra/prod/compose.sh exec -T agent lms-agent trace show TRACE_ID
```

| Triệu chứng | Kiểm tra |
| --- | --- |
| Chứng chỉ chưa cấp | So khớp DNS A/AAAA, cổng 80/443 và log Caddy. |
| Đăng nhập lặp hoặc cookie lỗi | So khớp tên miền, `MOODLE_URL`, `sslproxy` và cờ Secure của cookie. |
| Tutor lỗi 401 hoặc không đọc được Book/Quiz | Xem trace và kiểm tra JWT chung, token REST, mã khoá và quyền web service. |
| Nộp Quiz mà mastery chưa cập nhật | Xem log tác vụ Moodle, sức khoẻ cron, URL nội bộ của agent và JWT chung. |
| Tutor chậm hoặc warm-up lỗi | Kiểm tra dung lượng ổ, RAM, log agent, tải mô hình và quota provider. |
| Sao lưu lỗi | Xem journal của timer, dung lượng ổ và trạng thái PostgreSQL. Lặp lại backup sau khi xử lý. |

Trước khi phát tài khoản học sinh:

- [ ] SSH bằng khoá. Từ Internet chỉ thấy cổng 22, 80 và 443. PostgreSQL, Redis,
  Apache Moodle và agent không publish cổng riêng.
- [ ] HTTPS hợp lệ từ mạng ngoài. HTTP chuyển hướng HTTPS và cookie Moodle
  có cờ Secure. Hai endpoint nội bộ trả `404` ở cổng công khai.
- [ ] Tắt khách và tự đăng ký. Học sinh mới bị bắt đổi mật khẩu và vào đúng
  khoá. Giáo viên có đúng quyền. Tệp CSV và `.env` có quyền `600`.
- [ ] Giao diện mặc định là tiếng Việt và giờ hiển thị khớp giờ Việt Nam.
  Xác nhận ngưỡng khoá là 10 lần sai, cửa sổ theo dõi và thời gian khoá đều
  là 30 phút.
- [ ] Tutor qua HTTPS trả SSE, đọc được ngữ cảnh và giữ kín đáp án khi đang
  làm Quiz. Cron giao sự kiện nộp Quiz cho agent.
- [ ] Đặt hạn mức API. Theo dõi trace, CPU, RAM và dung lượng đĩa trong buổi đầu.
- [ ] Timer chạy thành công, có bản sao ngoài VPS và đã diễn tập khôi phục
  trên VPS cô lập.
