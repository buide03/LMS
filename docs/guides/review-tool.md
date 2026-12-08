# Duyệt bài học và câu hỏi

## Mở công cụ

Mở cửa sổ dòng lệnh trong thư mục LMS. Chạy hai lệnh sau. Lệnh đầu chỉ cần chạy khi cài công cụ lần đầu.

```text
uv sync --group review
uv run lms-content review
```

Mở địa chỉ http://127.0.0.1:8501 trong trình duyệt. Chọn sách và nhập tên của bạn ở thanh bên. Tên được dùng cho các lần duyệt trong phiên này.

## Duyệt nội dung

- **Tổng quan** cho biết mỗi chương có bao nhiêu bài sẵn sàng xuất bản. Bấm vào tên bài để xem lý do còn chờ.
- **Trang** đặt ảnh gốc bên trái và bản nhận dạng chữ bên phải. Các trang có nhiều lỗi được xếp lên đầu. Mở **Sửa khối** để sửa chữ, công thức hoặc loại nội dung.
- **Cấu trúc** cho sửa tên bài, tên mục và số trang PDF đầu hoặc cuối bài. Chọn **Gộp hai mục liền nhau** hoặc **Tách một mục** nếu cần. Kiểm tra lại mục liên quan trong màn **KC** sau khi gộp hoặc tách.
- **KC** liệt kê các thành phần kiến thức của bài. Chọn một mã để sửa hoặc xoá. Chọn **Thêm KC** để nhập mục mới.
- **Câu hỏi** cho lọc theo bài, nguồn đáp án hoặc yêu cầu kiểm tra. Bạn có thể sửa đề, đáp án, lời giải, mã KC và độ khó. Với đáp án do AI tạo hoặc câu được đánh dấu cần kiểm tra, hãy tự đối chiếu đáp án rồi tích **Đã kiểm đáp án** trước khi bấm **Duyệt**.

Chọn **Lưu nháp** để quay lại sửa, **Duyệt** khi nội dung đã đạt hoặc **Từ chối** kèm ghi chú nếu cần sửa lại. Đóng công cụ bằng `Ctrl+C` trong cửa sổ dòng lệnh.
