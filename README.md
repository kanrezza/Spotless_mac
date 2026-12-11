<div align="center">

# Spotless Mac

**Dọn dung lượng, theo dõi RAM/CPU và chăm pin cho macOS — chạy hoàn toàn trên máy bạn.**

Một tệp Python duy nhất, chỉ dùng thư viện chuẩn. Không cài gói, không gửi dữ liệu ra ngoài.

[![Phiên bản](https://img.shields.io/badge/version-7.1.0-0a84ff)](https://github.com/kanrezza/Spotless_mac/releases)
[![macOS](https://img.shields.io/badge/macOS-12%2B-black?logo=apple)](#yêu-cầu)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20stdlib--only-3776ab?logo=python&logoColor=white)](#yêu-cầu)
[![Kiểm thử](https://img.shields.io/badge/tests-333%20Python%20%2B%206%20UI-30d158)](#phát-triển)
[![Giấy phép](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

<img src="docs/screenshots/space-map.png" width="820" alt="Spotless Mac">

</div>

## Vì sao

Công cụ dọn máy thường đưa một danh sách dài rồi bảo "xóa đi". Spotless Mac trả lời năm câu hỏi cho **mọi mục** trước khi bạn bấm bất cứ nút nào:

> **Đây là gì** · **Xóa được gì** · **Vì sao nên cân nhắc** · **Nên làm gì** · **🕒 Nên xóa khi nào**

- 🔒 **Cục bộ 100%** — chỉ nghe trên `127.0.0.1`, mã bí mật sinh mới mỗi lần chạy. Không telemetry, không tài khoản, không cần mạng.
- ♻️ **Lấy lại chỗ mà không xóa gì** — gộp tệp trùng bằng clone APFS, chuyển thư mục sang ổ ngoài kèm liên kết, nén `.tar.gz`.
- ↩︎ **Hoàn tác được** — mặc định vào Thùng rác; một nút đưa cả lần dọn về chỗ cũ.
- 🛡 **Không xóa nhầm** — API chỉ nhận id vừa quét ra, không nhận đường dẫn tùy ý; vùng bảo vệ và danh sách **Luôn giữ** chặn ở mọi đường.

## Cài đặt

```bash
git clone https://github.com/kanrezza/Spotless_mac.git
cd Spotless_mac
python3 src/don_mac.py --install     # hoặc bỏ --install để chạy thử
```

Lệnh trên biên dịch `Spotless Mac.app` vào thư mục Ứng dụng rồi mở nó; cập nhật sau này chạy lại đúng lệnh đó. Sau khi cài, bật **Toàn quyền truy cập ổ đĩa** cho app trong Cài đặt hệ thống → Quyền riêng tư & Bảo mật.

#### Yêu cầu

macOS 12+ (Intel hoặc Apple Silicon) · Python 3.9+ (bản có sẵn của macOS là đủ) · không phụ thuộc gói nào · Xcode Command Line Tools để biên dịch vỏ app (`xcode-select --install`).

## Tính năng

**Dọn dung lượng** — tab *Đề xuất* gom cache, nhật ký, tệp cài đặt, Docker, Xcode, simulator, thư mục build của dự án, Thùng rác; mỗi mục có nhãn An toàn / Xem lại / Cẩn thận. *Tệp lớn*, *Bản tải về* và *Trình duyệt tệp* có xem trước và Quick Look, lọc theo lần mở gần nhất (chưa mở bao giờ · hơn 1 năm · hơn 2 năm). *Bản đồ dung lượng* vẽ cả thư mục nhà thành ô vuông để bấm đi sâu.

**Lấy lại chỗ mà không mất dữ liệu** — gộp bản trùng bằng clone APFS (mọi đường dẫn vẫn mở được), chuyển thư mục nặng sang ổ ngoài rồi để lại liên kết, hoặc nén `.tar.gz` có ước tính trước. Cả ba đều kiểm chứng bản mới rồi mới đụng tới bản gốc.

**Công cụ** — gỡ app kèm dữ liệu, tệp trùng (SHA-256), dữ liệu mồ côi, ảnh giống nhau, dấu vết của Claude/Codex/ChatGPT, và dọn sâu cho lập trình viên (Gradle, Android SDK, Docker, npm/pip/pyenv, `node_modules` bỏ quên).

**Hoạt động** — như Giám sát hoạt động nhưng gom tiến trình con về app chủ, trả lời *có nên đóng không* cho từng app, phát hiện tiến trình kẹt và rò rỉ bộ nhớ, xếp hạng tab trình duyệt nặng nhất để đóng ngay. Nút **Kết thúc phiên làm việc** tìm những gì còn sót lại sau khi bạn thoát app — máy ảo Android, Gradle daemon, dev server, container Docker, tiến trình mồ côi — và dừng tất cả bằng một nút.

**Pin & tối ưu** — pin còn dùng được bao lâu và đóng app nào thì thêm bao nhiêu phút, công suất củ sạc so với mức máy đang dùng, nhiệt độ và hạ xung, mạng theo app, quyền riêng tư, mục khởi động cùng máy, theo dõi nền kèm biểu tượng thanh menu, hoàn tác và lịch sử.

<details>
<summary>Ảnh chụp giao diện</summary>

<table>
<tr><td><img src="docs/screenshots/activity.png" alt="Hoạt động"></td><td><img src="docs/screenshots/battery.png" alt="Pin và sạc"></td></tr>
<tr><td><img src="docs/screenshots/browser-tabs.png" alt="Tab trình duyệt"></td><td><img src="docs/screenshots/dev-deep.png" alt="Dọn sâu"></td></tr>
<tr><td><img src="docs/screenshots/end-session.png" alt="Kết thúc phiên làm việc"></td><td><img src="docs/screenshots/space-map.png" alt="Bản đồ dung lượng"></td></tr>
</table>

<sub>Ảnh chụp từ dữ liệu mẫu dùng trong kiểm thử.</sub>
</details>

## Dòng lệnh

```bash
python3 src/don_mac.py --auto-clean --dry-run --min-mb 200   # xem trước
python3 src/don_mac.py --auto-clean --min-mb 200             # dọn các mục An toàn
```

`--auto-clean` chỉ chạm vào cache, nhật ký và tệp cài đặt đã dùng xong ở mức **An toàn**, bỏ qua danh sách Luôn giữ, ghi vào lịch sử. Dùng được với `launchd` để dọn theo lịch.

## An toàn dữ liệu

- Vùng bảo vệ (thư mục nhà, Documents, Keychains, `.ssh`…) và mục trong **Luôn giữ** không bao giờ xóa được.
- Mặc định chuyển vào Thùng rác. Vài thao tác bản chất không hoàn tác được (Docker prune, Homebrew cleanup, simulator, snapshot Time Machine) — app nói rõ trước.
- Spotless Mac không sửa cài đặt hệ thống và không phải phần mềm diệt virus; phần bảo mật và quyền riêng tư chỉ hiển thị trạng thái.

## Phát triển

```
src/don_mac.py   toàn bộ ứng dụng (~8.200 dòng): máy chủ cục bộ, giao diện nhúng, trình cài app
tests/           333 kiểm tra Python + 6 bộ kiểm thử giao diện (Playwright)
specs/           đặc tả theo Spec Kit, 001 → 007
```

Kiểm thử chạy được trên Linux hoặc macOS với thư mục nhà giả:

```bash
python3 tests/make_fake_home.py /tmp/fh
HOME=/tmp/fh python3 tests/test_core.py          # tương tự: test_advice, test_tools
python3 tests/test_activity.py
HOME=/tmp/fhs python3 tests/test_space.py        # tương tự: test_optim, test_deep
FAKE_HOME=/tmp/fh node tests/ui_smoke.js         # tương tự: ui_activity, ui_optim, ui_deep, ui_space
```

Chỉ kiểm được trên Mac thật: `mdls`, `qlmanage`, `sips`, `clonefile`, `ditto`, biên dịch Swift, `launchctl`.

## Giấy phép

[MIT](LICENSE) © 2026 trandanh
