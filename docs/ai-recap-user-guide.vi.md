# Hướng dẫn AI Recap Studio

AI Recap Studio tạo một video recap tiếng Việt có lời kể ngôi thứ ba từ một hoặc nhiều video. Luồng recap chạy song song với trình biên tập hiện có; timeline nguồn và project gốc được giữ nguyên.

## Chuẩn bị

1. Mở **Settings → AI connections** và thêm một kết nối AI. Khi tạo recap, bạn sẽ chọn kết nối này để sinh kịch bản. Nếu chưa có kết nối, màn hình recap sẽ yêu cầu thêm kết nối trong Settings.
2. Kiểm tra danh sách giọng kể ở bước **Giọng & phối âm**. Giọng nào không khả dụng sẽ được đánh dấu **Không khả dụng**.

## Mở studio và tạo recap

1. Mở project cần làm.
2. Trong menu **Projects** ở thanh bên trái, chọn **AI Recap Studio**.
3. Chọn **Tạo recap**, nhập **Tên recap**, chọn **Kết nối AI**, rồi tạo project recap.
4. Các bước trong studio gồm **Nhập video → Phân tích → Kịch bản → Giọng & phối âm → Render**. Bạn có thể quay lại bước trước bằng các nút bước trên đầu màn hình.

## Nhập nguồn video

Ở bước **Nhập video**:

- Dán một URL mỗi dòng vào ô **URL video** để nhập một danh sách video.
- Trên ứng dụng desktop, bấm **Chọn tệp video** để chọn một hoặc nhiều video cùng lúc.
- Đánh dấu **Tôi có quyền sử dụng các video này**, sau đó bấm **Thêm video**.
- Mỗi video có trạng thái, tiến độ và lỗi riêng. Chọn một dòng video để làm việc với video đó.

Trình duyệt web không thể cung cấp đường dẫn filesystem thật cho tệp cục bộ, nên chọn tệp cục bộ trong browser sẽ bị từ chối. Hãy dùng file picker của ứng dụng desktop hoặc nhập URL.

## Phân tích nội dung

Trong danh sách video, bấm **Phân tích** cho từng video. Khi job hoàn tất, chuyển sang bước **Phân tích** và bấm **Tải kết quả phân tích** để xem **Transcript** và **Bản đồ cảnh**. Hãy kiểm tra nội dung và cảnh trước khi viết lời kể.

## Tạo và duyệt kịch bản

Ở bước **Kịch bản**:

1. Chọn kết nối AI nếu studio yêu cầu.
2. Bấm **Tạo kịch bản**. Kịch bản được viết bằng tiếng Việt, ngôi thứ ba và bám theo các cảnh đã phân tích.
3. Chỉnh sửa phần lời kể của từng cảnh khi cần. Có thể bấm **Lưu bản nháp** để lưu thay đổi mà chưa duyệt.
4. Bấm **Duyệt kịch bản** để cho phép tạo lời kể. Dùng **Tạo lại kịch bản** nếu muốn sinh phiên bản mới.

Nếu lời kể dài hơn thời lượng cảnh, hãy rút ngắn câu hoặc chỉnh lại kịch bản trước khi tạo audio. Hệ thống sẽ báo khi audio không thể vừa thời lượng cảnh.

## Chọn giọng và phối âm

Sau khi kịch bản đã được duyệt, mở bước **Giọng & phối âm**:

- Chọn **Người kể** từ danh sách giọng khả dụng.
- Điều chỉnh **Âm lượng gốc** và **Âm lượng lời kể**.
- Bật **Tắt âm thanh gốc** nếu chỉ muốn nghe lời kể.
- Bật **Giảm âm gốc dưới lời kể** để hạ tiếng nền khi người kể đang nói.
- Bấm **Lưu phối âm** để lưu các thiết lập.
- Bấm **Xem trước lời kể** để nghe thử, hoặc **Tạo lời kể** để tạo narration cho video.

Nếu thay đổi kịch bản hoặc phối âm sau khi đã tạo narration, hãy tạo lại lời kể và render lại clip tương ứng.

## Render và ghép video cuối

1. Ở bước **Render**, chọn video cần xử lý trong danh sách. Nếu đang ở video khác, quay lại bước **Nhập video** và bấm chọn đúng dòng video trong danh sách.
2. Bấm **Render mục** để render clip đó. Lặp lại cho mọi video trong danh sách.
3. Dùng mũi tên **Đưa lên** và **Đưa xuống** để sắp xếp thứ tự clip.
4. Khi tất cả clip đã render, bấm **Ghép video cuối**.
5. Khi thấy **Video cuối đã sẵn sàng**, bấm **Tải xuống** để lưu file MP4.

Thay đổi kịch bản, giọng, âm lượng hoặc thứ tự clip sau khi render làm kết quả cũ không còn phù hợp. Hãy render lại clip bị ảnh hưởng rồi ghép lại video cuối.
