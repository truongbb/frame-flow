# Các thay đổi giao diện và hướng dẫn sử dụng công cụ chỉnh sửa

Tài liệu giải thích bằng tiếng Việt; tên nút tiếng Anh được giữ nguyên để đối chiếu với giao diện. “Playhead” là vị trí thời gian hiện tại của video.

Chín vấn đề trong ảnh đã được xử lý:

1. Màn trích xuất phụ đề tận dụng chiều ngang, chia thành cột cài đặt và cột xem trước. Thông báo phụ đề đang được sử dụng nhỏ gọn hơn. Vùng chọn phụ đề giữ đúng tỷ lệ khung hình gốc.
2. Follow playhead có mô tả và chú thích khi rê chuột.
3. Các mục nội dung phụ đề, thời gian và giọng đọc được chia nhóm; nhãn và ô nhập thẳng hàng.
4. Các công cụ lớp phủ có giải thích ngắn. Thanh tốc độ video dài hết chiều ngang nhóm, kèm ô nhập số từ 0.5 đến 2, chẳng hạn 1.3 hoặc 1.5.
5. Các công cụ âm thanh được chia thành nhóm phối âm, giọng đọc, từ điển dịch và căn thời gian giọng đọc. Thanh âm lượng dài hết nhóm.
6. Nhật ký chạy cuộn trong một khung giới hạn chiều cao, có thể chọn bằng bàn phím. Tiêu đề và bộ lọc cảnh báo nằm ngoài khung cuộn.
7. Danh sách dự án hiển thị thành các thẻ nhỏ gọn, bấm vào để mở; số cột thay đổi theo chiều rộng cửa sổ.
8. Các ô cấu hình nhà cung cấp được căn trên, đồng nhất kích thước. Nút Remove provider có viền và màu cảnh báo nhẹ.
9. Projects và Settings có nút mũi tên riêng để thu/mở menu con. Bấm tên mục vẫn đi tới trang tương ứng.

## Công cụ phụ đề

| Nút hoặc trường | Chức năng |
| --- | --- |
| Follow playhead | Tự cuộn danh sách để câu phụ đề đang phát luôn nằm trong tầm nhìn. Không thay đổi câu đang được chọn để chỉnh sửa. |
| Vietnamese | Nội dung bản dịch tiếng Việt, dùng để hiển thị phụ đề đầu ra và tạo giọng đọc. |
| Source | Nội dung gốc được trích xuất từ video. |
| Start / End | Thời điểm bắt đầu và kết thúc hiển thị của câu phụ đề đang chọn. |
| Set start/end to playhead | Lấy vị trí video hiện tại làm mốc bắt đầu hoặc kết thúc của câu. |
| Split at playhead | Tách câu phụ đề đang chọn thành hai đoạn tại vị trí video hiện tại. Vị trí này phải nằm trong khoảng thời gian của câu. |
| Merge with next | Ghép câu đang chọn với câu tiếp theo, gồm cả nội dung và khoảng thời gian. |
| Delete | Xóa câu phụ đề đang chọn cùng giọng đọc đã tạo cho câu đó. |
| Voice enabled | Bật hoặc tắt giọng đọc cho câu đang chọn. |
| Approve | Đánh dấu câu phụ đề đang chọn là đã được kiểm tra và duyệt. |
| Regenerate voice | Tạo lại giọng đọc cho câu đang chọn. |
| Font size | Đặt cỡ chữ phụ đề cho toàn bộ video, không chỉ câu đang chọn. |
| Play voice | Nghe giọng đọc của câu đang chọn khi âm thanh đã sẵn sàng. |

## Công cụ lớp phủ và âm thanh

| Nút hoặc trường | Chức năng |
| --- | --- |
| Add mask | Thêm vùng che hoặc làm mờ chữ, hình ảnh trong video gốc. |
| Add text / image | Thêm chữ hoặc hình ảnh làm dấu nhận diện, logo trên video. |
| Overlay | Chọn một vùng che hoặc dấu nhận diện đã có để chỉnh sửa. |
| Crop preset | Chọn tỷ lệ khung hình đầu ra hoặc vùng cắt tùy chỉnh. |
| Mirror | Lật video theo chiều ngang. |
| Speed | Thay đổi tốc độ toàn bộ video: 1 là bình thường, 1.5 nhanh hơn 50%. Thời lượng đầu ra ước tính cập nhật theo tốc độ. Ví dụ video 60 giây ở tốc độ 1.5 còn khoảng 40 giây. |
| Music mode | Chọn âm thanh gốc, chỉ nhạc nền, hoặc nhạc nền kèm giọng gốc. Các chế độ dùng âm thanh đã tách cần có kết quả tách nhạc/giọng. |
| Original / Voice volume | Điều chỉnh riêng âm lượng âm thanh gốc và giọng đọc được tạo. |
| Voice provider / model / ID | Chọn nhà cung cấp, mô hình và mã giọng đọc. Thay đổi cấu hình này khiến các giọng đọc hiện có cần được tạo lại. |
| Translation glossary | Quy định cách dịch tên riêng và thuật ngữ để dùng thống nhất. |
| Max voice speed | Giới hạn mức tăng tốc riêng giọng đọc để khớp khoảng thời gian của câu phụ đề. Khác với Speed, vốn thay đổi tốc độ toàn video. |
| Borrow gaps between sentences | Cho phép giọng đọc tận dụng khoảng lặng gần đó khi câu cần thêm thời gian. |
| Automatically shorten long translations | Cho phép rút gọn bản dịch nếu câu quá dài so với khoảng thời gian dành cho nó. |

## Kết quả kiểm tra của bản sửa

- 297 bài kiểm tra giao diện đã đạt, gồm kiểm tra giá trị tốc độ nhập vào và thao tác thu/mở menu bên.
- Kiểm tra TypeScript, ESLint cho các tệp sửa, bản dựng web và khoảng trắng đều đạt.
- Đã kiểm tra trực quan trên trình duyệt: thẻ dự án, căn chỉnh ô cấu hình nhà cung cấp, bố cục trích xuất và chỉnh sửa, đồng bộ tốc độ, cuộn nhật ký trong khung và thu/mở menu.
- Kiểm tra trình duyệt dùng dữ liệu mẫu riêng, không khởi chạy hoặc thay đổi tác vụ video thực tế.
