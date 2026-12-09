<div align="center">

# Spotless Mac

**Dọn dung lượng, theo dõi RAM/CPU và chăm pin cho macOS — chạy hoàn toàn trên máy bạn.**

Một tệp Python duy nhất, chỉ dùng thư viện chuẩn. Không cài gói, không gửi dữ liệu ra ngoài, không cần mạng.

[![Phiên bản](https://img.shields.io/badge/version-7.0.1-0a84ff)](https://github.com/kanrezza/Spotless_mac/releases)
[![macOS](https://img.shields.io/badge/macOS-12%2B%20(Intel%20%7C%20Apple%20Silicon)-black?logo=apple)](#yêu-cầu)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20stdlib--only-3776ab?logo=python&logoColor=white)](#yêu-cầu)
[![Kiểm thử](https://img.shields.io/badge/tests-323%20Python%20%2B%206%20UI-30d158)](#kiểm-thử)
[![Giấy phép](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

<img src="docs/screenshots/uninstall.png" width="860" alt="Giao diện Spotless Mac">

</div>

---

## Spotless Mac là gì

Các công cụ dọn máy thường đưa cho bạn một danh sách dài rồi bảo "xóa đi". Spotless Mac làm ngược lại: với **mọi mục**, nó trả lời năm câu hỏi trước khi bạn bấm bất cứ nút nào.

> **Đây là gì** · **Xóa được gì** · **Vì sao nên cân nhắc** · **Nên làm gì** · **🕒 Nên xóa khi nào**

Ngoài dọn dung lượng, app còn giải thích máy đang chậm, nóng hay hao pin **vì ai** — và cho bạn xử lý ngay tại chỗ.

### Điểm khác biệt

| | |
|---|---|
| 🔒 **Chạy cục bộ 100%** | Máy chủ chỉ nghe trên `127.0.0.1` với mã bí mật sinh mới mỗi lần chạy. Không có telemetry, không có tài khoản, không cần Internet. |
| ♻️ **Lấy lại chỗ mà không xóa gì** | Gộp tệp trùng bằng clone APFS, chuyển thư mục sang ổ ngoài rồi để lại liên kết, nén thành `.tar.gz` — đều giữ nguyên dữ liệu. |
| ↩︎ **Hoàn tác được** | Mặc định chuyển vào Thùng rác. Một nút đưa cả lần dọn về đúng chỗ cũ. |
| 🛡 **Không thể xóa nhầm** | API chỉ nhận id do chính app vừa quét ra, không nhận đường dẫn tùy ý. Vùng bảo vệ và danh sách **Luôn giữ** chặn ở mọi đường. |
| 🪶 **Nhẹ** | Dừng hẳn mọi phép đo khi bạn chuyển sang app khác; có **Chế độ tiết kiệm** cho máy yếu hoặc khi chạy pin. |

---

## Cài đặt

```bash
git clone https://github.com/kanrezza/Spotless_mac.git
cd Spotless_mac
python3 src/don_mac.py --install
```

Lệnh trên biên dịch `Spotless Mac.app` vào thư mục **Ứng dụng** rồi mở nó. Cập nhật về sau chỉ cần chạy lại đúng lệnh này — quyền đã cấp vẫn giữ nguyên.

Muốn chạy thử không cài: `python3 src/don_mac.py`.

### Yêu cầu

| | |
|---|---|
| Hệ điều hành | macOS 12 Monterey trở lên, Intel hoặc Apple Silicon |
| Python | 3.9+ (bản `/usr/bin/python3` có sẵn của macOS là đủ) |
| Phụ thuộc | Không có. Chỉ dùng thư viện chuẩn |
| Để biên dịch vỏ app | Xcode Command Line Tools — `xcode-select --install` |

### Sau khi cài

1. Mở **Cài đặt hệ thống → Quyền riêng tư & Bảo mật → Toàn quyền truy cập ổ đĩa**, bật cho Spotless Mac. Không có quyền này, app vẫn chạy nhưng bỏ qua phần lớn `~/Library`.
2. Lần đầu bấm **Xem tab**, macOS hỏi quyền điều khiển trình duyệt — app chỉ đọc tiêu đề và địa chỉ tab.
3. Muốn được nhắc khi máy nóng, pin tụt hay ổ sắp đầy: bật **Theo dõi nền** trong *Pin & tối ưu*.

---

## Tính năng

<table>
<tr>
<td width="50%"><img src="docs/screenshots/space-map.png" alt="Bản đồ dung lượng"></td>
<td width="50%"><img src="docs/screenshots/activity.png" alt="Tab Hoạt động"></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/battery.png" alt="Pin và sạc"></td>
<td width="50%"><img src="docs/screenshots/browser-tabs.png" alt="Tab trình duyệt nặng nhất"></td>
</tr>
</table>

<sub>Ảnh chụp từ dữ liệu mẫu dùng trong kiểm thử.</sub>

### 🧹 Dọn dung lượng

- **Đề xuất** — gom mọi thứ dọn được vào một chỗ: bộ nhớ đệm, nhật ký, tệp cài đặt, Docker/OrbStack, Xcode, simulator, thư mục build của dự án (`node_modules`, Rust `target`, `Pods`, `.next`, `.dart_tool`, `build`…), Thùng rác. Mỗi mục có nhãn **An toàn / Xem lại / Cẩn thận** và lời giải thích đầy đủ.
- **Tệp lớn · Bản tải về · Trình duyệt tệp** — bảng kiểu macOS, xem trước ảnh/PDF/video/văn bản, Quick Look bằng `Space`. Lọc theo lần mở gần nhất: *chưa mở bao giờ · hơn 1 năm · hơn 2 năm*.
- **Dung lượng → Bản đồ** — biểu đồ ô vuông cho cả thư mục nhà, bấm để đi sâu vào trong.
- **Dung lượng → Có thể giải phóng** — chỗ trống thật, phần lấy lại được ngay, và vì sao Finder báo con số khác.

### ♻️ Lấy lại chỗ mà không mất dữ liệu

- **Gộp trùng bằng clone APFS** — các bản giống hệt nhau dùng chung khối dữ liệu trên ổ: mọi đường dẫn vẫn mở được như cũ.
- **Chuyển sang ổ ngoài** — di chuyển thư mục nặng rồi để lại liên kết ở chỗ cũ; app vẫn mở bình thường khi có cắm ổ. Có nút đưa về máy.
- **Nén thành `.tar.gz`** — ước tính tiết kiệm trước khi làm, giải nén lại bất cứ lúc nào.
- Cả ba đều **kiểm chứng bản mới** (đếm đủ tệp, đúng tổng byte, đọc lại được) rồi mới đụng tới bản gốc.

### 🔧 Công cụ chuyên sâu

| Công cụ | Làm gì |
|---|---|
| **Gỡ app** | Gỡ app cùng dữ liệu đi kèm trong `~/Library`. |
| **Trùng lặp** | Tệp giống hệt nội dung, so bằng SHA-256; luôn giữ lại ít nhất một bản. |
| **Dữ liệu mồ côi** | Dữ liệu còn sót của app đã gỡ. |
| **Ảnh giống** | Ảnh trông giống nhau (băm cảm nhận qua `sips`), chọn cả nhóm hoặc "trừ ảnh lớn nhất". |
| **Dấu vết AI** | Tệp thừa của Claude Code, Claude Desktop, Codex, ChatGPT: bản cũ sau mỗi lần tự cập nhật, transcript và nhật ký quá hạn, máy ảo Cowork. Không bao giờ đụng vào cấu hình, đăng nhập, `CLAUDE.md` hay `memory/`. |
| **Dọn sâu (lập trình)** | Mổ xẻ Gradle, Android SDK (system image, NDK, build-tools), snapshot máy ảo Android, image Docker không dùng, cache npm/pnpm/yarn/bun/pip/uv/Poetry/CocoaPods/Rust, bản Python pyenv, và `node_modules`/venv quá 4 tháng không đụng tới. |

### 📊 Hoạt động

Giống Giám sát hoạt động, nhưng có giải thích và có nút xử lý:

- Gom tiến trình con về app chủ — hàng chục "Helper (Renderer)" thành một dòng **Brave Browser**.
- **Có nên đóng?** cho từng app: *Nên đóng · Có thể đóng · Đang hoạt động · Nhẹ, cứ để · Hệ thống*, kèm lý do.
- Phát hiện tiến trình bị kẹt (ví dụ `crashpad_handler` ăn hơn 100% CPU) và cảnh báo rò rỉ bộ nhớ theo xu hướng RAM.
- **Xem tab** cho Brave/Chrome/Edge/Arc/Safari: xếp hạng tab nặng nhất, đánh dấu tab nên đóng, đóng hàng loạt.
- Không bao giờ cho buộc dừng tiến trình hệ thống.

### 🔋 Pin & tối ưu

| Mục | Làm gì |
|---|---|
| **Pin & sạc** | Pin còn dùng được bao lâu với đúng những app đang mở, và **đóng app nào thì thêm được bao nhiêu phút**. Củ sạc cấp bao nhiêu W so với mức máy đang dùng, cảnh báo pin tụt dù cắm sạc, sức khỏe pin. |
| **Nhiệt độ** | Máy có đang bị macOS hạ xung vì nóng không, app nào đang đốt CPU, và xử lý ngay tại chỗ. |
| **Mạng** | App nào đang tải lên/xuống nhiều nhất, kèm lý do thường gặp. |
| **Quyền riêng tư** | App nào có quyền Camera, Micro, Ghi màn hình, Trợ năng, Toàn quyền ổ đĩa; đánh dấu app đã gỡ mà quyền vẫn còn. Chỉ đọc. |
| **Kiểm tra nhanh** | Tiết kiệm bộ nhớ và tăng tốc phần cứng của trình duyệt, tiện ích nặng hoặc thừa, app chạy từ Tải về, nên khởi động lại. |
| **Khởi động cùng máy** | Bật/tắt LaunchAgent (có sao lưu để bật lại) và app mở khi đăng nhập. |
| **Theo dõi nền** | Chạy mỗi phút kể cả khi app đóng: báo tiến trình kẹt, pin tụt, sạc chậm, máy nóng, thiếu RAM, ổ sắp đầy. Kèm biểu tượng trên thanh menu. |
| **Hoàn tác · Lịch sử** | Đưa cả một lần dọn về chỗ cũ; biểu đồ ổ đĩa/RAM/pin, dự báo ngày đầy ổ, đã dọn bao nhiêu mỗi tuần. |

---

## Dòng lệnh

```bash
python3 src/don_mac.py                                    # chạy thử, không cài
python3 src/don_mac.py --install                          # cài vào thư mục Ứng dụng
python3 src/don_mac.py --auto-clean --dry-run --min-mb 200  # xem trước
python3 src/don_mac.py --auto-clean --min-mb 200            # dọn các mục An toàn
```

`--auto-clean` chỉ chạm vào bộ nhớ đệm, nhật ký, tệp cài đặt đã dùng xong và cache công cụ ở mức **An toàn**, bỏ qua mục trong **Luôn giữ**, và ghi lại vào lịch sử. Dùng được với `launchd` để dọn theo lịch.

---

## An toàn dữ liệu

- **Vùng bảo vệ** — thư mục nhà, Documents, Keychains, `.ssh`… không bao giờ xóa được.
- **Luôn giữ** — mục trong danh sách này, và thư mục chứa chúng, bị chặn ở mọi đường.
- **Mặc định là Thùng rác.** Xóa vĩnh viễn chỉ khi bạn chọn, hoặc với những thao tác bản chất không thể hoàn tác (Docker prune, Homebrew cleanup, simulator, snapshot Time Machine) — và app nói rõ trước.
- **Chỉ xóa thứ vừa quét ra.** API nhận id do chính app cấp, không nhận đường dẫn tùy ý.
- Spotless Mac **không sửa cài đặt hệ thống** và không phải phần mềm diệt virus. Phần bảo mật và quyền riêng tư chỉ hiển thị trạng thái, việc thay đổi do bạn làm trong Cài đặt hệ thống.

---

## Kiến trúc

```
src/don_mac.py     toàn bộ ứng dụng: máy chủ HTTP cục bộ, giao diện nhúng, trình cài app
tests/             323 kiểm tra Python + 6 bộ kiểm thử giao diện (Playwright)
docs/screenshots/  ảnh chụp giao diện
specs/             đặc tả theo Spec Kit, 001 → 007
.specify/          hiến pháp dự án và mẫu Spec Kit
```

Một tệp ~8.200 dòng, không phụ thuộc bên ngoài: tải về là chạy, đọc được toàn bộ mã trước khi cấp quyền cho nó.

| Đặc tả | Nội dung |
|---|---|
| [001](specs/001-storage-browser-preview) | Duyệt tệp và xem trước |
| [002](specs/002-review-advice) | Lời khuyên 5 phần cho mọi mục |
| [003](specs/003-more-tools) | Bộ công cụ mở rộng |
| [004](specs/004-activity) | Tab Hoạt động (RAM/CPU) |
| [005](specs/005-optimize) | Pin, theo dõi nền, thanh menu, lịch sử |
| [006](specs/006-deep) | Dọn sâu, hoàn tác, nhiệt độ, mạng, quyền riêng tư |
| [007](specs/007-space) | Tối ưu dung lượng và làm app nhẹ hơn |

---

## Kiểm thử

Chạy được trên Linux hoặc macOS với thư mục nhà giả. Kiểm thử giao diện cần Node + Playwright.

```bash
# Python
python3 tests/make_fake_home.py /tmp/fh
HOME=/tmp/fh python3 tests/test_core.py
HOME=/tmp/fh python3 tests/test_advice.py
HOME=/tmp/fh python3 tests/test_tools.py
python3 tests/test_activity.py
HOME=/tmp/fho python3 tests/test_optim.py
HOME=/tmp/fhd python3 tests/test_deep.py
HOME=/tmp/fhs python3 tests/test_space.py

# Giao diện
FAKE_HOME=/tmp/fh  node tests/ui_smoke.js
FAKE_HOME=/tmp/fha node tests/ui_activity.js
FAKE_HOME=/tmp/fhp node tests/ui_optim.js
FAKE_HOME=/tmp/fhq node tests/ui_deep.js
FAKE_HOME=/tmp/fhu node tests/ui_space.js
python3 tests/seed_tools_home.py /tmp/fh3 && FAKE_HOME=/tmp/fh3 node tests/ui_tools.js
```

Những phần chỉ kiểm được trên máy Mac thật: `mdls`, `qlmanage`, `sips`, `clonefile`, `ditto`, biên dịch Swift, `launchctl`, và các lệnh đọc thông tin bảo mật.

---

## Giấy phép

[MIT](LICENSE) © 2026 trandanh
