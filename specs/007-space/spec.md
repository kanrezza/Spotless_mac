# Feature 007: Tối ưu dung lượng + app nhẹ hơn (v7.0.0)

- **US1 Gộp trùng bằng clone APFS**: `clonefile(2)` qua ctypes (dự phòng `cp -c`). Chỉ chạy khi volume là APFS, cùng thiết bị, cùng kích thước và cùng mã băm toàn bộ; tôn trọng danh sách Luôn giữ; ghi qua tệp tạm rồi `os.replace` nên không bao giờ mất bản gốc. Báo dung lượng ước tính và phần trống đo được thật (chênh lệch `statvfs` trước/sau).
- **US2 Chuyển sang ổ khác + liên kết**: `movable()` chặn ngoài thư mục nhà, `.app`, ~/Library (trừ Caches/Developer/Android), thư viện Ảnh/Nhạc, thư mục đám mây, dữ liệu của chính app. Chép bằng `ditto`, kiểm chứng số tệp và tổng byte, rồi mới chuyển bản gốc vào Thùng rác và tạo symlink. Lưu danh sách để **Đưa về máy**.
- **US3 Nén thư mục**: ước tính trước bằng cách nén thử mẫu tệp thật; `tar -czf`, kiểm tra đọc lại và đếm đủ tệp rồi mới dọn bản gốc. Có **Giải nén về chỗ cũ**.
- **US4 Bản đồ dung lượng**: `tree_children()` đo từng mục con (cache 10 phút), giao diện vẽ treemap squarified bằng SVG, bấm để đi sâu, breadcrumb, danh sách kèm hành động.
- **US5 Lọc theo lần mở**: `enrich_mdls` đánh dấu `never` khi Spotlight không có `kMDItemLastUsedDate`; bộ lọc ở tab Tệp lớn và cột “Lần dùng cuối” ghi rõ “chưa mở bao giờ”.
- **US6 Có thể giải phóng**: trống thật (`statvfs`) vs các nguồn lấy lại được (Thùng rác, mục An toàn, mục Xem lại, ảnh chụp Time Machine cục bộ), kèm giải thích vì sao Finder báo số khác.
- **US7 Việc chạy nền**: `start_job()` + `/api/job` cho chuyển/nén (mất vài phút), có tiến độ và kết quả.
- **US8 App nhẹ hơn**: mọi vòng đo dừng khi cửa sổ bị ẩn hoặc mất focus; nhịp đo 3→3,5 giây và 6→8 giây; **Chế độ tiết kiệm** nhân 2,5 lần nhịp và bỏ phép đo năng lượng (`top -l 2`, tốn ~1 giây CPU mỗi lần); `proc_snapshot(cheap=True)` bỏ lần gọi `ps` thứ hai cho thanh menu và theo dõi nền; theo dõi nền không còn quét lại toàn bộ tiến trình chỉ để biết máy có nóng không; `record_metric` nhớ mốc thời gian trong bộ nhớ; thanh menu làm mới 20→30 giây.

## Kiểm thử
`tests/test_space.py` (30 kiểm tra), `tests/ui_space.js`. Lưu ý: `clonefile` và `ditto` chỉ có trên macOS — kiểm thử trên Linux thay bằng bản sao thường và `cp -a`, phần điều phối vẫn được kiểm tra đầy đủ.

## Sửa trong v7.0.1 (từ phản hồi thực tế)
- **Dọn được qua liên kết sang ổ ngoài**: trước đây mọi đường dẫn mà `realpath` nằm ngoài thư mục nhà đều bị từ chối, nên thư mục đã chuyển sang ổ ngoài (ví dụ `~/.gradle` → `/Volumes/BIWIN/AndroidDev/gradle`) không dọn được — mâu thuẫn với chính tính năng “Chuyển sang ổ khác”. Nay cho phép khi: đường dẫn hợp lý nằm trong thư mục nhà, liên kết dẫn ra ngoài cũng nằm trong thư mục nhà, đích nằm trên một ổ gắn ngoài thật (khác thiết bị với ổ khởi động) và sâu hơn gốc ổ ít nhất một cấp.
- **Thùng rác của ổ ngoài**: `os.rename` không đi qua ổ khác được, nên mục nằm trên ổ ngoài được chuyển vào `.Trashes/<uid>` của chính ổ đó; Hoàn tác đọc được cả hai nơi.
- **Dọn ruột thư mục được bảo vệ**: `~/Library/Logs` nằm trong danh sách bảo vệ (không được xóa cả thư mục) nhưng lại được đề xuất dọn, nên luôn bị bỏ qua. Nay `kind="clear_dir"` có kiểm tra riêng (`clear_ok`): giữ nguyên thư mục, chỉ xóa nội dung, và bỏ qua mục nằm trong danh sách Luôn giữ.
