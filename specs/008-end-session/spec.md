# Feature 008: Kết thúc phiên làm việc (v7.1.0)

**Bối cảnh**: người dùng chạy Android Emulator qua Android Studio, thoát Android Studio, nhưng máy vẫn nóng và RAM vẫn đầy — vì máy ảo, Gradle daemon và các tiến trình con không tắt theo app.

## User stories
- **US1**: Một nút **🏁 Kết thúc phiên** ở tab Hoạt động liệt kê mọi thứ còn sót lại sau phiên làm việc, chia theo nhóm: tiến trình bị kẹt → máy ảo → công cụ build → tiến trình mồ côi → app nặng đang rảnh.
- **US2**: Mỗi mục nói rõ **đây là gì**, **vì sao nó vẫn chạy** (ví dụ: thoát Android Studio không tắt máy ảo; Gradle giữ daemon sống 3 giờ sau khi build) và **cách dừng** an toàn, kèm RAM và CPU đang chiếm.
- **US3**: Tick chọn, xem trước tổng RAM và CPU sẽ giải phóng, rồi dừng tất cả bằng một nút. App có tài liệu chưa lưu được thoát lịch sự như ⌘Q; tiến trình nền thì buộc dừng; container Docker dừng bằng `docker stop`.
- **US4**: Sau khi dừng, đo lại bộ nhớ và báo **thực sự** giải phóng được bao nhiêu; ghi vào nhật ký theo dõi.
- **US5**: Mặc định tick sẵn tiến trình kẹt, máy ảo, công cụ build và tiến trình mồ côi; app đang rảnh thì để người dùng tự chọn. Không bao giờ đụng tới tiến trình hệ thống hay chính Spotless Mac.

## Nhận diện
- `SESSION_RULES`: khớp trên tên tiến trình + tham số dòng lệnh (`ps -o args`) cho Android Emulator/qemu, Simulator của Xcode, máy ảo (UTM/Parallels/VMware/Virtualization), Docker/OrbStack, Gradle daemon, Kotlin daemon, SourceKit/XCBBuildService, dev server Node (vite, webpack, next, metro, expo…), Dart/Flutter, language server.
- **Mồ côi**: nhóm có bundle nhưng không còn tiến trình nào chạy từ `Contents/MacOS/` — app chính đã thoát, tiến trình con còn sống.
- **App rảnh**: `can_quit`, RAM ≥ 1 GB và `idle` (CPU gần như bằng 0 trong vài chục giây gần nhất).

## Kiểm thử
`tests/test_activity.py` (10 kiểm tra mới), `tests/ui_activity.js`.
