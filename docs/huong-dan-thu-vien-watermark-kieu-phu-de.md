# Thư viện watermark và kiểu phụ đề

Có từ FrameFlow v1.2.16. Hai mục **Watermark** và **Kiểu phụ đề** nằm trên thanh điều hướng, cạnh kho giọng mẫu.

## Tạo watermark dùng lại

1. Mở **Watermark → Tạo watermark**, đặt tên và chọn chữ hoặc ảnh.
2. Với chữ: nhập nội dung, chọn font riêng nếu cần, cỡ chữ, màu và viền. Với ảnh: chọn PNG, JPEG hoặc WebP.
3. Chỉnh độ mờ, chọn một trong 9 điểm neo, lề ngang/dọc; watermark ảnh có thêm chiều rộng theo phần trăm khung hình.
4. Kiểm tra hai bản xem trước dọc 9:16 và ngang 16:9 rồi **Lưu**.

Điểm neo thích nghi với khung hình lúc xuất. Khi kéo hoặc đổi khung watermark bằng tay trong video, watermark chuyển sang vị trí tự do. Ảnh dùng điểm neo giữ tỉ lệ; ảnh ở vị trí tự do giữ cách co theo khung như trước.

Có thể sửa, đổi tên, nhân bản hoặc xóa watermark trong thư viện. Nếu preset đang dùng mục đó, cần bỏ mục khỏi các preset được liệt kê trước khi xóa.

## Tạo kiểu phụ đề

1. Mở **Kiểu phụ đề → Tạo kiểu phụ đề** và đặt tên.
2. Chỉnh font, cỡ, độ đậm, màu, viền, bóng và nền; nền hỗ trợ chuyển màu và bo góc.
3. Xem câu mẫu trên khung dọc/ngang rồi **Lưu**.

Kiểu phụ đề chỉ chứa phần trình bày. Áp kiểu không dời khung phụ đề, vùng OCR hay vùng che chữ gốc. Cỡ chữ tính theo pixel đầu ra: cùng một cỡ chữ sẽ chiếm tỉ lệ khung nhỏ hơn khi tăng độ phân giải.

## Dùng trong preset

- Mở trình sửa preset, thêm watermark từ thư viện. Thứ tự trong danh sách là thứ tự ghép; có thể bật/tắt từng mục và dùng cùng một watermark nhiều lần.
- Chọn tối đa một kiểu phụ đề từ thư viện. Các thiết lập vị trí vẫn thuộc preset.
- Watermark cũ hiện nhãn **riêng của preset** và vẫn dùng được.

Sửa mục thư viện sẽ cập nhật các preset đang trỏ tới mục đó cho những lần áp dụng hoặc tạo lô tiếp theo. Lô và video đã tạo giữ bản sao đã đóng băng, kể cả tệp ảnh và font; chúng không tự đổi theo thư viện.

## Dùng trong video đang chỉnh

- Trong bảng watermark, chọn **Từ thư viện** để thêm một bản sao vào bản nháp. Chọn một watermark rồi dùng nút lưu vào thư viện để dùng lại ở video khác.
- Trong bảng kiểu chữ, chọn **Áp dụng kiểu từ thư viện**. Mặc định các trường bạn đã tự chỉnh được giữ lại; chọn **Ghi đè tất cả** nếu muốn thay toàn bộ phần trình bày.
- Bấm **Lưu** của video để ghi bản nháp. Undo/redo áp dụng cả phần kiểu và trạng thái trường đã tự chỉnh.
- **Lưu thành preset** giữ được watermark ảnh và font riêng bằng cách đưa các tệp cần thiết vào thư viện. Áp preset thay danh sách watermark và kiểu theo preset như trước.

## Nâng cấp và sao lưu

Ứng dụng tự sao lưu DB hiện có trước khi nâng cấp schema. Bản sao nằm trong thư mục **backups** cạnh tệp DB, tên dạng `<tên DB>.before-v24-<mã>.sqlite3`. Nếu không sao lưu được, ứng dụng dừng nâng cấp để giữ DB cũ.

Nếu cần quay về phiên bản trước: thoát hoàn toàn FrameFlow, chuyển DB hiện tại cùng các tệp `-wal`/`-shm` còn sót sang nơi lưu riêng, khôi phục bản sao trước nâng cấp về đúng tên/vị trí DB ban đầu rồi mở bản app cũ. Không mở trực tiếp DB schema mới bằng bản app cũ. Bản sao chỉ khôi phục dữ liệu tại thời điểm trước nâng cấp.
