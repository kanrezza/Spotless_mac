#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Spotless Mac: công cụ dọn dung lượng chạy ngay trên máy bạn.

CÀI THÀNH APP (chỉ cần làm 1 lần), trong Terminal:
    python3 ~/Downloads/don_mac.py --install
→ Biên dịch app gốc macOS "Spotless Mac.app" (cửa sổ riêng, icon trên Dock) vào thư mục Ứng dụng.
  Sau đó mở bằng Launchpad / Spotlight (⌘ + Space, gõ "Spotless Mac") như mọi app khác.
  Bật "Toàn quyền truy cập ổ đĩa" cho Spotless Mac MỘT LẦN là không bị hỏi quyền nữa.

Hoặc chạy trực tiếp không cần cài:
    python3 don_mac.py

- Chỉ dùng thư viện chuẩn của Python, không gửi dữ liệu ra ngoài.
- Server chỉ nghe trên 127.0.0.1 và yêu cầu mã bí mật ngẫu nhiên mỗi lần chạy.
- Chỉ xóa được những mục tool vừa quét ra. Mặc định chuyển vào Thùng rác.
- Đóng tab trình duyệt là app tự tắt.

Dòng lệnh: --auto-clean [--dry-run] [--min-mb N]  dọn các mục An toàn (dùng cho lịch tự động).
"""
import base64
import calendar
import mimetypes
import json
import os
import plistlib
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "7.1.0"
APP_NAME = "Spotless Mac"
LEGACY_APP_NAMES = ("Dọn Mac",)  # tên cũ: bị gỡ khi cài bản mới (giữ nguyên mã gói/dữ liệu)
APP_BUNDLE_ID = "local.donmac.app"
NATIVE = "--native" in sys.argv  # chạy bên trong app gốc (cửa sổ Swift)
APP_MODE = "--app" in sys.argv or NATIVE

# ------------------------------------------------------------------ cấu hình
HOME = os.path.realpath(os.path.expanduser("~"))
TRASH = os.path.join(HOME, ".Trash")
DATA_DIR = os.path.join(HOME, "Library/Application Support/DonMac")  # cấu hình, danh sách giữ, lịch sử
BIG_FILE_BYTES = 50 * 1024 ** 2      # tab "Tệp lớn" (như macOS)
MIN_INSTALLER_BYTES = 1 * 1024 ** 2
CACHE_MIN_BYTES = 20 * 1024 ** 2
APP_MIN_BYTES = 50 * 1024 ** 2
TOKEN = secrets.token_urlsafe(24)

for _p in ("/opt/homebrew/bin", "/usr/local/bin", os.path.join(HOME, ".orbstack/bin")):
    if os.path.isdir(_p) and _p not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + _p

PROTECTED = {HOME} | {
    os.path.join(HOME, d) for d in (
        "Library", "Desktop", "Documents", "Downloads", "Pictures", "Movies", "Music",
        "Applications", "Public", ".Trash", ".ssh", ".config", "Library/Application Support",
        "Library/Caches", "Library/Containers", "Library/Preferences", "Library/Logs",
    )
}
APP_DIRS = ["/Applications", os.path.join(HOME, "Applications")]
SKIP_BUNDLES = {"com.apple.Safari", APP_BUNDLE_ID}
SOUND_LIBS = ["/Library/Application Support/GarageBand", "/Library/Application Support/Logic",
              "/Library/Audio/Apple Loops"]

CATEGORIES = [
    ("system", "Hệ thống", "Snapshot Time Machine cục bộ: phần lớn của “Dữ liệu hệ thống”."),
    ("apps", "Ứng dụng", "Gỡ app cùng dữ liệu đi kèm (cài đặt, cache). App được chuyển vào Thùng rác."),
    ("docker", "Docker / OrbStack", "Image, container, volume và build cache không còn dùng."),
    ("trash", "Thùng rác", "File đã xóa nhưng vẫn chiếm chỗ cho tới khi dọn sạch Thùng rác."),
    ("dev", "Công cụ lập trình", "Cache build và gói đã tải; công cụ sẽ tự tải lại khi cần."),
    ("sims", "Simulator & máy ảo", "Simulator iOS, runtime Xcode, máy ảo và system image Android."),
    ("envs", "node_modules, môi trường ảo & thư mục build", "Cài/build lại được: npm install, pip install, cargo build, pod install, flutter pub get…"),
    ("installers", "File cài đặt & file nén", "File .dmg, .pkg, .zip… thường không cần giữ sau khi đã cài/giải nén."),
    ("caches", "Bộ nhớ đệm ứng dụng", "Ứng dụng sẽ tự tạo lại. Nên đóng ứng dụng đó trước khi xóa."),
    ("appcache", "Cache trong dữ liệu ứng dụng", "Cache của Discord, Slack, VS Code, Zalo, trình duyệt… nằm trong Application Support/Containers."),
    ("appdata", "Dữ liệu ứng dụng lớn", "Dữ liệu chính của app (tin nhắn, file đã nhận…). Bấm “Vì sao?” trước khi xóa."),
    ("backups", "Sao lưu iPhone/iPad", "Chỉ xóa khi đã có bản sao lưu khác (iCloud) hoặc không cần nữa."),
    ("logs", "Nhật ký (Logs)", "File log của ứng dụng, xóa an toàn."),
]

DEV_PATHS = [
    ("Library/Developer/Xcode/DerivedData", "Xcode DerivedData", "safe", "Kết quả build tạm của Xcode."),
    ("Library/Developer/Xcode/iOS DeviceSupport", "Xcode iOS DeviceSupport", "safe", "Tự tạo lại khi cắm thiết bị."),
    ("Library/Developer/Xcode/macOS DeviceSupport", "Xcode macOS DeviceSupport", "safe", ""),
    ("Library/Developer/Xcode/Archives", "Xcode Archives", "careful", "Bản build đã archive; cần nếu muốn đọc crash log cũ."),
    ("Library/Developer/CoreSimulator/Caches", "Simulator caches", "safe", ""),
    (".npm/_cacache", "npm cache", "safe", ""),
    ("Library/pnpm/store", "pnpm store", "safe", ""),
    ("Library/Caches/Yarn", "Yarn cache", "safe", ""),
    (".gradle/caches", "Gradle caches", "safe", ""),
    (".m2/repository", "Maven repository", "safe", ""),
    (".cargo/registry", "Cargo registry", "safe", ""),
    ("go/pkg/mod", "Go module cache", "safe", ""),
    (".nuget/packages", "NuGet packages (.NET)", "safe", "Tự tải lại khi build."),
    (".pub-cache/hosted", "Pub cache (Flutter/Dart)", "safe", "Chạy flutter pub get để tải lại."),
    ("Library/Caches/pip", "pip cache", "safe", ""),
    ("miniconda3/pkgs", "Conda pkgs (miniconda3)", "safe", ""),
    ("anaconda3/pkgs", "Conda pkgs (anaconda3)", "safe", ""),
    ("opt/anaconda3/pkgs", "Conda pkgs (anaconda3)", "safe", ""),
    (".cache/huggingface", "Model Hugging Face", "careful", "Model/dataset đã tải; xóa thì phải tải lại."),
    (".ollama/models", "Model Ollama", "careful", "Model đã tải; xóa thì phải tải lại."),
]

WALK_SKIP_TOP = {"Library", ".Trash", "OrbStack", "Applications"}
WALK_SKIP_SUFFIX = (".app", ".photoslibrary", ".musiclibrary", ".tvlibrary", ".photolibrary", ".fcpbundle")
WALK_SKIP_PATHS = {os.path.join(HOME, p) for p in (
    ".cache", ".npm", ".gradle", ".m2", ".cargo", "go/pkg", ".ollama", ".nuget", ".pub-cache",
    ".rustup", ".android", "Music/Music", "Music/iTunes", "Movies/TV", "Pictures/Photo Booth Library",
    "miniconda3/pkgs", "anaconda3/pkgs", "opt/anaconda3/pkgs", ".orbstack",
)}
INSTALLER_EXT = {".dmg", ".pkg", ".mpkg", ".iso", ".xip"}
ARCHIVE_EXT = {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz"}

# ------------------------------------------------------------------ trạng thái
STATE = {"running": False, "step": "", "items": [], "warnings": [], "scanned_at": None, "need_fda": False}
ITEMS = {}
LOCK = threading.Lock()
ENTRIES = {}        # id -> Entry (tab Tệp lớn / Bản tải về / Trình duyệt tệp)
PATH2ID = {}
TABS = {"big": [], "downloads": []}
DIRSIZE = {}
DIR_PENDING = set()
SIZE_POOL = ThreadPoolExecutor(max_workers=4)
_THUMB = [None]


def thumb_dir():
    if not _THUMB[0]:
        _THUMB[0] = tempfile.mkdtemp(prefix="donmac-thumbs-")
    return _THUMB[0]
QL_PROC = [None]
LAST_PING = [time.time()]
BYE_AT = [0.0]
BUSY = [0]


# ------------------------------------------------------------------ tiện ích
def run(cmd, timeout=60):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None


def du(path):
    r = run(["du", "-sk", path], timeout=900)
    try:
        return int(r.stdout.strip().splitlines()[-1].split()[0]) * 1024
    except Exception:
        return 0


def du_many(paths):
    with ThreadPoolExecutor(max_workers=8) as ex:
        return list(ex.map(du, paths))


def listdir(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def item_akey(cat, label, kind, risk):
    if cat in ("trash", "logs", "cache", "appcache", "backups"):
        return {"backups": "backup", "cache": "cache", "caches": "cache"}.get(cat, cat)
    if cat == "caches":
        return "cache"
    if cat == "system":
        return "tm_snap"
    if cat == "apps":
        return "sound_lib" if kind == "admin_cmd" else ("app_old" if risk == "safe" else "app_recent")
    if cat == "docker":
        return {"Image": "docker_images", "Container": "docker_containers", "Build": "docker_build",
                "Volume": "docker_volumes"}.get(label.split()[0], "docker_images")
    if cat == "dev":
        for k, v in (("Archives", "dev_archives"), ("Model", "dev_models"), ("Homebrew", "brew"),
                     ("~/.cache", "dotcache"), ("DeviceSupport", "dev_devsupport")):
            if k in label:
                return v
        return "dev_cache"
    if cat == "sims":
        for k, v in (("Simulator không", "sims_bad"), ("Runtime", "sims_runtime"), ("Máy ảo Android", "android_avd"),
                     ("system image", "android_img")):
            if k in label:
                return v
    if cat == "envs":
        return "node_modules" if label.endswith("node_modules") else "venv"
    return None


def add(items, cat, label, size, path=None, cmd=None, kind="path", risk="safe", note="", mtime=None,
        extra=None, shell=None, unknown_ok=False, akey=None, advice=None):
    """size=None nghĩa là không đo được dung lượng (vẫn hiện nếu unknown_ok)."""
    if size is None:
        if not unknown_ok:
            return
    elif size <= 0:
        return
    it = {"id": uuid.uuid4().hex[:12], "cat": cat, "label": label,
          "size": None if size is None else int(size), "path": path, "kind": kind,
          "risk": risk, "note": note, "mtime": mtime}
    for k, v in (("cmd", cmd), ("extra", extra), ("shell", shell)):
        if v:
            it[k] = v
    if advice is None and cat == "installers" and path:
        try:
            r, advice = advise_path(path, False, size, None)
            it["risk"] = r
        except Exception:
            advice = None
    it["advice"] = advice or ADVICE.get(akey or item_akey(cat, label, kind, risk) or "")
    items.append(it)


_SIZE_RE = re.compile(r"([\d.]+)\s*([kKMGT]?B)")
_SIZE_MULT = {"B": 1, "kB": 1e3, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}


def parse_docker_size(s):
    m = _SIZE_RE.search(s or "")
    return int(float(m.group(1)) * _SIZE_MULT.get(m.group(2), 1)) if m else 0


def mtime_of(path):
    try:
        return os.lstat(path).st_mtime
    except OSError:
        return None


def as_str(s):
    """Thoát chuỗi để nhúng vào AppleScript."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def human(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u in ("B", "KB") else f"{n:.1f} {u}".replace(".", ",")
        n /= 1024
    return f"{n:.1f} PB"


def has_fda():
    """Có “Toàn quyền truy cập ổ đĩa” chưa: thư mục TCC chỉ đọc được khi đã có quyền."""
    try:
        os.listdir(os.path.join(HOME, "Library/Application Support/com.apple.TCC"))
        return True
    except PermissionError:
        return False
    except OSError:
        return True


def bundle_path():
    for base in ("/Applications", os.path.join(HOME, "Applications")):
        b = os.path.join(base, f"{APP_NAME}.app")
        if os.path.isdir(b):
            return b
    return None


def sys_info():
    info = {}
    r = run(["sysctl", "-n", "kern.boottime"], 5)
    m = re.search(r"sec = (\d+)", r.stdout if r else "")
    if m:
        info["uptime_days"] = (time.time() - int(m.group(1))) / 86400
    r = run(["sysctl", "-n", "vm.swapusage"], 5)
    m = re.search(r"used = ([\d.]+)M", r.stdout if r else "")
    if m:
        info["swap_gb"] = float(m.group(1)) / 1024
    return info


# ------------------------------------------------------------------ Entry (các tab kiểu macOS)
EXT_KIND = {
    ".jpg": "Ảnh JPEG", ".jpeg": "Ảnh JPEG", ".png": "Ảnh PNG", ".gif": "Ảnh GIF", ".heic": "Hình ảnh HEIF",
    ".heif": "Hình ảnh HEIF", ".webp": "Ảnh WebP", ".tiff": "Ảnh TIFF", ".tif": "Ảnh TIFF", ".bmp": "Ảnh BMP",
    ".svg": "Ảnh SVG", ".pdf": "Tài liệu PDF", ".doc": "Microsoft Word", ".docx": "Microsoft Word",
    ".xls": "Microsoft Excel", ".xlsx": "Microsoft Excel", ".ppt": "Microsoft PowerPoint",
    ".pptx": "Microsoft PowerPoint", ".pages": "Tài liệu Pages", ".numbers": "Bảng tính Numbers",
    ".key": "Bài thuyết trình Keynote", ".txt": "Văn bản thuần", ".md": "Markdown", ".csv": "Văn bản CSV",
    ".json": "JSON", ".py": "Mã nguồn Python", ".js": "JavaScript", ".ts": "TypeScript", ".html": "HTML",
    ".mp4": "Video MPEG-4", ".mov": "Phim QuickTime", ".m4v": "Video MPEG-4", ".mkv": "Video Matroska",
    ".avi": "Video AVI", ".webm": "Video WebM", ".mp3": "Âm thanh MP3", ".m4a": "Âm thanh MPEG-4",
    ".wav": "Âm thanh WAV", ".flac": "Âm thanh FLAC", ".aac": "Âm thanh AAC", ".zip": "Tệp lưu trữ ZIP",
    ".rar": "Tệp lưu trữ RAR", ".7z": "Tệp lưu trữ 7z", ".tar": "Tệp lưu trữ tar", ".gz": "Tệp nén gzip",
    ".dmg": "Ảnh Đĩa", ".iso": "Ảnh Đĩa ISO", ".pkg": "Gói cài đặt", ".app": "Ứng dụng",
    ".ipa": "Ứng dụng iOS", ".apk": "Ứng dụng Android", ".psd": "Ảnh Photoshop", ".sketch": "Tệp Sketch",
    ".fig": "Tệp Figma", ".epub": "Sách EPUB", ".log": "Nhật ký", ".sqlite": "Cơ sở dữ liệu SQLite",
}
PV_IMAGE = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".heif", ".tif", ".tiff", ".avif", ".ico"}
PV_VIDEO = {".mp4", ".mov", ".m4v", ".webm"}
PV_AUDIO = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".aiff", ".aif", ".ogg"}
PV_TEXT = {".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".log",
           ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".scss", ".java", ".kt", ".c", ".h", ".cpp",
           ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".swift", ".dart", ".sh", ".zsh", ".sql", ".r", ".tex",
           ".env", ".gitignore", ".dockerfile", ".vue", ".svelte", ".lua", ".pl"}
PREVIEW_MAX_INLINE = 50 * 1024 ** 2
LIB = os.path.join(HOME, "Library")
LIB_OK = tuple(os.path.join(LIB, d) + os.sep for d in (
    "Caches", "Logs", "Developer", "Application Support", "Containers", "Group Containers",
    "Saved Application State", "HTTPStorages", "WebKit"))
NO_DELETE_PREFIX = tuple(os.path.join(HOME, d) + os.sep for d in (".ssh", ".gnupg", ".Trash"))


def deletable(path):
    """Có được phép xóa mục này khi duyệt tự do không (research R6)."""
    if not is_safe(path) or keep_conflict(path):
        return False
    full = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
    if (full + os.sep).startswith(LIB + os.sep):
        return full.startswith(LIB_OK)
    return not full.startswith(NO_DELETE_PREFIX)


def preview_kind(path, is_dir, size):
    if is_dir:
        return "dir"
    ext = os.path.splitext(path)[1].lower()
    if ext in PV_IMAGE:
        return "image" if (size or 0) <= PREVIEW_MAX_INLINE and ext not in (".heic", ".heif", ".tif", ".tiff") \
            else "thumb"
    if ext == ".pdf":
        return "pdf"
    if ext in PV_VIDEO:
        return "video"
    if ext in PV_AUDIO:
        return "audio"
    if ext in PV_TEXT or (not ext and (size or 0) < 2 * 1024 ** 2):
        return "text"
    return "thumb"


def kind_of(path, is_dir):
    if is_dir:
        ext = os.path.splitext(path)[1].lower()
        return EXT_KIND.get(ext, "Thư mục") if ext in (".app",) else "Thư mục"
    ext = os.path.splitext(path)[1].lower()
    return EXT_KIND.get(ext) or ((ext[1:].upper() + " tệp") if ext else "Tài liệu")


# ------------------------------------------------------------------ Lời khuyên "Có nên xóa?" (feature 002)
def A(what, ok, keep, tip="", when=""):
    """Lời khuyên 5 phần: Đây là gì, Xóa được gì, Vì sao nên cân nhắc, Nên làm gì, Nên xóa khi nào."""
    return {"what": what, "ok": ok, "keep": keep, "tip": tip, "when": when}


ADVICE = {
    "trash": A("Những gì bạn đã xóa trước đó nhưng vẫn nằm trong Thùng rác và vẫn chiếm ổ đĩa.",
               "Mọi thứ trong Thùng rác, nếu chắc không cần khôi phục.",
               "Sau khi dọn sạch thì không lấy lại được nữa, kể cả các file Spotless Mac vừa chuyển vào.",
               "Mở Thùng rác trong Finder lướt qua một lần trước khi dọn."),
    "tm_snap": A("Bản chụp nhanh Time Machine lưu tạm ngay trên ổ máy, được tạo mỗi giờ khi có bật Time Machine.",
                 "Tất cả: bản sao lưu thật trên ổ Time Machine không bị ảnh hưởng.",
                 "Mất khả năng khôi phục file về vài giờ trước khi chưa cắm ổ sao lưu. macOS cũng tự xóa chúng khi thiếu chỗ.",
                 "Đây thường là phần lớn của “Dữ liệu hệ thống”. Cần nhập mật khẩu máy."),
    "app_old": A("Ứng dụng đã lâu không mở, cùng dữ liệu đi kèm (cài đặt, cache).",
                 "App và dữ liệu đi kèm: tất cả vào Thùng rác, tải lại được từ App Store/trang chủ.",
                 "Dữ liệu đi kèm có thể chứa cài đặt, tài khoản đăng nhập hoặc file nội bộ của app (ví dụ lịch sử chat).",
                 "Nếu cần giữ dữ liệu, gỡ app bằng Finder thay vì Spotless Mac."),
    "app_recent": A("Ứng dụng bạn mới dùng gần đây (hoặc macOS chưa ghi nhận lần mở).",
                    "App bạn chắc chắn không dùng nữa.",
                    "Bạn vẫn đang dùng app này. Gỡ đi sẽ mất cả cài đặt và dữ liệu đi kèm của nó.",
                    "Xem dòng “Mở lần cuối” để quyết định. Thoát app trước khi xóa."),
    "sound_lib": A("Loop, nhạc cụ ảo và mẫu âm thanh của GarageBand/Logic Pro.",
                   "Toàn bộ, nếu bạn không dùng GarageBand (Tạo Nhạc) hay Logic.",
                   "Xóa vĩnh viễn (không vào Thùng rác). Nếu mở lại GarageBand sẽ phải tải lại vài GB.",
                   "Nếu đã gỡ GarageBand ở nhóm Ứng dụng thì nên xóa luôn phần này."),
    "docker_images": A("Image Docker không còn container nào dùng.",
                       "Image cũ, image thử nghiệm, các bản build trung gian.",
                       "Lần sau chạy project cần pull/build lại, có thể mất vài phút và tốn mạng.",
                       "Xem trước bằng lệnh: docker images"),
    "docker_containers": A("Container đã dừng (không chạy).",
                           "Container tạm, container thử nghiệm đã xong việc.",
                           "Dữ liệu ghi bên trong container (không nằm trong volume) sẽ mất.",
                           "Xem trước bằng lệnh: docker ps -a"),
    "docker_build": A("Cache của lệnh docker build.", "Toàn bộ.",
                      "Lần build kế tiếp chậm hơn một chút. Không mất dữ liệu.", ""),
    "docker_volumes": A("Volume Docker không gắn với container nào: thường là dữ liệu database (Postgres, MySQL, Mongo…).",
                        "Volume của project đã bỏ hoặc dữ liệu thử nghiệm.",
                        "Đây là DỮ LIỆU THẬT. Xóa là mất database của project, không có Thùng rác.",
                        "Kiểm tra bằng: docker volume ls. Sao lưu volume quan trọng trước."),
    "dev_cache": A("Cache gói/thư viện của công cụ lập trình.",
                   "Toàn bộ: công cụ sẽ tự tải lại khi cần.",
                   "Lần build/cài đặt tiếp theo tải lại từ mạng, chậm hơn một chút.", ""),
    "dev_devsupport": A("Ký hiệu gỡ lỗi Xcode tải về cho từng phiên bản iOS/macOS bạn từng cắm máy.",
                        "Các phiên bản iOS cũ bạn không còn dùng.",
                        "Cắm lại thiết bị phiên bản đó thì Xcode tải lại (vài phút).", ""),
    "dev_archives": A("Bản build đã Archive trong Xcode (để nộp App Store/TestFlight).",
                      "Archive của bản đã phát hành lâu, app đã bỏ.",
                      "Cần archive (dSYM) để đọc crash log của các bản đang có người dùng.",
                      "Giữ lại archive của bản mới nhất mỗi app."),
    "dev_models": A("Model AI/dataset đã tải về máy.", "Model không còn dùng.",
                    "Muốn dùng lại phải tải lại, thường rất nặng (vài GB).", ""),
    "brew": A("File tải và phiên bản cũ của các gói Homebrew.", "Toàn bộ (chạy brew cleanup).",
              "Không thể quay về phiên bản cũ của gói mà không tải lại.", ""),
    "dotcache": A("Cache của công cụ dòng lệnh trong ~/.cache.",
                  "Phần lớn là cache tải về, tạo lại được.",
                  "Một số công cụ để model hoặc dữ liệu đáng giá ở đây. Xem tên thư mục trước khi xóa.",
                  "Bấm “Hiện trong Finder” để xem bên trong."),
    "sims_bad": A("Simulator của các phiên bản iOS đã gỡ, không mở được nữa.", "Toàn bộ.",
                  "Không có lý do giữ.", ""),
    "sims_runtime": A("Bộ chạy simulator iOS/watchOS/visionOS của Xcode.",
                      "Runtime của phiên bản iOS bạn không còn test.",
                      "Muốn test lại trên phiên bản đó phải tải lại trong Xcode (vài GB).",
                      "Giữ lại runtime mới nhất."),
    "android_avd": A("Máy ảo Android Emulator cùng dữ liệu bên trong.",
                     "Máy ảo cũ không còn dùng.",
                     "Mất app đã cài, dữ liệu, tài khoản đăng nhập trong máy ảo đó. Tắt máy ảo trước khi xóa.",
                     "Cách chuẩn: Android Studio → Device Manager → ⋮ → Delete."),
    "android_img": A("System image Android dùng để tạo máy ảo.",
                     "Phiên bản Android không còn dùng.",
                     "Máy ảo dùng image này sẽ không chạy được cho tới khi tải lại.",
                     "Tải lại trong Android Studio → SDK Manager."),
    "node_modules": A("Thư viện npm cài cho một project.",
                      "node_modules của project cũ/không còn làm.",
                      "Muốn chạy lại project phải npm install (tốn thời gian + mạng). Project đang làm thì giữ.",
                      "Xem ngày “Sửa lần cuối” để biết project còn dùng không."),
    "build_artifact": A("Thư mục sinh ra khi build/chạy dự án (Rust target, CocoaPods Pods, .next, .dart_tool, build…).",
                        "Toàn bộ thư mục: được tạo lại hoàn toàn từ mã nguồn.",
                        "Lần build kế tiếp lâu hơn vì phải biên dịch/tải lại, và cần mạng để tải thư viện. Đừng xóa nếu đang build dở hoặc làm việc offline.",
                        "Xóa ở dự án không còn làm việc là hợp lý nhất."),
    "venv": A("Môi trường ảo Python của một project.",
              "venv của project cũ.",
              "Muốn chạy lại phải tạo venv và pip install lại. Nếu thiếu requirements.txt có thể không biết cài gì.",
              "Kiểm tra project có requirements.txt/pyproject.toml trước."),
    "installer": A("File cài đặt ứng dụng (.dmg, .pkg, .iso).",
                   "File cài đặt của app đã cài xong.",
                   "Nếu app chưa cài, hoặc bản này khó tải lại (bản cũ, bản có license), hãy giữ.", ""),
    "archive": A("File nén (.zip, .rar, .7z…).",
                 "File nén đã giải nén ra rồi.",
                 "Nếu chưa giải nén, đây có thể là bản duy nhất của dữ liệu bên trong.",
                 "Mở xem trước hoặc Quick Look để biết bên trong có gì."),
    "cache": A("Bộ nhớ đệm của ứng dụng trong ~/Library/Caches.",
               "Toàn bộ: app tự tạo lại.",
               "App có thể mở chậm hơn lần đầu, có thể phải tải lại ảnh/thumbnail.",
               "Thoát app đó trước khi xóa."),
    "appcache": A("Thư mục cache bên trong dữ liệu của app (thường là app Electron như Discord, Slack, VS Code, Zalo…).",
                  "Toàn bộ: chỉ là dữ liệu tạm.",
                  "App sẽ tải lại ảnh/nội dung, lần mở đầu chậm hơn.",
                  "Thoát app đó trước khi xóa."),
    "appdata": A("Dữ liệu chính của ứng dụng: tin nhắn, file đã nhận, cài đặt, tài khoản.",
                 "Chỉ khi bạn đã gỡ app hoặc không cần dữ liệu trên máy nữa.",
                 "Xóa nguyên thư mục = mất lịch sử, file đã tải, cài đặt; app có thể bị đăng xuất hoặc lỗi.",
                 "Nên dọn từ bên trong app (mục quản lý bộ nhớ/dung lượng trong Cài đặt của app)."),
    "backup": A("Bản sao lưu iPhone/iPad trên máy.",
                "Bản sao lưu của máy cũ đã bán hoặc đã có bản sao lưu iCloud mới hơn.",
                "Đây có thể là bản sao lưu DUY NHẤT của tin nhắn, ảnh, dữ liệu app trên điện thoại.",
                "Kiểm tra iPhone → Cài đặt → [tên] → iCloud → Sao lưu iCloud trước khi xóa."),
    "logs": A("Nhật ký hoạt động của các ứng dụng.", "Toàn bộ.",
              "Chỉ cần nếu đang gửi báo lỗi cho nhà phát triển.", ""),
}

# "Nên xóa khi nào" cho từng nhóm Đề xuất
WHEN = {
    "trash": "Khi bạn đã lướt qua Thùng rác và chắc chắn không cần khôi phục gì. Làm sau cùng, vì các file Spotless Mac vừa chuyển vào cũng nằm ở đây.",
    "tm_snap": "Khi ổ đĩa sắp đầy và bạn cần chỗ ngay. Không cần làm thường xuyên: macOS tự xóa snapshot khi thiếu chỗ.",
    "app_old": "Khi app đã hơn 6 tháng không mở và bạn không nhớ dùng nó vào việc gì. Cần lại thì tải lại được.",
    "app_recent": "Chỉ khi bạn đã quyết định thôi dùng app này hẳn (ví dụ đã chuyển sang app khác) và đã xuất/sao lưu dữ liệu cần giữ.",
    "sound_lib": "Khi bạn không còn làm nhạc bằng GarageBand/Logic, hoặc đã gỡ các app đó. Còn dùng thì giữ.",
    "docker_images": "Khi xong một đợt làm việc và cần chỗ, sau khi chạy docker images mà không thấy image nào đang cần. Tránh làm đúng lúc sắp deploy hoặc đang không có mạng.",
    "docker_containers": "Khi các container đó đã xong việc (kiểm tra bằng docker ps -a). Đừng xóa container chứa dữ liệu chưa sao lưu.",
    "docker_build": "Bất cứ lúc nào cần chỗ; hợp lý nhất khi ổ gần đầy hoặc sau khi xong dự án.",
    "docker_volumes": "Chỉ khi chắc chắn project dùng volume đó đã bỏ hẳn hoặc dữ liệu đã được sao lưu. Còn do dự thì đừng xóa.",
    "dev_cache": "Khi cần chỗ, hoặc khi build báo lỗi lạ nghi cache hỏng. Nên làm khi có mạng vì lần build sau phải tải lại.",
    "dev_devsupport": "Khi bạn đã nâng iPhone/iPad lên iOS mới và không còn cắm thiết bị chạy bản cũ.",
    "dev_archives": "Khi app đã phát hành hơn 1 năm hoặc đã có archive mới hơn của cùng app. Luôn giữ bản mới nhất của mỗi app.",
    "dev_models": "Khi bạn không còn chạy model/dataset đó (hơn vài tháng) và chấp nhận tải lại nếu cần.",
    "brew": "Làm đều đặn mỗi vài tuần: rất an toàn vì chỉ dọn bản cũ.",
    "dotcache": "Khi cần chỗ và bạn đã xem tên thư mục, biết công cụ nào sinh ra nó. Thư mục chứa model thì để nguyên trừ khi không dùng nữa.",
    "sims_bad": "Ngay bây giờ: simulator này không còn mở được.",
    "sims_runtime": "Khi bạn không còn test trên phiên bản iOS/watchOS đó. Giữ lại runtime mới nhất.",
    "android_avd": "Khi dự án dùng máy ảo đó đã xong và bạn không cần dữ liệu bên trong. Xóa qua Android Studio → Device Manager.",
    "android_img": "Khi bạn không còn tạo máy ảo bằng phiên bản Android đó.",
    "node_modules": "Khi project đã hơn vài tháng không đụng tới. Project đang làm thì giữ để khỏi cài lại.",
    "build_artifact": "Khi dự án đã lâu không build, hoặc khi bạn cần chỗ. Build lại sẽ tạo lại thư mục này.",
    "venv": "Khi project Python đã bỏ, hoặc khi venv bị lỗi và bạn muốn tạo lại cho sạch.",
    "installer": "Ngay sau khi cài xong app. Hoặc khi file nằm trong Tải về hơn vài tuần mà bạn vẫn chưa cài.",
    "archive": "Sau khi đã giải nén và kiểm tra dữ liệu bên trong đầy đủ.",
    "cache": "Khi cần chỗ, hoặc khi app chạy chậm/lỗi lạ (cache hỏng). Thoát app trước.",
    "appcache": "Khi cần chỗ, hoặc khi app lag/lỗi hiển thị. Không cần làm thường xuyên.",
    "appdata": "Chỉ khi bạn đã gỡ app, hoặc dọn từ bên trong app vẫn chưa đủ. App còn dùng hằng ngày thì dọn trong Cài đặt của app thay vì xóa thư mục.",
    "backup": "Khi đã có bản sao lưu iCloud mới hơn, hoặc điện thoại/máy tính bảng đó không còn dùng.",
    "logs": "Bất cứ lúc nào cần chỗ, hoặc sau khi xử lý xong lỗi bạn đang điều tra.",
}
for _k, _w in WHEN.items():
    ADVICE[_k]["when"] = _w
assert all(ADVICE[k].get("when") for k in ADVICE), [k for k in ADVICE if not ADVICE[k].get("when")]


# Thư mục con thường gặp trong dữ liệu của app Electron/Chromium: tên -> (rủi ro, đây là gì, xóa được, cân nhắc, khi nào)
ELECTRON_DIRS = {
    "CertificateRevocation": ("safe", "Danh sách chứng chỉ bị thu hồi (CRLSet) mà lõi Chromium tải về để kiểm tra kết nối an toàn.",
                              "Toàn bộ: tự tải lại khi app mở.", "Không mất dữ liệu nào của bạn. Chỉ tốn vài MB mạng để tải lại.",
                              "Bất cứ lúc nào, thường chỉ vài MB nên không đáng làm riêng. Xóa kèm các cache khác khi dọn app."),
    "Crashpad": ("safe", "Báo cáo sự cố (crash dump) chờ gửi về nhà phát triển.", "Toàn bộ.",
                 "Mất các báo cáo lỗi chưa gửi; không ảnh hưởng dữ liệu của bạn.", "Khi cần chỗ; hoặc sau khi app đã hết crash."),
    "component_crx_cache": ("safe", "Gói thành phần Chromium (CRX) đã tải về.", "Toàn bộ: tự tải lại.", "Chỉ tải lại một lần.", "Khi cần chỗ."),
    "extensions_crx_cache": ("safe", "Bản tải về của các tiện ích mở rộng.", "Toàn bộ: tự tải lại.", "Tiện ích cài lại từ cache nên chậm hơn lần đầu.", "Khi cần chỗ."),
    "GrShaderCache": ("safe", "Cache shader đồ họa.", "Toàn bộ.", "Lần mở đầu vẽ giao diện chậm hơn một chút.", "Khi cần chỗ hoặc khi giao diện app bị lỗi hiển thị."),
    "GraphiteDawnCache": ("safe", "Cache shader đồ họa (Dawn/Graphite).", "Toàn bộ.", "Lần mở đầu vẽ giao diện chậm hơn một chút.", "Khi cần chỗ hoặc khi app lỗi hiển thị."),
    "ShaderCache": ("safe", "Cache shader đồ họa.", "Toàn bộ.", "Lần mở đầu vẽ giao diện chậm hơn một chút.", "Khi cần chỗ hoặc khi app lỗi hiển thị."),
    "Shared Dictionary": ("safe", "Từ điển nén dùng chung do trang web/app tải về để tải nhanh hơn.", "Toàn bộ.", "Lần tải kế tiếp hơi chậm.", "Khi cần chỗ."),
    "blob_storage": ("safe", "Dữ liệu tạm của trang web/app (blob).", "Toàn bộ khi app đã đóng.", "Đóng app trước, kẻo mất dữ liệu đang dùng dở.", "Sau khi thoát hẳn app, khi cần chỗ."),
    "Dictionaries": ("safe", "Từ điển kiểm tra chính tả đã tải về.", "Toàn bộ: tự tải lại.", "Cần mạng để tải lại.", "Khi cần chỗ."),
    "logs": ("safe", "Nhật ký hoạt động của app.", "Toàn bộ.", "Mất thông tin để điều tra lỗi cũ.", "Khi cần chỗ, hoặc sau khi xử lý xong lỗi."),
    "Service Worker": ("review", "Dữ liệu chạy ngầm và bộ nhớ đệm offline của giao diện web trong app.", "Thường xóa được: app tải lại khi mở.",
                       "Một số nội dung chỉ dùng được offline sẽ phải tải lại; chưa đến mức mất dữ liệu cá nhân.", "Khi app lỗi hiển thị lạ hoặc cần chỗ; thoát app trước."),
    "Session Storage": ("review", "Trạng thái các cửa sổ/tab đang mở của app (để khôi phục sau khi mở lại).", "Xóa được.",
                        "App có thể không khôi phục lại các cửa sổ cũ.", "Khi app mở chậm hoặc treo ở màn hình cũ."),
    "Local Storage": ("careful", "Cài đặt và mã đăng nhập (token) mà giao diện web của app lưu trên máy.", "Chỉ khi chấp nhận đăng nhập lại.",
                      "Xóa sẽ bị đăng xuất và mất cài đặt cục bộ của app.", "Khi app không đăng nhập được hoặc bạn muốn đăng xuất sạch khỏi máy này."),
    "IndexedDB": ("careful", "Cơ sở dữ liệu cục bộ của giao diện web trong app (có thể gồm dữ liệu offline, cache hội thoại).", "Chỉ khi chấp nhận app tải lại dữ liệu hoặc đăng nhập lại.",
                  "Dữ liệu chỉ có trên máy (nếu có) sẽ mất; dữ liệu đã đồng bộ lên tài khoản thì lấy lại được.", "Khi app đồng bộ lỗi, hoặc bạn không dùng app nữa."),
    "Cookies": ("careful", "Cookie đăng nhập của app.", "Chỉ khi chấp nhận đăng nhập lại.", "Bị đăng xuất khỏi mọi dịch vụ của app.", "Khi cần đăng xuất sạch hoặc khi đăng nhập bị kẹt."),
    "Network": ("careful", "Cookie và trạng thái mạng của app.", "Chỉ khi chấp nhận đăng nhập lại.", "Bị đăng xuất.", "Khi đăng nhập bị kẹt."),
    "Partitions": ("careful", "Dữ liệu từng phân vùng web của app (đăng nhập, lưu trữ cục bộ).", "Chỉ khi chấp nhận đăng nhập lại.", "Bị đăng xuất, mất cài đặt cục bộ.", "Khi gỡ app hoặc khi đăng nhập bị kẹt."),
    "databases": ("careful", "Cơ sở dữ liệu web cục bộ của app.", "Chỉ khi chấp nhận mất dữ liệu cục bộ.", "Có thể mất dữ liệu chỉ lưu trên máy.", "Khi gỡ app hoặc khi app báo lỗi dữ liệu."),
    "WebStorage": ("careful", "Kho lưu trữ web cục bộ của app.", "Chỉ khi chấp nhận đăng nhập lại.", "Bị đăng xuất, mất cài đặt cục bộ.", "Khi gỡ app hoặc đăng nhập bị kẹt."),
    "vm_bundles": ("careful", "Máy ảo Linux mà Claude Desktop dựng để chạy chế độ Cowork (khoảng 10 GB trở lên).", "Cả thư mục nếu bạn không dùng Cowork.",
                   "Mất lịch sử và gói cài trong Cowork. Mở Cowork lần sau phải tải lại ~10 GB, và có thể phình lại.",
                   "Khi bạn không dùng Cowork nữa, hoặc ổ đĩa đang thiếu chỗ gấp. Thoát Claude trước."),
    "claude-code": ("review", "Các phiên bản Claude Code được Claude Desktop tải về để dùng nhúng.", "Các bản cũ (giữ bản mới nhất).",
                    "Xóa bản đang dùng làm tính năng Code trong Claude Desktop tải lại.", "Sau khi Claude Desktop đã cập nhật lên bản mới."),
    "Claude Extensions": ("careful", "Tiện ích (extension) bạn đã cài cho Claude Desktop.", "Chỉ tiện ích bạn không dùng.",
                          "Mất cấu hình và dữ liệu của tiện ích; phải cài lại.", "Khi bạn không dùng tiện ích đó nữa."),
}
GENERIC_REVIEW_WHEN = "Chỉ khi bạn đã gỡ app, hoặc không dùng nó nữa. Chưa chắc thì cứ để nguyên, hoặc chuyển vào Thùng rác trước và chờ 2–4 tuần."


def electron_advice(name):
    """(risk, advice) cho một thư mục con quen thuộc trong dữ liệu app Electron/Chromium; None nếu chưa nhận diện."""
    e = ELECTRON_DIRS.get(name)
    return (e[0], A(f"Thư mục “{name}”: {e[1]}", e[2], e[3], when=e[4])) if e else None


KNOWN_APPS = [  # (từ khóa trong đường dẫn, tên hiển thị, lời khuyên riêng)
    ("zalo", "Zalo", "Dữ liệu Zalo trên máy gồm tin nhắn, ảnh, video, file đã nhận. Dọn trong Zalo: Cài đặt → mục Dữ liệu/Quản lý dung lượng, xóa file đã tải thay vì xóa thư mục."),
    ("telegram", "Telegram", "Telegram lưu tin trên máy chủ, phần trên máy chủ yếu là cache ảnh/video. Dọn trong Telegram: Cài đặt → Nâng cao → Quản lý bộ nhớ cục bộ."),
    ("keepcoder", "Telegram", "Telegram lưu tin trên máy chủ, phần trên máy chủ yếu là cache ảnh/video. Dọn trong Cài đặt → Dữ liệu và bộ nhớ của Telegram."),
    ("discord", "Discord", "Tin nhắn Discord lưu trên máy chủ; dữ liệu trên máy chủ yếu là cache. Xóa sẽ phải đăng nhập lại."),
    ("slack", "Slack", "Tin nhắn Slack lưu trên máy chủ; xóa sẽ phải đăng nhập lại các workspace."),
    ("google/chrome", "Google Chrome", "Hồ sơ Chrome: lịch sử, cookie, mật khẩu đã lưu, tiện ích. Dọn trong Chrome: Cài đặt → Quyền riêng tư → Xóa dữ liệu duyệt web."),
    ("bravesoftware", "Brave", "Hồ sơ Brave: lịch sử, cookie, mật khẩu, ví. Dọn trong Brave: Cài đặt → Quyền riêng tư → Xóa dữ liệu duyệt web."),
    ("/code/", "VS Code", "Cấu hình và dữ liệu VS Code. Thư mục User/workspaceStorage của project cũ xóa được; giữ User/settings.json."),
    ("cursor", "Cursor", "Cấu hình và dữ liệu Cursor. workspaceStorage của project cũ xóa được."),
    ("jetbrains", "JetBrains", "Cấu hình/cache của các IDE JetBrains. Thư mục của phiên bản IDE cũ (vd PyCharm2024.1) xóa được nếu đã lên bản mới."),
    ("spotify", "Spotify", "Chủ yếu là nhạc tải offline và cache. Dọn trong Spotify: Cài đặt → Bộ nhớ."),
    ("whatsapp", "WhatsApp", "Tin nhắn và file đính kèm WhatsApp. Dọn trong WhatsApp: Cài đặt → Bộ nhớ và dữ liệu."),
    ("messenger", "Messenger", "Dữ liệu Messenger trên máy; tin nhắn vẫn còn trên máy chủ."),
    ("microsoft teams", "Microsoft Teams", "Chủ yếu là cache; tin nhắn lưu trên máy chủ."),
    ("com.microsoft.teams", "Microsoft Teams", "Chủ yếu là cache; tin nhắn lưu trên máy chủ."),
    ("orbstack", "OrbStack", "Ổ đĩa ảo chứa toàn bộ container, image, volume Docker và máy Linux. Không xóa file này; dọn bằng nhóm Docker ở tab Đề xuất hoặc lệnh docker system prune."),
    ("com.docker", "Docker Desktop", "Ổ đĩa ảo Docker Desktop. Không xóa file; dọn bằng docker system prune hoặc Docker Desktop → Troubleshoot."),
    ("adobe", "Adobe", "Dữ liệu/cache của ứng dụng Adobe. Xóa cache media trong Cài đặt của từng app Adobe."),
    ("application support/claude", "Claude", "Dữ liệu Claude Desktop: cache, máy ảo Cowork (vm_bundles, ~10 GB), phiên bản Claude Code nhúng. Dùng tab Công cụ → Dấu vết AI để dọn có chọn lọc. Hội thoại lưu trên tài khoản."),
    ("com.openai.chat", "ChatGPT", "Dữ liệu app ChatGPT trên máy. Hội thoại lưu trên tài khoản OpenAI; xóa sẽ phải đăng nhập lại."),
    ("application support/codex", "Codex", "Dữ liệu app Codex. Transcript phiên làm việc nằm ở ~/.codex/sessions; dùng tab Công cụ → Dấu vết AI để dọn theo tuổi."),
    ("steam", "Steam", "Game đã cài. Gỡ game trong Steam để giải phóng."),
    ("riot", "Riot Games", "Dữ liệu game Riot (Liên Minh, TFT). Gỡ qua Riot Client."),
    ("minecraft", "Minecraft", "Thế giới đã lưu và bản game. Sao lưu thư mục saves trước khi xóa."),
]
APP_CACHE_DIRS = ("Cache", "Code Cache", "GPUCache", "DawnCache", "DawnWebGPUCache", "DawnGraphiteCache",
                  "Service Worker/CacheStorage", "Service Worker/ScriptCache", "CachedData",
                  "CachedExtensionVSIXs", "ShaderCache", "GrShaderCache", "Crashpad/completed", "logs")
PERSONAL_DOC = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pages", ".numbers", ".key",
                ".psd", ".ai", ".sketch", ".fig", ".epub", ".txt", ".md", ".csv"}
VM_EXT = {".img", ".qcow2", ".vmdk", ".vdi", ".vhd", ".vhdx", ".hdd", ".raw", ".sparseimage", ".sparsebundle", ".utm"}
PKG_SUFFIX = (".photoslibrary", ".musiclibrary", ".tvlibrary", ".photolibrary", ".fcpbundle", ".imovielibrary",
              ".logicx", ".band", ".sparsebundle", ".utm", ".pvm")
_APPS_CACHE = {"t": 0, "names": {}}


def known_app(path):
    low = path.lower()
    for key, name, tip in KNOWN_APPS:
        if key in low:
            return name, tip
    return None, None


def installed_apps():
    if time.time() - _APPS_CACHE["t"] > 120:
        names = {}
        for base in APP_DIRS + ["/System/Applications"]:
            for n in listdir(base):
                if n.endswith(".app"):
                    names[re.sub(r"[^a-z0-9]", "", n[:-4].lower())] = n[:-4]
        _APPS_CACHE.update(t=time.time(), names=names)
    return _APPS_CACHE["names"]


def installed_match(filename):
    m = re.match(r"[A-Za-z]+", filename)
    token = m.group(0).lower() if m else ""
    if len(token) < 3:
        return None
    for norm, disp in installed_apps().items():
        if norm and (norm.startswith(token) or (len(norm) >= 4 and token.startswith(norm))):
            return disp
    return None


def app_folder_name(path):
    for marker in ("/Library/Application Support/", "/Library/Containers/", "/Library/Group Containers/"):
        if marker in path:
            return path.split(marker, 1)[1].split("/", 1)[0]
    return None


def advise_path(path, is_dir, size=None, used=None):
    """Trả (risk, advice) cho một file/thư mục bất kỳ (FR-003)."""
    name = os.path.basename(path)
    low = path.lower()
    ext = os.path.splitext(name)[1].lower()
    lib = LIB + os.sep
    if not deletable(path):
        return "careful", A("Thư mục hệ thống hoặc dữ liệu được Spotless Mac bảo vệ.",
                            "Không xóa trực tiếp trong Spotless Mac.",
                            "Xóa nhầm có thể làm hỏng app, mất mật khẩu (Keychain), khóa SSH hoặc dữ liệu cá nhân.",
                            "Mở vào bên trong để tìm mục con nặng; nhóm Đề xuất đã gom sẵn những phần xóa được.",
                            "Không xóa trong Spotless Mac. Chỉ đụng tới khi bạn hiểu rõ và làm thủ công bằng Finder.")
    if path.startswith(os.path.join(LIB, "Caches") + os.sep):
        return "safe", ADVICE["cache"]
    if "/data/library/caches/" in low or any(f"/{c.lower()}/" in low + "/" for c in APP_CACHE_DIRS if "/" not in c) \
            and "/library/application support/" in low:
        return "safe", ADVICE["appcache"]
    app_name, app_tip = known_app(path)
    if ext in VM_EXT or name.lower() in ("docker.raw", "data.img") or app_name in ("OrbStack", "Docker Desktop"):
        if app_name in ("OrbStack", "Docker Desktop"):
            return "careful", A(f"Ổ đĩa ảo của {app_name}.", "Không nên xóa file này trực tiếp.",
                                "Xóa là mất TOÀN BỘ container, image, volume (database) và máy ảo Linux.", app_tip,
                                "Chỉ khi bạn bỏ hẳn OrbStack/Docker. Còn dùng thì dọn bằng docker prune hoặc nhóm Docker ở tab Đề xuất.")
        return "careful", A("Ổ đĩa/ảnh máy ảo.", "Máy ảo bạn không còn dùng.",
                            "Bên trong là cả một hệ điều hành và dữ liệu của máy ảo đó.",
                            "Xóa máy ảo trong chính app quản lý nó (UTM, Parallels, VMware…).",
                            "Khi máy ảo đó đã bỏ hẳn và bạn đã lấy hết dữ liệu cần giữ ra ngoài.")
    if path.startswith(os.path.join(LIB, "Developer") + os.sep):
        if "deriveddata" in low or "/caches/" in low:
            return "safe", ADVICE["dev_cache"]
        if "devicesupport" in low:
            return "safe", ADVICE["dev_devsupport"]
        if "/archives/" in low:
            return "review", ADVICE["dev_archives"]
        return "review", A("Dữ liệu công cụ lập trình của Apple (Xcode, Simulator).", "Simulator/runtime cũ.",
                           "Simulator chứa app và dữ liệu test của bạn.", "Dùng nhóm Simulator ở tab Đề xuất để dọn an toàn hơn.",
                           "Khi bạn không còn dùng Xcode/Simulator, hoặc khi đã xong dự án dùng chúng.")
    if path.startswith(lib) and app_folder_name(path):
        folder = app_folder_name(path)
        disp = app_name or folder
        sub = path.split("/Library/Application Support/", 1)[1].split("/", 2)[1:2] if "/Library/Application Support/" in path else []
        ea = electron_advice(sub[0]) if sub else None
        if ea:
            return ea
        adv = dict(ADVICE["appdata"]); adv["what"] = f"Dữ liệu của ứng dụng {disp}: tin nhắn, file đã nhận, cài đặt, tài khoản."
        if app_tip:
            adv["tip"] = app_tip
        return "careful", adv
    if "/library/cloudstorage/" in low:
        svc = path.split("/Library/CloudStorage/", 1)[1].split("/", 1)[0] if "/Library/CloudStorage/" in path else "ổ đám mây"
        return "careful", A(f"File trên ổ đám mây ({svc}).", "File bạn không cần trên mọi thiết bị.",
                            "Xóa ở đây là xóa trên đám mây và mọi máy đồng bộ. Dung lượng thường không nằm trên máy này.",
                            "Muốn chỉ giải phóng máy này: chuột phải trong Finder → “Giải phóng dung lượng”/“Free up space”.",
                            "Chỉ khi bạn chắc chắn không cần file đó trên mọi thiết bị. Muốn lấy lại chỗ thì dùng “Giải phóng dung lượng”.")
    if "/library/mobile documents/" in low:
        return "careful", A("File trong iCloud Drive.", "File bạn không cần trên mọi thiết bị.",
                            "Xóa ở đây là xóa trên iCloud và MỌI thiết bị đồng bộ.",
                            "Muốn chỉ giải phóng máy này: chuột phải trong Finder → “Xóa bản tải về”.",
                            "Chỉ khi bạn chắc chắn không cần file đó trên mọi thiết bị. Muốn lấy lại chỗ thì dùng “Xóa bản tải về”.")
    if "/library/mail/" in low or "/library/messages/" in low:
        return "careful", A("Thư/tin nhắn và tệp đính kèm của app Mail/Tin nhắn.", "Tệp đính kèm cũ.",
                            "Xóa thẳng file có thể làm hỏng hộp thư hoặc lịch sử tin nhắn.",
                            "Xóa trong chính app Mail/Tin nhắn (Tin nhắn → Cài đặt → Giữ tin nhắn: 1 năm).",
                            "Khi bạn đã lưu những tệp đính kèm cần thiết ra nơi khác. Luôn xóa trong chính app, đừng xóa thẳng file.")
    if name.endswith(".photoslibrary"):
        return "careful", A("Thư viện app Ảnh (toàn bộ ảnh, video, album).", "Không nên xóa cả thư viện.",
                            "Đây là TOÀN BỘ ảnh của bạn. Xóa là mất hết nếu chưa bật Ảnh iCloud.",
                            "Xóa ảnh/video trong app Ảnh, hoặc bật “Tối ưu hóa dung lượng máy Mac” trong Ảnh → Cài đặt → iCloud.",
                            "Hầu như không bao giờ xóa cả thư viện. Chỉ khi bạn đã chuyển ảnh sang thư viện khác và đã kiểm tra đủ.")
    if name.endswith(PKG_SUFFIX):
        return "careful", A("Thư viện/dự án của một ứng dụng (iMovie, Final Cut, Logic, GarageBand…).",
                            "Dự án đã xuất xong, không cần chỉnh sửa lại.",
                            "Xóa là mất dự án gốc để chỉnh sửa.",
                            "Trong iMovie/Final Cut có thể xóa “tệp kết xuất” để giảm dung lượng mà vẫn giữ dự án.",
                            "Khi dự án đã xuất bản/giao xong và bạn sẽ không chỉnh sửa lại nữa.")
    if "/node_modules" in low:
        return "safe" if not is_dir or name == "node_modules" else "review", ADVICE["node_modules"]
    if "/.git/" in low:
        return "careful", A("Dữ liệu nội bộ của Git (lịch sử commit).", "Không xóa file lẻ trong .git.",
                            "Có thể làm hỏng repo, mất lịch sử chưa push.", "Thu gọn bằng lệnh: git gc --aggressive",
                            "Không bao giờ xóa file lẻ trong .git. Chỉ xóa cả dự án khi đã bỏ hẳn và đã push mọi thứ cần giữ.")
    for d in (".npm", ".gradle", ".m2", ".cargo/registry", ".pub-cache", ".nuget", ".cache/pip", "go/pkg/mod",
              "library/caches/pip"):
        if f"/{d}/" in low:
            return "safe", ADVICE["dev_cache"]
    if "/.cache/" in low:
        return "review", ADVICE["dotcache"]
    old = used and (time.time() - used) > 365 * 86400
    in_dl = path.startswith(os.path.join(HOME, "Downloads") + os.sep)
    age_tip = " File này đã hơn 1 năm không mở." if old else ""
    if not is_dir and ext in INSTALLER_EXT:
        app = installed_match(name)
        if app:
            return "safe", A(f"File cài đặt. Máy đã cài {app}.", "Xóa được: app đã cài xong, file này không còn cần.",
                             "Chỉ giữ nếu bạn cần đúng phiên bản này để cài lại.", "Cần thì tải bản mới từ trang chủ." + age_tip,
                             "Ngay bây giờ: app đã được cài xong.")
        return "review", A("File cài đặt; Spotless Mac không thấy app tương ứng trong Ứng dụng.",
                           "Nếu đã cài vào nơi khác hoặc không định cài nữa.",
                           "Có thể bạn chưa cài app này. Xóa thì phải tải lại.", "Mở file để kiểm tra trước." + age_tip,
                           "Khi bạn xác nhận không còn định cài app đó, hoặc app đã được cài từ nguồn khác (App Store, Homebrew…).")
    if not is_dir and (ext in ARCHIVE_EXT or name.lower().endswith((".tar.gz", ".tar.xz"))):
        stem = re.sub(r"\.(tar\.gz|tar\.xz|tar\.bz2|zip|rar|7z|tar|gz|tgz|bz2|xz)$", "", name, flags=re.I)
        if stem and os.path.isdir(os.path.join(os.path.dirname(path), stem)):
            return "safe", A("File nén, đã có thư mục giải nén cùng tên bên cạnh.", "Xóa được file nén.",
                             "Chỉ giữ nếu cần gửi lại nguyên file nén cho người khác.", "",
                             "Ngay bây giờ nếu bạn đã mở thư mục giải nén và thấy đủ dữ liệu.")
        return "review", dict(ADVICE["archive"], tip=ADVICE["archive"]["tip"] + age_tip,
                              when="Sau khi bạn đã giải nén và kiểm tra đủ dữ liệu bên trong. Chưa mở thử thì đừng xóa: đây có thể là bản duy nhất.")
    if not is_dir and (ext in PV_IMAGE or ext in PV_VIDEO or ext in PV_AUDIO or ext in (".mkv", ".avi")):
        kind = "Ảnh" if ext in PV_IMAGE else "Video" if ext in PV_VIDEO | {".mkv", ".avi"} else "Âm thanh"
        return ("review" if in_dl and old else "careful"), A(
            f"{kind} cá nhân.", "Bản trùng, bản đã có trong app Ảnh/iCloud/Google Photos, hoặc file tải tạm.",
            "Ảnh/video cá nhân không tạo lại được. Chỉ xóa khi chắc đã có bản sao ở nơi khác.",
            "Xem trước ở khung bên phải hoặc nhấn Space để xem toàn màn hình." + age_tip,
            "Khi bạn chắc chắn đã có bản sao ở nơi khác (Ảnh iCloud, ổ ngoài, Google Photos), hoặc là file tải tạm/ảnh chụp màn hình đã dùng xong. "
            "Ảnh/video trong Tải về quá 1 năm là ứng viên tốt.")
    if not is_dir and ext in PERSONAL_DOC:
        return ("review" if in_dl and old else "careful"), A(
            "Tài liệu cá nhân/công việc.", "Bản nháp cũ, bản trùng, tài liệu tải tạm đã dùng xong.",
            "Có thể là bản duy nhất (bài tập, báo cáo, hợp đồng). Xóa nhầm khó lấy lại sau khi dọn Thùng rác.",
            "Xem trước để chắc chắn." + age_tip,
            "Khi tài liệu đã nộp/xong việc và bạn có bản lưu ở nơi khác (email, Drive, USB). Bản duy nhất thì đừng xóa.")
    if is_dir:
        if app_name:
            return "careful", A(f"Thư mục của {app_name}.", "Phần cache/tệp tạm bên trong.",
                                "Có thể chứa dữ liệu chính của app.", app_tip,
                                "Khi bạn đã gỡ app đó, hoặc chỉ xóa phần cache/tệp tạm bên trong.")
        return "review", A("Thư mục của bạn.", "Thư mục project/tải về đã không còn dùng.",
                           "Bên trong có thể có file quan trọng.",
                           "Bấm đúp để mở vào trong và xem từng mục trước khi xóa cả thư mục." + age_tip,
                           "Khi project/thư mục này đã hết dùng và bạn đã mở ra kiểm tra nội dung bên trong.")
    return "review", A("File không rõ mục đích.", "Nếu bạn nhận ra và không cần nữa.",
                       "Spotless Mac không đoán được file này dùng làm gì; có thể là dữ liệu của app hoặc project.",
                       "Mở xem trước, hoặc Hiển thị trong Finder để xem nó nằm cạnh những gì." + age_tip,
                       "Chỉ khi bạn nhận ra file đó và biết chắc không cần nữa. Không nhận ra thì để nguyên.")


def scan_appdata(items, warn):
    """Nhóm mới: cache trong dữ liệu app (an toàn) + dữ liệu app lớn (cẩn thận) — feature 002 US3."""
    fda = has_fda()
    asup = os.path.join(LIB, "Application Support")
    bases = [(asup, n) for n in listdir(asup)]
    if fda:
        for root in ("Containers", "Group Containers"):
            r = os.path.join(LIB, root)
            bases += [(r, n) for n in listdir(r)]
    bases = [(r, n) for r, n in bases if not n.startswith("com.apple.") and not n.startswith("group.com.apple.")
             and n not in ("MobileSync", "CrashReporter", "AddressBook", "CallHistoryDB", "Knowledge", "CloudDocs")
             and os.path.isdir(os.path.join(r, n)) and not os.path.islink(os.path.join(r, n))]
    caches = []
    for r, n in bases:
        p = os.path.join(r, n)
        for c in APP_CACHE_DIRS:
            q = os.path.join(p, c)
            if os.path.isdir(q) and not os.path.islink(q):
                caches.append((n, c, q))
        q = os.path.join(p, "Data/Library/Caches")
        if os.path.isdir(q):
            caches.append((n, "Caches", q))
        # hồ sơ trình duyệt Chromium: <app>/Default/Cache… và <app>/Profile N/Cache…
        for sub in listdir(p):
            if sub == "Default" or sub.startswith("Profile "):
                for c in ("Cache", "Code Cache", "GPUCache", "Service Worker/CacheStorage"):
                    q = os.path.join(p, sub, c)
                    if os.path.isdir(q):
                        caches.append((n, f"{sub}/{c}", q))
    cache_sizes = du_many([q for _, _, q in caches])
    cached_by_app = {}
    for (n, c, q), s in zip(caches, cache_sizes):
        cached_by_app[n] = cached_by_app.get(n, 0) + s
        if s >= CACHE_MIN_BYTES:
            name = known_app(q)[0] or n
            add(items, "appcache", f"{name}: bộ nhớ đệm ({c})", s, path=q, risk="safe", mtime=mtime_of(q),
                note=home_short(q), akey="appcache")
    big = [(r, n) for r, n in bases]
    sizes = du_many([os.path.join(r, n) for r, n in big])
    for (r, n), s in zip(big, sizes):
        if s >= 300 * 1024 ** 2:
            p = os.path.join(r, n)
            risk, adv = advise_path(p, True)
            name = known_app(p)[0] or n
            rest = s - cached_by_app.get(n, 0)
            note = f"Trong đó ~{human(cached_by_app[n])} là cache (đã liệt kê ở nhóm trên)." if cached_by_app.get(n, 0) > CACHE_MIN_BYTES else ""
            add(items, "appdata", f"Dữ liệu {name}", s, path=p, risk="careful", mtime=mtime_of(p),
                note=note, advice=adv)


def home_short(p):
    return "~" + p[len(HOME):] if p.startswith(HOME) else p


def make_entry(path, st=None, size=None, group=None):
    """Tạo/cập nhật Entry cho một đường dẫn; id ổn định theo đường dẫn trong một phiên."""
    try:
        st = st or os.lstat(path)
    except OSError:
        return None
    import stat as _stat
    is_dir = _stat.S_ISDIR(st.st_mode)
    if size is None and not is_dir:
        size = (getattr(st, "st_blocks", 0) * 512) or st.st_size
    eid = PATH2ID.get(path) or uuid.uuid4().hex[:12]
    old = ENTRIES.get(eid, {})
    e = {
        "id": eid, "name": os.path.basename(path) or path, "path": path,
        "kind": old.get("kind") or kind_of(path, is_dir),
        "size": size if size is not None else (DIRSIZE.get(path) if is_dir else None),
        "mtime": st.st_mtime, "is_dir": is_dir,
        # thư mục: atime bị chính lệnh du cập nhật, nên dùng ngày sửa
        "used": old.get("used") or (st.st_mtime if is_dir else st.st_atime),
        "deletable": deletable(path), "preview": preview_kind(path, is_dir, size), "group": group,
        "kept": bool(keep_conflict(path)),
    }
    try:
        e["risk"], e["advice"] = advise_path(path, is_dir, e["size"], e["used"])
    except Exception:
        e["risk"], e["advice"] = "review", None
    ENTRIES[eid] = e
    PATH2ID[path] = eid
    return e


def enrich_mdls(entries):
    """Lấy Loại (đã bản địa hóa) + Lần dùng cuối từ Spotlight theo lô (research R3)."""
    if not entries or not shutil.which("mdls"):
        return
    for i in range(0, len(entries), 200):
        chunk = entries[i:i + 200]
        r = run(["mdls", "-raw", "-name", "kMDItemKind", "-name", "kMDItemLastUsedDate"]
                + [e["path"] for e in chunk], 60)
        if not r or r.returncode != 0:
            continue
        parts = r.stdout.split("\0")
        if len(parts) < 2 * len(chunk):
            continue
        for j, e in enumerate(chunk):
            kind, used = parts[2 * j].strip(), parts[2 * j + 1].strip()
            if kind and kind != "(null)":
                e["kind"] = kind
            e["never"] = not used or used == "(null)"
            if used and used != "(null)":
                try:
                    e["used"] = calendar.timegm(time.strptime(used[:19], "%Y-%m-%d %H:%M:%S"))
                except ValueError:
                    pass
            try:
                e["risk"], e["advice"] = advise_path(e["path"], e["is_dir"], e["size"], e["used"])
            except Exception:
                pass


def forget_path(path):
    """Gỡ một đường dẫn (và mọi thứ bên trong) khỏi mọi danh sách sau khi xóa."""
    pre = path.rstrip(os.sep) + os.sep
    gone = lambda q: q and (q == path or q.startswith(pre))
    with LOCK:
        for k in [k for k, v in ENTRIES.items() if gone(v["path"])]:
            PATH2ID.pop(ENTRIES[k]["path"], None)
            ENTRIES.pop(k, None)
        for name in TABS:
            TABS[name] = [e for e in TABS[name] if not gone(e["path"])]
        for k in [k for k, v in ITEMS.items() if gone(v.get("path"))]:
            ITEMS.pop(k, None)
        STATE["items"] = [x for x in STATE["items"] if not gone(x.get("path"))]
        for q in [q for q in DIRSIZE if gone(q)]:
            DIRSIZE.pop(q, None)
        parent = os.path.dirname(path)
        while parent.startswith(HOME):  # dung lượng thư mục cha không còn đúng
            DIRSIZE.pop(parent, None)
            if parent == HOME:
                break
            parent = os.path.dirname(parent)


def scan_downloads():
    base = os.path.join(HOME, "Downloads")
    now = time.time()
    names = [n for n in listdir(base) if not n.startswith(".")]
    paths = [os.path.join(base, n) for n in names]
    dirs = [p for p in paths if os.path.isdir(p) and not os.path.islink(p)]
    dsz = dict(zip(dirs, du_many(dirs)))
    out = [e for e in (make_entry(p, size=dsz.get(p)) for p in paths) if e]
    enrich_mdls(out)
    for e in out:
        age = (now - (e["used"] or e["mtime"])) / 86400
        e["group"] = "old1y" if age > 365 else "old3m" if age > 90 else "recent"
    out.sort(key=lambda e: -(e["size"] or 0))
    return out


def _dir_size_job(path):
    try:
        size = du(path)
        DIRSIZE[path] = size
        eid = PATH2ID.get(path)
        if eid in ENTRIES:
            ENTRIES[eid]["size"] = size
    finally:
        DIR_PENDING.discard(path)


def in_home(path):
    rp = os.path.realpath(path)
    return rp == HOME or rp.startswith(HOME + os.sep)


def browse(eid):
    if eid:
        e = ENTRIES.get(eid)
        if not e or not e["is_dir"]:
            return None
        path = e["path"]
    else:
        path = HOME
    if not in_home(path) or not os.path.isdir(path):
        return None
    children = []
    it = []
    try:
        with os.scandir(path) as sc:
            for x in sc:
                it.append(x)
    except OSError:
        pass  # lấy được bao nhiêu hiện bấy nhiêu
    for d in it:
        try:
            st = d.stat(follow_symlinks=False)
        except OSError:
            continue
        e = make_entry(d.path, st)
        if not e:
            continue
        cloud = any(seg in d.path for seg in ("/Library/CloudStorage/", "/Library/Mobile Documents/")) \
            or d.path in MEDIA_SKIP
        if e["is_dir"] and not cloud and d.path not in DIRSIZE and d.path not in DIR_PENDING:
            DIR_PENDING.add(d.path)
            SIZE_POOL.submit(_dir_size_job, d.path)
        children.append(e)
    files = [c for c in children if not c["is_dir"]]
    if len(files) <= 400:
        enrich_mdls(files)
    crumbs, cur = [], path
    while True:
        ce = make_entry(cur) if cur != HOME else None
        crumbs.append({"id": ce["id"] if ce else None,
                       "name": "Thư mục nhà" if cur == HOME else os.path.basename(cur)})
        if cur == HOME or not cur.startswith(HOME):
            break
        cur = os.path.dirname(cur)
    crumbs.reverse()
    pending = sum(1 for c in children if c["is_dir"] and c["path"] in DIR_PENDING)
    for c in children:
        if c["is_dir"] and c["path"] in DIRSIZE:
            c["size"] = DIRSIZE[c["path"]]
    return {"dir": {"id": eid, "path": path}, "crumbs": crumbs, "children": children, "pending": pending}


def thumb_for(e, size=1024):
    """Hình thu nhỏ do Quick Look tạo (research R1); None nếu không có."""
    out = os.path.join(thumb_dir(), f"{e['id']}-{size}.png")
    if os.path.exists(out):
        return out
    if not shutil.which("qlmanage") or not os.path.exists(e["path"]):
        return None
    tmp = tempfile.mkdtemp(dir=thumb_dir())
    run(["qlmanage", "-t", "-s", str(size), "-o", tmp, e["path"]], 20)
    made = [os.path.join(tmp, n) for n in listdir(tmp) if n.endswith(".png")]
    if made:
        os.replace(made[0], out)
    shutil.rmtree(tmp, ignore_errors=True)
    return out if os.path.exists(out) else None


def read_text(e, limit=64 * 1024):
    with open(e["path"], "rb") as f:
        data = f.read(limit + 1)
    text = data[:limit].decode("utf-8", errors="replace")
    lines = text.splitlines()
    truncated = len(data) > limit or len(lines) > 200
    return {"text": "\n".join(lines[:200]), "truncated": truncated}


def quicklook(e):
    if not shutil.which("qlmanage") or not os.path.exists(e["path"]):
        return False
    old = QL_PROC[0]
    if old and old.poll() is None:
        old.terminate()
    QL_PROC[0] = subprocess.Popen(["qlmanage", "-p", e["path"]], stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
    return True


# ------------------------------------------------------------------ các bước quét
def scan_trash(items, warn):
    if not os.path.isdir(TRASH):
        return
    try:
        os.listdir(TRASH)
    except PermissionError:
        warn.append("Chưa đọc được Thùng rác và một phần ~/Library. Hãy bật “Toàn quyền truy cập ổ đĩa” cho "
                    + ("Spotless Mac" if APP_MODE else "Terminal") + ", rồi mở lại tool.")
        return
    add(items, "trash", "Dọn sạch Thùng rác", du(TRASH), path=TRASH, kind="empty_trash", risk="review",
        note="Xóa vĩnh viễn mọi thứ đang nằm trong Thùng rác.")


def scan_system(items, warn):
    r = run(["tmutil", "listlocalsnapshots", "/"], 30)
    if r and r.returncode == 0:
        snaps = [ln for ln in r.stdout.splitlines() if "com.apple" in ln]
        if snaps:
            add(items, "system", f"Snapshot Time Machine cục bộ ({len(snaps)} bản)", None,
                kind="admin_cmd", shell="tmutil deletelocalsnapshots /", risk="review", unknown_ok=True,
                note="macOS không cho biết dung lượng chính xác, thường từ vài đến vài chục GB. "
                     "Bản sao lưu trên ổ Time Machine vẫn giữ nguyên. Cần mật khẩu máy.")


def app_info(path):
    try:
        with open(os.path.join(path, "Contents/Info.plist"), "rb") as f:
            return plistlib.load(f)
    except Exception:
        return {}


def last_used(path):
    r = run(["mdls", "-raw", "-name", "kMDItemLastUsedDate", path], 20)
    s = (r.stdout.strip() if r else "")
    if s and s != "(null)":
        try:
            return calendar.timegm(time.strptime(s[:19], "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            pass
    return None


def app_leftovers(bid, name):
    L = os.path.join(HOME, "Library")
    c = []
    if bid:
        c += [f"{L}/Application Support/{bid}", f"{L}/Caches/{bid}", f"{L}/Preferences/{bid}.plist",
              f"{L}/Containers/{bid}", f"{L}/Saved Application State/{bid}.savedState",
              f"{L}/HTTPStorages/{bid}", f"{L}/WebKit/{bid}", f"{L}/Logs/{bid}"]
    if name and len(name) >= 4:
        c += [f"{L}/Application Support/{name}", f"{L}/Caches/{name}", f"{L}/Logs/{name}"]
    return [p for p in dict.fromkeys(c) if os.path.lexists(p) and p not in PROTECTED]


def scan_apps(items, warn):
    apps = []
    for base in APP_DIRS:
        for n in listdir(base):
            p = os.path.join(base, n)
            if n.endswith(".app") and not os.path.islink(p):
                apps.append(p)

    def one(p):
        info = app_info(p)
        bid = info.get("CFBundleIdentifier", "")
        if bid in SKIP_BUNDLES:
            return None
        name = info.get("CFBundleName") or os.path.basename(p)[:-4]
        extra = app_leftovers(bid, name)
        size = du(p) + sum(du(x) for x in extra)
        return p, bid, extra, size, last_used(p)

    with ThreadPoolExecutor(max_workers=8) as ex:
        res = [r for r in ex.map(one, apps) if r]
    now = time.time()
    for p, bid, extra, size, used in res:
        if size < APP_MIN_BYTES:
            continue
        if used:
            days = (now - used) / 86400
            note = "Mở lần cuối " + time.strftime("%d/%m/%Y", time.localtime(used))
            risk = "safe" if days > 180 else "review"
            if days > 180:
                note += f" (≈{int(days // 30)} tháng trước)"
        else:
            note, risk = "Chưa ghi nhận lần mở nào", "review"
        if extra:
            note += f" · gồm {len(extra)} thư mục dữ liệu đi kèm"
        add(items, "apps", os.path.basename(p)[:-4], size, path=p, kind="app", risk=risk, note=note,
            mtime=used, extra=extra)

    libs = [p for p in SOUND_LIBS if os.path.isdir(p)]
    if libs:
        add(items, "apps", "Thư viện âm thanh GarageBand / Logic", sum(du_many(libs)), kind="admin_cmd",
            shell="rm -rf " + " ".join(shlex.quote(p) for p in libs), risk="review",
            note="Loop và nhạc cụ ảo. Chỉ xóa nếu không dùng GarageBand (Tạo Nhạc). Cần mật khẩu máy, xóa vĩnh viễn.")


def scan_docker(items, warn):
    if not shutil.which("docker"):
        return
    r = run(["docker", "system", "df", "--format", "{{json .}}"], 60)
    if r is None or r.returncode != 0:
        warn.append("Docker/OrbStack chưa chạy nên chưa quét được phần này. Mở OrbStack rồi bấm “Quét lại”.")
        return
    spec = {
        "Images": ("Image không dùng", ["docker", "image", "prune", "-a", "-f"], "review",
                   "Xóa image không có container nào dùng. Lần sau cần pull/build lại."),
        "Containers": ("Container đã dừng", ["docker", "container", "prune", "-f"], "review",
                       "Xóa các container đang ở trạng thái dừng."),
        "Build Cache": ("Build cache", ["docker", "builder", "prune", "-a", "-f"], "safe",
                        "Cache khi build image; lần build sau chậm hơn một chút."),
        "Local Volumes": ("Volume không dùng", ["docker", "volume", "prune", "-a", "-f"], "careful",
                          "Volume chứa dữ liệu (ví dụ database). Chỉ xóa nếu chắc không cần."),
    }
    for line in r.stdout.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("Type") in spec:
            label, cmd, risk, note = spec[d["Type"]]
            add(items, "docker", label, parse_docker_size(d.get("Reclaimable")), cmd=cmd, kind="cmd",
                risk=risk, note=f"{note} Tổng {d.get('Size', '?')}, {d.get('TotalCount', '?')} mục.")


def scan_dev(items, warn):
    found = [(os.path.join(HOME, rel), label, risk, note) for rel, label, risk, note in DEV_PATHS
             if os.path.isdir(os.path.join(HOME, rel))]
    cache_dir = os.path.join(HOME, ".cache")
    for n in listdir(cache_dir):
        p = os.path.join(cache_dir, n)
        if n != "huggingface" and os.path.isdir(p) and not os.path.islink(p):
            found.append((p, f"~/.cache/{n}", "review", "Cache của công cụ dòng lệnh."))
    for (p, label, risk, note), s in zip(found, du_many([f[0] for f in found])):
        add(items, "dev", label, s, path=p, risk=risk, note=note, mtime=mtime_of(p))

    if shutil.which("brew"):
        r = run(["brew", "--cache"], 30)
        bc = r.stdout.strip() if r else ""
        if bc and os.path.isdir(bc):
            add(items, "dev", "Homebrew: file tải cũ", du(bc), cmd=["brew", "cleanup", "--prune=all", "-s"],
                kind="cmd", risk="safe", note="Chạy “brew cleanup”: xóa bản tải và phiên bản cũ.")


def xcode_ready():
    r = run(["xcode-select", "-p"], 10)
    return bool(r and r.returncode == 0 and ".app/" in r.stdout)


def scan_sims(items, warn):
    devdir = os.path.join(HOME, "Library/Developer/CoreSimulator/Devices")
    if os.path.isdir(devdir) and xcode_ready():
        r = run(["xcrun", "simctl", "list", "devices", "-j"], 60)
        try:
            data = json.loads(r.stdout)["devices"]
            bad = [d["udid"] for devs in data.values() for d in devs if not d.get("isAvailable", True)]
        except Exception:
            bad = []
        if bad:
            add(items, "sims", f"Simulator không còn dùng được ({len(bad)})",
                sum(du_many([os.path.join(devdir, u) for u in bad])),
                cmd=["xcrun", "simctl", "delete", "unavailable"], kind="cmd", risk="safe",
                note="Simulator của các phiên bản iOS đã gỡ.")
        r = run(["xcrun", "simctl", "runtime", "list", "-j"], 60)
        try:
            rts = json.loads(r.stdout)
        except Exception:
            rts = {}
        for rid, info in (rts.items() if isinstance(rts, dict) else []):
            ident = (info.get("runtimeIdentifier") or "").split(".")[-1]
            parts = ident.split("-")
            label = (parts[0] + " " + ".".join(parts[1:])) if len(parts) > 1 else (ident or rid)
            add(items, "sims", f"Runtime {label} (Xcode)", info.get("sizeBytes") or 0,
                cmd=["xcrun", "simctl", "runtime", "delete", rid], kind="cmd", risk="careful",
                note="Runtime simulator; muốn dùng lại phải tải lại trong Xcode.")

    avd = os.path.join(HOME, ".android/avd")
    avds = [os.path.join(avd, n) for n in listdir(avd) if n.endswith(".avd")]
    for p, s in zip(avds, du_many(avds)):
        ini = p[:-4] + ".ini"
        add(items, "sims", f"Máy ảo Android: {os.path.basename(p)[:-4]}", s, path=p, risk="careful",
            note="Máy ảo Android Emulator cùng dữ liệu bên trong.", mtime=mtime_of(p),
            extra=[ini] if os.path.exists(ini) else None)
    si = os.path.join(HOME, "Library/Android/sdk/system-images")
    imgs = [os.path.join(si, a, b) for a in listdir(si) for b in listdir(os.path.join(si, a))
            if os.path.isdir(os.path.join(si, a, b))]
    for p, s in zip(imgs, du_many(imgs)):
        add(items, "sims", f"Android system image: {os.path.relpath(p, si)}", s, path=p, risk="careful",
            note="Tải lại được trong Android Studio → SDK Manager.", mtime=mtime_of(p))


MEDIA_SKIP = {os.path.join(HOME, p) for p in ("Music/Music", "Music/iTunes", "Movies/TV", "Pictures/Photo Booth Library",
                                               # ổ đám mây (OneDrive, Google Drive, Dropbox, iCloud Drive): quét sẽ
                                               # bắt máy tải file về hoặc treo chờ mạng, và xóa ở đây là xóa trên mây
                                               "Library/CloudStorage", "Library/Mobile Documents")}
CLOUD_HINT = ("OneDrive", "Google Drive", "GoogleDrive", "Dropbox", "Box", "iCloud Drive")
ALWAYS_PERMANENT = {"cmd", "admin_cmd", "empty_trash", "clear_dir", "prune_old"}
BIG_SCAN_MIN = 10 * 1024 ** 2   # gom từ 10 MB, giao diện lọc theo ngưỡng người dùng chọn
SCAN_INFO = {"library": False}


# thư mục build của dự án: (file anh em bắt buộc, nhãn loại)
ARTIFACT_RULES = {
    "target": (("Cargo.toml",), "rust_target"),
    "Pods": (("Podfile",), "pods"),
    ".next": (("package.json",), "next"),
    ".nuxt": (("package.json",), "nuxt"),
    ".dart_tool": (("pubspec.yaml",), "dart_tool"),
    "build": (("pubspec.yaml", "build.gradle", "build.gradle.kts"), "build_dir"),
}
ARTIFACT_NOTES = {
    "rust_target": "Thư mục build của Rust. Tạo lại bằng cargo build",
    "pods": "Thư viện CocoaPods. Tạo lại bằng pod install",
    "next": "Cache build của Next.js. Tạo lại khi chạy next dev/build",
    "nuxt": "Cache build của Nuxt. Tạo lại khi chạy",
    "dart_tool": "Cache của Dart/Flutter. Tạo lại bằng flutter pub get",
    "build_dir": "Kết quả build (Flutter/Gradle). Tạo lại khi build",
}


def walk_home(items, step):
    """Một lượt đi qua thư mục người dùng.
    full=True: vùng bình thường (gom file cài đặt, node_modules, venv, file lớn).
    full=False: vùng đã có nhóm riêng (Library, OrbStack, cache ẩn, .git): chỉ gom file lớn cho tab Tệp lớn."""
    home_dev = os.stat(HOME).st_dev
    drop_dirs = (os.path.join(HOME, "Downloads") + os.sep, os.path.join(HOME, "Desktop") + os.sep)
    lib_ok = has_fda()
    SCAN_INFO["library"] = lib_ok
    SCAN_INFO["skipped"] = []
    envs, stack, count, big, pkgs = [], [(HOME, True)], 0, [], []
    while stack:
        d, full = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            while True:
                try:
                    e = next(it)
                except StopIteration:
                    break
                except OSError as err:  # thư mục treo/ngắt giữa chừng (ổ mạng, ổ đám mây…): bỏ qua phần còn lại
                    SCAN_INFO.setdefault("skipped", []).append(f"{home_short(d)} ({err.strerror or err})")
                    break
                try:
                    if e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if d == HOME and e.name in CLOUD_HINT:
                            continue
                        if (d == HOME and e.name == ".Trash") or e.path in MEDIA_SKIP or e.name.endswith(".app"):
                            continue
                        if e.stat(follow_symlinks=False).st_dev != home_dev:
                            continue
                        if e.name.endswith(PKG_SUFFIX):
                            if lib_ok:
                                pkgs.append(e.path)
                            continue
                        sub_full = full
                        if d == HOME and e.name == "Library":
                            if not lib_ok:
                                continue
                            sub_full = False
                        elif full and ((d == HOME and e.name in WALK_SKIP_TOP) or e.name == ".git"
                                       or e.path in WALK_SKIP_PATHS):
                            sub_full = False
                        if full and e.name == "node_modules":
                            envs.append((e.path, "node_modules"))
                            continue
                        if full and os.path.isfile(os.path.join(e.path, "pyvenv.cfg")):
                            envs.append((e.path, "venv"))
                            continue
                        rule = ARTIFACT_RULES.get(e.name) if full else None
                        if rule and any(os.path.exists(os.path.join(d, sib)) for sib in rule[0]):
                            envs.append((e.path, rule[1]))
                            continue
                        stack.append((e.path, sub_full))
                    elif e.is_file(follow_symlinks=False):
                        count += 1
                        if count % 5000 == 0:
                            step(f"Đang quét thư mục người dùng… {count:,} file".replace(",", "."))
                        st = e.stat(follow_symlinks=False)
                        size = getattr(st, "st_blocks", 0) * 512 or st.st_size
                        if full:
                            ext = os.path.splitext(e.name)[1].lower()
                            in_drop = e.path.startswith(drop_dirs)
                            if size >= MIN_INSTALLER_BYTES and (ext in INSTALLER_EXT or (ext in ARCHIVE_EXT and in_drop)):
                                add(items, "installers", e.name, size, path=e.path,
                                    risk="safe" if ext in INSTALLER_EXT else "review",
                                    note="File cài đặt" if ext in INSTALLER_EXT else "File nén", mtime=st.st_mtime)
                        if size >= BIG_SCAN_MIN:
                            big.append((e.path, st, size))
                except OSError:
                    continue

    step("Đang đọc thông tin tệp lớn…")
    big_entries = [e for e in (make_entry(p, st, sz) for p, st, sz in big) if e]
    for p, sz in zip(pkgs, du_many(pkgs)):
        if sz >= BIG_SCAN_MIN:
            e = make_entry(p, size=sz)
            if e:
                big_entries.append(e)
    enrich_mdls(big_entries)
    big_entries.sort(key=lambda e: -(e["size"] or 0))
    with LOCK:
        TABS["big"] = big_entries

    step("Đang tính dung lượng node_modules và môi trường ảo…")
    for (p, kind), s in zip(envs, du_many([p for p, _ in envs])):
        add(items, "envs", f"{os.path.basename(os.path.dirname(p))}/{os.path.basename(p)}", s, path=p,
            risk="review", mtime=mtime_of(p), akey={"node_modules": "node_modules", "venv": "venv"}.get(kind, "build_artifact"),
            note={"node_modules": "Cài lại bằng npm install", "venv": "Môi trường ảo Python, tạo lại được"}.get(
                kind, ARTIFACT_NOTES.get(kind, "Thư mục build, tạo lại được")))


def scan_caches(items, warn):
    base = os.path.join(HOME, "Library/Caches")
    skip = {"Homebrew", "pip", "Yarn"}
    paths = [os.path.join(base, n) for n in listdir(base) if not n.startswith("com.apple.") and n not in skip]
    paths = [p for p in paths if os.path.isdir(p) and not os.path.islink(p)]
    for p, s in zip(paths, du_many(paths)):
        if s >= CACHE_MIN_BYTES:
            add(items, "caches", os.path.basename(p), s, path=p, risk="safe", mtime=mtime_of(p))


def scan_backups(items, warn):
    base = os.path.join(HOME, "Library/Application Support/MobileSync/Backup")
    paths = [os.path.join(base, n) for n in listdir(base) if os.path.isdir(os.path.join(base, n))]
    for p, s in zip(paths, du_many(paths)):
        name, note = os.path.basename(p), ""
        try:
            with open(os.path.join(p, "Info.plist"), "rb") as f:
                info = plistlib.load(f)
            name = info.get("Device Name") or info.get("Display Name") or name
            if info.get("Last Backup Date"):
                note = "Sao lưu lần cuối " + info["Last Backup Date"].strftime("%d/%m/%Y")
        except Exception:
            pass
        add(items, "backups", name, s, path=p, risk="careful", note=note, mtime=mtime_of(p))


def scan_logs(items, warn):
    p = os.path.join(HOME, "Library/Logs")
    if os.path.isdir(p):
        add(items, "logs", "~/Library/Logs", du(p), path=p, kind="clear_dir", risk="safe",
            note="Xóa nội dung bên trong, giữ lại thư mục.")


def run_scan():
    items, warn = [], []

    def step(msg):
        with LOCK:
            STATE["step"] = msg

    steps = [
        ("Đang kiểm tra Thùng rác…", lambda: scan_trash(items, warn)),
        ("Đang kiểm tra snapshot Time Machine…", lambda: scan_system(items, warn)),
        ("Đang kiểm tra ứng dụng…", lambda: scan_apps(items, warn)),
        ("Đang kiểm tra Docker / OrbStack…", lambda: scan_docker(items, warn)),
        ("Đang kiểm tra công cụ lập trình…", lambda: scan_dev(items, warn)),
        ("Đang kiểm tra simulator & máy ảo…", lambda: scan_sims(items, warn)),
        ("Đang quét thư mục người dùng…", lambda: walk_home(items, step)),
        ("Đang kiểm tra thư mục Tải về…", lambda: TABS.__setitem__("downloads", scan_downloads())),
        ("Đang kiểm tra bộ nhớ đệm…", lambda: scan_caches(items, warn)),
        ("Đang kiểm tra dữ liệu ứng dụng…", lambda: scan_appdata(items, warn)),
        ("Đang kiểm tra bản sao lưu iPhone/iPad…", lambda: scan_backups(items, warn)),
        ("Đang kiểm tra nhật ký…", lambda: scan_logs(items, warn)),
    ]
    for msg, fn in steps:
        step(msg)
        try:
            fn()
        except Exception as e:
            import traceback
            traceback.print_exc(file=sys.stderr)
            warn.append(f"{msg.rstrip('…')}: lỗi {e}")
    if SCAN_INFO.get("skipped"):
        sk = SCAN_INFO["skipped"]
        warn.append(f"Bỏ qua {len(sk)} thư mục không phản hồi kịp: " + "; ".join(sk[:3]) + (" …" if len(sk) > 3 else ""))
    items.sort(key=lambda i: -(i["size"] or 0))
    with LOCK:
        ITEMS.clear()
        ITEMS.update({i["id"]: i for i in items})
        STATE.update(running=False, step="", items=items, warnings=warn, scanned_at=time.time(),
                     need_fda=any("Toàn quyền" in w for w in warn))
    record_scan(items)


def start_scan():
    with LOCK:
        if STATE["running"]:
            return
        STATE.update(running=True, step="Đang bắt đầu…")
    threading.Thread(target=run_scan, daemon=True).start()


# ------------------------------------------------------------------ xóa
def _force(func, path, _exc):
    try:
        os.chmod(os.path.dirname(path), 0o700)
        os.chmod(path, 0o700)
        func(path)
    except Exception:
        pass


def remove_path(p):
    if os.path.islink(p) or not os.path.isdir(p):
        os.unlink(p)
    else:
        shutil.rmtree(p, onerror=_force)
    return not os.path.lexists(p)


MOVED = []  # [(đường dẫn gốc, đường dẫn trong Thùng rác)] của thao tác đang chạy, dùng cho Hoàn tác


def trash_dir_for(p):
    """Thùng rác dùng cho một mục: ~/.Trash, hoặc .Trashes của chính ổ ngoài (đổi tên không qua ổ khác được)."""
    try:
        same = os.lstat(p).st_dev == os.stat(HOME).st_dev and mount_of(p) == mount_of(HOME)
    except OSError:
        same = True
    if same:
        return TRASH
    mp = mount_of(p)
    d = os.path.join(mp, ".Trashes", str(os.getuid()))
    try:
        os.makedirs(d, exist_ok=True)
        return d
    except OSError:
        return os.path.join(mp, ".SpotlessMac Trash")


def move_to_trash(p):
    """Đổi tên vào Thùng rác (cùng ổ đĩa, không sao chép). Ghi lại cặp đường dẫn để hoàn tác."""
    name = os.path.basename(p.rstrip("/"))
    tdir = trash_dir_for(p)
    dest = os.path.join(tdir, name)
    if os.path.lexists(dest):
        base, ext = os.path.splitext(name)
        stamp = time.strftime("%H.%M.%S")
        dest = os.path.join(tdir, f"{base} {stamp}{ext}")
        i = 2
        while os.path.lexists(dest):
            dest = os.path.join(tdir, f"{base} {stamp} {i}{ext}")
            i += 1
    os.makedirs(tdir, exist_ok=True)
    os.rename(p, dest)
    MOVED.append((p, dest))
    return dest


def finder_trash(p):
    r = run(["osascript", "-e", f'tell application "Finder" to delete (POSIX file "{as_str(p)}" as alias)'], 300)
    if r and r.returncode == 0:
        return True, ""
    err = (r.stderr.strip() if r else "hết thời gian chờ")
    if "-128" in err:
        err = "Đã hủy nhập mật khẩu"
    return False, err[-200:]


def run_admin(shell):
    r = run(["osascript", "-e", f'do shell script "{as_str(shell)}" with administrator privileges'], 3600)
    if r and r.returncode == 0:
        return True, ""
    err = (r.stderr.strip() if r else "hết thời gian chờ")
    if "-128" in err:
        err = "Đã hủy nhập mật khẩu"
    return False, err[-300:]


def ext_target_ok(full):
    """Đích của liên kết có nằm trên một ổ gắn ngoài, đủ sâu để không chạm vào gốc ổ không."""
    if not full.startswith("/Volumes/"):
        return False
    parts = [x for x in full[len("/Volumes/"):].split(os.sep) if x]
    if len(parts) < 2:
        return False  # không đụng vào gốc ổ hoặc thư mục cấp một của ổ
    try:
        return os.stat(os.path.join("/Volumes", parts[0])).st_dev != os.stat("/").st_dev
    except OSError:
        return False


def link_out_of_home(p):
    """Liên kết nằm trong thư mục nhà đã dẫn ra ngoài (None nếu không có)."""
    link = os.path.dirname(p)
    while link.startswith(HOME + os.sep) and not os.path.islink(link):
        link = os.path.dirname(link)
    return link if (os.path.islink(link) and link.startswith(HOME + os.sep)) else None


def unsafe_reason(p):
    """Lý do không được xóa (None = an toàn). Nói rõ để người dùng biết vì sao bị bỏ qua."""
    logical = os.path.normpath(p)
    if not logical.startswith(HOME + os.sep):
        return f"nằm ngoài thư mục nhà ({logical})"
    parent = os.path.realpath(os.path.dirname(p))
    full = os.path.join(parent, os.path.basename(p))
    if not full.startswith(HOME + os.sep):
        link = link_out_of_home(p)
        if link and ext_target_ok(full):
            return None  # bạn đã chuyển thư mục này sang ổ ngoài rồi để lại liên kết — vẫn dọn được
        via = f" qua liên kết {home_short(link)}" if link else ""
        return f"thực chất nằm ở {full}{via}, ngoài thư mục nhà, nên Spotless Mac không tự xóa"
    if full in PROTECTED:
        return "là thư mục được bảo vệ"
    return None


def is_safe(p):
    return unsafe_reason(p) is None


def is_safe_app(p):
    parent = os.path.realpath(os.path.dirname(p))
    return parent in [os.path.realpath(d) for d in APP_DIRS] and p.endswith(".app") \
        and app_info(p).get("CFBundleIdentifier") not in SKIP_BUNDLES


def app_running(p):
    r = run(["pgrep", "-f", re.escape(p + "/Contents/MacOS/")], 10)
    return bool(r and r.returncode == 0)


def clear_ok(p):
    """Được phép dọn RUỘT thư mục này không (bản thân thư mục vẫn được giữ lại)."""
    logical = os.path.normpath(p)
    if not logical.startswith(HOME + os.sep):
        return f"nằm ngoài thư mục nhà ({logical})"
    if logical in (HOME, LIB) or logical.startswith(NO_DELETE_PREFIX):
        return "là thư mục gốc, không dọn kiểu này được"
    full = os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p))
    if (full + os.sep).startswith(LIB + os.sep) and not (full + os.sep).startswith(LIB_OK):
        return "nằm trong ~/Library nhưng không thuộc nhóm được phép dọn"
    if not os.path.isdir(p):
        return "không còn là thư mục"
    return None


def clear_dir(p):
    errs = 0
    for n in listdir(p):
        c = os.path.join(p, n)
        if keep_conflict(c):
            continue  # đang trong danh sách Luôn giữ
        try:
            if not remove_path(c):
                errs += 1
        except OSError:
            errs += 1
    return errs


def trash_extras(extra):
    bad = 0
    for x in extra or []:
        if os.path.lexists(x) and is_safe(x):
            try:
                move_to_trash(x)
            except OSError:
                bad += 1
    return bad


def delete_one(it, mode):
    kind = it["kind"]
    if kind == "cmd":
        r = run(it["cmd"], 3600)
        if r and r.returncode == 0:
            out = r.stdout.strip().splitlines()
            return True, out[-1] if out else ""
        return False, ((r.stderr.strip() or r.stdout.strip()) if r else "hết thời gian chờ")[-300:]
    if kind == "admin_cmd":
        return run_admin(it["shell"])
    if kind == "empty_trash":
        errs = clear_dir(TRASH)
        return errs == 0, "" if errs == 0 else f"{errs} mục không xóa được"
    p = it["path"]
    k = keep_conflict(p) or next((keep_conflict(x) for x in it.get("extra") or [] if keep_conflict(x)), None)
    if k:
        return False, "Bỏ qua: nằm trong danh sách “Luôn giữ” (" + home_short(k) + ")"
    if kind == "app":
        if not is_safe_app(p):
            return False, "Không phải ứng dụng hợp lệ, đã bỏ qua"
        if app_running(p):
            return False, "Ứng dụng đang mở, hãy thoát nó rồi thử lại"
        if os.path.lexists(p):
            try:
                move_to_trash(p)
            except OSError:
                ok, msg = finder_trash(p)  # app của root/App Store: Finder sẽ hỏi mật khẩu
                if not ok:
                    return False, msg
        bad = trash_extras(it.get("extra"))
        return True, "Đã chuyển vào Thùng rác" + (f" ({bad} mục dữ liệu không chuyển được)" if bad else "")
    if kind == "clear_dir":
        why = clear_ok(p)
        if why:
            return False, "Bỏ qua: " + why + ". Hãy dọn bằng Finder (Hiện trong Finder)."
        errs = clear_dir(p)
        return errs == 0, "" if errs == 0 else f"{errs} mục không xóa được"
    if not is_safe(p):
        return False, "Bỏ qua: " + unsafe_reason(p) + ". Hãy xóa bằng Finder (Hiện trong Finder) hoặc trong app quản lý nó."
    if kind == "prune_old":
        rules = prune_rules()
        if p not in rules:
            return False, "Không phải thư mục được phép dọn theo tuổi"
        days = max(1, min(int(it.get("days") or 30), 3650))
        n, freed = prune_old(p, days, rules[p])
        return True, f"Đã xóa vĩnh viễn {n} file cũ hơn {days} ngày ({human(freed)})"
    if not os.path.lexists(p):
        return True, "Đã không còn tồn tại"
    if mode == "permanent":
        ok = remove_path(p)
        for x in it.get("extra") or []:
            if os.path.lexists(x) and is_safe(x):
                remove_path(x)
        return ok, "" if ok else "Chỉ xóa được một phần (thiếu quyền?)"
    move_to_trash(p)
    trash_extras(it.get("extra"))
    return True, "Đã chuyển vào Thùng rác"


def do_delete(ids, mode, src="manual"):
    results, hist = [], []
    batch = uuid.uuid4().hex[:12]
    blocked = dup_blocked(ids)
    BUSY[0] += 1
    try:
        for i in ids:
            with LOCK:
                it = ITEMS.get(i) or TOOL_ITEMS.get(i)
                ent = ENTRIES.get(i) if not it else None
            if i in blocked:
                nm = (it or ent or {}).get("label") or (ent or {}).get("name") or i
                results.append({"id": i, "ok": False, "msg": "Giữ lại ít nhất một bản trong nhóm file trùng lặp", "label": nm})
                continue
            if ent:
                if not deletable(ent["path"]):
                    why = "Mục nằm trong danh sách “Luôn giữ”" if keep_conflict(ent["path"]) else "Mục được bảo vệ, không xóa"
                    results.append({"id": i, "ok": False, "msg": why, "label": ent["name"]})
                    continue
                it = {"kind": "path", "path": ent["path"], "label": ent["name"], "size": ent["size"]}
            if not it:
                results.append({"id": i, "ok": False, "msg": "Không tìm thấy mục này, hãy quét lại"})
                continue
            MOVED.clear()
            try:
                ok, msg = delete_one(it, mode)
            except Exception as e:
                ok, msg = False, str(e)
            moved = list(MOVED)
            MOVED.clear()
            if ok:
                with LOCK:
                    ITEMS.pop(i, None)
                    STATE["items"] = [x for x in STATE["items"] if x["id"] != i]
                if it.get("path") and it["kind"] in ("path", "app"):
                    forget_path(it["path"])
                row = {"t": int(time.time()), "label": it["label"], "size": it.get("size"),
                       "path": home_short(it["path"]) if it.get("path") else None,
                       "mode": mode if it["kind"] not in ALWAYS_PERMANENT else "permanent",
                       "kind": it["kind"], "src": src, "batch": batch}
                if moved:
                    row["moved"] = [list(x) for x in moved]
                hist.append(row)
            results.append({"id": i, "ok": ok, "msg": msg, "label": it["label"], "size": it["size"]})
    finally:
        BUSY[0] -= 1
    log_history(hist)
    prune_tools([r["id"] for r in results if r["ok"]])
    return results


def status():
    d = shutil.disk_usage(HOME)
    with LOCK:
        return {
            "running": STATE["running"], "step": STATE["step"], "items": STATE["items"],
            "warnings": STATE["warnings"], "scanned_at": STATE["scanned_at"], "need_fda": STATE["need_fda"],
            "disk": {"total": d.total, "free": d.free}, "sys": sys_info(), "app_mode": APP_MODE,
            "native": NATIVE, "fda": has_fda(), "library_scanned": SCAN_INFO.get("library", False),
        }


# ------------------------------------------------------------------ 003: cấu hình, danh sách giữ, lịch sử
_KEEP = {"paths": None}
TOOL_ITEMS = {}      # id -> item (kết quả công cụ: gỡ app, mồ côi); không bị run_scan xóa
DUP_GROUPS = {}      # gid -> [entry id]
DUP_KEEP = {}        # gid -> entry id được đề xuất giữ
TOOLS = {n: {"running": False, "step": "", "done": False, "data": None, "error": None, "at": None}
         for n in ("apps", "dupes", "orphans", "similar", "ai")}
LA_LABEL = "local.donmac.auto"


def cfg_path():
    return os.path.join(DATA_DIR, "config.json")


def history_path():
    return os.path.join(DATA_DIR, "history.jsonl")


def load_cfg():
    try:
        with open(cfg_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    if not isinstance(d.get("keep"), list):
        d["keep"] = []
    if not isinstance(d.get("schedule"), dict):
        d["schedule"] = {"enabled": False, "min_mb": 200}
    return d


def save_cfg(d):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = cfg_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, cfg_path())
    _KEEP["paths"] = None


def kept_paths():
    if _KEEP["paths"] is None:
        _KEEP["paths"] = [os.path.normpath(p) for p in load_cfg()["keep"] if isinstance(p, str) and p]
    return _KEEP["paths"]


def keep_conflict(path):
    """Trả về đường dẫn trong danh sách giữ mà `path` nằm trong / chứa / trùng; None nếu không vướng."""
    if not path:
        return None
    p = os.path.normpath(path)
    for k in kept_paths():
        if p == k or p.startswith(k + os.sep) or k.startswith(p + os.sep):
            return k
    return None


def refresh_kept_flags():
    """Cập nhật cờ kept/deletable của mọi Entry và gỡ mục bị giữ khỏi danh sách Đề xuất."""
    with LOCK:
        for e in ENTRIES.values():
            e["kept"] = bool(keep_conflict(e["path"]))
            e["deletable"] = deletable(e["path"])
        for k in [k for k, v in ITEMS.items() if v.get("path") and keep_conflict(v["path"])]:
            ITEMS.pop(k, None)
        STATE["items"] = [x for x in STATE["items"] if not (x.get("path") and keep_conflict(x["path"]))]


def keep_set(paths, keep=True):
    """Thêm/bỏ đường dẫn khỏi danh sách giữ. Chỉ nhận đường dẫn trong thư mục nhà."""
    cfg = load_cfg()
    cur = [os.path.normpath(p) for p in cfg["keep"]]
    n = 0
    for p in paths:
        p = os.path.normpath(p)
        if keep:
            if p.startswith(HOME + os.sep) and p not in cur:
                cur.append(p)
                n += 1
        elif p in cur:
            cur.remove(p)
            n += 1
    cfg["keep"] = cur
    save_cfg(cfg)
    refresh_kept_flags()
    return n


def log_history(rows):
    if not rows:
        return
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(history_path(), "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read_history(limit=300):
    try:
        with open(history_path(), "r", encoding="utf-8") as f:
            lines = f.readlines()[-limit:]
    except OSError:
        return []
    out = []
    for ln in reversed(lines):
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def clear_history():
    try:
        os.remove(history_path())
    except OSError:
        pass


def item_by_id(i):
    with LOCK:
        return ITEMS.get(i) or TOOL_ITEMS.get(i) or ENTRIES.get(i)


# ------------------------------------------------------------------ 003: công cụ quét theo yêu cầu
def slim(e):
    return {k: e.get(k) for k in ("id", "name", "path", "size", "mtime", "used", "deletable", "kept", "preview", "kind", "never")}


def iter_user_files(step=None, skip_hidden=True):
    """Đi qua file trong thư mục nhà, bỏ Library, thư mục ẩn, gói app, node_modules, đám mây, ổ khác."""
    home_dev = os.stat(HOME).st_dev
    stack, count = [HOME], 0
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            while True:
                try:
                    e = next(it)
                except StopIteration:
                    break
                except OSError:
                    break
                try:
                    if e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        n = e.name
                        if d == HOME and (n in CLOUD_HINT or n in ("Library", ".Trash", "OrbStack", "Applications")):
                            continue
                        if skip_hidden and n.startswith("."):
                            continue
                        if n == "node_modules" or n.endswith(".app") or n.endswith(PKG_SUFFIX) or e.path in MEDIA_SKIP \
                                or e.path in WALK_SKIP_PATHS:
                            continue
                        if e.stat(follow_symlinks=False).st_dev != home_dev:
                            continue
                        stack.append(e.path)
                    elif e.is_file(follow_symlinks=False):
                        count += 1
                        if step and count % 4000 == 0:
                            step(f"Đang đọc danh sách file… {count:,}".replace(",", "."))
                        yield e.path, e.stat(follow_symlinks=False)
                except OSError:
                    continue


# ---- Gỡ app sạch
UNINSTALL_APPLE_OK = {"com.apple.garageband10", "com.apple.iMovieApp", "com.apple.iWork.Keynote",
                      "com.apple.iWork.Numbers", "com.apple.iWork.Pages", "com.apple.dt.Xcode"}


def scan_uninstall(step):
    with LOCK:
        for k in [k for k, v in TOOL_ITEMS.items() if v.get("cat") == "uninstall"]:
            TOOL_ITEMS.pop(k, None)
    apps = []
    for base in APP_DIRS:
        for n in listdir(base):
            p = os.path.join(base, n)
            if n.endswith(".app") and not os.path.islink(p):
                apps.append(p)
    step(f"Đang đo {len(apps)} ứng dụng…")

    def one(p):
        info = app_info(p)
        bid = info.get("CFBundleIdentifier", "")
        if bid in SKIP_BUNDLES or (bid.startswith("com.apple.") and bid not in UNINSTALL_APPLE_OK):
            return None
        name = info.get("CFBundleName") or os.path.basename(p)[:-4]
        extra = app_leftovers(bid, name)
        app_size = du(p)
        left = sum(du(x) for x in extra)
        return p, bid, name, info.get("CFBundleShortVersionString", ""), extra, app_size, left, last_used(p)

    with ThreadPoolExecutor(max_workers=8) as ex:
        res = [r for r in ex.map(one, apps) if r]
    now, items = time.time(), []
    for p, bid, name, ver, extra, app_size, left, used in res:
        days = (now - used) / 86400 if used else None
        risk = "safe" if days is not None and days > 180 else "review"
        if used:
            note = "Mở lần cuối " + time.strftime("%d/%m/%Y", time.localtime(used))
        else:
            note = "Chưa ghi nhận lần mở nào"
        adv = A(f"Ứng dụng {name}" + (f" {ver}" if ver else "") + ", cùng dữ liệu đi kèm trong Library.",
                "Cả ứng dụng và dữ liệu đi kèm (cài đặt, cache) được chuyển vào Thùng rác." if extra
                else "Ứng dụng được chuyển vào Thùng rác.",
                "Mất cài đặt, đăng nhập và dữ liệu cục bộ của app (nếu có). App tải từ App Store hoặc có giấy phép riêng "
                "thì cần mua/đăng nhập lại khi cài lại.",
                "Chưa mở hơn 6 tháng thì thường an toàn." if risk == "safe"
                else "App mới dùng gần đây, hãy chắc chắn bạn không cần nữa. Thoát app trước khi xóa.",
                WHEN["app_old"] if risk == "safe" else WHEN["app_recent"])
        add(items, "uninstall", name, app_size + left, path=p, kind="app", risk=risk, note=note, mtime=used,
            extra=extra, advice=adv)
        it = items[-1]
        it.update(app_size=app_size, left_size=left, bid=bid, version=ver,
                  leftovers=[home_short(x) for x in extra], used=used)
    with LOCK:
        TOOL_ITEMS.update({i["id"]: i for i in items})
    items.sort(key=lambda i: -(i["size"] or 0))
    return {"rows": items}


# ---- File trùng lặp
DUP_MIN = 1024 ** 2
DUP_MAX = 8 * 1024 ** 3


def hash_file(path, limit=None):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        if limit:
            h.update(f.read(limit))
        else:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
    return h.digest()


def _safe_hash(path, limit=None):
    try:
        return hash_file(path, limit)
    except OSError:
        return None


def _dup_score(e):
    p = e["path"]
    messy = p.startswith((os.path.join(HOME, "Downloads") + os.sep, os.path.join(HOME, "Desktop") + os.sep))
    return (1 if messy else 0, e["mtime"] or 0, p.count(os.sep))  # ưu tiên: ngoài Tải về/Desktop, cũ nhất, nông nhất


def scan_dupes(step):
    by_size, seen_ino, total = {}, set(), 0
    for path, st in iter_user_files(step):
        if DUP_MIN <= st.st_size <= DUP_MAX:
            key = (st.st_dev, st.st_ino)
            if key in seen_ino:
                continue  # hard link tới cùng dữ liệu: không tiết kiệm được gì
            seen_ino.add(key)
            by_size.setdefault(st.st_size, []).append((path, st))
        total += 1
    cands = [(s, v) for s, v in by_size.items() if len(v) > 1]
    step(f"Đang so sánh nội dung {sum(len(v) for _, v in cands)} file có cùng dung lượng…")
    groups = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for size, files in cands:
            part = {}
            for (path, st), h in zip(files, ex.map(lambda f: _safe_hash(f[0], 1024 * 1024), files)):
                if h:
                    part.setdefault(h, []).append((path, st))
            for same in part.values():
                if len(same) < 2:
                    continue
                if size <= 1024 * 1024:
                    groups.append((size, same))
                    continue
                full = {}
                for (path, st), h in zip(same, ex.map(lambda f: _safe_hash(f[0]), same)):
                    if h:
                        full.setdefault(h, []).append((path, st))
                groups += [(size, g) for g in full.values() if len(g) > 1]
    groups.sort(key=lambda g: -g[0] * (len(g[1]) - 1))
    with LOCK:
        DUP_GROUPS.clear()
        DUP_KEEP.clear()
    out, wasted, built = [], 0, []
    for size, files in groups[:500]:
        ents = [e for e in (make_entry(p, st, size) for p, st in files) if e]
        if len(ents) >= 2:
            built.append((size, ents))
    enrich_mdls([e for _, ents in built for e in ents])
    for size, ents in built:
        keep = min(ents, key=_dup_score)
        gid = uuid.uuid4().hex[:10]
        with LOCK:
            DUP_GROUPS[gid] = [e["id"] for e in ents]
            DUP_KEEP[gid] = keep["id"]
        wasted += size * (len(ents) - 1)
        out.append({"gid": gid, "size": size, "wasted": size * (len(ents) - 1), "keep": keep["id"],
                    "files": [slim(e) for e in sorted(ents, key=_dup_score)]})
    return {"groups": out, "wasted": wasted, "scanned": total}


def dup_blocked(ids):
    """Id bị chặn vì việc xóa sẽ làm mất mọi bản của một nhóm trùng lặp."""
    idset, blocked = set(ids), set()
    with LOCK:
        groups = {g: list(m) for g, m in DUP_GROUPS.items()}
    for gid, members in groups.items():
        chosen = [m for m in members if m in idset]
        if not chosen:
            continue
        alive = [m for m in members if m in ENTRIES and os.path.lexists(ENTRIES[m]["path"])]
        if len([m for m in alive if m not in idset]) == 0:
            keep = DUP_KEEP.get(gid)
            blocked.add(keep if keep in chosen else chosen[-1])
    return blocked


# ---- Dữ liệu mồ côi
ORPHAN_MIN = 100 * 1024
TLDS = {"com", "org", "net", "io", "app", "me", "co", "de", "fr", "uk", "jp", "cn", "vn", "dev", "ai", "tv", "us", "fm",
        "so", "pro", "ch", "nl", "ru", "it", "es", "se", "no", "dk", "fi", "be", "at", "au", "ca", "kr", "tw", "hk",
        "sg", "in", "br", "info", "xyz", "cc", "ly", "gg", "sh", "to", "is", "pw", "eu", "pl", "cz", "ua"}
ORPHAN_DIRS = (  # (thư mục con của ~/Library, hậu tố cần cắt)
    ("Application Support", ""), ("Caches", ""), ("Containers", ""), ("Group Containers", ""),
    ("Preferences", ".plist"), ("Saved Application State", ".savedState"), ("HTTPStorages", ""),
    ("HTTPStorages", ".binarycookies"), ("WebKit", ""), ("Logs", ""), ("Cookies", ".binarycookies"),
    ("Application Scripts", ""),
)


def bundle_id_of(name):
    """Tách mã gói kiểu com.hang.app từ tên thư mục; None nếu không giống."""
    n = re.sub(r"^[A-Z0-9]{10}\.", "", name)   # tiền tố Team ID của Group Containers
    n = re.sub(r"^group\.", "", n)
    parts = n.split(".")
    if len(parts) < 3 or parts[0].lower() not in TLDS or not all(re.fullmatch(r"[A-Za-z0-9_-]+", x) for x in parts):
        return None
    return n


def installed_bundle_ids():
    ids = set()
    bases = APP_DIRS + ["/System/Applications", "/Applications/Utilities"]
    for base in list(bases):  # thêm một cấp thư mục con, ví dụ /Applications/Adobe/…
        for n in listdir(base):
            p = os.path.join(base, n)
            if os.path.isdir(p) and not n.endswith(".app"):
                bases.append(p)
    for base in bases:
        for n in listdir(base):
            if n.endswith(".app"):
                bid = app_info(os.path.join(base, n)).get("CFBundleIdentifier")
                if bid:
                    ids.add(bid.lower())
    return ids


def orphan_covered(bid, installed):
    b = bid.lower()
    for i in installed:
        if b == i or b.startswith(i + ".") or i.startswith(b + "."):
            return True
    return False


def scan_orphans(step):
    with LOCK:
        for k in [k for k, v in TOOL_ITEMS.items() if v.get("cat") == "orphan"]:
            TOOL_ITEMS.pop(k, None)
    step("Đang đọc danh sách ứng dụng đã cài…")
    installed = installed_bundle_ids()
    found = {}
    for sub, suffix in ORPHAN_DIRS:
        base = os.path.join(LIB, sub)
        for n in listdir(base):
            if suffix and not n.endswith(suffix):
                continue
            core = n[:-len(suffix)] if suffix else n
            bid = bundle_id_of(core)
            if not bid or bid.lower().startswith(("com.apple.", "apple.")) or orphan_covered(bid, installed):
                continue
            p = os.path.join(base, n)
            if p not in PROTECTED and not os.path.islink(p):
                found.setdefault(bid, []).append(p)
    step(f"Đang đo {len(found)} nhóm dữ liệu…")
    flat = [p for ps in found.values() for p in ps]
    sizes = dict(zip(flat, du_many(flat)))
    items = []
    for bid, paths in found.items():
        size = sum(sizes[p] for p in paths)
        if size < ORPHAN_MIN:
            continue
        adv = A(f"Dữ liệu còn sót lại của ứng dụng mang mã {bid}. Không thấy ứng dụng này trong thư mục Ứng dụng.",
                "Xóa được nếu bạn chắc chắn đã gỡ app đó và không định dùng lại.",
                "Có thể app vẫn được cài ở chỗ khác (ổ ngoài, Setapp, bản thử nghiệm) hoặc bạn định cài lại: "
                "xóa sẽ mất cài đặt, tài khoản đăng nhập và dữ liệu cục bộ của nó.",
                "Không nhớ app nào? Cứ chuyển vào Thùng rác trước, vài tuần sau không thấy vấn đề gì thì dọn Thùng rác.",
                "Khi bạn nhớ rõ app đó đã được gỡ từ lâu (hoặc tên mã gói là của app bạn nhận ra là đã bỏ). Không chắc thì chuyển vào Thùng rác và chờ 2–4 tuần.")
        add(items, "orphan", bid, size, path=sorted(paths)[0], kind="path", risk="review", extra=sorted(paths)[1:],
            note=f"{len(paths)} vị trí trong Library", mtime=max((mtime_of(p) or 0) for p in paths) or None, advice=adv)
        items[-1]["locations"] = [home_short(p) for p in sorted(paths)]
    with LOCK:
        TOOL_ITEMS.update({i["id"]: i for i in items})
    items.sort(key=lambda i: -(i["size"] or 0))
    return {"rows": items, "limited": not has_fda(), "installed": len(installed)}


# ---- Ảnh giống nhau
SIM_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
SIM_MIN = 20 * 1024
SIM_MAX_IMAGES = 4000
SIM_DISTANCE = 5
SIPS = shutil.which("sips")


def bmp_dhash(data):
    """dHash 64-bit từ ảnh BMP 24/32-bit đã thu nhỏ (lấy mẫu 9 cột × 8 hàng). None nếu không đọc được."""
    try:
        if data[:2] != b"BM":
            return None
        off = int.from_bytes(data[10:14], "little")
        w = int.from_bytes(data[18:22], "little", signed=True)
        h = int.from_bytes(data[22:26], "little", signed=True)
        bpp = int.from_bytes(data[28:30], "little")
        if bpp not in (24, 32) or w < 2 or h == 0:
            return None
        top_down, h = h < 0, abs(h)
        bpr, px = ((w * bpp + 31) // 32) * 4, bpp // 8

        def gray(x, y):
            sx, sy = x * (w - 1) // 8, y * (h - 1) // 7
            row = sy if top_down else h - 1 - sy
            o = off + row * bpr + sx * px
            return (299 * data[o + 2] + 587 * data[o + 1] + 114 * data[o]) // 1000

        bits = 0
        for y in range(8):
            for x in range(8):
                bits = (bits << 1) | (1 if gray(x, y) > gray(x + 1, y) else 0)
        return bits
    except (IndexError, ValueError):
        return None


def image_hash(path):
    if not SIPS:
        return None
    tmp = os.path.join(thumb_dir(), "h_" + uuid.uuid4().hex[:10] + ".bmp")
    try:
        r = run([SIPS, "-z", "9", "9", "-s", "format", "bmp", path, "--out", tmp], 30)
        if not r or r.returncode != 0:
            return None
        with open(tmp, "rb") as f:
            return bmp_dhash(f.read())
    except OSError:
        return None
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def cluster_hashes(hashes, dist=SIM_DISTANCE):
    """hashes: {key: int64}. Gom các key có khoảng cách Hamming ≤ dist (chia 64 bit thành dist+1 đoạn, bồ câu)."""
    keys = list(hashes)
    parent = {k: k for k in keys}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    nseg = dist + 1
    cuts = [round(i * 64 / nseg) for i in range(nseg + 1)]
    for s in range(nseg):
        lo, hi = cuts[s], cuts[s + 1]
        mask = (1 << (hi - lo)) - 1
        buckets = {}
        for k in keys:
            buckets.setdefault((hashes[k] >> lo) & mask, []).append(k)
        for b in buckets.values():
            if len(b) < 2 or len(b) > 400:
                continue
            for i in range(len(b)):
                for j in range(i + 1, len(b)):
                    if bin(hashes[b[i]] ^ hashes[b[j]]).count("1") <= dist:
                        parent[find(b[i])] = find(b[j])
    out = {}
    for k in keys:
        out.setdefault(find(k), []).append(k)
    return [v for v in out.values() if len(v) > 1]


def scan_similar(step):
    if not SIPS:
        return {"groups": [], "unavailable": "Máy này không có công cụ sips nên chưa so sánh được ảnh."}
    files = []
    for path, st in iter_user_files(step):
        if os.path.splitext(path)[1].lower() in SIM_EXT and st.st_size >= SIM_MIN:
            files.append((path, st))
    files.sort(key=lambda f: -f[1].st_mtime)
    files = files[:SIM_MAX_IMAGES]
    step(f"Đang tính dấu vân tay của {len(files)} ảnh…")
    hashes, done = {}, 0
    with ThreadPoolExecutor(max_workers=4) as ex:
        for (path, st), h in zip(files, ex.map(lambda f: image_hash(f[0]), files)):
            done += 1
            if done % 100 == 0:
                step(f"Đang tính dấu vân tay ảnh… {done}/{len(files)}")
            if h is not None and 6 <= bin(h).count("1") <= 58:  # bỏ ảnh trơn một màu
                hashes[path] = h
    stat = dict(files)
    out = []
    for g in cluster_hashes(hashes):
        if len(g) > 40:
            continue
        ents = [e for e in (make_entry(p, stat[p]) for p in g) if e]
        if len(ents) < 2:
            continue
        ents.sort(key=lambda e: -(e["size"] or 0))
        out.append({"gid": uuid.uuid4().hex[:10], "size": sum(e["size"] or 0 for e in ents),
                    "files": [slim(e) for e in ents]})
    out.sort(key=lambda g: -g["size"])
    return {"groups": out[:300], "checked": len(hashes)}


# ---- Dấu vết của công cụ AI (Claude, Codex, ChatGPT)
def _p(*parts):
    return os.path.join(HOME, *parts)


# thư mục chỉ được dọn theo tuổi file: {đường dẫn: đuôi file được phép xóa (None = mọi file)}
def prune_rules():
    return {
        _p(".claude/projects"): (".jsonl",),         # chỉ transcript; không đụng memory/*.md
        _p(".claude/file-history"): None,
        _p(".claude/debug"): None,
        _p(".claude/shell-snapshots"): None,
        _p(".claude/image-cache"): None,
        _p(".claude/paste-cache"): None,
        _p(".codex/sessions"): (".jsonl",),
        _p(".codex/archived_sessions"): (".jsonl",),
        _p(".codex/log"): None,
        _p(".codex/generated_images"): None,
        _p(".codex/attachments"): None,
    }


def walk_old(root, days, exts=None):
    """(dung lượng, số file) của file cũ hơn `days` ngày trong root (không đi theo liên kết)."""
    import stat as _st
    cutoff, size, count = time.time() - days * 86400, 0, 0
    for dp, _dn, fn in os.walk(root, followlinks=False):
        for f in fn:
            if exts and not f.lower().endswith(exts):
                continue
            try:
                st = os.lstat(os.path.join(dp, f))
            except OSError:
                continue
            if not _st.S_ISLNK(st.st_mode) and st.st_mtime < cutoff:
                size += getattr(st, "st_blocks", 0) * 512 or st.st_size
                count += 1
    return size, count


def prune_old(root, days, exts=None):
    """Xóa vĩnh viễn file cũ hơn `days` ngày trong root, rồi dọn thư mục rỗng. Trả (số file, byte)."""
    import stat as _st
    cutoff, n, freed = time.time() - days * 86400, 0, 0
    for dp, _dn, fn in os.walk(root, topdown=False, followlinks=False):
        for f in fn:
            if exts and not f.lower().endswith(exts):
                continue
            p = os.path.join(dp, f)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if _st.S_ISLNK(st.st_mode) or st.st_mtime >= cutoff or keep_conflict(p):
                continue
            try:
                os.unlink(p)
                n += 1
                freed += getattr(st, "st_blocks", 0) * 512 or st.st_size
            except OSError:
                pass
        if dp != root:
            try:
                os.rmdir(dp)
            except OSError:
                pass
    return n, freed


def vkey(name):
    return tuple(int(x) for x in re.findall(r"\d+", name)[:4]) or (0,)


def live_binaries(cmd):
    cands = [shutil.which(cmd), _p(".local/bin", cmd), "/opt/homebrew/bin/" + cmd, "/usr/local/bin/" + cmd]
    return {os.path.realpath(c) for c in cands if c and os.path.exists(c)}


def old_versions(root, live=()):
    """Các bản cài cũ trong root (mỗi mục con là một phiên bản), trừ bản mới nhất và bản đang được dùng."""
    ents = [os.path.join(root, n) for n in listdir(root) if not n.startswith(".")]
    if len(ents) < 2:
        return []
    ents.sort(key=lambda p: vkey(os.path.basename(p)))
    keep = {ents[-1]}
    out = []
    for p in ents:
        rp = os.path.realpath(p)
        if p in keep or any(l == rp or l.startswith(rp + os.sep) for l in live):
            continue
        out.append(p)
    return out


AI_CHROME_CACHE = {"Cache", "Code Cache", "GPUCache", "DawnCache", "Service Worker", "Crashpad", "logs", "Logs", "blob_storage"}
AI_PRECIOUS = {"IndexedDB", "Local Storage", "Session Storage", "databases", "Partitions", "Cookies", "Network", "Local State"}
AI_KEYWORDS = ("claude", "anthropic", "openai", "chatgpt", "codex")


WHEN_VM = ELECTRON_DIRS["vm_bundles"][4]


def scan_ai(step):
    with LOCK:
        for k in [k for k, v in TOOL_ITEMS.items() if v.get("cat") == "ai"]:
            TOOL_ITEMS.pop(k, None)
    items, done = [], set()

    def row(group, label, size, path, kind="path", risk="review", note="", extra=None, advice=None, **kw):
        add(items, "ai", label, size, path=path, kind=kind, risk=risk, note=note, extra=extra, advice=advice,
            mtime=mtime_of(path))
        if items and items[-1]["path"] == path and items[-1]["label"] == label:
            items[-1]["group"] = group
            items[-1].update(kw)
            done.add(path)

    def versions(group, root, what_cmd, label, tool):
        olds = old_versions(root, live_binaries(what_cmd))
        if not olds:
            return
        sizes = du_many(olds)
        row(group, f"{label}: {len(olds)} phiên bản cũ", sum(sizes), olds[0], risk="safe", extra=olds[1:],
            note=f"{home_short(root)} · giữ lại bản mới nhất và bản đang dùng",
            advice=A(f"Mỗi lần {tool} tự cập nhật, các bản chạy cũ vẫn nằm lại trên ổ đĩa (thường vài trăm MB mỗi bản).",
                     "Mọi bản cũ, trừ bản mới nhất và bản đang được lệnh dùng.",
                     f"Phiên {tool} nào còn đang chạy bằng bản cũ có thể lỗi nếu xóa giữa chừng.",
                     f"Thoát các phiên {tool} đang mở trước khi xóa.",
                     f"Sau mỗi vài lần {tool} tự cập nhật, hoặc khi cần chỗ. Làm lúc không có phiên {tool} nào đang chạy."))

    step("Đang kiểm tra Claude Code…")
    versions("Claude Code", _p(".local/share/claude/versions"), "claude", "Claude Code", "Claude Code")
    versions("Claude Desktop", os.path.join(LIB, "Application Support/Claude/claude-code"), "claude",
             "Claude Desktop (Claude Code nhúng)", "Claude")
    rules = prune_rules()

    def pruned(group, rel, days, label, risk, advice, abs_path=None):
        root = abs_path or _p(rel)
        if not os.path.isdir(root):
            return
        size, count = walk_old(root, days, rules.get(root))
        if size > 0:
            row(group, f"{label} cũ hơn {days} ngày ({count} file)", size, root, kind="prune_old", risk=risk,
                note=f"{home_short(root)} · xóa vĩnh viễn, giữ lại file mới hơn {days} ngày", advice=advice, days=days)

    pruned("Claude Code", ".claude/projects", 30, "Transcript phiên làm việc", "review",
           A("Mỗi phiên Claude Code ghi lại toàn bộ hội thoại, lệnh và kết quả công cụ thành file .jsonl; chạy nhiều là phình rất to.",
             "Transcript cũ của các phiên bạn không cần mở lại. Thư mục memory (ghi nhớ của Claude) và CLAUDE.md không bị đụng tới.",
             "Mất khả năng tiếp tục (--resume) và xem lại các phiên cũ đó; đây cũng là bản ghi \"vì sao đổi như thế\".",
             "Giữ 30 ngày gần nhất là mức cân bằng. Cần lâu hơn thì đặt cleanupPeriodDays trong ~/.claude/settings.json.",
             "Khi transcript cũ hơn 30 ngày và bạn không còn định --resume hay tra lại phiên đó. Làm hằng tháng, hoặc ngay khi thư mục vượt vài GB."))
    pruned("Claude Code", ".claude/file-history", 14, "Ảnh chụp file để /rewind", "review",
           A("Trước mỗi lần sửa file, Claude Code lưu một bản sao để có thể hoàn tác (/rewind).",
             "Bản sao của các phiên cũ không cần hoàn tác nữa.",
             "Không còn /rewind được cho các phiên đó. File hiện tại trong dự án của bạn không bị ảnh hưởng.",
             "Có báo cáo file-history phình tới hàng trăm GB, nên đây là chỗ đáng dọn đều đặn.",
             "Khi phiên đó đã xong hơn 2 tuần và bạn không cần /rewind về nó nữa. Nên làm mỗi 2–4 tuần."))
    pruned("Claude Code", ".claude/debug", 7, "Nhật ký gỡ lỗi", "safe",
           A("File log gỡ lỗi của Claude Code.", "Toàn bộ log cũ.", "Mất thông tin để điều tra lỗi cũ.",
             "Chỉ cần khi báo lỗi cho nhà phát triển.",
             "Bất cứ lúc nào, miễn không đang điều tra một lỗi của Claude Code. Làm hằng tuần cũng được."))
    pruned("Claude Code", ".claude/shell-snapshots", 7, "Ảnh chụp môi trường shell", "safe",
           A("Bản chụp môi trường shell mỗi phiên để chạy lệnh nhanh hơn.", "Mọi bản cũ.", "Không có, phiên mới tự tạo lại.", "",
             "Bất cứ lúc nào: phiên mới tự tạo lại. Dọn kèm nhóm log mỗi tuần/tháng."))
    for sub in ("image-cache", "paste-cache"):
        pruned("Claude Code", ".claude/" + sub, 14, "Ảnh/nội dung đã dán vào phiên", "review",
               A("Ảnh hoặc văn bản bạn dán vào Claude Code được lưu lại để gửi kèm.", "Các bản cũ của phiên đã xong.",
                 "Phiên cũ khi mở lại có thể không còn hiện ảnh đã dán.", "Dọn nếu bạn dán nhiều ảnh chụp màn hình.",
                 "Khi phiên đó xong hơn 2 tuần. Nếu bạn dán nhiều ảnh chụp màn hình thì làm mỗi tháng."))
    vm = os.path.join(LIB, "Application Support/Claude/vm_bundles")
    if os.path.isdir(vm):
        row("Claude Desktop", "Máy ảo của Cowork (vm_bundles)", du(vm), vm, risk="careful",
            note=home_short(vm), advice=A(
                "Claude Desktop dựng một máy ảo Linux (khoảng 10 GB trở lên) để chạy chế độ Cowork.",
                "Cả thư mục nếu bạn không dùng Cowork, hoặc muốn lấy lại chỗ tạm thời.",
                "Mất lịch sử/gói cài trong Cowork (sessiondata.img). Mở Cowork lần sau phải tải lại ~10 GB và có thể phình lại.",
                "Thoát Claude trước khi xóa. Nếu chỉ dùng Claude Code (CLI) thì không cần máy ảo này.",
                WHEN_VM))

    step("Đang kiểm tra Codex…")
    versions("Codex", _p(".codex/packages/standalone/releases"), "codex", "Codex", "Codex")
    pruned("Codex", ".codex/sessions", 30, "Transcript phiên làm việc", "review",
           A("Mỗi phiên Codex ghi toàn bộ hội thoại và kết quả công cụ thành file rollout .jsonl.",
             "Transcript cũ của các phiên bạn không cần mở lại.", "Mất khả năng tiếp tục (resume) các phiên cũ đó.",
             "Báo cáo cho thấy thư mục này có thể lên hàng chục GB.",
             "Khi phiên đó cũ hơn 30 ngày và bạn không còn resume lại. Làm hằng tháng, hoặc ngay khi vượt vài GB."))
    pruned("Codex", ".codex/archived_sessions", 30, "Transcript đã lưu trữ", "review",
           A("Phiên Codex đã được lưu trữ (archive).", "Các transcript cũ.", "Không còn mở lại được các phiên đó.", "",
             "Khi bạn chắc chắn không cần đọc lại các phiên đã lưu trữ đó (hơn 30 ngày)."))
    pruned("Codex", ".codex/log", 7, "Nhật ký", "safe", A("Log của Codex CLI.", "Log cũ.", "Mất thông tin điều tra lỗi cũ.", "",
                                    "Bất cứ lúc nào, trừ khi đang điều tra lỗi Codex. Làm hằng tuần."))
    logs = [os.path.join(_p(".codex"), n) for n in listdir(_p(".codex")) if n.startswith("logs") and ".sqlite" in n]
    if logs:
        sz = du_many(logs)
        row("Codex", f"Cơ sở dữ liệu nhật ký ({len(logs)} file)", sum(sz), logs[0], risk="review", extra=logs[1:],
            note=home_short(_p(".codex")), advice=A(
                "Codex ghi nhật ký chi tiết vào các file logs*.sqlite; đã có báo cáo file này phình rất lớn.",
                "Các file nhật ký.", "Mất nhật ký gỡ lỗi. Cần thoát Codex trước khi xóa kẻo nó ghi lại ngay.",
                "Thoát hẳn Codex (cả app và CLI) rồi mới xóa.",
                "Khi file này lên vài trăm MB trở lên. Thoát hẳn Codex rồi mới xóa; làm lúc không đang chạy tác vụ nào."))
    pruned("Codex", ".codex/generated_images", 30, "Ảnh do Codex tạo ra", "review",
           A("Ảnh Codex đã tạo trong các phiên làm việc.", "Ảnh cũ bạn đã lấy dùng hoặc không cần nữa.",
             "Không tạo lại được đúng ảnh đó. Nếu ảnh đã nằm trong dự án của bạn thì bản đó không bị ảnh hưởng.",
             "Xem lại ảnh (tab Ảnh giống/Tệp lớn) trước khi dọn.",
             "Khi bạn đã lấy ảnh cần dùng ra khỏi thư mục này (hoặc ảnh đã nằm trong dự án). Ảnh quá 30 ngày thường là bản nháp."))
    pruned("Codex", ".codex/attachments", 30, "File đính kèm phiên", "review",
           A("File bạn đính kèm vào các phiên Codex.", "Bản đính kèm cũ.", "Phiên cũ có thể không còn hiện file đã đính kèm.", "",
             "Khi phiên đã xong hơn 30 ngày và file gốc vẫn còn ở nơi bạn đã lấy ra."))

    step("Đang kiểm tra ChatGPT và dữ liệu ứng dụng…")
    seen = set()
    for sub in ("Application Support", "Caches", "Containers", "Group Containers", "Logs"):
        base = os.path.join(LIB, sub)
        for n in listdir(base):
            if not any(k in n.lower() for k in AI_KEYWORDS) or n.startswith("com.apple."):
                continue
            top = os.path.join(base, n)
            if not os.path.isdir(top) or os.path.islink(top) or top in done:
                continue
            kids = [os.path.join(top, k) for k in listdir(top)]
            kids = [k for k in kids if os.path.isdir(k) and not os.path.islink(k) and k not in done
                    and not any(d.startswith(k + os.sep) or d == k for d in done)]
            ksz = du_many(kids) if kids else []
            group = "ChatGPT" if any(w in n.lower() for w in ("openai", "chatgpt")) and "codex" not in n.lower() \
                else ("Codex" if "codex" in n.lower() else "Claude Desktop")
            for k, s in zip(kids, ksz):
                if s < 50 * 1024 ** 2 or k in seen:
                    continue
                seen.add(k)
                nm = os.path.basename(k)
                cache = nm in AI_CHROME_CACHE or sub == "Caches"
                precious = nm in AI_PRECIOUS
                ea = electron_advice(nm)
                if ea:
                    risk, adv = ea
                elif cache:
                    risk, adv = "safe", A(f"Thư mục “{nm}” nằm trong vùng bộ nhớ đệm của {n}.", "Toàn bộ: app tự tạo lại khi cần.",
                                          "Chỉ là cache, không mất dữ liệu cá nhân. Lần mở kế tiếp có thể chậm hơn một chút.",
                                          "Thoát app trước khi xóa.", "Khi cần chỗ hoặc khi app chạy chậm/lỗi lạ.")
                elif precious:
                    risk, adv = "careful", A(f"Thư mục “{nm}” trong dữ liệu của {n}: đăng nhập, cài đặt hoặc lưu trữ cục bộ.",
                                             "Chỉ khi chấp nhận đăng nhập lại.",
                                             "Xóa sẽ bị đăng xuất và mất cài đặt cục bộ. Hội thoại lưu trên tài khoản thì không mất.",
                                             "Thoát app trước khi xóa.", ELECTRON_DIRS["Local Storage"][4])
                else:
                    risk, adv = "review", A(
                        f"Thư mục “{nm}” trong dữ liệu của {n} ({human(s)}). Spotless Mac chưa nhận diện tên này nên chưa biết chính xác nó lưu gì.",
                        "Cân nhắc nếu nó phình to bất thường: tên thư mục dạng cache/tmp/log thường dọn được; "
                        "tên dạng data/db/storage/session thường là dữ liệu cục bộ.",
                        "Có thể là dữ liệu cục bộ của app (đăng nhập, bản nháp, lịch sử offline). Xóa có thể phải đăng nhập lại hoặc mất bản nháp chưa đồng bộ.",
                        "Chuyển vào Thùng rác (không xóa vĩnh viễn), mở lại app dùng thử vài ngày; ổn thì dọn Thùng rác. Thoát app trước khi xóa.",
                        GENERIC_REVIEW_WHEN)
                row(group, f"{n}/{nm}", s, k, risk=risk, note=home_short(k), advice=adv)
            if not kids:
                s = du(top)
                if s >= 50 * 1024 ** 2 and top not in seen:
                    seen.add(top)
                    row(group, n, s, top, risk="safe" if sub == "Caches" else "review", note=home_short(top),
                        advice=A(f"Dữ liệu của {n}.", "Cache tự tạo lại." if sub == "Caches" else "Có thể xóa nếu không cần dữ liệu cục bộ.",
                                 "Có thể phải đăng nhập lại.", "Thoát app trước khi xóa.",
                                 GENERIC_REVIEW_WHEN if sub != "Caches" else "Khi cần chỗ hoặc app chạy chậm/lỗi lạ."))
    with LOCK:
        TOOL_ITEMS.update({i["id"]: i for i in items})
    order = {"Claude Code": 0, "Claude Desktop": 1, "Codex": 2, "ChatGPT": 3}
    items.sort(key=lambda i: (order.get(i.get("group"), 9), -(i["size"] or 0)))
    return {"rows": items}


TOOL_FUNCS = {"apps": scan_uninstall, "dupes": scan_dupes, "orphans": scan_orphans, "similar": scan_similar,
              "ai": scan_ai}


def start_tool(name):
    if name not in TOOL_FUNCS:
        return False
    t = TOOLS[name]
    with LOCK:
        if t["running"]:
            return True
        t.update(running=True, step="Đang bắt đầu…", done=False, error=None)

    def step(m):
        with LOCK:
            t["step"] = m

    def job():
        try:
            data = TOOL_FUNCS[name](step)
            with LOCK:
                t.update(data=data, at=time.time())
        except Exception as e:
            import traceback
            traceback.print_exc(file=sys.stderr)
            with LOCK:
                t.update(error=str(e))
        finally:
            with LOCK:
                t.update(running=False, step="", done=True)

    BUSY[0] += 1
    threading.Thread(target=lambda: (job(), BUSY.__setitem__(0, max(0, BUSY[0] - 1))), daemon=True).start()
    return True


def prune_tools(gone_ids):
    """Gỡ các id đã xóa khỏi kết quả của công cụ."""
    gone = set(gone_ids)
    with LOCK:
        for k in gone:
            TOOL_ITEMS.pop(k, None)
        for name in ("apps", "orphans", "ai"):
            d = TOOLS[name]["data"]
            if d:
                d["rows"] = [r for r in d["rows"] if r["id"] not in gone]
        for name in ("dupes", "similar"):
            d = TOOLS[name]["data"]
            if d and d.get("groups"):
                for g in d["groups"]:
                    g["files"] = [f for f in g["files"] if f["id"] not in gone]
                    if name == "dupes":
                        g["wasted"] = g["size"] * max(0, len(g["files"]) - 1)
                d["groups"] = [g for g in d["groups"] if len(g["files"]) > 1]
                if name == "dupes":
                    d["wasted"] = sum(g["wasted"] for g in d["groups"])


# ------------------------------------------------------------------ 004: Hoạt động (RAM/CPU như Giám sát hoạt động)
GB = 1024 ** 3
MB = 1024 ** 2
SYS_PREFIX = ("/System/", "/usr/", "/sbin/", "/bin/", "/Library/Apple/", "/private/", "/Library/SystemExtensions/")
USER_PREFIX = ("/usr/local/", "/Applications/", "/opt/")
CRITICAL_PROCS = {"loginwindow", "windowserver", "launchd", "dock", "finder", "systemuiserver", "controlcenter",
                  "kernel_task", "coreaudiod", "cfprefsd", "distnoted", "usereventagent", "notificationcenter"}
CRASH_PROCS = {"crashpad_handler", "chrome_crashpad_handler", "sentry-crashpad", "crashpad"}
CHROMIUM_IDS = {"com.brave.Browser": "Brave", "com.brave.Browser.beta": "Brave Beta", "com.google.Chrome": "Chrome",
                "com.google.Chrome.beta": "Chrome Beta", "com.google.Chrome.canary": "Chrome Canary",
                "com.microsoft.edgemac": "Edge", "com.vivaldi.Vivaldi": "Vivaldi", "com.operasoftware.Opera": "Opera",
                "org.chromium.Chromium": "Chromium", "company.thebrowser.Browser": "Arc"}
SAFARI_IDS = {"com.apple.Safari": "Safari", "com.apple.SafariTechnologyPreview": "Safari Technology Preview"}
BUNDLE_ID_GUESS = {"Brave Browser": "com.brave.Browser", "Google Chrome": "com.google.Chrome", "Microsoft Edge": "com.microsoft.edgemac",
                   "Vivaldi": "com.vivaldi.Vivaldi", "Opera": "com.operasoftware.Opera", "Chromium": "org.chromium.Chromium",
                   "Arc": "company.thebrowser.Browser", "Safari": "com.apple.Safari", "Claude": "com.anthropic.claudefordesktop"}
def hd(n):
    """Dung lượng kiểu thập phân giống giao diện (và Giám sát hoạt động): 1 GB = 1000³ byte."""
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or u == "TB":
            s = f"{n:.0f}" if u in ("B", "KB") or n >= 100 else (f"{n:.1f}" if n >= 10 else f"{n:.2f}")
            return s.replace(".", ",") + " " + u
        n /= 1000


PROC_HIST = {}
GROUP_HIST = {}  # key -> [(thời điểm, RAM, CPU)] ~2 phút gần nhất
HEAVY_KINDS = ("qemu", "virtualization", "emulator", "android studio", "orbstack", "docker", "xcode", "simulator",
               "intellij", "pycharm", "webstorm", "goland", "rider", "clion", "parallels", "vmware", "utm", "virtualbox")
VERDICT_LABEL = {"close": "Nên đóng", "maybe": "Có thể đóng", "using": "Đang hoạt động", "keep": "Nhẹ, cứ để",
                 "sys": "Hệ thống", "fix": "Có tiến trình kẹt", "self": "Spotless Mac"}
_APPINFO = {}
_LIBC = [None]


def _libsys():
    if _LIBC[0] is None:
        try:
            import ctypes
            lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
            lib.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
            _LIBC[0] = (ctypes, lib)
        except Exception:
            _LIBC[0] = False
    return _LIBC[0]


def footprint(pid):
    """Bộ nhớ thật (phys_footprint), đúng con số cột Bộ nhớ của Giám sát hoạt động. None nếu không đọc được."""
    x = _libsys()
    if not x:
        return None
    ctypes, lib = x
    buf = ctypes.create_string_buffer(128)  # rusage_info_v0: 96 byte, phys_footprint ở offset 72
    try:
        if lib.proc_pid_rusage(pid, 0, buf) != 0:
            return None
    except Exception:
        return None
    import struct
    return struct.unpack_from("<Q", buf.raw, 72)[0]


def _dur(s):
    """'1-02:03:04', '440:49.03', '03:04' -> giây."""
    try:
        d = 0
        if "-" in s:
            a, s = s.split("-", 1)
            d = int(a)
        sec = 0.0
        for p in s.split(":"):
            sec = sec * 60 + float(p.replace(",", "."))
        return d * 86400 + sec
    except ValueError:
        return 0.0


def ps_text(fields):
    try:
        r = subprocess.run(["ps", "-A", "-ww", "-o", fields], capture_output=True, text=True, timeout=10,
                           env=dict(os.environ, LC_ALL="C", LANG="C"))
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""


def parse_ps(text):
    rows = []
    for ln in text.splitlines():
        p = ln.split(None, 7)
        if len(p) < 8 or not p[0].isdigit():
            continue
        try:
            rows.append({"pid": int(p[0]), "ppid": int(p[1]), "user": p[2], "rss": int(p[3]) * 1024,
                         "cpu": float(p[4].replace(",", ".")), "etime": _dur(p[5]), "cputime": _dur(p[6]),
                         "path": p[7].strip()})
        except ValueError:
            continue
    return rows


def parse_args(text):
    out = {}
    for ln in text.splitlines():
        p = ln.strip().split(None, 1)
        if len(p) < 2 or not p[0].isdigit():
            continue
        a = p[1]
        m = re.search(r"--type=([\w-]+)", a)
        t = m.group(1) if m else ""
        if t == "renderer" and "--extension-process" in a:
            t = "extension"
        if t == "utility":
            m = re.search(r"--utility-sub-type=([\w.]+)", a)
            sub = (m.group(1) if m else "").lower()
            t = "network" if "network" in sub else ("storage" if "storage" in sub else ("audio" if "audio" in sub else "utility"))
        out[int(p[0])] = t
    return out


def outer_bundle(path):
    i = path.find(".app/")
    return path[:i + 4] if i >= 0 else None


def bundle_meta(b):
    if b not in _APPINFO:
        info = app_info(b)
        _APPINFO[b] = {"name": os.path.basename(b)[:-4] or info.get("CFBundleDisplayName") or info.get("CFBundleName"),
                       "bid": info.get("CFBundleIdentifier") or BUNDLE_ID_GUESS.get(os.path.basename(b)[:-4], ""),
                       "electron": os.path.isdir(os.path.join(b, "Contents/Frameworks/Electron Framework.framework"))}
    return _APPINFO[b]


def is_sys_path(p):
    if not p.startswith("/") or p.startswith(USER_PREFIX) or "/System/Applications/" in p or p.startswith(HOME + "/") \
            or "/AppTranslocation/" in p:  # app mở thẳng từ Tải về (macOS chạy bản sao tạm trong /private/var)
        return False
    return p.startswith(SYS_PREFIX)


def me_user():
    """UID dạng chuỗi (ps cột uid=): so sánh chủ sở hữu tiến trình, không bị cắt tên dài như cột user."""
    return str(os.getuid())


PTYPE_LABEL = {"renderer": "Trang web / giao diện", "extension": "Tiện ích mở rộng", "gpu-process": "Đồ họa (GPU)",
               "network": "Mạng", "storage": "Lưu trữ", "audio": "Âm thanh", "utility": "Tiện ích nền",
               "crash": "Báo cáo sự cố", "zygote": "Khởi tạo tiến trình", "plugin": "Plugin"}

# tên tiến trình (chữ thường) -> (đây là gì, vì sao có thể cao, nên làm gì, đóng được?: ok/careful/no)
KNOWN_PROCS = {
    "crashpad_handler": ("Bộ thu báo cáo sự cố (Crashpad) đi kèm các app dùng lõi Chromium/Electron (Claude, Brave, Slack, VS Code…). "
                         "Bình thường gần như 0% CPU và vài MB RAM: nó chỉ ngồi chờ app bị lỗi để ghi lại.",
                         "Nếu ngốn CPU cao (hàng chục đến trên 100%) là nó bị kẹt vòng lặp: lỗi đã biết, hay gặp sau khi máy ngủ dậy, "
                         "app tự cập nhật hoặc app con bị crash liên tục. Lúc đó nó chỉ làm nóng máy, tốn pin, không có ích gì cho bạn.",
                         "Buộc dừng an toàn: app chủ vẫn chạy bình thường, chỉ tạm không gửi báo cáo lỗi cho tới lần mở lại. "
                         "Nếu nó kẹt lại lần nữa: thoát hẳn app chủ (⌘Q), mở lại, và cập nhật app.", "ok"),
    "kernel_task": ("Nhân của macOS: quản lý bộ nhớ, ổ đĩa, mạng, phần cứng.",
                    "CPU cao thường là macOS cố tình chiếm CPU để hạ nhiệt khi máy nóng (sạc nhanh, phòng nóng, màn hình ngoài). "
                    "RAM lớn là bộ nhớ hệ thống, bình thường.",
                    "Không đóng được. Để máy thoáng, kê cao đáy, đóng bớt app nặng nếu máy đang nóng.", "no"),
    "windowserver": ("Vẽ mọi thứ bạn thấy trên màn hình: cửa sổ, hiệu ứng, con trỏ.",
                     "Tăng khi mở nhiều cửa sổ/tab, màn hình ngoài độ phân giải cao, hiệu ứng trong suốt, video, nhiều Desktop.",
                     "Không đóng được. Đóng bớt cửa sổ và tab video; Cài đặt → Trợ năng → Màn hình → bật Giảm độ trong suốt.", "no"),
    "mds": ("Spotlight: quản lý chỉ mục tìm kiếm.", "Cao sau khi cài/cập nhật macOS, chép nhiều file, cắm ổ mới.", "Không cần làm gì, nó tự xong.", "no"),
    "mds_stores": ("Spotlight: ghi chỉ mục tìm kiếm.", "Cao khi đang lập chỉ mục lại.", "Chờ vài phút đến vài giờ; ổ ngoài không cần tìm thì thêm vào Cài đặt → Spotlight → Quyền riêng tư.", "no"),
    "mdworker_shared": ("Spotlight: đọc nội dung file để lập chỉ mục.", "Nhiều bản cùng lúc là bình thường khi có nhiều file mới.", "Không cần làm gì.", "no"),
    "mdworker": ("Spotlight: đọc nội dung file để lập chỉ mục.", "Cao khi có nhiều file mới.", "Không cần làm gì.", "no"),
    "corespotlightd": ("Spotlight: chỉ mục dữ liệu bên trong app (thư, ghi chú…).", "Cao sau khi cập nhật macOS.", "Không cần làm gì.", "no"),
    "spotlight": ("Giao diện tìm kiếm Spotlight (⌘ Space).", "Thường rất nhẹ.", "Không cần làm gì.", "no"),
    "photoanalysisd": ("App Ảnh phân tích khuôn mặt, vật thể, kỷ niệm.", "Chạy khi máy rảnh, nhất là sau khi nhập nhiều ảnh.", "Không cần làm gì; tự dừng khi bạn dùng máy.", "no"),
    "mediaanalysisd": ("Phân tích ảnh/video (Văn bản trực tiếp, nhận diện).", "Chạy khi máy rảnh.", "Không cần làm gì.", "no"),
    "bird": ("Đồng bộ iCloud Drive.", "Cao khi đang tải lên/tải về nhiều file.", "Chờ đồng bộ xong.", "no"),
    "cloudd": ("Đồng bộ dữ liệu iCloud của các app.", "Cao khi đang đồng bộ.", "Chờ đồng bộ xong.", "no"),
    "fileproviderd": ("Đồng bộ ổ đám mây (iCloud, Google Drive, OneDrive, Dropbox).", "Cao khi có nhiều file thay đổi.", "Chờ đồng bộ xong.", "no"),
    "backupd": ("Time Machine đang sao lưu.", "Cao trong lúc sao lưu.", "Để nó chạy xong.", "no"),
    "softwareupdated": ("Cập nhật phần mềm macOS.", "Cao khi đang tải/chuẩn bị bản cập nhật.", "Để nó chạy xong.", "no"),
    "tccd": ("Quản lý quyền riêng tư (camera, micro, quyền truy cập file…).", "Thường rất nhẹ; cao chốc lát khi app hỏi quyền.", "Không cần làm gì.", "no"),
    "trustd": ("Kiểm tra chứng chỉ bảo mật cho kết nối và app.", "Cao chốc lát khi mở nhiều trang/app mới.", "Không cần làm gì.", "no"),
    "opendirectoryd": ("Quản lý tài khoản người dùng và đăng nhập.", "Thường nhẹ.", "Không cần làm gì.", "no"),
    "loginwindow": ("Phiên đăng nhập của bạn.", "Thường nhẹ.", "Không được đóng: sẽ đăng xuất.", "no"),
    "biomeagent": ("Thu thập thói quen dùng máy cho Siri/Apple Intelligence (chỉ trên máy).", "Thường nhẹ.", "Không cần làm gì.", "no"),
    "contextstoreagent": ("Lưu ngữ cảnh cho Siri/gợi ý.", "Thường nhẹ.", "Không cần làm gì.", "no"),
    "perfpowerservices": ("Đo năng lượng và hiệu năng (dữ liệu cho mục Pin).", "Thường nhẹ.", "Không cần làm gì.", "no"),
    "replayd": ("Quay/chia sẻ màn hình (ScreenCaptureKit).", "Cao khi đang quay màn hình hoặc một app (Zoom, Meet, OBS, app AI) đang chụp màn hình.",
                "Dừng quay/chia sẻ màn hình trong app đang dùng nó.", "no"),
    "com.apple.driverkit-applebcmwlan": ("Driver Wi‑Fi.", "Cao khi tải nặng qua Wi‑Fi hoặc VPN.", "Không cần làm gì.", "no"),
    "cloudflarewarp": ("VPN Cloudflare WARP (1.1.1.1).", "Mọi lưu lượng mạng đi qua nó nên tốn CPU khi tải nặng.", "Tắt WARP khi không cần.", "careful"),
    "syspolicyd": ("Gatekeeper kiểm tra app trước khi mở.", "Cao chốc lát khi mở app mới.", "Không cần làm gì.", "no"),
    "xprotectservice": ("XProtect quét mã độc.", "Cao chốc lát.", "Không cần làm gì.", "no"),
    "vtdecoderxpcservice": ("Giải mã video bằng phần cứng.", "Cao khi đang xem video.", "Đóng tab/app video không xem.", "no"),
    "node": ("Node.js: máy chủ dev, công cụ build hoặc tiện ích chạy nền (thường do VS Code, Claude Code, terminal mở).",
             "Dev server, watcher và language server có thể giữ hàng trăm MB và ngốn CPU khi theo dõi nhiều file.",
             "Nếu không còn dùng project đó: dừng bằng Ctrl+C ở terminal, hoặc buộc dừng ở đây.", "careful"),
    "python": ("Chương trình Python đang chạy.", "Tùy script.", "Buộc dừng nếu bạn biết đó là script nào và không cần nữa.", "careful"),
    "python3": ("Chương trình Python đang chạy.", "Tùy script.", "Buộc dừng nếu bạn biết đó là script nào và không cần nữa.", "careful"),
    "java": ("Chương trình Java (thường là Android Studio/Gradle, Minecraft, IntelliJ…).", "Java giữ trước nhiều RAM.", "Dừng Gradle bằng ./gradlew --stop nếu không build nữa.", "careful"),
    "claude": ("Claude Code (CLI) đang chạy trong terminal.", "Phiên dài, nhiều công cụ chạy nền.", "Thoát phiên bằng /exit khi xong.", "careful"),
    "codex": ("Codex CLI đang chạy.", "Phiên dài.", "Thoát phiên khi xong.", "careful"),
    "com.apple.virtualization.virtualmachine": ("Máy ảo của Apple Virtualization (OrbStack, Docker, UTM, Claude Cowork…).",
                                                "RAM cấp cho máy ảo, thường 2–8 GB.", "Tắt máy ảo/app sở hữu nó khi không dùng.", "careful"),
    "qemu-system-aarch64": ("Máy ảo QEMU (UTM, Docker, Android Emulator).", "RAM cấp cho máy ảo.", "Tắt máy ảo khi không dùng.", "careful"),
    "sourcekitservice": ("Phân tích mã Swift cho Xcode.", "Cao khi mở project lớn.", "Đóng project Xcode không dùng.", "careful"),
}

APP_HINTS = [  # (từ khóa trong mã gói/tên, đây là gì, vì sao nặng, nên làm gì)
    ("anthropic|claude", "Claude Desktop: app Electron (giao diện web Chromium đóng gói).",
     "Hội thoại dài có nhiều artifact, ảnh, file đính kèm làm giao diện nặng dần; chế độ Cowork chạy thêm một máy ảo Linux vài GB.",
     "Mở cuộc trò chuyện mới thay vì kéo dài mãi; thoát hẳn (⌘Q) khi không dùng."),
    ("orbstack", "OrbStack: chạy Docker và máy ảo Linux.",
     "RAM là của máy ảo và các container đang chạy; càng nhiều container càng nặng.",
     "Dừng container không dùng (docker stop) hoặc thoát OrbStack; giới hạn RAM trong OrbStack → Cài đặt → System."),
    ("docker", "Docker Desktop: máy ảo Linux chạy container.", "RAM cấp cố định cho máy ảo.",
     "Thoát Docker Desktop khi không dùng; giảm RAM trong Settings → Resources."),
    ("com.openai|chatgpt", "ChatGPT: app giao diện web.", "Hội thoại dài nặng dần.", "Mở cuộc trò chuyện mới; thoát khi không dùng."),
    ("com.microsoft.vscode|visual studio code", "VS Code: trình soạn code (Electron) cùng extension và language server.",
     "Mỗi cửa sổ, extension và language server (TypeScript, Python…) là tiến trình riêng.",
     "Đóng cửa sổ project không dùng; tắt extension nặng."),
    ("cursor", "Cursor: trình soạn code (Electron, dựa trên VS Code).", "Như VS Code, cộng thêm chỉ mục AI.", "Đóng cửa sổ project không dùng."),
    ("xcode", "Xcode.", "Chỉ mục mã, build, Simulator.", "Đóng project và Simulator không dùng."),
    ("slack", "Slack (Electron).", "Mỗi workspace giữ tin nhắn, ảnh trong bộ nhớ.", "Bỏ bớt workspace ít dùng; thoát khi không cần."),
    ("discord", "Discord (Electron).", "Gọi thoại/video và kênh nhiều ảnh động.", "Thoát khi không dùng."),
    ("zalo", "Zalo.", "Lịch sử chat, ảnh, video.", "Thoát khi không dùng."),
    ("telegram", "Telegram.", "Kênh nhiều ảnh/video.", "Thoát khi không dùng."),
    ("whatsapp", "WhatsApp.", "Lịch sử chat, ảnh.", "Thoát khi không dùng."),
    ("messenger", "Messenger.", "Lịch sử chat, ảnh.", "Thoát khi không dùng."),
    ("teams", "Microsoft Teams.", "Gọi video, nhiều nhóm.", "Thoát khi không họp."),
    ("zoom", "Zoom.", "Gọi video, chia sẻ màn hình.", "Thoát hẳn sau cuộc gọi (Zoom hay chạy ngầm)."),
    ("notion", "Notion (Electron).", "Trang dài, cơ sở dữ liệu lớn.", "Thoát khi không dùng."),
    ("figma", "Figma.", "File thiết kế lớn giữ toàn bộ trong RAM.", "Đóng file không dùng."),
    ("spotify", "Spotify.", "Bộ đệm nhạc, giao diện web.", "Thoát khi không nghe."),
    ("adobe", "Ứng dụng Adobe.", "Ảnh/video lớn, bộ đệm hoàn tác.", "Đóng file không dùng; giảm RAM trong Preferences → Performance."),
    ("com.apple.finalcut", "Final Cut Pro.", "Dự án video, bộ đệm kết xuất.", "Đóng thư viện không dùng."),
    ("com.google.android.studio", "Android Studio.", "IDE Java + Gradle + máy ảo Android.", "Tắt Emulator, chạy ./gradlew --stop."),
    ("jetbrains", "IDE JetBrains.", "Java giữ trước nhiều RAM để lập chỉ mục.", "Đóng project không dùng."),
]
BROWSER_ADVICE = ("Trình duyệt chạy mỗi tab, mỗi tiện ích mở rộng và mỗi khung trang trong một tiến trình riêng "
                  "(“Helper (Renderer)”), nên một trình duyệt có hàng chục tiến trình.",
                  "RAM tăng theo số tab, trang nặng (video, Figma, Google Docs, mạng xã hội cuộn lâu), tab mở lâu ngày và tiện ích mở rộng.",
                  "Bấm “Xem tab” để biết tab nào nặng nhất rồi đóng tab bạn không xem. Bật Tiết kiệm bộ nhớ "
                  "(Cài đặt → Hệ thống/Hiệu suất → Memory Saver) để tab không dùng tự ngủ.")
ELECTRON_ADVICE = ("App Electron: thực chất là một trình duyệt Chromium riêng đóng gói giao diện web.",
                   "Mỗi app Electron tốn khoảng 200–800 MB dù chỉ để chat/ghi chú, vì phải chạy cả lõi trình duyệt.",
                   "Nếu ít dùng, mở bản web trong trình duyệt bạn đang dùng thay vì app; thoát app (⌘Q) khi không cần.")


def explain_proc(name, ptype, owner):
    low = name.lower()
    if low in CRASH_PROCS or ptype == "crash":
        k = KNOWN_PROCS["crashpad_handler"]
        return {"what": k[0] + (f" Tiến trình này thuộc {owner}." if owner else ""), "why": k[1], "act": k[2], "close": "ok"}
    for key in (low, low.split(" ")[0]):
        if key in KNOWN_PROCS:
            k = KNOWN_PROCS[key]
            return {"what": k[0], "why": k[1], "act": k[2], "close": k[3]}
    if low.startswith("com.apple.webkit.webcontent"):
        return {"what": "Một trang web đang mở trong Safari (hoặc Mail, app dùng WebKit). Mỗi tab Safari có tiến trình riêng.",
                "why": "Trang nặng (video, mạng xã hội, tài liệu trực tuyến) dùng hàng trăm MB.",
                "act": "Bấm “Xem tab” ở nhóm Safari để biết tab nào và đóng tab không xem.", "close": "careful"}
    if low.startswith("com.apple.webkit."):
        return {"what": "Tiến trình phụ của WebKit (mạng, đồ họa) phục vụ Safari và các app dùng WebKit.", "why": "Tăng theo số trang đang mở.",
                "act": "Đóng bớt tab Safari.", "close": "no"}
    if ptype in ("renderer", "extension", "gpu-process", "network", "storage", "audio", "utility") or "helper" in low:
        lab = PTYPE_LABEL.get(ptype, "Tiến trình phụ")
        return {"what": f"{lab} của {owner or 'ứng dụng'}.", "why": "Tăng theo số tab/cửa sổ và nội dung đang mở.",
                "act": f"Đóng bớt tab/cửa sổ trong {owner or 'app'}, hoặc thoát app. Không nên buộc dừng lẻ: tab tương ứng sẽ báo lỗi “Aw, Snap”.",
                "close": "careful"}
    return None


def explain_group(g):
    bid, name = (g.get("bid") or "").lower(), g["label"]
    if g.get("browser"):
        w, y, a = BROWSER_ADVICE
        return {"what": f"{name}: " + w, "why": y, "act": a,
                "when": "Khi Áp lực bộ nhớ chuyển vàng/đỏ hoặc máy chậm: đóng các tab nặng bạn không xem trước, rồi mới tới cả trình duyệt."}
    for kw, w, y, a in APP_HINTS:
        if any(k in bid or k in name.lower() for k in kw.split("|")):
            return {"what": w, "why": y, "act": a, "when": "Khi bạn không dùng app trong vài giờ tới, hoặc khi máy chậm/Áp lực bộ nhớ vàng."}
    if g.get("electron"):
        w, y, a = ELECTRON_ADVICE
        return {"what": f"{name}. " + w, "why": y, "act": a, "when": "Khi không dùng app trong vài giờ tới."}
    if g.get("bundle"):
        if g.get("system"):
            return {"what": f"{name}: thành phần của macOS.", "why": "Thường nhẹ; cao chốc lát khi đang làm việc nền.",
                    "act": "Không cần đóng.", "when": "Không cần đóng."}
        return {"what": f"Ứng dụng {name}.", "why": "RAM tăng theo cửa sổ, tài liệu và dữ liệu đang mở.",
                "act": "Nếu không dùng, thoát app (⌘Q) để giải phóng RAM. Lưu công việc trước.",
                "when": "Khi bạn không dùng app trong vài giờ tới."}
    p = g["procs"][0]
    if "/emulator/" in p.get("path", "") and "qemu" in p["name"].lower():
        return {"what": "Android Emulator: máy ảo Android do Android Studio mở để chạy thử app (thiết bị ảo trong Device Manager).",
                "why": "Máy ảo được cấp cố định 2–6 GB RAM cho cả hệ điều hành Android bên trong, kể cả khi bạn không bấm gì trên điện thoại ảo.",
                "act": "Đóng cửa sổ Emulator, hoặc Android Studio → Device Manager → bấm ■ (Stop) ở thiết bị đang chạy. "
                       "Muốn nhẹ hơn lần sau: Device Manager → Edit → giảm RAM của thiết bị ảo, hoặc test trên điện thoại thật qua USB.",
                "when": "Ngay khi bạn không còn chạy thử app Android trong lúc này. Mở lại mất khoảng 10–30 giây (Quick Boot)."}
    e = explain_proc(p["name"], p.get("type", ""), g.get("owner"))
    if e:
        return {"what": e["what"], "why": e["why"], "act": e["act"],
                "when": {"ok": "Ngay khi thấy nó ngốn CPU/RAM bất thường.", "careful": "Khi bạn biết nó là gì và không cần nữa.",
                         "no": "Không cần đóng: là thành phần của macOS."}[e["close"]]}
    if g.get("system"):
        return {"what": f"Tiến trình hệ thống “{name}” của macOS.", "why": "Phục vụ chức năng nền của hệ thống.",
                "act": "Không đóng. Nếu nó ngốn CPU lâu, khởi động lại máy.", "when": "Không cần đóng."}
    return {"what": f"Chương trình “{name}” chạy dưới tài khoản của bạn" + (f", mở bởi {g['owner']}." if g.get("owner") else "."),
            "why": "Spotless Mac chưa nhận diện chương trình này.",
            "act": "Nếu không biết nó là gì, đừng buộc dừng; tra tên trên mạng hoặc xem đường dẫn bên dưới.",
            "when": "Chỉ khi bạn biết rõ nó là gì và không cần nữa."}


def mem_summary(vm=None, total=None, swap=None, level=None):
    if vm is None:
        vm, total = sh(["vm_stat"]), sh(["sysctl", "-n", "hw.memsize"]).strip()
        swap = sh(["sysctl", "-n", "vm.swapusage"])
        level = sh(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"]).strip()
    if not vm or not str(total).isdigit():
        return None
    total = int(total)
    m = re.search(r"page size of (\d+) bytes", vm)
    page = int(m.group(1)) if m else 4096

    def pg(label):
        mm = re.search(re.escape(label) + r":\s+(\d+)\.", vm)
        return int(mm.group(1)) * page if mm else 0
    anon, purge = pg("Anonymous pages"), pg("Pages purgeable")
    app = (anon - purge) if anon else pg("Pages active")
    wired, comp = pg("Pages wired down"), pg("Pages occupied by compressor")
    cached = pg("File-backed pages") + purge
    used = min(total, app + wired + comp)
    sw = {}
    for k in ("total", "used"):
        mm = re.search(k + r"\s*=\s*([\d.,]+)([MG])", swap or "")
        if mm:
            sw[k] = float(mm.group(1).replace(",", ".")) * (GB if mm.group(2) == "G" else MB)
    lv = {"1": "normal", "2": "warn", "4": "critical"}.get(str(level).strip(), "normal")
    if lv == "normal" and total and (comp > total * 0.25 or sw.get("used", 0) > total * 0.5):
        lv = "warn"
    return {"total": total, "used": used, "app": app, "wired": wired, "compressed": comp, "cached": cached,
            "swap_used": int(sw.get("used", 0)), "swap_total": int(sw.get("total", 0)), "pressure": lv}


def proc_snapshot(ps_main=None, ps_args=None, mem=None, cheap=False):
    """cheap=True: bỏ lần gọi ps thứ hai (không phân loại tiến trình con của trình duyệt) — dùng cho thanh menu, theo dõi nền."""
    rows = parse_ps(ps_main if ps_main is not None else ps_text("pid=,ppid=,uid=,rss=,pcpu=,etime=,time=,comm="))
    types = {} if (cheap and ps_args is None) else parse_args(ps_args if ps_args is not None else ps_text("pid=,args="))
    me = me_user()
    mine = bundle_path()
    protect = {os.getpid(), os.getppid()}
    bypid = {r["pid"]: r for r in rows}
    now_pids = set(bypid)
    for pid in list(PROC_HIST):
        if pid not in now_pids:
            del PROC_HIST[pid]
    groups = {}
    for r in rows:
        path = r["path"]
        name = os.path.basename(path) or path
        low = name.lower()
        fp = footprint(r["pid"])
        mem_b = fp if fp is not None else r["rss"]
        bundle = outer_bundle(path)
        owner_b = bundle
        q, hop = r, 0
        while not owner_b and q and q["ppid"] > 1 and hop < 6:
            q = bypid.get(q["ppid"])
            owner_b = outer_bundle(q["path"]) if q else None
            hop += 1
        owner = bundle_meta(owner_b)["name"] if owner_b else ""
        ptype = "crash" if low in CRASH_PROCS else types.get(r["pid"], "")
        hist = PROC_HIST.setdefault(r["pid"], [])
        hist.append(r["cpu"])
        del hist[:-6]
        avg = (r["cputime"] / r["etime"] * 100) if r["etime"] > 60 else 0.0
        system = r["user"] != me or is_sys_path(path) or low in CRITICAL_PROCS
        killable = (not system and r["pid"] not in protect and not (mine and path.startswith(mine + "/"))) \
            or (low in CRASH_PROCS and r["user"] == me)
        flags = []
        if low in CRASH_PROCS and (r["cpu"] >= 20 or avg >= 3):
            flags.append({"lv": "bad", "t": f"Bị kẹt: bộ báo cáo sự cố lẽ ra gần như không dùng CPU, đang dùng {r['cpu']:.0f}%"
                                            + (f" (trung bình {avg:.0f}% từ lúc chạy)" if avg >= 3 else "")})
        elif len(hist) >= 3 and min(hist[-3:]) >= 60 and low not in ("kernel_task", "windowserver"):
            flags.append({"lv": "warn", "t": f"Ngốn CPU liên tục (~{sum(hist[-3:]) / 3:.0f}%)"})
        elif avg >= 40 and r["etime"] > 3600 and not system:
            flags.append({"lv": "warn", "t": f"Trung bình {avg:.0f}% CPU từ lúc chạy"})
        p = {"pid": r["pid"], "name": name, "mem": mem_b, "exact": fp is not None, "cpu": round(r["cpu"], 1),
             "avg": round(avg, 1), "etime": int(r["etime"]), "type": ptype, "tlabel": PTYPE_LABEL.get(ptype, ""),
             "user": r["user"], "path": path, "killable": bool(killable), "flags": flags, "owner": owner}
        e = explain_proc(name, ptype, owner) if (flags or low in CRASH_PROCS) else None
        if e:
            p["info"] = e
        if bundle:
            key = bundle
        elif low.startswith("com.apple.webkit."):
            key = "webkit"
        else:
            key = "p:" + name
        g = groups.get(key)
        if not g:
            if bundle:
                meta = bundle_meta(bundle)
                bid = meta["bid"]
                label, electron = meta["name"], meta["electron"]
            else:
                bid, electron = "", False
                label = "Trang web Safari/WebKit" if key == "webkit" else name
            g = groups[key] = {"key": key, "label": label, "bundle": bundle or "", "bid": bid, "electron": electron,
                               "browser": "chromium" if bid in CHROMIUM_IDS else ("safari" if bid in SAFARI_IDS else ""),
                               "mem": 0, "cpu": 0.0, "procs": [], "owners": {}}
        g["mem"] += mem_b
        g["cpu"] += r["cpu"]
        g["procs"].append(p)
        if owner and not bundle:
            g["owners"][owner] = g["owners"].get(owner, 0) + 1
    total = (mem or {}).get("total") or 0
    out = []
    for g in groups.values():
        g["procs"].sort(key=lambda x: -x["mem"])
        g["n"] = len(g["procs"])
        g["cpu"] = round(g["cpu"], 1)
        g["owner"] = max(g["owners"], key=g["owners"].get) if g["owners"] else ""
        del g["owners"]
        g["system"] = all(x["user"] != me or is_sys_path(x["path"]) or x["name"].lower() in CRITICAL_PROCS for x in g["procs"]) \
            or g["bundle"].startswith("/System/Library/")
        g["can_quit"] = bool(g["bundle"]) and not g["system"] and g["bundle"] != mine and bool(g["bid"])
        g["flags"] = [f for x in g["procs"] for f in x["flags"]]
        if total and g["mem"] >= total * 0.15:
            g["flags"].append({"lv": "warn", "t": f"Chiếm {g['mem'] / total * 100:.0f}% RAM của máy"})
        g["info"] = explain_group(g)
        g["self"] = bool(mine) and g["bundle"] == mine
        now = time.time()
        h = GROUP_HIST.setdefault(g["key"], [])
        h.append((now, g["mem"], g["cpu"]))
        del h[:-40]
        g["etime"] = max(x["etime"] for x in g["procs"])
        g["avg"] = round(sum(x["avg"] for x in g["procs"]), 1)
        span = h[-1][0] - h[0][0]
        g["trend"] = int((h[-1][1] - h[0][1]) / span * 60) if span >= 45 else None
        g["idle"] = (max(c for _, _, c in h[-6:]) < 1.0) if len(h) >= 5 else g["cpu"] < 0.5
        bd = {}
        for x in g["procs"]:
            k = x["type"] or "other"
            m0, n0 = bd.get(k, (0, 0))
            bd[k] = (m0 + x["mem"], n0 + 1)
        g["breakdown"] = [{"type": k, "label": PTYPE_LABEL.get(k, "Tiến trình chính và khác"), "mem": v[0], "n": v[1]}
                          for k, v in sorted(bd.items(), key=lambda kv: -kv[1][0])] if len(bd) > 1 else []
        g["procs"] = g["procs"][:40]
        out.append(g)
    live = {g["key"] for g in out}
    for k in list(GROUP_HIST):
        if k not in live:
            del GROUP_HIST[k]
    out.sort(key=lambda g: -g["mem"])
    browsers = [g for g in out if g["browser"] and not g["system"]]
    for g in out:
        g["verdict"] = verdict(g, mem, browsers)
    return out


def verdict(g, mem, browsers=()):
    """Có nên đóng app/tiến trình này không: v (close/maybe/using/keep/sys/fix/self) + lời giải thích cụ thể."""
    pressure = (mem or {}).get("pressure", "normal")
    size = hd(g["mem"])
    name = g["label"].lower()
    kind = "heavy" if any(k in name or k in (g.get("bid") or "").lower() for k in HEAVY_KINDS) else ""

    def V(v, t):
        return {"v": v, "label": VERDICT_LABEL[v], "t": t, "save": g["mem"] if v in ("close", "maybe") else 0}
    if g.get("self"):
        return V("self", "Chính app này. Nhẹ, và tự tắt khi bạn đóng cửa sổ.")
    if any(f["lv"] == "bad" for f in g["flags"]):
        return V("fix", "Không cần đóng cả app: chỉ cần buộc dừng tiến trình bị kẹt (dòng đỏ bên dưới). App vẫn dùng bình thường.")
    if g["system"]:
        return V("sys", "Thành phần của macOS. Không cần và không nên đóng; macOS tự quản lý bộ nhớ của nó.")
    if g["mem"] < 150 * MB:
        return V("keep", f"Chỉ dùng {size}: đóng cũng không lấy lại được bao nhiêu RAM.")
    other = [b for b in browsers if b is not g]
    if g["browser"] and other and g["mem"] <= max(b["mem"] for b in other):
        big = max(other, key=lambda b: b["mem"])
        return V("close" if g["idle"] or pressure != "normal" else "maybe",
                 f"Bạn đang mở cùng lúc {g['label']} và {big['label']}. Nếu không cần cả hai, đóng {g['label']} lấy lại khoảng {size}.")
    if g["browser"]:
        return V("using" if not g["idle"] else "maybe",
                 f"Đừng đóng cả trình duyệt nếu đang dùng: bấm “Xem tab” và đóng các tab nặng bạn không xem. "
                 f"Đóng hẳn {g['label']} sẽ lấy lại khoảng {size}.")
    if not g["idle"]:
        return V("using", f"Đang chạy (dùng {g['cpu']:.1f}% CPU), có thể bạn đang dùng. Nếu không, đóng để lấy lại khoảng {size}.")
    if kind and g["mem"] >= 500 * MB:
        return V("close", f"Đang rảnh nhưng giữ {size}. Loại app này (máy ảo, IDE, Docker) chiếm RAM cố định dù không làm gì: "
                          "nếu không dùng trong lúc này thì nên đóng.")
    if g["mem"] >= GB and pressure != "normal":
        return V("close", f"Đang rảnh nhưng giữ {size} trong lúc máy thiếu RAM. Nên đóng nếu không dùng ngay.")
    if g["mem"] >= 300 * MB:
        return V("maybe", f"Đang rảnh, giữ {size}. " + ("RAM còn đủ nên không bắt buộc; đóng nếu bạn không định dùng lại sớm."
                                                       if pressure == "normal" else "Máy đang thiếu RAM: đóng nếu không dùng."))
    return V("keep", f"Dùng {size}, đang rảnh. Không đáng đóng trừ khi bạn không dùng nữa.")


def activity_suggest(groups, mem):
    sug = []
    for g in groups:
        for p in g["procs"]:
            if any(f["lv"] == "bad" for f in p["flags"]) and p["killable"]:
                sug.append({"lv": "bad", "t": f"{p['name']}" + (f" (của {p['owner']})" if p["owner"] else f" (ở {home_short(os.path.dirname(p['path']))})")
                            + f" đang dùng {p['cpu']:.0f}% CPU dù lẽ ra gần như 0%: bị kẹt. Buộc dừng an toàn, app chủ vẫn chạy.",
                            "act": {"kind": "kill", "pid": p["pid"], "name": p["name"], "label": "Buộc dừng"}})
    if mem and mem["pressure"] in ("warn", "critical"):
        sug.append({"lv": "bad" if mem["pressure"] == "critical" else "warn",
                    "t": "Áp lực bộ nhớ đang " + ("đỏ" if mem["pressure"] == "critical" else "vàng")
                         + ": RAM không đủ nên macOS phải nén và đẩy ra ổ đĩa (swap), máy sẽ chậm. Đóng bớt các app/tab nặng dưới đây."})
    close = [g for g in groups if g["verdict"]["v"] == "close"]
    if close:
        sug.append({"lv": "warn" if mem and mem["pressure"] != "normal" else "info",
                    "t": f"Nên đóng: {', '.join(g['label'] for g in close[:5])}. Đang rảnh nhưng giữ tổng khoảng "
                         f"{hd(sum(g['mem'] for g in close))} RAM.", "act": {"kind": "open", "key": close[0]["key"], "label": "Xem lý do"}})
    n = 0
    for g in groups:
        if n >= 3 or g["mem"] < 400 * MB:
            break
        if g["system"] or g in close or g.get("self"):
            continue
        n += 1
        if g["browser"]:
            sug.append({"lv": "info", "t": f"{g['label']} dùng {hd(g['mem'])} qua {g['n']} tiến trình. Xem tab nào nặng nhất để đóng.",
                        "act": {"kind": "tabs", "key": g["key"], "label": "Xem tab"}})
        else:
            sug.append({"lv": "info", "t": f"{g['label']} dùng {hd(g['mem'])}. {g['info']['act']}",
                        "act": {"kind": "open", "key": g["key"], "label": "Chi tiết"}})
    if mem and mem["pressure"] == "normal" and mem["swap_used"] > 2 * GB:
        sug.append({"lv": "info", "t": f"Đang dùng {hd(mem['swap_used'])} swap (RAM tràn ra ổ đĩa). Không sao nếu máy vẫn mượt; "
                                       "khởi động lại máy sẽ xóa sạch swap."})
    return sug


def activity():
    mem = mem_summary()
    groups = proc_snapshot(mem=mem)
    ncpu = os.cpu_count() or 1
    try:
        record_metric(mem=mem)
    except Exception:
        pass
    return {"mem": mem, "groups": groups, "suggest": activity_suggest(groups, mem), "ncpu": ncpu,
            "cpu": round(min(100.0, sum(g["cpu"] for g in groups) / ncpu), 1), "t": time.time()}


def _proc_now(pid):
    for r in parse_ps(ps_text("pid=,ppid=,uid=,rss=,pcpu=,etime=,time=,comm=")):
        if r["pid"] == pid:
            return r
    return None


def proc_kill(pid, name, force=False):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return {"ok": False, "error": "PID không hợp lệ"}
    r = _proc_now(pid)
    if not r or os.path.basename(r["path"]) != name:
        return {"ok": False, "error": "Tiến trình đã thoát hoặc đã đổi."}
    low = name.lower()
    me = me_user()
    mine = bundle_path()
    if r["user"] != me or pid in (os.getpid(), os.getppid()) or (mine and r["path"].startswith(mine + "/")) \
            or ((is_sys_path(r["path"]) or low in CRITICAL_PROCS) and low not in CRASH_PROCS):
        return {"ok": False, "error": "Đây là tiến trình hệ thống hoặc của chính Spotless Mac nên không buộc dừng."}
    import signal
    try:
        os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    if not force:
        for _ in range(10):
            time.sleep(0.2)
            try:
                os.kill(pid, 0)
            except OSError:
                return {"ok": True}
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return {"ok": True}


def app_quit(bundle, force=False):
    me, mine = me_user(), bundle_path()
    if not bundle or not bundle.endswith(".app") or bundle == mine or bundle.startswith("/System/Library/"):
        return {"ok": False, "error": "Không thoát được app này."}
    bid = bundle_meta(bundle)["bid"]
    rows = [r for r in parse_ps(ps_text("pid=,ppid=,uid=,rss=,pcpu=,etime=,time=,comm="))
            if r["path"].startswith(bundle + "/") and r["user"] == me]
    if not rows:
        return {"ok": True}
    if not force and bid:
        r = run(["osascript", "-e", f"tell application id {aq(bid)} to quit"], 20)
        if r and r.returncode == 0:
            return {"ok": True, "graceful": True}
    import signal
    main = [r for r in rows if r["path"].startswith(bundle + "/Contents/MacOS/")] or rows
    for r in main:
        try:
            os.kill(r["pid"], signal.SIGKILL if force else signal.SIGTERM)
        except OSError:
            pass
    return {"ok": True}


# ---- tab trình duyệt
def aq(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


SITE_WEIGHTS = [
    (r"(^|\.)(youtube\.com|youtu\.be)$", 250, 800, "Video YouTube: bộ đệm video, quảng cáo, danh sách đề xuất; xem càng lâu càng tăng."),
    (r"meet\.google\.com|zoom\.us|teams\.(microsoft|live)\.com|whereby\.com|discord\.com", 400, 1200,
     "Gọi video/thoại: xử lý camera, micro, chia sẻ màn hình rất nặng."),
    (r"figma\.com|canva\.com|miro\.com|excalidraw|tldraw|photopea", 400, 2000,
     "Công cụ thiết kế giữ toàn bộ bản vẽ trong bộ nhớ; file lớn có thể lên vài GB."),
    (r"docs\.google\.com|sheets\.google|slides\.google|office\.com|sharepoint\.com|onedrive\.live", 200, 700,
     "Tài liệu/bảng tính trực tuyến: tài liệu càng dài càng nặng."),
    (r"mail\.google\.com|outlook\.(live|office|office365)\.com", 200, 500, "Hộp thư web liên tục tải thư mới trong nền."),
    (r"(^|\.)(facebook\.com|instagram\.com|tiktok\.com|threads\.net|reddit\.com|x\.com|twitter\.com|linkedin\.com)$", 300, 900,
     "Mạng xã hội: bảng tin cuộn vô tận với video tự phát; cuộn càng lâu càng nặng."),
    (r"netflix\.com|twitch\.tv|open\.spotify\.com|soundcloud\.com|fptplay|vieon|nhaccuatui|zingmp3|bilibili", 300, 800,
     "Phát nhạc/video trực tuyến."),
    (r"chatgpt\.com|chat\.openai\.com|claude\.ai|gemini\.google\.com|perplexity\.ai|grok\.com|copilot\.microsoft\.com|chat\.deepseek", 200, 700,
     "Trợ lý AI: hội thoại dài với nhiều mã, ảnh, artifact làm trang nặng dần."),
    (r"notion\.so|notion\.site|clickup\.com|asana\.com|linear\.app|atlassian\.net|trello\.com|airtable\.com", 200, 600,
     "App làm việc nhóm giao diện nặng."),
    (r"google\.[a-z.]+/maps|maps\.google|earth\.google", 250, 700, "Bản đồ tải ảnh nền và mô hình 3D."),
    (r"colab\.research\.google|jupyter|kaggle\.com|replit\.com|codesandbox\.io|stackblitz\.com|vscode\.dev|github\.dev", 250, 800,
     "Môi trường lập trình trên web."),
    (r"^(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])$", 150, 800,
     "Trang dev chạy trên máy: chế độ dev (hot reload, source map) thường nặng hơn bản thật nhiều."),
    (r"web\.whatsapp\.com|messenger\.com|chat\.zalo\.me|web\.telegram\.org|app\.slack\.com", 250, 700, "Chat trên web giữ lịch sử tin nhắn và ảnh."),
    (r"shopee\.|lazada\.|tiki\.vn|amazon\.|aliexpress\.|taobao\.", 200, 500, "Trang mua sắm nhiều ảnh, quảng cáo và mã theo dõi."),
    (r"(^|\.)(github\.com|gitlab\.com|stackoverflow\.com)$", 80, 250, "Trang lập trình, thường nhẹ trừ khi xem diff rất lớn."),
]


STREAM_HOST = re.compile(r"flix|phim|movie|film|anime|motchill|hbo|disney|vieon|fptplay|bilibili|iqiyi|wetv|xem|tv360|galaxyplay", re.I)
STREAM_TITLE = re.compile(r"\b(tập|tap|episode|ep\.?)\s*\d+|vietsub|thuyết minh|lồng tiếng|\(\d{4}\)\s*-|full hd", re.I)
LOGIN_RE = re.compile(r"(^|[/.])(login|signin|sign-in|sign_in|auth|authn|oauth|accounts?|sso)([/.?#]|$)", re.I)
LOGIN_TITLE = re.compile(r"sign in|log in|đăng nhập|authentication|xác thực|verify", re.I)


def tab_weight(url, title=""):
    """(MB thấp, MB cao, vì sao, loại) ước tính theo loại trang."""
    u = url or ""
    if re.match(r"^(chrome|brave|edge|arc|about|vivaldi|opera|favorites|safari)[-\w]*:", u) or not u:
        return 20, 60, "Trang nội bộ của trình duyệt, rất nhẹ.", "internal"
    rest = u.split("://", 1)[-1].lower()
    host = rest.split("/", 1)[0].split("?", 1)[0].split("@")[-1]
    hostname = re.sub(r":\d+$", "", host)
    path = rest[len(host):]
    if re.search(r"(^|\.)(youtube\.com|youtu\.be)$", hostname):
        if re.match(r"/(watch|shorts|live)\b", path) or hostname == "youtu.be":
            return 150, 500, "Video YouTube: trình phát giữ bộ đệm video, quảng cáo, bình luận, danh sách đề xuất; mở càng lâu càng tăng.", "video"
        return 100, 300, "Trang kênh/trang chủ YouTube: nhiều ảnh thu nhỏ, video tự xem trước khi rê chuột.", "video"
    if LOGIN_RE.search(hostname) or LOGIN_RE.search(path) or LOGIN_TITLE.search(title or ""):
        return 40, 120, "Trang đăng nhập/xác thực: thường đã xong việc nhưng vẫn để mở.", "login"
    for pat, lo, hi, why in SITE_WEIGHTS:
        if re.search(pat, hostname) or re.search(pat, rest):
            kind = "call" if hi >= 1200 else ("heavy" if hi >= 800 else "site")
            return lo, hi, why, kind
    if STREAM_HOST.search(hostname) or STREAM_TITLE.search(title or ""):
        return 200, 600, "Trang xem phim/video: trình phát, quảng cáo và cửa sổ quảng cáo ẩn rất nặng, kể cả khi đang tạm dừng.", "video"
    return 60, 200, "Trang web thông thường.", "site"


US, RS = "\x1f", "\x1e"


def _tabs_script(bid, measure):
    if bid in SAFARI_IDS:
        return f'''set US to character id 31
set RS to character id 30
tell application id {aq(bid)}
  set out to ""
  repeat with w in windows
    try
      set wid to id of w
      set ct to 0
      try
        set ct to index of current tab of w
      end try
      set i to 0
      repeat with t in tabs of w
        set i to i + 1
        set ti to ""
        try
          set ti to name of t
        end try
        set u to ""
        try
          set u to URL of t
        end try
        set out to out & wid & US & i & US & i & US & (i = ct) & US & "false" & US & "" & US & ti & US & u & RS
      end repeat
    end try
  end repeat
  return out
end tell'''
    js = '''
        try
          set h to (execute t javascript "(performance.memory?performance.memory.usedJSHeapSize:-1)+''")
        on error errm
          set h to "ERR:" & errm
        end try''' if measure else ""
    return f'''set US to character id 31
set RS to character id 30
tell application id {aq(bid)}
  set out to ""
  repeat with w in windows
    try
      set wid to id of w
      set ati to 0
      try
        set ati to active tab index of w
      end try
      set i to 0
      repeat with t in tabs of w
        set i to i + 1
        set h to ""{js}
        set ti to ""
        try
          set ti to title of t
        end try
        set u to ""
        try
          set u to URL of t
        end try
        set tid to i
        try
          set tid to id of t
        end try
        set ld to "false"
        try
          set ld to (loading of t) as text
        end try
        set out to out & wid & US & tid & US & i & US & (i = ati) & US & ld & US & h & US & ti & US & u & RS
      end repeat
    end try
  end repeat
  return out
end tell'''


def _osa_err(err, browser):
    if "-1743" in err or "not allowed" in err.lower() or "không được phép" in err.lower():
        return {"error": f"Spotless Mac chưa được phép đọc tab của {browser}.", "perm": True,
                "hint": f"Mở Cài đặt hệ thống → Quyền riêng tư & Bảo mật → Tự động hóa → Spotless Mac → bật {browser}, rồi bấm Xem tab lại. "
                        "Spotless Mac chỉ đọc tiêu đề và địa chỉ tab, không đọc nội dung trang."}
    if "-600" in err or "isn't running" in err or "not running" in err:
        return {"error": f"{browser} chưa mở."}
    return {"error": f"Không đọc được tab của {browser}.", "hint": err.strip()[:300]}


def parse_tab_rows(out, chromium=True):
    tabs = []
    for rec in out.split(RS):
        f = rec.strip("\n").split(US)
        if len(f) < 8:
            continue
        wid, tid, idx, act, ld, h, ti, u = f[:8]
        try:
            idx = int(idx)
        except ValueError:
            continue
        heap, js_err = None, ""
        if h.startswith("ERR:"):
            js_err = h[4:]
        elif h.strip().lstrip("-").isdigit() and int(h) >= 0:
            heap = int(h)
        lo, hi, why, kind = tab_weight(u, ti)
        m = re.match(r"^[a-z]+://([^/?#]+)", u or "")
        tabs.append({"win": wid.strip(), "id": tid.strip(), "idx": idx, "active": act.strip() == "true",
                     "loading": ld.strip() == "true", "title": ti, "url": u, "host": (m.group(1) if m else u)[:80],
                     "lo": lo * MB, "hi": hi * MB, "why": why, "kind": kind, "heap": heap, "js_err": js_err})
    return tabs


def site_of(t):
    h = (t.get("host") or "").lower()
    return h[4:] if h.startswith("www.") else h


def rank_tabs(tabs, render_total=0):
    """Ước tính RAM từng tab (chia tổng RAM tiến trình trang web theo trọng số loại trang, hoặc số đo thật),
    xếp hạng và đánh dấu tab nên đóng kèm lý do cụ thể."""
    measured = any(t["heap"] is not None for t in tabs)
    seen, per_site = {}, {}
    for t in tabs:
        if t["url"]:
            seen[t["url"]] = seen.get(t["url"], 0) + 1
        per_site[site_of(t)] = per_site.get(site_of(t), 0) + 1
    wsum = sum((t["lo"] + t["hi"]) / 2 for t in tabs) or 1
    for t in tabs:
        t["dup"] = seen.get(t["url"], 0) > 1
        w = (t["lo"] + t["hi"]) / 2
        t["est"] = int(render_total * w / wsum) if render_total else int(w)
        t["score"] = (t["heap"] if t["heap"] is not None else -1) if measured else t["est"] + (1 if t["kind"] == "video" else 0)
    tabs.sort(key=lambda t: (-t["score"], t["idx"]))
    shown_dup, heavy_n = set(), 0
    for t in tabs:
        reasons = []
        if t["dup"]:
            if t["url"] in shown_dup:
                reasons.append("Trang này đang mở nhiều lần: đóng bản thừa.")
            shown_dup.add(t["url"])
        if not t["active"]:
            if t["kind"] == "video":
                reasons.append("Tab video bạn không xem: vẫn giữ bộ đệm video và quảng cáo. Muốn xem sau thì bấm “Lưu” → Xem sau.")
            elif t["kind"] == "login":
                reasons.append("Trang đăng nhập đã xong việc; cần thì mở lại.")
            elif t["kind"] in ("call", "heavy") or (measured and (t["heap"] or 0) >= 150 * MB):
                reasons.append("Trang nặng mà bạn không xem.")
            elif heavy_n < 3 and t["score"] >= 250 * MB:
                reasons.append("Nặng nhất trong các tab bạn không xem.")
                heavy_n += 1
            if per_site.get(site_of(t), 0) >= 4 and not reasons:
                reasons.append(f"Bạn đang mở {per_site[site_of(t)]} tab {site_of(t)}; giữ lại tab cần dùng thôi.")
        t["close"] = bool(reasons) and not t["active"]
        t["reason"] = " ".join(reasons)
    return measured


def site_groups(tabs):
    """Nhóm tab theo trang (≥2 tab) để đóng hàng loạt."""
    g = {}
    for t in tabs:
        k = site_of(t)
        if not k:
            continue
        x = g.setdefault(k, {"site": k, "n": 0, "mem": 0, "closable": 0, "active": False})
        x["n"] += 1
        x["mem"] += t["heap"] if t["heap"] is not None else t["est"]
        x["active"] = x["active"] or t["active"]
        x["closable"] += 0 if t["active"] else 1
    return sorted([x for x in g.values() if x["n"] >= 2], key=lambda x: -x["mem"])


def browser_tabs(bid, measure=False, groups=None):
    browser = CHROMIUM_IDS.get(bid) or SAFARI_IDS.get(bid)
    if not browser:
        return {"error": "Trình duyệt này chưa được hỗ trợ."}
    r = run(["osascript", "-e", _tabs_script(bid, measure and bid in CHROMIUM_IDS)], 90 if measure else 25)
    if not r:
        return {"error": f"{browser} không phản hồi (quá thời gian)."}
    if r.returncode != 0:
        return _osa_err(r.stderr or "", browser)
    tabs = parse_tab_rows(r.stdout, bid in CHROMIUM_IDS)
    g = next((x for x in (groups or proc_snapshot()) if x["bid"] == bid), None)
    rend = sorted([p["mem"] for p in g["procs"] if p["type"] == "renderer"], reverse=True) if g else []
    rtot = next((b["mem"] for b in g["breakdown"] if b["type"] == "renderer"), sum(rend)) if g else 0
    measured = rank_tabs(tabs, rtot)
    js_off = measure and not measured and any(t["js_err"] for t in tabs)
    ext = sum(p["mem"] for p in g["procs"] if p["type"] == "extension") if g else 0
    gpu = sum(p["mem"] for p in g["procs"] if p["type"] == "gpu-process") if g else 0
    for t in tabs:
        t.pop("js_err", None)
    return {"ok": True, "browser": browser, "bid": bid, "tabs": tabs[:200], "count": len(tabs), "measured": measured,
            "js_off": js_off, "can_measure": bid in CHROMIUM_IDS, "renderers": rend[:10], "n_renderers": len(rend),
            "ext_mem": ext, "gpu_mem": gpu, "total": g["mem"] if g else 0, "render_total": rtot,
            "sites": site_groups(tabs), "n_close": sum(1 for t in tabs if t["close"]),
            "close_mem": sum((t["heap"] if t["heap"] is not None else t["est"]) for t in tabs if t["close"])}


def tabs_close_many(bid, items):
    """Đóng nhiều tab: Safari đóng theo chỉ số nên đi từ cuối lên để chỉ số không lệch."""
    done, fail = 0, 0
    items = sorted(items[:200], key=lambda x: (str(x.get("win")), -int(x.get("idx") or 0)))
    for x in items:
        r = tab_action(bid, str(x.get("win", "")), str(x.get("id", "")), x.get("idx"), str(x.get("url", "")), "close")
        done, fail = (done + 1, fail) if r.get("ok") else (done, fail + 1)
        if r.get("perm"):
            return dict(r, done=done)
    return {"ok": True, "done": done, "fail": fail}


def tab_action(bid, win, tid, idx, url, action):
    browser = CHROMIUM_IDS.get(bid) or SAFARI_IDS.get(bid)
    if not browser or action not in ("close", "focus"):
        return {"ok": False, "error": "Không hỗ trợ."}
    try:
        idx = int(idx)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Tab không hợp lệ."}
    if bid in SAFARI_IDS:
        body = (f"if URL of tab {idx} of w is {aq(url)} then\n        close tab {idx} of w\n        return \"ok\"\n      end if"
                if action == "close" else
                f"if URL of tab {idx} of w is {aq(url)} then\n        set current tab of w to tab {idx} of w\n        set index of w to 1\n"
                f"        activate\n        return \"ok\"\n      end if")
        script = f'''tell application id {aq(bid)}
  repeat with w in windows
    if (id of w as text) is {aq(win)} then
      {body}
    end if
  end repeat
  return "notfound"
end tell'''
    else:
        do = ("close t" if action == "close" else
              "set active tab index of w to i\n          set index of w to 1\n          activate")
        script = f'''tell application id {aq(bid)}
  repeat with w in windows
    if (id of w as text) is {aq(win)} then
      set i to 0
      repeat with t in tabs of w
        set i to i + 1
        set tid to i as text
        try
          set tid to (id of t) as text
        end try
        if tid is {aq(tid)} then
          {do}
          return "ok"
        end if
      end repeat
    end if
  end repeat
  return "notfound"
end tell'''
    r = run(["osascript", "-e", script], 20)
    if not r or r.returncode != 0:
        return dict(_osa_err((r.stderr if r else "") or "", browser), ok=False)
    if r.stdout.strip() != "ok":
        return {"ok": False, "error": "Không tìm thấy tab (có thể đã đóng hoặc đã chuyển trang)."}
    return {"ok": True}


# ------------------------------------------------------------------ 003: thông tin máy, bảo mật, khởi động
def sh(cmd, t=10):
    r = run(cmd, t)
    return r.stdout if r and r.returncode == 0 else ""


def machine_info():
    info = {"cores": os.cpu_count()}
    try:
        info["load"] = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        info["load"] = None
    total = sh(["sysctl", "-n", "hw.memsize"]).strip()
    vm = sh(["vm_stat"])
    if total.isdigit() and vm:
        m = re.search(r"page size of (\d+) bytes", vm)
        page = int(m.group(1)) if m else 4096

        def pages(label):
            mm = re.search(label + r":\s+(\d+)\.", vm)
            return int(mm.group(1)) if mm else 0
        avail = (pages("Pages free") + pages("Pages inactive") + pages("Pages speculative")) * page
        info["mem"] = {"total": int(total), "used": max(0, int(total) - avail)}
    m = re.search(r"sec = (\d+)", sh(["sysctl", "-n", "kern.boottime"]))
    info["uptime"] = int(time.time() - int(m.group(1))) if m else None
    batt = sh(["pmset", "-g", "batt"])
    m = re.search(r"(\d+)%;\s*([a-zA-Z ]+)", batt)
    info["battery"] = {"percent": int(m.group(1)), "state": m.group(2).strip()} if m else None
    procs = []
    for ln in sh(["ps", "-Axo", "pid=,pcpu=,rss=,comm=", "-r"]).splitlines()[:8]:
        parts = ln.split(None, 3)
        if len(parts) == 4:
            try:
                procs.append({"pid": int(parts[0]), "cpu": float(parts[1]), "mem": int(parts[2]) * 1024,
                              "name": os.path.basename(parts[3])})
            except ValueError:
                pass
    info["procs"] = procs
    return info


def security_info():
    rows = []

    def row(key, label, out, good, hint):
        low = (out or "").lower()
        state = "unknown" if not low else ("ok" if good(low) else "warn")
        rows.append({"key": key, "label": label, "value": (out or "").strip().splitlines()[0] if out and out.strip()
                     else "Không đọc được", "state": state, "hint": hint})
    row("filevault", "FileVault (mã hóa ổ đĩa)", sh(["fdesetup", "status"]), lambda s: "is on" in s,
        "Bật trong Cài đặt Hệ thống → Quyền riêng tư & Bảo mật → FileVault.")
    row("firewall", "Tường lửa", sh(["/usr/libexec/ApplicationFirewall/socketfilterfw", "--getglobalstate"]),
        lambda s: "enabled" in s, "Bật trong Cài đặt Hệ thống → Mạng → Tường lửa.")
    row("sip", "SIP (bảo vệ toàn vẹn hệ thống)", sh(["csrutil", "status"]), lambda s: "enabled" in s,
        "Chỉ tắt khi bạn cố ý. Bật lại bằng lệnh csrutil enable trong Recovery.")
    row("gatekeeper", "Gatekeeper (chặn app không rõ nguồn)", sh(["spctl", "--status"]), lambda s: "enabled" in s,
        "Bật bằng lệnh sudo spctl --master-enable.")
    ver = None
    for p in ("/Library/Apple/System/Library/CoreServices/XProtect.bundle/Contents/Info.plist",
              "/Library/Apple/System/Library/CoreServices/XProtect.app/Contents/Info.plist"):
        try:
            with open(p, "rb") as f:
                ver = plistlib.load(f).get("CFBundleShortVersionString")
            break
        except Exception:
            continue
    rows.append({"key": "xprotect", "label": "XProtect (chống mã độc tích hợp)",
                 "value": f"Phiên bản {ver}" if ver else "Không đọc được", "state": "ok" if ver else "unknown",
                 "hint": "macOS tự cập nhật. Đây không phải phần mềm diệt virus."})
    return rows


def startup_items():
    out = []
    for d in (os.path.join(HOME, "Library/LaunchAgents"), "/Library/LaunchAgents", "/Library/LaunchDaemons"):
        for n in listdir(d):
            if not n.endswith(".plist") or n.startswith("com.apple."):
                continue
            p = os.path.join(d, n)
            try:
                with open(p, "rb") as f:
                    pl = plistlib.load(f)
            except Exception:
                continue
            prog = pl.get("Program") or (pl.get("ProgramArguments") or [None])[0]
            e = make_entry(p)
            out.append({"id": e["id"] if e else None, "label": pl.get("Label") or n[:-6], "file": n,
                        "where": home_short(d), "program": prog, "run_at_load": bool(pl.get("RunAtLoad")),
                        "broken": bool(prog and isinstance(prog, str) and prog.startswith("/") and not os.path.exists(prog))})
    out.sort(key=lambda x: (not x["broken"], x["label"].lower()))
    return out


# ------------------------------------------------------------------ 003: dọn tự động theo lịch
AUTO_CATS = {"caches", "appcache", "logs", "installers", "dev"}


def auto_candidates(items):
    return [i for i in items if i["cat"] in AUTO_CATS and i["risk"] == "safe" and i["kind"] in ("path", "clear_dir")
            and i.get("path") and not keep_conflict(i["path"])]


def auto_clean(dry_run=False, min_mb=200, out=print):
    with LOCK:
        STATE["running"] = True
    run_scan()
    with LOCK:
        chosen = auto_candidates(STATE["items"])
    total = sum(i["size"] or 0 for i in chosen)
    for i in chosen:
        out(f"  {human(i['size']):>10}  {i['label']}  ({home_short(i['path'])})")
    out(f"Tổng các mục An toàn tự dọn được: {human(total)}")
    if total < min_mb * 1024 ** 2:
        out(f"Chưa đạt ngưỡng {min_mb} MB, không dọn gì.")
        return 0
    if dry_run:
        out("Chế độ xem thử (--dry-run): không xóa gì.")
        return 0
    res = do_delete([i["id"] for i in chosen], "trash", src="auto")
    ok = [r for r in res if r["ok"]]
    out(f"Đã dọn {len(ok)}/{len(res)} mục, ~{human(sum(r.get('size') or 0 for r in ok))}.")
    return 0


def la_path():
    return os.path.join(HOME, "Library/LaunchAgents", LA_LABEL + ".plist")


def schedule_get():
    s = load_cfg()["schedule"]
    return {"enabled": bool(s.get("enabled")), "min_mb": int(s.get("min_mb") or 200), "weekday": int(s.get("weekday", 0)),
            "hour": int(s.get("hour", 10)), "installed": os.path.exists(la_path())}


def schedule_plist(min_mb, weekday, hour):
    script = os.path.join(DATA_DIR, "don_mac.py")
    if not os.path.exists(script):
        script = os.path.realpath(__file__)
    log = os.path.join(HOME, "Library/Logs/DonMac-auto.log")
    return {"Label": LA_LABEL, "ProgramArguments": [sys.executable, script, "--auto-clean", "--min-mb", str(min_mb)],
            "StartCalendarInterval": {"Weekday": weekday, "Hour": hour, "Minute": 17},
            "StandardErrorPath": log, "StandardOutPath": log}


def schedule_set(enabled, min_mb=200, weekday=0, hour=10):
    min_mb = max(10, min(int(min_mb), 100000))
    weekday, hour = int(weekday) % 7, int(hour) % 24
    cfg = load_cfg()
    cfg["schedule"] = {"enabled": bool(enabled), "min_mb": min_mb, "weekday": weekday, "hour": hour}
    save_cfg(cfg)
    if sys.platform == "darwin":
        target = f"gui/{os.getuid()}"
        run(["launchctl", "bootout", f"{target}/{LA_LABEL}"], 20)
        if enabled:
            plist = schedule_plist(min_mb, weekday, hour)
            os.makedirs(os.path.dirname(la_path()), exist_ok=True)
            with open(la_path(), "wb") as f:
                plistlib.dump(plist, f)
            run(["launchctl", "bootstrap", target, la_path()], 20)
        else:
            try:
                os.remove(la_path())
            except OSError:
                pass
    return schedule_get()


# ------------------------------------------------------------------ 005: Pin & sạc, theo dõi nền, khởi động, kiểm tra, lịch sử
WATCH_LABEL = "local.donmac.watch"
MENU_LABEL = "local.donmac.menu"
_CACHE = {}


def cached(key, ttl, fn):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    v = fn()
    _CACHE[key] = (time.time(), v)
    return v


def _signed(v):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return 0
    return v - 2 ** 64 if v >= 2 ** 63 else v


def ioreg_battery(text=None):
    """Đọc AppleSmartBattery (ioreg -a: plist XML). None nếu máy không có pin hoặc không đọc được."""
    if text is None:
        r = run(["ioreg", "-rn", "AppleSmartBattery", "-a"], 10)
        text = r.stdout if r and r.returncode == 0 else ""
    if not text.strip():
        return None
    try:
        arr = plistlib.loads(text.encode("utf-8"))
    except Exception:
        return None
    b = arr[0] if isinstance(arr, list) and arr else arr
    return b if isinstance(b, dict) else None


def hw_model():
    def f():
        out = sh(["system_profiler", "SPHardwareDataType", "-json"], 20)
        try:
            h = json.loads(out)["SPHardwareDataType"][0]
            return {"name": h.get("machine_name", ""), "model": h.get("machine_model", ""), "chip": h.get("chip_type", "")}
        except Exception:
            return {"name": "", "model": sh(["sysctl", "-n", "hw.model"]).strip(), "chip": ""}
    return cached("hw", 3600, f)


def sp_power():
    """Sức khỏe pin theo system_profiler (giống mục Pin trong Thông tin hệ thống)."""
    def f():
        out = sh(["system_profiler", "SPPowerDataType", "-json"], 20)
        flat = {}

        def walk(x):
            if isinstance(x, dict):
                for k, v in x.items():
                    if isinstance(v, (dict, list)):
                        walk(v)
                    else:
                        flat.setdefault(k, v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        try:
            walk(json.loads(out))
        except Exception:
            return {}
        res = {}
        for k, v in flat.items():
            kl = k.lower()
            if "maximum_capacity" in kl:
                m = re.search(r"\d+", str(v))
                res["max_pct"] = int(m.group(0)) if m else None
            elif kl.endswith("cycle_count"):
                res["cycles"] = v
            elif kl.endswith("battery_health") and "maximum" not in kl:
                res["condition"] = str(v)
            elif "watts" in kl:
                res["watts"] = v
        return res
    return cached("sppower", 120, f)


def charger_advice(hw, watts):
    name = (hw or {}).get("name", "").lower()
    rec, fast = (30, 70) if "air" in name else ((67, 96) if "pro" in name else (30, 65))
    if "pro" in name and "16" in (hw or {}).get("model", ""):
        rec, fast = 140, 140
    if not watts:
        return rec, ""
    if watts < rec:
        return rec, (f"Củ sạc {watts:.0f}W yếu hơn mức Apple đi kèm máy này ({rec}W). Khi mở nhiều app máy dùng nhiều hơn {watts:.0f}W "
                     f"nên pin sạc chậm hoặc tụt. Nên dùng củ USB‑C PD từ {rec}W trở lên.")
    if watts < fast:
        return rec, (f"Củ {watts:.0f}W đủ dùng. Khi tải rất nặng (máy ảo, build, nhiều tab video) máy có thể dùng sát {watts:.0f}W nên pin lên chậm; "
                     f"củ {fast}W sẽ dư sức và sạc nhanh hơn.")
    return rec, f"Củ {watts:.0f}W dư sức cho máy này."


def battery_info(ioreg_text=None, pmset_text=None, light=False):
    b = ioreg_battery(ioreg_text)
    if not b:
        return None
    mx = b.get("MaxCapacity") or 100
    pct = round((b.get("CurrentCapacity") or 0) / mx * 100) if mx else None
    volt = (b.get("Voltage") or b.get("AppleRawBatteryVoltage") or 0) / 1000
    amp = _signed(b.get("InstantAmperage", b.get("Amperage", 0))) / 1000
    batt_w = round(volt * amp, 1)
    tel = b.get("PowerTelemetryData") or {}
    load = tel.get("SystemLoad")
    pin = tel.get("SystemPowerIn")
    ad = b.get("AdapterDetails") or {}
    connected = bool(b.get("ExternalConnected"))
    adapter_w = ad.get("Watts") or 0
    sys_w = round(load / 1000, 1) if load else None
    in_w = round(pin / 1000, 1) if pin else None
    if sys_w is None:
        sys_w = round(in_w - batt_w, 1) if (connected and in_w) else (round(-batt_w, 1) if not connected else None)
    temp = b.get("Temperature") or (b.get("BatteryData") or {}).get("Temperature")
    temp = round(temp / 100, 1) if isinstance(temp, (int, float)) and temp > 200 else temp
    design = b.get("DesignCapacity") or 0
    rawmax = b.get("NominalChargeCapacity") or b.get("AppleRawMaxCapacity") or 0
    sp = sp_power() if (ioreg_text is None and not light) else {}
    health = sp.get("max_pct") or (round(rawmax / design * 100) if design and rawmax else None)
    pm = pmset_text if pmset_text is not None else ("" if light else sh(["pmset", "-g", "batt"]))
    tte = b.get("AvgTimeToEmpty") or b.get("TimeRemaining")
    ttf = b.get("AvgTimeToFull")
    charging = bool(b.get("IsCharging"))
    full = bool(b.get("FullyCharged"))
    info = {"pct": pct, "connected": connected, "charging": charging, "full": full, "batt_w": batt_w, "sys_w": sys_w,
            "in_w": in_w, "adapter_w": adapter_w, "adapter": ad.get("Name") or ad.get("Description") or "",
            "temp": temp, "volt": round(volt, 2), "cycles": b.get("CycleCount") or sp.get("cycles"), "health": health,
            "condition": sp.get("condition") or "", "design_mah": design, "max_mah": rawmax,
            "tte": tte if isinstance(tte, int) and 0 < tte < 65535 else None,
            "ttf": ttf if isinstance(ttf, int) and 0 < ttf < 65535 else None,
            "hold": "on hold" in pm or "not charging" in pm}
    info.update(battery_verdict(info))
    info["verdict"] = re.sub(r"(\d)\.(\d)", r"\1,\2", info["verdict"])
    return info


def battery_verdict(i):
    """Câu kết luận + mức (ok/warn/bad/info) cho tình trạng sạc."""
    sw = i.get("sys_w")
    use = f"máy đang dùng khoảng {sw:.0f}W" if sw else "máy đang dùng nhiều điện"
    aw = i.get("adapter_w") or 0
    if not i["connected"]:
        left = f", còn khoảng {i['tte'] // 60} giờ {i['tte'] % 60} phút" if i.get("tte") else ""
        return {"lv": "info", "verdict": f"Đang chạy bằng pin: {use}{left}."}
    if i["batt_w"] <= -0.5:
        return {"lv": "bad", "verdict": f"Pin đang TỤT dù cắm sạc ({i['batt_w']:.1f}W): {use}, nhiều hơn củ sạc"
                                       + (f" {aw}W" if aw else "") + " cấp được. Đóng bớt app tốn điện bên dưới, hoặc dùng củ sạc mạnh hơn."}
    if i["full"] or (i["pct"] or 0) >= 100:
        return {"lv": "ok", "verdict": f"Pin đầy, máy chạy thẳng bằng điện sạc ({use})."}
    if not i["charging"] or i["batt_w"] < 0.3:
        if i.get("temp") and i["temp"] >= 35:
            return {"lv": "warn", "verdict": f"Tạm dừng sạc vì pin nóng ({i['temp']:.0f}°C). macOS sẽ sạc lại khi pin nguội; kê máy thoáng, đóng app nặng."}
        if 75 <= (i["pct"] or 0) <= 85:
            return {"lv": "ok", "verdict": "Đang giữ pin quanh 80% (Sạc pin tối ưu hoặc giới hạn sạc của macOS) để pin bền hơn. Bình thường, "
                                           "macOS sẽ sạc đầy trước giờ bạn hay rút sạc."}
        return {"lv": "warn", "verdict": f"Đang cắm sạc nhưng pin không lên: {use}, vừa bằng mức củ sạc cấp. Đóng bớt app tốn điện để pin lên."}
    if i["batt_w"] < 5 and (i["pct"] or 0) < 90:
        return {"lv": "warn", "verdict": f"Sạc chậm: chỉ {i['batt_w']:.1f}W vào pin vì {use}"
                                        + (f" trên củ {aw}W" if aw else "") + "."}
    eta = f", đầy sau khoảng {i['ttf'] // 60} giờ {i['ttf'] % 60} phút" if i.get("ttf") else ""
    return {"lv": "ok", "verdict": f"Đang sạc tốt: {i['batt_w']:.1f}W vào pin{eta}."}


def parse_top_power(text):
    """`top -l 2 -stats pid,power,command`: lấy mẫu thứ hai (mẫu đầu luôn bằng 0)."""
    lines = text.splitlines()
    starts = [i for i, ln in enumerate(lines) if ln.strip().startswith("PID")]
    if not starts:
        return {}
    out = {}
    for ln in lines[starts[-1] + 1:]:
        p = ln.split(None, 2)
        if len(p) < 2:
            continue
        pid = re.sub(r"\D", "", p[0])
        try:
            out[int(pid)] = float(p[1].replace(",", "."))
        except ValueError:
            continue
    return out


def energy_apps(groups=None, top_text=None):
    if top_text is None:
        try:
            r = subprocess.run(["top", "-l", "2", "-s", "1", "-n", "40", "-o", "power", "-stats", "pid,power,command"],
                               capture_output=True, text=True, timeout=15, env=dict(os.environ, LC_ALL="C"))
            top_text = r.stdout if r.returncode == 0 else ""
        except Exception:
            top_text = ""
    pw = parse_top_power(top_text)
    groups = groups if groups is not None else proc_snapshot()
    out = []
    for g in groups:
        e = sum(pw.get(p["pid"], 0) for p in g["procs"])
        if e >= 0.5:
            tip = g["info"]["act"]
            if g["browser"]:
                tip = ("Tab video/phim và trang mạng xã hội tốn điện nhất. Đóng tab không xem (nút Xem tab ở tab Hoạt động), "
                       "tắt Chế độ môi trường của YouTube, dùng tiện ích chặn AV1 trên máy M1/M2.")
            out.append({"key": g["key"], "label": g["label"], "energy": round(e, 1), "cpu": g["cpu"], "mem": g["mem"],
                        "system": g["system"], "verdict": g["verdict"], "tip": tip,
                        "stuck": any(f["lv"] == "bad" for f in g["flags"])})
    out.sort(key=lambda x: -x["energy"])
    return out[:15]


def idle_watts(rows=None, fallback=5.0):
    """Mức điện “nền” khi máy gần như rảnh: lấy từ các mẫu đã ghi (phân vị 10%), để biết phần nào là của app."""
    vals = sorted(r["sys_w"] for r in (rows if rows is not None else read_jsonl("metrics.jsonl", 3000))
                  if isinstance(r.get("sys_w"), (int, float)) and 1 <= r["sys_w"] <= 80)
    if len(vals) < 8:
        return fallback, "ước lượng chung (chưa đủ dữ liệu đã ghi)"
    return round(vals[len(vals) // 10], 1), "đo từ lúc máy rảnh nhất trong lịch sử của bạn"


def fmt_dur(mins):
    mins = int(max(0, mins))
    return f"{mins // 60} giờ {mins % 60} phút" if mins >= 60 else f"{mins} phút"


def battery_runtime(b, apps, groups=None, rows=None):
    """Pin còn dùng được bao lâu với mức tiêu thụ hiện tại, và đóng app nào thì thêm được bao nhiêu."""
    if not b or not b.get("max_mah") or not b.get("volt"):
        return None
    wh_full = b["max_mah"] * b["volt"] / 1000.0
    wh_left = wh_full * (b.get("pct") or 0) / 100.0
    draw = b.get("sys_w") or (-b["batt_w"] if b["batt_w"] < 0 else 0)
    if not draw or draw <= 0.5 or wh_left <= 0:
        return None
    base, base_src = idle_watts(rows)
    base = min(base, draw * 0.8)
    mins = wh_left / draw * 60
    app_w = max(0.0, draw - base)
    mine = [a for a in (apps or []) if not a["system"] and a["energy"] > 0]
    tot = sum(a["energy"] for a in mine) or 1
    nproc = {g["key"]: g["n"] for g in (groups or [])}
    items = []
    for a in mine[:4]:
        w = app_w * a["energy"] / tot
        if w < 0.2:
            continue
        nd = max(base * 0.9, draw - w)
        items.append({"key": a["key"], "label": a["label"], "watts": round(w, 1), "browser": a.get("browser", ""),
                      "procs": nproc.get(a["key"], 0), "gain": int(wh_left / nd * 60 - mins)})
    allw = sum(i["watts"] for i in items)
    nd = max(base, draw - allw)
    return {"wh_left": round(wh_left, 1), "wh_full": round(wh_full, 1), "draw": round(draw, 1), "base": base,
            "base_src": base_src, "mins": int(mins), "mac_mins": b.get("tte"), "on_battery": not b.get("connected"),
            "items": items, "all": {"watts": round(allw, 1), "gain": int(wh_left / nd * 60 - mins),
                                    "mins": int(wh_left / nd * 60), "n": len(items)},
            "screen": int(wh_left / max(base * 0.75, 1) * 60)}


def power_page(light=False):
    b = battery_info()
    hw = hw_model() if sys.platform == "darwin" else {}
    rec, cadv = charger_advice(hw, (b or {}).get("adapter_w"))
    pm = sh(["pmset", "-g"])
    m = re.search(r"lowpowermode\s+(\d)", pm)
    groups = proc_snapshot(mem=None, cheap=light)
    apps = [] if light else energy_apps(groups)
    tips = []
    if b and b["lv"] in ("bad", "warn") and apps:
        heavy = [a for a in apps if not a["system"]][:3]
        if heavy:
            tips.append("Tốn điện nhất lúc này: " + ", ".join(f"{a['label']} ({a['energy']:.0f})" for a in heavy) + ".")
    if any(a["stuck"] for a in apps):
        tips.append("Có tiến trình bị kẹt đang đốt CPU: buộc dừng nó ở tab Hoạt động là giảm điện ngay.")
    return {"battery": b, "hw": hw, "charger_rec": rec, "charger_advice": cadv, "low_power": (m.group(1) == "1") if m else None,
            "apps": apps, "tips": tips, "runtime": battery_runtime(b, apps, groups), "light": light, "t": time.time()}


# ---- thông báo + theo dõi nền
def notify(text, title="Spotless Mac", subtitle=""):
    if sys.platform != "darwin":
        return
    s = f"display notification {aq(text)} with title {aq(title)}" + (f" subtitle {aq(subtitle)}" if subtitle else "")
    run(["osascript", "-e", s], 15)


def watch_cfg():
    w = load_cfg().get("watch")
    d = {"enabled": False, "stuck": True, "auto_kill": False, "battery": True, "slowcharge": True, "heat": True,
         "pressure": True, "disk": True, "metrics": True, "cpu": 90, "minutes": 5, "disk_gb": 10, "menu": False}
    if isinstance(w, dict):
        d.update({k: w[k] for k in d if k in w})
    return d


def wpath(name):
    return os.path.join(DATA_DIR, name)


def read_json(p, default):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, p)


def watch_log(kind, text):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(wpath("watch.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), "kind": kind, "text": text}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read_jsonl(name, limit=1000):
    try:
        with open(wpath(name), "r", encoding="utf-8") as f:
            lines = f.readlines()[-limit:]
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


_METRIC_LAST = [0.0]


def record_metric(mem=None, batt=None, force=False):
    """Ghi một mẫu (ổ đĩa, RAM, pin) tối đa mỗi 30 phút vào metrics.jsonl; giữ 60 ngày."""
    now = time.time()
    if not force and now - _METRIC_LAST[0] < 1700:
        return False
    st = read_json(wpath("metrics_state.json"), {})
    if not force and now - st.get("last", 0) < 1700:
        _METRIC_LAST[0] = st.get("last", 0)
        return False
    try:
        d = shutil.disk_usage(HOME)
    except OSError:
        return False
    mem = mem if mem is not None else mem_summary()
    batt = batt if batt is not None else battery_info(light=True)
    row = {"t": int(now), "free": d.free, "total": d.total}
    if mem:
        row.update(mem_used=mem["used"], mem_total=mem["total"], pressure=mem["pressure"], swap=mem["swap_used"], comp=mem["compressed"])
    if batt:
        row.update(batt=batt.get("pct"), sys_w=batt.get("sys_w"), plugged=batt.get("connected"))
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        p = wpath("metrics.jsonl")
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        if os.path.getsize(p) > 1_500_000:
            keep = [r for r in read_jsonl("metrics.jsonl", 100000) if r.get("t", 0) > now - 60 * 86400]
            with open(p, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(r) + "\n" for r in keep)
    except OSError:
        return False
    st["last"] = now
    _METRIC_LAST[0] = now
    write_json(wpath("metrics_state.json"), st)
    return True


def record_scan(items):
    """Sau mỗi lần quét: lưu dung lượng từng nhóm Đề xuất để biết lần sau ổ đầy lên vì đâu."""
    cats = {}
    for i in items:
        cats[i["cat"]] = cats.get(i["cat"], 0) + (i.get("size") or 0)
    try:
        d = shutil.disk_usage(HOME)
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(wpath("scans.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": int(time.time()), "free": d.free, "cats": cats}) + "\n")
    except OSError:
        pass


def sustained(st, key, on, now, need, cooldown):
    """True đúng một lần khi điều kiện đã đúng liên tục đủ lâu, và chưa báo trong khoảng cooldown."""
    if not on:
        st[key] = None
        return False
    st[key] = st.get(key) or now
    if now - st[key] >= need - 5 and now - st.get(key + "_noted", 0) >= cooldown:
        st[key + "_noted"] = now
        return True
    return False


def watch_once(now=None, ps_main=None, batt=None, level=None, th=None, free=None):
    """Một lượt theo dõi nền (LaunchAgent gọi mỗi phút). Trả về danh sách sự kiện (để kiểm thử)."""
    cfg = watch_cfg()
    now = now or time.time()
    st = read_json(wpath("watch_state.json"), {})
    prev_t = st.get("t")
    dt = now - prev_t if prev_t else 0
    events = []
    me = me_user()
    rows = [r for r in parse_ps(ps_main if ps_main is not None else ps_text("pid=,ppid=,uid=,rss=,pcpu=,etime=,time=,comm="))
            if r["user"] == me]
    procs_prev = st.get("procs", {})
    procs = {}
    mins = max(1, int(cfg["minutes"]))
    for r in rows:
        k, name = str(r["pid"]), os.path.basename(r["path"])
        low = name.lower()
        pv = procs_prev.get(k)
        if pv and pv.get("name") != name:
            pv = None
        cpu = max(0.0, (r["cputime"] - pv["ct"]) / dt * 100) if (pv and 20 <= dt <= 600) else r["cpu"]
        crash = low in CRASH_PROCS
        high = cpu >= (20 if crash else float(cfg["cpu"]))
        rec = {"name": name, "ct": r["cputime"], "high": ((pv or {}).get("high") or now) if high else None,
               "noted": (pv or {}).get("noted", 0), "cpu": round(cpu)}
        if high and now - rec["high"] >= mins * 60 - 5 and now - rec["noted"] >= 1800 and cfg["stuck"]:
            lasted = max(1, int((now - rec["high"]) / 60))
            if crash and cfg["auto_kill"]:
                res = proc_kill(r["pid"], name)
                txt = (f"Đã tự buộc dừng {name} (ăn {cpu:.0f}% CPU suốt {lasted} phút). App chủ vẫn chạy bình thường."
                       if res.get("ok") else f"{name} ăn {cpu:.0f}% CPU suốt {lasted} phút nhưng không buộc dừng được: {res.get('error')}")
                events.append(("kill" if res.get("ok") else "stuck", txt))
            else:
                txt = f"{name} ăn {cpu:.0f}% CPU suốt {lasted} phút" + (" (bị kẹt, buộc dừng là an toàn)." if crash else ".") \
                    + " Mở Spotless Mac → Hoạt động để xử lý."
                events.append(("stuck", txt))
            rec["noted"] = now
        if high or r["cpu"] >= 15 or now - rec["noted"] < 3600:
            procs[k] = rec
    st["procs"] = procs
    b = batt if batt is not None else (battery_info(light=True) if cfg["battery"] or cfg["metrics"] else None)
    if cfg["battery"] and b and b.get("connected") and b.get("batt_w", 0) <= -0.5:
        st["drain"] = st.get("drain") or now
        if now - st["drain"] >= mins * 60 - 5 and now - st.get("drain_noted", 0) >= 3600:
            events.append(("battery", f"Pin đang tụt dù cắm sạc: máy dùng khoảng {b.get('sys_w') or 0:.0f}W, nhiều hơn củ sạc "
                                      f"{b.get('adapter_w') or '?'}W cấp được. Mở Spotless Mac → Pin & tối ưu để xem app nào tốn điện."))
            st["drain_noted"] = now
    else:
        st["drain"] = None
    pct = (b or {}).get("pct") or 0
    if cfg["slowcharge"] and b and b.get("connected") and not b.get("full") and pct < 90 \
            and -0.5 < b.get("batt_w", 0) < 3 and not (75 <= pct <= 85 and not b.get("charging")):
        if sustained(st, "slow", True, now, mins * 60, 3 * 3600):
            events.append(("slow", f"Pin đang sạc rất chậm ({b['batt_w']:.1f}W vào pin, pin {pct}%): máy dùng khoảng "
                                   f"{b.get('sys_w') or 0:.0f}W trên củ sạc {b.get('adapter_w') or '?'}W. Đóng bớt app nặng, "
                                   "hoặc dùng củ sạc mạnh hơn."))
    else:
        sustained(st, "slow", False, now, 0, 0)
    if cfg["heat"]:
        if th is None:
            top = sorted(rows, key=lambda r: -r["cpu"])[:8]
            cheap_groups = [{"key": str(r["pid"]), "label": os.path.basename(r["path"]), "cpu": r["cpu"], "avg": 0,
                             "system": is_sys_path(r["path"]), "procs": [], "info": {}, "n": 1, "browser": "",
                             "bid": "", "bundle": "", "can_quit": False, "flags": []} for r in top]
            t = thermal(cheap_groups, batt=b)
        else:
            t = th
        hot = (t.get("sources") or [{}])[0].get("label", "")
        if sustained(st, "heat", t["state"] == "throttle", now, mins * 60, 2 * 3600):
            events.append(("heat", f"Máy nóng nên macOS đang ép CPU chạy chậm lại ({t['msg']})."
                                   + (f" Đốt CPU nhiều nhất: {hot}." if hot else "")
                                   + " Mở Spotless Mac → Pin & tối ưu → Nhiệt độ để đóng ngay."))
        elif sustained(st, "warm", t["state"] == "hot", now, max(mins, 10) * 60, 6 * 3600):
            tc = t.get("temp")
            warm = f"Máy đang ấm lên (pin {tc:.0f}°C)" if tc else "Máy đang ấm lên"
            events.append(("heat", warm + (f", chủ yếu do {hot}" if hot else "")
                           + ". Chưa bị chậm, nhưng nên đóng bớt app nặng."))
    if cfg["disk"]:
        try:
            fr = free if free is not None else shutil.disk_usage(HOME).free
        except OSError:
            fr = None
        lim = max(1, int(cfg["disk_gb"])) * GB
        if fr is not None and fr < lim and now - st.get("disk_noted", 0) >= 6 * 3600:
            st["disk_noted"] = now
            last = read_jsonl("scans.jsonl", 1)
            big = ""
            if last and last[-1].get("cats"):
                k, v = max(last[-1]["cats"].items(), key=lambda kv: kv[1])
                big = f" Lần quét gần nhất thấy {next((t2 for c, t2, _ in CATEGORIES if c == k), k)} đang chiếm {hd(v)}."
            events.append(("disk", f"Ổ đĩa chỉ còn {hd(fr)} trống (dưới mức {cfg['disk_gb']} GB bạn đặt).{big}"
                                   " Mở Spotless Mac để quét và dọn."))
    lv = level if level is not None else sh(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"]).strip()
    if cfg["pressure"] and str(lv) in ("2", "4"):
        st["press"] = st.get("press") or now
        if now - st["press"] >= mins * 60 - 5 and now - st.get("press_noted", 0) >= 7200:
            top = sorted(rows, key=lambda r: -r["rss"])[:2]
            names = ", ".join(os.path.basename(r["path"]) for r in top)
            events.append(("pressure", f"Máy thiếu RAM (áp lực {'đỏ' if str(lv) == '4' else 'vàng'}) đã {mins} phút. Nặng nhất: {names}."))
            st["press_noted"] = now
    else:
        st["press"] = None
    st["t"] = now
    write_json(wpath("watch_state.json"), st)
    for kind, txt in events:
        watch_log(kind, txt)
        notify(txt, subtitle={"kill": "Đã xử lý tiến trình kẹt", "stuck": "Tiến trình bị kẹt", "battery": "Pin & sạc",
                              "pressure": "Thiếu RAM", "slow": "Sạc chậm", "heat": "Máy nóng",
                              "disk": "Sắp hết dung lượng"}.get(kind, ""))
    if cfg["metrics"]:
        record_metric(batt=b)
    return events


def agent_path(label):
    return os.path.join(HOME, "Library/LaunchAgents", label + ".plist")


def script_path():
    p = os.path.join(DATA_DIR, "don_mac.py")
    return p if os.path.exists(p) else os.path.realpath(__file__)


def agent_set(label, plist):
    """Cài (plist != None) hoặc gỡ LaunchAgent của Spotless Mac."""
    if sys.platform != "darwin":
        return False
    target = f"gui/{os.getuid()}"
    run(["launchctl", "bootout", f"{target}/{label}"], 20)
    p = agent_path(label)
    if plist is None:
        try:
            os.remove(p)
        except OSError:
            pass
        return True
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        plistlib.dump(plist, f)
    r = run(["launchctl", "bootstrap", target, p], 20)
    return bool(r and r.returncode == 0)


def watch_set(**kw):
    cfg = load_cfg()
    w = watch_cfg()
    for k in ("enabled", "stuck", "auto_kill", "battery", "slowcharge", "heat", "pressure", "disk", "metrics"):
        if k in kw:
            w[k] = bool(kw[k])
    if "cpu" in kw:
        w["cpu"] = max(30, min(400, int(kw["cpu"])))
    if "minutes" in kw:
        w["minutes"] = max(1, min(60, int(kw["minutes"])))
    if "disk_gb" in kw:
        w["disk_gb"] = max(1, min(500, int(kw["disk_gb"])))
    cfg["watch"] = w
    save_cfg(cfg)
    log = os.path.join(HOME, "Library/Logs/DonMac-watch.log")
    agent_set(WATCH_LABEL, {"Label": WATCH_LABEL, "ProgramArguments": [sys.executable, script_path(), "--watch"],
                            "StartInterval": 60, "RunAtLoad": True, "ProcessType": "Background", "LowPriorityIO": True,
                            "Nice": 10, "StandardErrorPath": log, "StandardOutPath": log} if w["enabled"] else None)
    return watch_get()


def watch_get():
    w = watch_cfg()
    w["installed"] = os.path.exists(agent_path(WATCH_LABEL))
    w["menu_installed"] = os.path.exists(agent_path(MENU_LABEL))
    w["menu_bin"] = os.path.exists(wpath("SpotlessMenu"))
    w["log"] = list(reversed(read_jsonl("watch.jsonl", 60)))
    w["darwin"] = sys.platform == "darwin"
    return w


# ---- thanh menu (app phụ Swift riêng: lỗi biên dịch không ảnh hưởng app chính)
MENU_SWIFT = r"""
import Cocoa

final class MenuApp: NSObject, NSApplicationDelegate, NSMenuDelegate {
    var item: NSStatusItem!
    var data: [String: Any] = [:]
    let py: String
    let script: String

    init(py: String, script: String) {
        self.py = py
        self.script = script
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.title = "◌"
        let menu = NSMenu()
        menu.delegate = self
        item.menu = menu
        refresh()
        Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in
            self?.refresh()
        }
    }

    func runPy(_ args: [String], done: @escaping (Data) -> Void) {
        let py = self.py
        let script = self.script
        DispatchQueue.global(qos: .utility).async {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: py)
            p.arguments = [script] + args
            let out = Pipe()
            p.standardOutput = out
            p.standardError = FileHandle.nullDevice
            do {
                try p.run()
            } catch {
                return
            }
            let d = out.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            DispatchQueue.main.async {
                done(d)
            }
        }
    }

    func refresh() {
        runPy(["--mini"]) { d in
            if let j = (try? JSONSerialization.jsonObject(with: d, options: [])) as? [String: Any] {
                self.data = j
                self.item.button?.title = (j["title"] as? String) ?? "◌"
            }
        }
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.autoenablesItems = false
        menu.removeAllItems()
        let lines = (data["lines"] as? [String]) ?? ["Đang đọc…"]
        for line in lines {
            let it = NSMenuItem(title: line, action: nil, keyEquivalent: "")
            it.isEnabled = true
            it.attributedTitle = NSAttributedString(string: line, attributes: [
                .font: NSFont.menuFont(ofSize: 0),
                .foregroundColor: NSColor.labelColor])
            menu.addItem(it)
        }
        let actions = (data["actions"] as? [[String: String]]) ?? []
        if !actions.isEmpty {
            menu.addItem(NSMenuItem.separator())
        }
        for a in actions {
            let it = NSMenuItem(title: a["title"] ?? "", action: #selector(doAction(_:)), keyEquivalent: "")
            it.target = self
            it.isEnabled = true
            it.representedObject = a["arg"] ?? ""
            menu.addItem(it)
        }
        menu.addItem(NSMenuItem.separator())
        let o = NSMenuItem(title: "Mở Spotless Mac", action: #selector(openApp), keyEquivalent: "")
        o.target = self
        o.isEnabled = true
        menu.addItem(o)
        let r = NSMenuItem(title: "Làm mới", action: #selector(reload), keyEquivalent: "")
        r.target = self
        r.isEnabled = true
        menu.addItem(r)
        let q = NSMenuItem(title: "Ẩn biểu tượng này", action: #selector(hideMenu), keyEquivalent: "")
        q.target = self
        q.isEnabled = true
        menu.addItem(q)
    }

    @objc func doAction(_ sender: NSMenuItem) {
        guard let arg = sender.representedObject as? String else { return }
        runPy(["--mini-act", arg]) { _ in
            self.refresh()
        }
    }

    @objc func reload() {
        refresh()
    }

    @objc func openApp() {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        p.arguments = ["-b", "local.donmac.app"]
        try? p.run()
    }

    @objc func hideMenu() {
        runPy(["--menu-off"]) { _ in
            NSApp.terminate(nil)
        }
    }
}

let argv = CommandLine.arguments
let app = NSApplication.shared
let delegate = MenuApp(py: argv.count > 1 ? argv[1] : "/usr/bin/python3", script: argv.count > 2 ? argv[2] : "")
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
"""


def mini_status(groups=None, mem=None, batt=None):
    """Dữ liệu cho biểu tượng thanh menu: tiêu đề ngắn, vài dòng tóm tắt, hành động nhanh."""
    mem = mem if mem is not None else mem_summary()
    batt = batt if batt is not None else battery_info(light=True)
    groups = groups if groups is not None else proc_snapshot(mem=mem, cheap=True)
    ncpu = os.cpu_count() or 1
    cpu = min(100.0, sum(g["cpu"] for g in groups) / ncpu)
    stuck = [(p, g) for g in groups for p in g["procs"] if any(f["lv"] == "bad" for f in p["flags"]) and p["killable"]]
    dot = {"normal": "●", "warn": "◐", "critical": "◉"}.get((mem or {}).get("pressure", "normal"), "●")
    title = f"{dot} {cpu:.0f}%"
    if stuck:
        title = "⚠︎ " + title
    if batt and batt["connected"] and batt["batt_w"] <= -0.5:
        title += " ⚡︎"
    lines = []
    if mem:
        lines.append(f"RAM: {hd(mem['used'])} / {hd(mem['total'])} · áp lực "
                     + {"normal": "bình thường", "warn": "cao", "critical": "quá tải"}[mem["pressure"]])
    lines.append(f"CPU: {cpu:.0f}% ({ncpu} nhân)")
    if batt:
        lines.append(f"Pin {batt['pct']}% · " + batt["verdict"][:90])
    top = [g for g in groups if not g["system"]][:3]
    if top:
        lines.append("Nặng nhất: " + ", ".join(f"{g['label']} {hd(g['mem'])}" for g in top))
    actions = [{"title": f"Buộc dừng {p['name']} (đang {p['cpu']:.0f}% CPU)", "arg": f"kill:{p['pid']}:{p['name']}"} for p, g in stuck[:3]]
    return {"title": title, "lines": lines, "actions": actions}


def mini_act(arg):
    if arg.startswith("kill:"):
        _, pid, name = arg.split(":", 2)
        r = proc_kill(pid, name)
        notify(f"Đã buộc dừng {name}." if r.get("ok") else f"Không buộc dừng được {name}: {r.get('error')}")
        return r
    return {"ok": False}


def menu_set(enabled):
    cfg = load_cfg()
    w = watch_cfg()
    w["menu"] = bool(enabled)
    cfg["watch"] = w
    save_cfg(cfg)
    if not enabled:
        agent_set(MENU_LABEL, None)
        run(["pkill", "-f", "DonMac/SpotlessMenu"], 10)
        return {"ok": True, **watch_get()}
    exe = wpath("SpotlessMenu")
    sig = hashlib_sha(MENU_SWIFT)
    if not (os.path.exists(exe) and read_json(wpath("menu_build.json"), {}).get("sig") == sig):
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = tempfile.mkdtemp(prefix="donmac-menu-")
        src = os.path.join(tmp, "menu.swift")
        with open(src, "w", encoding="utf-8") as f:
            f.write(MENU_SWIFT)
        r = run(["xcrun", "swiftc", "-O", "-swift-version", "5", src, "-o", exe, "-framework", "Cocoa"], 600)
        shutil.rmtree(tmp, ignore_errors=True)
        if not (r and r.returncode == 0 and os.path.exists(exe)):
            w["menu"] = False
            cfg["watch"] = w
            save_cfg(cfg)
            err = (r.stderr.strip()[-600:] if r else "") or "Không chạy được swiftc (cần Command Line Tools: xcode-select --install)."
            return {"ok": False, "error": "Không biên dịch được biểu tượng thanh menu.", "detail": err, **watch_get()}
        run(["codesign", "--force", "--sign", "-", exe], 60)
        write_json(wpath("menu_build.json"), {"sig": sig})
    ok = agent_set(MENU_LABEL, {"Label": MENU_LABEL, "ProgramArguments": [exe, sys.executable, script_path()],
                                "RunAtLoad": True, "LimitLoadToSessionType": "Aqua", "ProcessType": "Interactive"})
    return {"ok": ok, **watch_get()}


def hashlib_sha(s):
    import hashlib
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


# ---- mục tự khởi động: tắt/bật được (chỉ LaunchAgent của người dùng), có sao lưu để hoàn tác
KNOWN_AGENTS = [
    (r"keystone|googleupdater|com\.google\.(keystone|updater|googleupdater)", "Trình cập nhật Google (Chrome, Drive…)",
     "Tự kiểm tra cập nhật Chrome/Google mỗi vài giờ.", "Tắt được; Chrome vẫn tự cập nhật khi bạn mở nó."),
    (r"brave", "Trình cập nhật Brave", "Kiểm tra cập nhật Brave chạy nền.", "Tắt được; Brave tự cập nhật khi mở."),
    (r"microsoft\.(update|autoupdate)|msupdate|com\.microsoft\.office\.licensing", "Microsoft AutoUpdate",
     "Cập nhật Office/Teams/Edge chạy nền.", "Tắt được; mở app Microsoft vẫn tự cập nhật."),
    (r"adobe", "Dịch vụ nền của Adobe", "Creative Cloud, cập nhật, đồng bộ phông chữ.", "Tắt nếu ít dùng Adobe; mở Creative Cloud sẽ bật lại."),
    (r"zoom|us\.zoom", "Zoom", "Trình cập nhật/daemon của Zoom.", "Tắt được nếu ít họp."),
    (r"orbstack|dev\.kdrag0n", "OrbStack", "Khởi động máy ảo Docker/Linux cùng máy.", "Tắt nếu không cần Docker mỗi lần mở máy: tiết kiệm 1–4 GB RAM."),
    (r"docker", "Docker Desktop", "Khởi động Docker cùng máy.", "Tắt nếu không cần Docker mỗi lần mở máy."),
    (r"cloudflare", "Cloudflare WARP", "VPN WARP chạy cùng máy.", "Tắt nếu bạn chỉ thỉnh thoảng bật VPN."),
    (r"homebrew\.mxcl\.", "Dịch vụ Homebrew (brew services)", "Database/dịch vụ (Postgres, Redis, MySQL…) chạy nền mãi.",
     "Tắt bằng: brew services stop <tên>. Chỉ bật khi đang làm project cần nó."),
    (r"spotify", "Spotify", "Mở Spotify cùng máy.", "Tắt được."),
    (r"dropbox|onedrive|googledrive|com\.google\.drivefs", "Đồng bộ đám mây", "Đồng bộ file chạy nền.", "Giữ nếu bạn cần file luôn đồng bộ."),
    (r"teamviewer|anydesk|ultraviewer", "Điều khiển từ xa", "Cho phép người khác điều khiển máy từ xa.", "Tắt nếu không dùng: an toàn hơn."),
    (r"jetbrains|toolbox", "JetBrains Toolbox", "Quản lý IDE JetBrains.", "Tắt được."),
    (r"local\.donmac\.", "Spotless Mac", "Tác vụ nền của chính Spotless Mac.", "Bật/tắt trong tab Pin & tối ưu → Theo dõi nền."),
]


def agent_explain(label, prog):
    s = f"{label} {prog or ''}".lower()
    for pat, name, what, adv in KNOWN_AGENTS:
        if re.search(pat, s):
            return {"name": name, "what": what, "advice": adv}
    return {"name": "", "what": "Chương trình chạy nền do một app cài.", "advice": "Tắt nếu bạn nhận ra và không cần nó chạy cùng máy; bật lại được."}


def disabled_dir():
    return wpath("disabled_agents")


def startup_manage():
    rows = []
    me_agents = os.path.join(HOME, "Library/LaunchAgents")
    for x in startup_items():
        user = x["where"] == home_short(me_agents)
        e = agent_explain(x["label"], x["program"])
        ours = x["label"].startswith("local.donmac.")
        rows.append(dict(x, scope="user" if user else "system", can_toggle=user and not ours, enabled=True, **e))
    for n in listdir(disabled_dir()):
        if n.endswith(".plist"):
            p = os.path.join(disabled_dir(), n)
            try:
                with open(p, "rb") as f:
                    pl = plistlib.load(f)
            except Exception:
                continue
            prog = pl.get("Program") or (pl.get("ProgramArguments") or [None])[0]
            rows.append(dict({"id": None, "label": pl.get("Label") or n[:-6], "file": n, "where": "Đã tắt bởi Spotless Mac",
                              "program": prog, "run_at_load": bool(pl.get("RunAtLoad")), "broken": False},
                             scope="user", can_toggle=True, enabled=False, **agent_explain(pl.get("Label") or n, prog)))
    return {"agents": rows, "login": login_items()}


def agent_toggle(file, enable):
    if not re.fullmatch(r"[\w.\-]+\.plist", file or "") or file.startswith("local.donmac."):
        return {"ok": False, "error": "Mục không hợp lệ."}
    src_dir = os.path.join(HOME, "Library/LaunchAgents")
    on, off = os.path.join(src_dir, file), os.path.join(disabled_dir(), file)
    target = f"gui/{os.getuid()}"
    if enable:
        if not os.path.exists(off):
            return {"ok": False, "error": "Không tìm thấy bản sao lưu."}
        if os.path.exists(on):
            return {"ok": False, "error": "Đã có mục cùng tên đang bật."}
        shutil.move(off, on)
        run(["launchctl", "bootstrap", target, on], 20)
        return {"ok": True}
    if not os.path.exists(on):
        return {"ok": False, "error": "Không tìm thấy mục."}
    os.makedirs(disabled_dir(), exist_ok=True)
    run(["launchctl", "bootout", target, on], 20)
    shutil.move(on, off)
    return {"ok": True}


def login_items():
    if sys.platform != "darwin":
        return {"items": [], "error": ""}
    r = run(["osascript", "-e", 'set US to character id 31\ntell application "System Events"\nset out to ""\n'
             'repeat with li in login items\ntry\nset out to out & (name of li) & US & (path of li) & linefeed\nend try\nend repeat\nreturn out\nend tell'], 20)
    if not r or r.returncode != 0:
        err = (r.stderr if r else "") or ""
        return {"items": [], "error": "Chưa được phép đọc danh sách mở khi đăng nhập (cần cho phép Spotless Mac điều khiển System Events)."
                if "-1743" in err else ("Không đọc được." if err else "")}
    items = []
    for ln in r.stdout.splitlines():
        if US in ln:
            n, p = ln.split(US, 1)
            items.append({"name": n, "path": p, **agent_explain(n, p)})
    removed = load_cfg().get("removed_login", [])
    return {"items": items, "removed": removed if isinstance(removed, list) else [], "error": ""}


def login_toggle(name, path, enable):
    if not name:
        return {"ok": False}
    cfg = load_cfg()
    removed = [x for x in cfg.get("removed_login", []) if isinstance(x, dict)]
    if enable:
        x = next((x for x in removed if x["name"] == name), None)
        if not x:
            return {"ok": False, "error": "Không có thông tin để bật lại."}
        r = run(["osascript", "-e", f'tell application "System Events" to make login item at end with properties '
                 f'{{path:{aq(x["path"])}, hidden:false}}'], 20)
        if r and r.returncode == 0:
            cfg["removed_login"] = [y for y in removed if y["name"] != name]
            save_cfg(cfg)
            return {"ok": True}
        return {"ok": False, "error": "Không bật lại được."}
    r = run(["osascript", "-e", f'tell application "System Events" to delete login item {aq(name)}'], 20)
    if r and r.returncode == 0:
        removed.append({"name": name, "path": path, "t": time.time()})
        cfg["removed_login"] = removed
        save_cfg(cfg)
        return {"ok": True}
    return {"ok": False, "error": "Không tắt được (cần cho phép Spotless Mac điều khiển System Events)."}


# ---- kiểm tra cài đặt tiết kiệm
CHROMIUM_DATA = [("Brave", "BraveSoftware/Brave-Browser", "brave"), ("Chrome", "Google/Chrome", "chrome"),
                 ("Edge", "Microsoft Edge", "edge")]
HEAVY_EXT = re.compile(r"grammarly|honey|loom|dark ?reader|google translate|wappalyzer|react developer|redux|vue\.js devtools|"
                       r"capital one|rakuten|monica|merlin|sider|maxai|tampermonkey", re.I)
ADBLOCK_EXT = re.compile(r"adblock|ublock|adguard|ghostery|privacy badger", re.I)


def _ext_name(d):
    """Tên tiện ích từ manifest (kể cả dạng __MSG_appName__)."""
    vers = sorted(listdir(d))
    if not vers:
        return None
    root = os.path.join(d, vers[-1])
    m = read_json(os.path.join(root, "manifest.json"), {})
    n = m.get("name") or ""
    mm = re.fullmatch(r"__MSG_(\w+)__", n)
    if mm:
        key = mm.group(1).lower()
        for loc in (m.get("default_locale") or "en", "vi", "en", "en_US"):
            msgs = read_json(os.path.join(root, "_locales", loc, "messages.json"), {})
            for k, v in msgs.items():
                if k.lower() == key and isinstance(v, dict):
                    return v.get("message")
    return n or None


def browser_checks(base=None):
    out = []
    base = base or os.path.join(HOME, "Library/Application Support")
    for name, rel, key in CHROMIUM_DATA:
        root = os.path.join(base, rel)
        ls = read_json(os.path.join(root, "Local State"), None)
        if ls is None:
            continue
        pt = ls.get("performance_tuning") or {}
        hem = (pt.get("high_efficiency_mode") or {})
        st = hem.get("state", hem.get("enabled"))
        if st in (0, False):
            out.append({"id": f"{key}-memsaver", "lv": "warn", "title": f"{name}: Tiết kiệm bộ nhớ đang tắt",
                        "text": "Tab bạn không xem vẫn giữ nguyên RAM. Bật lên thì tab lâu không dùng tự ngủ, bấm vào là tải lại.",
                        "fix": f"{name} → Cài đặt → Hệ thống (hoặc Hiệu suất) → bật Tiết kiệm bộ nhớ (Memory Saver)."})
        elif st is None:
            out.append({"id": f"{key}-memsaver", "lv": "info", "title": f"{name}: kiểm tra Tiết kiệm bộ nhớ",
                        "text": "Không đọc được trạng thái (thường là cài đặt mặc định).",
                        "fix": f"{name} → Cài đặt → Hệ thống/Hiệu suất → bật Tiết kiệm bộ nhớ (Memory Saver)."})
        else:
            out.append({"id": f"{key}-memsaver", "lv": "ok", "title": f"{name}: Tiết kiệm bộ nhớ đang bật", "text": "Tab lâu không dùng sẽ tự ngủ.", "fix": ""})
        if (ls.get("hardware_acceleration_mode") or {}).get("enabled") is False:
            out.append({"id": f"{key}-hw", "lv": "bad", "title": f"{name}: tắt tăng tốc phần cứng",
                        "text": "Video và hiệu ứng trang phải xử lý bằng CPU: rất tốn pin và nóng máy.",
                        "fix": f"{name} → Cài đặt → Hệ thống → bật “Sử dụng tăng tốc đồ họa khi có”, rồi khởi động lại {name}."})
        if (ls.get("background_mode") or {}).get("enabled") is True:
            out.append({"id": f"{key}-bg", "lv": "warn", "title": f"{name}: vẫn chạy nền sau khi đóng cửa sổ",
                        "text": f"Đóng hết cửa sổ nhưng {name} vẫn chạy (tiện ích, thông báo), tiếp tục tốn RAM và pin.",
                        "fix": f"{name} → Cài đặt → Hệ thống → tắt “Tiếp tục chạy ứng dụng nền khi đóng {name}”."})
        exts = {}
        for prof in [p for p in listdir(root) if p == "Default" or p.startswith("Profile ")]:
            ed = os.path.join(root, prof, "Extensions")
            for eid in listdir(ed):
                if eid.startswith(".") or eid == "Temp":
                    continue
                n = _ext_name(os.path.join(ed, eid))
                if n and not n.startswith("__"):
                    exts[eid] = n
        names = sorted(set(exts.values()), key=str.lower)
        heavy = [n for n in names if HEAVY_EXT.search(n)]
        ads = [n for n in names if ADBLOCK_EXT.search(n)]
        lv = "warn" if len(names) >= 12 or heavy or (key == "brave" and ads) or len(ads) > 1 else "ok"
        txt = f"{len(names)} tiện ích: " + ", ".join(names[:20]) + ("…" if len(names) > 20 else "") if names else "Không có tiện ích nào."
        notes = []
        if heavy:
            notes.append("Tiện ích hay tốn tài nguyên: " + ", ".join(heavy) + ".")
        if key == "brave" and ads:
            notes.append("Brave Shields đã chặn quảng cáo sẵn nên " + ", ".join(ads) + " là thừa.")
        elif len(ads) > 1:
            notes.append("Đang dùng nhiều tiện ích chặn quảng cáo cùng lúc: chỉ cần một.")
        if len(names) >= 12:
            notes.append("Mỗi tiện ích chạy tiến trình riêng; gỡ cái không dùng.")
        out.append({"id": f"{key}-ext", "lv": lv, "title": f"{name}: tiện ích mở rộng", "text": txt + (" " + " ".join(notes) if notes else ""),
                    "fix": f"Gõ {key}://extensions vào thanh địa chỉ để tắt/gỡ." if lv != "ok" else ""})
    return out


def find_original_app(name):
    for base in (os.path.join(HOME, "Downloads"), os.path.join(HOME, "Desktop")):
        for root, dirs, _ in os.walk(base):
            if root.count(os.sep) - base.count(os.sep) > 2:
                dirs[:] = []
                continue
            if name + ".app" in dirs:
                return os.path.join(root, name + ".app")
            dirs[:] = [d for d in dirs if not d.endswith(".app")]
    return None


def opt_checks(groups=None):
    checks = []
    groups = groups if groups is not None else proc_snapshot()
    seen = set()
    for g in groups:
        b = g.get("bundle") or ""
        if "/AppTranslocation/" in b and g["label"] not in seen:
            seen.add(g["label"])
            orig = find_original_app(os.path.basename(b)[:-4])
            checks.append({"id": "transloc-" + g["label"], "lv": "warn", "title": f"{g['label']} đang chạy thẳng từ thư mục Tải về",
                           "text": "macOS chạy bản sao tạm (App Translocation) nên app không tự cập nhật được, mở chậm hơn và hay bị hỏi quyền lại.",
                           "fix": "Thoát app, kéo nó vào thư mục Ứng dụng, rồi mở lại từ đó.",
                           "action": {"kind": "move_app", "src": orig, "label": "Chuyển vào Ứng dụng"} if orig else None})
    for base in (os.path.join(HOME, "Downloads"), os.path.join(HOME, "Desktop")):
        for n in listdir(base):
            if n.endswith(".app") and n[:-4] not in seen and os.path.isdir(os.path.join(base, n)):
                seen.add(n[:-4])
                checks.append({"id": "dlapp-" + n, "lv": "info", "title": f"{n[:-4]} đang nằm trong {home_short(base)}",
                               "text": "App để ngoài thư mục Ứng dụng sẽ chạy dạng bản sao tạm, không tự cập nhật.",
                               "fix": "Chuyển vào thư mục Ứng dụng (hoặc xóa nếu đã có bản trong đó).",
                               "action": {"kind": "move_app", "src": os.path.join(base, n), "label": "Chuyển vào Ứng dụng"}})
    checks += browser_checks()
    pm = sh(["pmset", "-g"])
    m = re.search(r"lowpowermode\s+(\d)", pm)
    if m:
        on = m.group(1) == "1"
        checks.append({"id": "lowpower", "lv": "ok" if on else "info", "title": "Chế độ nguồn điện thấp " + ("đang bật" if on else "đang tắt"),
                       "text": "Giảm xung CPU và độ sáng để mát máy, pin lâu hơn; hầu như không thấy chậm khi duyệt web, xem phim, soạn thảo.",
                       "fix": "" if on else "Cài đặt hệ thống → Pin → Chế độ nguồn điện thấp → “Khi chạy bằng pin” (hoặc “Luôn luôn” khi sạc yếu).",
                       "action": None if on else {"kind": "open", "url": "x-apple.systempreferences:com.apple.preference.battery", "label": "Mở cài đặt Pin"}})
    mi = machine_info() if sys.platform == "darwin" else {}
    mem = mem_summary()
    up = mi.get("uptime") or 0
    if up > 10 * 86400 and mem and mem["swap_used"] > 3 * GB:
        checks.append({"id": "restart", "lv": "warn", "title": f"Máy đã chạy {up // 86400} ngày chưa khởi động lại",
                       "text": f"Swap đang {hd(mem['swap_used'])} và bộ nhớ bị phân mảnh dần. Khởi động lại sẽ dọn sạch swap, tiến trình kẹt và RAM rò rỉ.",
                       "fix": "Lưu công việc rồi khởi động lại máy (menu  → Khởi động lại)."})
    n_agents = len([x for x in startup_items() if not x["label"].startswith("local.donmac.")])
    if n_agents >= 8:
        checks.append({"id": "agents", "lv": "info", "title": f"{n_agents} chương trình chạy nền cùng máy",
                       "text": "Nhiều updater/dịch vụ chạy nền làm máy khởi động chậm và tốn pin.",
                       "fix": "Xem và tắt bớt ở mục “Khởi động cùng máy”.", "action": {"kind": "sub", "sub": "startup", "label": "Xem"}})
    order = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
    checks.sort(key=lambda c: order.get(c["lv"], 9))
    return checks


def move_app(src):
    if not src or not src.endswith(".app") or not os.path.isdir(src) or not src.startswith(HOME + "/") \
            or not any(src.startswith(os.path.join(HOME, d) + "/") for d in ("Downloads", "Desktop")):
        return {"ok": False, "error": "Không chuyển được app này."}
    dest = os.path.join("/Applications", os.path.basename(src))
    if os.path.exists(dest):
        return {"ok": False, "error": f"Đã có {os.path.basename(src)} trong thư mục Ứng dụng. Mở bản trong Ứng dụng và xóa bản ở Tải về."}
    running = [r for r in parse_ps(ps_text("pid=,ppid=,uid=,rss=,pcpu=,etime=,time=,comm="))
               if "/AppTranslocation/" in r["path"] and "/" + os.path.basename(src) + "/" in r["path"]]
    if running:
        return {"ok": False, "error": f"Hãy thoát {os.path.basename(src)[:-4]} trước (⌘Q), rồi bấm lại."}
    try:
        shutil.move(src, dest)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    run(["xattr", "-dr", "com.apple.quarantine", dest], 30)
    return {"ok": True, "dest": dest}


# ---- lịch sử ổ đĩa / RAM / pin
def downsample(rows, n=400):
    if len(rows) <= n:
        return rows
    step = len(rows) / n
    return [rows[int(i * step)] for i in range(n)]


def trends(days=30):
    now = time.time()
    rows = [r for r in read_jsonl("metrics.jsonl", 100000) if r.get("t", 0) >= now - days * 86400]
    rows.sort(key=lambda r: r["t"])
    proj = None
    week = [r for r in rows if r["t"] >= now - 7 * 86400]
    if len(week) >= 4 and week[-1]["t"] - week[0]["t"] >= 86400:
        xs = [r["t"] / 86400 for r in week]
        ys = [r["free"] for r in week]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        den = sum((x - mx) ** 2 for x in xs) or 1
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den  # byte/ngày
        proj = {"per_day": slope, "days_left": (week[-1]["free"] / -slope) if slope < -50 * MB else None}
    scans = read_jsonl("scans.jsonl", 50)
    growth = []
    if len(scans) >= 2:
        a, b = scans[-2], scans[-1]
        for k in set(a.get("cats", {})) | set(b.get("cats", {})):
            dlt = b.get("cats", {}).get(k, 0) - a.get("cats", {}).get(k, 0)
            if abs(dlt) >= 100 * MB:
                growth.append({"cat": k, "title": next((t for c, t, _ in CATEGORIES if c == k), k), "delta": dlt})
        growth.sort(key=lambda x: -x["delta"])
    weeks = {}
    for h in read_history(100000):
        if h.get("mode") == "x" or not h.get("t"):
            continue
        wk = time.strftime("%Y-%W", time.localtime(h["t"]))
        w = weeks.setdefault(wk, {"week": wk, "size": 0, "n": 0, "t": h["t"]})
        w["size"] += h.get("size") or 0
        w["n"] += 1
        w["t"] = min(w["t"], h["t"])
    return {"metrics": downsample(rows), "proj": proj, "scans": scans[-10:], "growth": growth,
            "last_scan_pair": [scans[-2]["t"], scans[-1]["t"]] if len(scans) >= 2 else None,
            "freed": sorted(weeks.values(), key=lambda w: w["week"])[-12:], "now": now}


# ------------------------------------------------------------------ 006: hoàn tác, dọn sâu cho dev, nhiệt độ, mạng, quyền riêng tư
def _hist_groups(rows):
    """Gom lịch sử theo từng lần dọn (batch)."""
    undone = {r.get("batch") for r in rows if r.get("kind") == "undo"}
    g = {}
    for r in rows:
        b = r.get("batch")
        if not b or r.get("kind") == "undo":
            continue
        x = g.setdefault(b, {"batch": b, "t": r["t"], "n": 0, "size": 0, "labels": [], "can": 0, "can_size": 0,
                             "gone": 0, "blocked": 0, "undone": b in undone, "src": r.get("src", "manual")})
        x["t"] = max(x["t"], r["t"])
        x["n"] += 1
        x["size"] += r.get("size") or 0
        if len(x["labels"]) < 4:
            x["labels"].append(r.get("label") or "")
        for pair in r.get("moved") or []:
            if len(pair) != 2:
                continue
            orig, dest = pair
            if not os.path.lexists(dest):
                x["gone"] += 1
            elif os.path.lexists(orig):
                x["blocked"] += 1
            else:
                x["can"] += 1
                x["can_size"] += r.get("size") or 0
    return sorted(g.values(), key=lambda x: -x["t"])


def undo_list(limit=25):
    return _hist_groups(read_history(2000))[:limit]


def undo_batch(batch):
    """Đưa các file của một lần dọn từ Thùng rác về đúng chỗ cũ."""
    rows = [r for r in read_history(5000) if r.get("batch") == batch and r.get("moved")]
    if not rows:
        return {"ok": False, "error": "Không tìm thấy lần dọn này, hoặc lần đó đã xóa vĩnh viễn (không hoàn tác được)."}
    done, size, skipped = 0, 0, []
    for r in rows:
        for pair in r.get("moved") or []:
            if len(pair) != 2:
                continue
            orig, dest = pair
            name = os.path.basename(orig.rstrip("/")) or orig
            in_trash = dest.startswith(TRASH + "/") or "/.Trashes/" in dest or "/.SpotlessMac Trash/" in dest
            if not (in_trash and (orig.startswith(HOME + "/") or ext_target_ok(orig))):
                skipped.append(f"{name}: đường dẫn không hợp lệ")
                continue
            if not os.path.lexists(dest):
                skipped.append(f"{name}: không còn trong Thùng rác (đã dọn Thùng rác hoặc đã đổi tên)")
                continue
            if os.path.lexists(orig):
                skipped.append(f"{name}: chỗ cũ đã có tệp khác, không ghi đè")
                continue
            try:
                os.makedirs(os.path.dirname(orig), exist_ok=True)
                os.rename(dest, orig)
            except OSError as e:
                skipped.append(f"{name}: {e}")
                continue
            done += 1
            size += r.get("size") or 0
            forget_path(orig)
    if done:
        log_history([{"t": int(time.time()), "kind": "undo", "batch": batch, "mode": "restore", "src": "undo",
                      "label": f"Hoàn tác {done} mục", "size": size}])
    return {"ok": done > 0, "done": done, "size": size, "skipped": skipped[:20],
            "error": "" if done else "Không khôi phục được mục nào." }


# ---- dọn sâu cho công cụ lập trình
_VER_RE = re.compile(r"(\d+)")


def ver_key(name):
    return [int(x) for x in _VER_RE.findall(name)[:4]] or [0]


def dev_old_dirs(root, keep=1):
    """Các thư mục con dạng phiên bản trong root, trả về (bản cũ, bản giữ lại)."""
    kids = [n for n in listdir(root) if os.path.isdir(os.path.join(root, n)) and not n.startswith(".")]
    if len(kids) <= keep:
        return [], kids
    kids.sort(key=ver_key)
    return [os.path.join(root, n) for n in kids[:-keep]], kids[-keep:]


def scan_dev_deep(step):
    with LOCK:
        for k in [k for k, v in TOOL_ITEMS.items() if v.get("cat") == "dev2"]:
            TOOL_ITEMS.pop(k, None)
    items = []

    def row(group, label, size, path=None, risk="review", note="", extra=None, advice=None, cmd=None, kind="path"):
        if not size or size < 20 * MB:
            return
        add(items, "dev2", label, size, path=path, cmd=cmd, kind=kind, risk=risk, note=note, extra=extra,
            advice=advice, mtime=mtime_of(path) if path else None)
        if items and items[-1]["label"] == label:
            items[-1]["group"] = group

    def one(group, rel, label, risk, advice, abs_path=None):
        p = abs_path or _p(rel)
        if os.path.isdir(p):
            row(group, label, du(p), p, risk=risk, note=home_short(p), advice=advice)

    def olds(group, root, label, keep, advice, risk="safe"):
        if not os.path.isdir(root):
            return
        old, kept = dev_old_dirs(root, keep)
        if not old:
            return
        sizes = du_many(old)
        row(group, f"{label}: {len(old)} bản cũ", sum(sizes), old[0], risk=risk, extra=old[1:],
            note=f"{home_short(root)} · giữ lại {', '.join(kept)}", advice=advice)

    # ----- Gradle
    step("Đang kiểm tra Gradle…")
    gr = _p(".gradle")
    if os.path.isdir(gr):
        one("Gradle", ".gradle/caches/modules-2", "Thư viện đã tải (modules-2)", "safe",
            A("Kho thư viện Gradle tải về cho mọi project Android/Java trên máy (androidx, kotlin, firebase…).",
              "Toàn bộ: lần build sau Gradle tải lại đúng những gì project cần.",
              "Lần build kế tiếp phải có mạng và sẽ lâu hơn vài phút.",
              "Nên xóa khi đang rảnh và có mạng tốt, đừng xóa ngay trước lúc cần build gấp.",
              "Khi thư mục vượt vài GB và bạn không build gấp. Vài tháng một lần là hợp lý."))
        one("Gradle", ".gradle/caches/build-cache-1", "Build cache", "safe",
            A("Kết quả biên dịch được Gradle lưu lại để build lần sau nhanh hơn.", "Toàn bộ.",
              "Lần build sau chậm hơn một chút; không ảnh hưởng mã nguồn.", "",
              "Bất cứ lúc nào cần chỗ."))
        tr = [os.path.join(gr, "caches", n) for n in listdir(os.path.join(gr, "caches"))
              if n.startswith(("transforms", "jars-", "journal-"))]
        if tr:
            row("Gradle", "Cache biến đổi (transforms, jars)", sum(du_many(tr)), tr[0], risk="safe", extra=tr[1:],
                note=home_short(os.path.join(gr, "caches")),
                advice=A("Bản đã giải nén/biến đổi của các thư viện (AAR → JAR, lớp đã xử lý).",
                         "Toàn bộ: Gradle tạo lại khi build.", "Lần build sau lâu hơn một chút.", "",
                         "Khi cần chỗ, hoặc khi build báo lỗi lạ nghi cache hỏng."))
        olds("Gradle", os.path.join(gr, "wrapper/dists"), "Bản Gradle đã tải", 1,
             A("Mỗi project chỉ định một phiên bản Gradle riêng; Gradle Wrapper tải về và giữ lại tất cả (mỗi bản 100–250 MB).",
               "Các bản cũ không project nào còn dùng.",
               "Nếu còn project dùng đúng bản cũ đó, lần build sau sẽ tải lại bản ấy.",
               "Giữ lại bản mới nhất là đủ cho hầu hết trường hợp.",
               "Sau khi đã nâng các project lên Gradle mới."))
        vc = [os.path.join(gr, "caches", n) for n in listdir(os.path.join(gr, "caches"))
              if re.fullmatch(r"\d+(\.\d+)+", n)]
        if len(vc) > 1:
            vc.sort(key=ver_key)
            old = vc[:-1]
            row("Gradle", f"Cache của {len(old)} phiên bản Gradle cũ", sum(du_many(old)), old[0], risk="safe",
                extra=old[1:], note=f"giữ lại {os.path.basename(vc[-1])}",
                advice=A("Mỗi phiên bản Gradle có thư mục cache riêng trong ~/.gradle/caches.",
                         "Cache của các phiên bản bạn không còn dùng.", "Không ảnh hưởng project.", "",
                         "Sau khi đã nâng Gradle lên bản mới."))
        for rel, lab, ad in ((".gradle/daemon", "Nhật ký Gradle Daemon",
                              A("Log của tiến trình Gradle chạy nền.", "Toàn bộ.", "Mất log để tra lỗi build cũ.", "",
                                "Bất cứ lúc nào.")),
                             (".gradle/native", "Thư viện native của Gradle",
                              A("File hỗ trợ chạy Gradle trên máy.", "Toàn bộ: tự tải lại.",
                                "Lần build đầu sau đó chậm hơn.", "", "Khi cần chỗ."))):
            one("Gradle", rel, lab, "safe", ad)

    # ----- Android SDK
    step("Đang kiểm tra Android SDK…")
    sdk = next((p for p in (_p("Library/Android/sdk"), _p("Android/Sdk"), os.environ.get("ANDROID_HOME") or "")
                if p and os.path.isdir(p)), None)
    if sdk:
        for rel, lab, risk, ad in (
            ("system-images", "System image (máy ảo Android)", "careful",
             A("Ảnh hệ điều hành Android cho máy ảo (Emulator). Mỗi bản API 1,5–3 GB.",
               "Những API bạn không còn tạo máy ảo để test.",
               "Máy ảo đang dùng ảnh đó sẽ không chạy được cho tới khi tải lại.",
               "Xóa qua Android Studio → SDK Manager → SDK Tools để SDK biết; xóa ở đây cũng được nhưng nên mở SDK Manager sau đó.",
               "Khi bạn chỉ còn test trên 1–2 phiên bản Android.")),
            ("ndk", "NDK (bộ biên dịch C/C++)", "careful",
             A("Native Development Kit, chỉ cần nếu project có mã C/C++. Mỗi bản 3–6 GB.",
               "Các bản NDK không project nào khai báo.",
               "Project có mã native sẽ báo thiếu NDK và phải tải lại.",
               "Kiểm tra build.gradle xem có khai báo ndkVersion không.",
               "Khi bạn không làm project nào dùng C/C++.")),
            ("sources", "Mã nguồn Android (sources)", "safe",
             A("Mã nguồn của các API Android, chỉ dùng để nhảy vào xem code trong Android Studio.",
               "Toàn bộ: chỉ mất tiện ích xem mã nguồn.", "Bấm vào lớp hệ thống sẽ hiện mã đã dịch ngược thay vì mã gốc.",
               "", "Khi cần chỗ.")),
            ("docs", "Tài liệu Android", "safe",
             A("Tài liệu API bản offline.", "Toàn bộ: xem online được.", "Không ảnh hưởng build.", "", "Khi cần chỗ."))):
            p = os.path.join(sdk, rel)
            if os.path.isdir(p):
                kids = [os.path.join(p, n) for n in listdir(p)]
                sizes = du_many(kids) if kids else []
                for k, sz in sorted(zip(kids, sizes), key=lambda x: -x[1])[:12]:
                    row("Android SDK", f"{lab}: {os.path.basename(k)}", sz, k, risk=risk,
                        note=home_short(k), advice=ad)
        olds("Android SDK", os.path.join(sdk, "build-tools"), "Build-tools", 1,
             A("Bộ công cụ đóng gói APK; Android Studio tải thêm mỗi khi project cần bản khác.",
               "Các bản cũ hơn bản mới nhất.", "Project ghim đúng bản cũ (buildToolsVersion) sẽ phải tải lại.",
               "", "Sau khi các project đã dùng build-tools mới."))
        olds("Android SDK", os.path.join(sdk, "platforms"), "Platform (API)", 2,
             A("Thư viện biên dịch của từng phiên bản Android (android.jar).",
               "Các API cũ hơn hai bản mới nhất.", "Project đặt compileSdk vào API cũ sẽ phải tải lại (vài chục MB).",
               "", "Khi bạn không còn build cho API cũ."), risk="review")
    one("Android SDK", ".android/cache", "Cache của Android Studio (~/.android/cache)", "safe",
        A("Cache tạm của công cụ Android.", "Toàn bộ.", "Không mất gì, tự tạo lại.", "", "Bất cứ lúc nào."))

    # ----- máy ảo Android: snapshot
    avd = _p(".android/avd")
    snaps = [os.path.join(avd, n, "snapshots") for n in listdir(avd) if n.endswith(".avd")]
    snaps = [p for p in snaps if os.path.isdir(p)]
    for p in snaps:
        row("Máy ảo Android", f"Snapshot của {os.path.basename(os.path.dirname(p))[:-4]}", du(p), p, risk="safe",
            note=home_short(p),
            advice=A("Ảnh chụp trạng thái máy ảo để lần sau mở nhanh (Quick Boot). Thường 1–3 GB mỗi máy ảo.",
                     "Toàn bộ: máy ảo vẫn còn, chỉ khởi động lại từ đầu (chậm hơn 10–30 giây).",
                     "Mất trạng thái đang mở dở trong máy ảo (app đang chạy, dữ liệu chưa lưu).",
                     "Tắt Emulator trước khi xóa.",
                     "Khi cần chỗ, hoặc khi máy ảo khởi động lỗi."))

    # ----- Docker / OrbStack
    step("Đang kiểm tra Docker / OrbStack…")
    if shutil.which("docker"):
        r = run(["docker", "images", "--format", "{{json .}}", "--filter", "dangling=false"], 60)
        used = set()
        rc = run(["docker", "ps", "-a", "--format", "{{.Image}}"], 60)
        if rc and rc.returncode == 0:
            used = {x.strip() for x in rc.stdout.splitlines() if x.strip()}
        imgs = []
        for ln in (r.stdout.splitlines() if r and r.returncode == 0 else []):
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            tag = f"{d.get('Repository')}:{d.get('Tag')}"
            imgs.append((tag, d.get("ID", ""), parse_docker_size(d.get("Size")), tag in used, d.get("CreatedSince", "")))
        for tag, iid, sz, inuse, age in sorted(imgs, key=lambda x: -x[2])[:20]:
            if inuse:
                continue
            row("Docker / OrbStack", f"Image {tag}", sz, cmd=["docker", "rmi", iid], kind="cmd", risk="review",
                note=f"ID {iid} · tạo {age} · không container nào dùng",
                advice=A(f"Image Docker “{tag}” nằm trong ổ đĩa ảo của OrbStack/Docker Desktop.",
                         "Image này: hiện không container nào dùng.",
                         "Lần chạy sau phải tải (docker pull) hoặc build lại, có thể mất nhiều phút.",
                         "Muốn dọn gọn một lần: docker system prune -a (xóa mọi image không dùng).",
                         "Khi bạn đã xong project dùng image đó, hoặc image là bản thử nghiệm cũ."))
    one("Docker / OrbStack", ".orbstack/log", "Nhật ký OrbStack", "safe",
        A("Log của OrbStack.", "Toàn bộ.", "Mất thông tin tra lỗi cũ.", "", "Bất cứ lúc nào."))

    # ----- Node / web
    step("Đang kiểm tra Node, Python và các cache khác…")
    for group, rel, lab, risk, ad in (
        ("Node.js", ".npm/_cacache", "npm cache", "safe", ("npm", "npm install")),
        ("Node.js", "Library/pnpm/store", "pnpm store", "safe", ("pnpm", "pnpm install")),
        ("Node.js", ".pnpm-store", "pnpm store (cũ)", "safe", ("pnpm", "pnpm install")),
        ("Node.js", "Library/Caches/Yarn", "Yarn cache", "safe", ("Yarn", "yarn install")),
        ("Node.js", ".bun/install/cache", "Bun cache", "safe", ("Bun", "bun install")),
        ("Node.js", "Library/Caches/deno", "Deno cache", "safe", ("Deno", "deno cache")),
        ("Node.js", ".cache/puppeteer", "Chromium của Puppeteer", "review", ("Puppeteer", "lệnh cài lại")),
        ("Node.js", "Library/Caches/ms-playwright", "Trình duyệt của Playwright", "review", ("Playwright", "playwright install")),
        ("Node.js", ".electron", "Bản Electron đã tải", "safe", ("Electron", "lệnh build")),
        ("Node.js", ".cache/electron", "Bản Electron đã tải", "safe", ("Electron", "lệnh build")),
        ("Python", "Library/Caches/pip", "pip cache", "safe", ("pip", "pip install")),
        ("Python", ".cache/pip", "pip cache", "safe", ("pip", "pip install")),
        ("Python", "Library/Caches/uv", "uv cache", "safe", ("uv", "uv sync")),
        ("Python", ".cache/uv", "uv cache", "safe", ("uv", "uv sync")),
        ("Python", "Library/Caches/pypoetry", "Poetry cache", "safe", ("Poetry", "poetry install")),
        ("Python", "Library/Caches/pre-commit", "pre-commit cache", "safe", ("pre-commit", "pre-commit install")),
        ("Khác", "Library/Caches/CocoaPods", "CocoaPods cache", "safe", ("CocoaPods", "pod install")),
        ("Khác", ".cocoapods/repos", "Kho CocoaPods (repos)", "review", ("CocoaPods", "pod repo update")),
        ("Khác", ".rustup/toolchains", "Rust toolchains", "review", ("Rust", "rustup toolchain install")),
        ("Khác", ".swiftpm", "Swift Package Manager", "safe", ("SwiftPM", "lần build sau")),
    ):
        tool, cmdname = ad
        one(group, rel, lab, risk,
            A(f"Kho gói {tool} tải về dùng chung cho mọi project trên máy.",
              "Toàn bộ: tải lại khi bạn chạy " + cmdname + ".",
              "Lần cài/build kế tiếp cần mạng và lâu hơn.",
              "Nên làm khi đang có mạng tốt.",
              "Khi thư mục vượt vài GB, hoặc vài tháng một lần."))
    pv = _p(".pyenv/versions")
    if os.path.isdir(pv):
        kids = [os.path.join(pv, n) for n in listdir(pv)]
        for k, sz in sorted(zip(kids, du_many(kids) if kids else []), key=lambda x: -x[1])[:8]:
            row("Python", f"Python {os.path.basename(k)} (pyenv)", sz, k, risk="careful", note=home_short(k),
                advice=A(f"Bản Python {os.path.basename(k)} cài bằng pyenv, kèm các gói đã cài trong đó.",
                         "Bản nào không project nào dùng (xem file .python-version trong project).",
                         "Môi trường ảo tạo từ bản này sẽ hỏng.",
                         "Xóa đúng cách: pyenv uninstall " + os.path.basename(k),
                         "Khi bạn đã chuyển hết project sang bản Python mới hơn."))

    # ----- môi trường ảo & node_modules bỏ quên
    step("Đang tìm môi trường ảo và node_modules lâu không dùng…")
    old_envs = [i for i in STATE["items"] if i["cat"] == "envs" and i.get("mtime")
                and time.time() - i["mtime"] > 120 * 86400]
    if old_envs:
        tot = sum(i["size"] or 0 for i in old_envs)
        row("Bỏ quên", f"{len(old_envs)} thư mục node_modules / môi trường ảo quá 4 tháng không đụng tới",
            tot, old_envs[0]["path"], risk="review", extra=[i["path"] for i in old_envs[1:]],
            note="Xem chi tiết từng thư mục ở tab Đề xuất → " + next((t for c, t, _ in CATEGORIES if c == "envs"), "envs"),
            advice=A("Các thư mục cài gói của project (node_modules, venv, .venv, vendor) đã lâu không được sửa.",
                     "Toàn bộ: cài lại bằng npm install / pip install -r requirements.txt khi cần dùng lại project.",
                     "Project nào cần chạy ngay sẽ phải cài lại (vài phút).",
                     "Mở tab Đề xuất để xem từng project nếu muốn chọn lọc.",
                     "Khi project đã lâu không đụng tới. Đây thường là nhóm giải phóng nhiều nhất trên máy lập trình."))
    with LOCK:
        TOOL_ITEMS.update({i["id"]: i for i in items})
    TOOLS["dev2"]["total"] = sum(i["size"] or 0 for i in items)
    order = {"Gradle": 0, "Android SDK": 1, "Máy ảo Android": 2, "Docker / OrbStack": 3, "Node.js": 4,
             "Python": 5, "Khác": 6, "Bỏ quên": 7}
    items.sort(key=lambda i: (order.get(i.get("group"), 9), -(i["size"] or 0)))
    return {"rows": items, "total": sum(i["size"] or 0 for i in items)}


# ---- nhiệt độ & giảm xung
def parse_therm(text):
    out = {}
    for m in re.finditer(r"(\w+)\s*=\s*(\d+)", text or ""):
        out[m.group(1)] = int(m.group(2))
    return out


def heat_sources(groups, limit=6):
    """App/tiến trình đang bắt CPU chạy nhiều nhất — kèm sẵn cách xử lý ngay tại chỗ."""
    out = []
    for g in sorted(groups, key=lambda x: -x.get("cpu", 0))[:limit]:
        cpu = g.get("cpu", 0)
        if cpu < 8 and len(out) >= 3:
            break
        if cpu < 1:
            break
        procs = g.get("procs") or []
        stuck = next((p for p in procs if any(f["lv"] == "bad" for f in p["flags"]) and p.get("killable")), None)
        hottest = max(procs, key=lambda p: p["cpu"]) if procs else None
        info = g.get("info") or {}
        out.append({"key": g["key"], "label": g["label"], "cpu": cpu, "avg": g.get("avg", 0),
                    "system": g.get("system", False), "browser": g.get("browser", ""), "bid": g.get("bid", ""),
                    "bundle": g.get("bundle", ""), "can_quit": g.get("can_quit", False),
                    "why": info.get("why", ""), "act": info.get("act", ""),
                    "kill": {"pid": stuck["pid"], "name": stuck["name"], "cpu": stuck["cpu"]} if stuck else None,
                    "hot_proc": (hottest["name"] if hottest and len(procs) > 1 and hottest["name"] != g["label"] else ""),
                    "share": None})
    tot = sum(x["cpu"] for x in out) or 1
    for x in out:
        x["share"] = x["cpu"] / tot * 100
    return out


def thermal(groups=None, therm_text=None, batt=None):
    t = parse_therm(therm_text if therm_text is not None else sh(["pmset", "-g", "therm"]))
    speed = t.get("CPU_Speed_Limit")
    sched = t.get("CPU_Scheduler_Limit")
    avail = t.get("CPU_Available_CPUs")
    ncpu = os.cpu_count() or 1
    b = batt if batt is not None else battery_info(light=True)
    groups = groups if groups is not None else proc_snapshot()
    temp = (b or {}).get("temp")
    kt = next((g["cpu"] for g in groups if g["label"] == "kernel_task"), 0)
    thr = []
    if speed is not None and speed < 100:
        thr.append(f"macOS đang hạ xung CPU còn {speed}% để giảm nhiệt")
    if sched is not None and sched < 100:
        thr.append(f"chỉ cho phép dùng {sched}% lịch CPU")
    if avail is not None and avail < ncpu:
        thr.append(f"tạm khóa bớt nhân CPU ({avail}/{ncpu} nhân đang dùng được)")
    if kt >= 100:
        thr.append(f"kernel_task đang chiếm {kt:.0f}% CPU — cách macOS tự chiếm chỗ để ép máy chạy chậm lại cho nguội")
    hot = [dict(key=g["key"], label=g["label"], cpu=g["cpu"], system=g.get("system", False),
                act=(g.get("info") or {}).get("act", "")) for g in groups if g["cpu"] >= 40][:5]
    if temp is None and not t and not thr:
        state, lv = "unknown", "info"
    elif thr:
        state, lv = "throttle", "bad"
    elif (temp or 0) >= 37 or kt >= 50:
        state, lv = "hot", "warn"
    else:
        state, lv = "ok", "ok"
    hotnames = ", ".join(f"{g['label']} {g['cpu']:.0f}%" for g in hot[:2])
    msg = {"throttle": "Máy đang nóng và bị hạ hiệu năng: " + "; ".join(thr) + ".",
           "hot": f"Máy đang ấm{f' (pin {temp:.0f}°C)' if temp else ''} nhưng chưa bị hạ hiệu năng.",
           "ok": f"Nhiệt độ bình thường{f' (pin {temp:.0f}°C)' if temp else ''}, không bị hạ hiệu năng."
                 + (f" Có app đang chạy nặng ({hotnames}) nên máy sẽ ấm dần nếu kéo dài." if hot else ""),
           "unknown": "Không đọc được thông tin nhiệt trên máy này."}[state]
    tips = []
    closable = [g for g in hot if not g["system"]]
    if closable:
        tips.append("Đang đốt CPU nhiều nhất: " + ", ".join(f"{g['label']} {g['cpu']:.0f}%" for g in closable)
                    + ". Đóng hoặc buộc dừng ở tab Hoạt động sẽ hạ nhiệt nhanh nhất.")
    for g in hot:
        if g["system"] and g["label"].lower() != "kernel_task":
            tips.append(f"{g['label']} đang ở {g['cpu']:.0f}% CPU. Đây là thành phần của macOS, không đóng được. "
                        + (g["act"] or "Đóng bớt cửa sổ và tab để nó nhẹ bớt."))
    if state in ("throttle", "hot"):
        tips += ["Kê máy lên mặt phẳng cứng, thoáng (đừng đặt trên chăn, gối, đùi): MacBook thoát nhiệt qua vỏ.",
                 "Rút sạc một lát nếu pin đang nóng, hoặc bật Chế độ nguồn điện thấp.",
                 "Phòng nóng, nắng chiếu trực tiếp hoặc ốp lưng dày đều làm máy nóng hơn thấy rõ."]
    if kt >= 100:
        tips.append("kernel_task cao gần như luôn là chuyện nhiệt chứ không phải lỗi: đừng buộc dừng nó (cũng không dừng được).")
    note = ("macOS không cho đọc nhiệt độ CPU nếu không có quyền quản trị, nên Spotless Mac dùng nhiệt độ pin "
            "và tín hiệu hạ xung của hệ thống — đủ để biết máy có đang nóng và bị chậm lại hay không.")
    if speed is None:
        note += (" Trên máy chip Apple (M1/M2/M3…), macOS thường không báo chỉ số “tốc độ CPU” qua pmset, nên ô đó để trống "
                 "là bình thường; lúc đó dấu hiệu máy bị ép chạy chậm vì nóng là kernel_task vọt lên hàng trăm phần trăm.")
    total_cpu = min(100.0, sum(g.get("cpu", 0) for g in groups) / ncpu)
    return {"state": state, "lv": lv, "msg": msg, "temp": temp, "speed": speed, "sched": sched,
            "avail": avail, "ncpu": ncpu, "kernel_task": kt, "raw": t, "hot": hot, "tips": tips, "note": note,
            "sources": heat_sources(groups), "cpu": round(total_cpu, 1)}


# ---- mạng theo app
def parse_nettop(text):
    """nettop -x -L 2: trả về danh sách các mẫu {pid: (byte vào, byte ra)}. Đọc theo tên cột trong dòng tiêu đề."""
    samples, cur, ci, co, cn = [], None, 2, 3, 1
    for ln in (text or "").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        f = [x.strip() for x in ln.split(",")]
        low = [x.lower() for x in f]
        if "bytes_in" in low or low[:1] == ["time"]:
            if cur:
                samples.append(cur)
            cur = {}
            if "bytes_in" in low:
                ci, co = low.index("bytes_in"), low.index("bytes_out")
                cn = next((i for i, x in enumerate(low) if x in ("name", "")), 1)
            continue
        if cur is None:
            cur = {}
        if max(ci, co, cn) >= len(f):
            continue
        name = f[cn]
        pid = name.rsplit(".", 1)[-1]
        if not pid.isdigit():
            continue
        try:
            cur[int(pid)] = (int(float(f[ci] or 0)), int(float(f[co] or 0)))
        except ValueError:
            continue
    if cur:
        samples.append(cur)
    return [x for x in samples if x]


def _nettop(args, t=25):
    try:
        r = subprocess.run(["nettop"] + args, capture_output=True, text=True, timeout=t,
                           env=dict(os.environ, LC_ALL="C", TERM="dumb"))
        return r.stdout, (r.stderr or "").strip()
    except FileNotFoundError:
        return "", "Máy không có lệnh nettop."
    except Exception as e:
        return "", str(e)


def net_total(text=None):
    """Dự phòng: tổng lưu lượng theo card mạng (netstat -ib) khi không đọc được theo app."""
    if text is None:
        text = sh(["netstat", "-ib"], 15)
    seen, tin, tout = set(), 0, 0
    for ln in (text or "").splitlines()[1:]:
        f = ln.split()
        if len(f) < 10 or not f[0].startswith(("en", "utun", "ppp", "bridge", "awdl")) or f[0] in seen:
            continue
        seen.add(f[0])
        nums = [x for x in f if x.isdigit()]
        if len(nums) >= 6:
            tin += int(nums[-5])
            tout += int(nums[-2])
    return {"in": tin, "out": tout, "ifaces": sorted(seen)}


def net_apps(groups=None, text=None, secs=1.0):
    err = ""
    if text is None:
        for args in (["-P", "-x", "-L", "2", "-J", "bytes_in,bytes_out"], ["-P", "-x", "-L", "2"],
                     ["-x", "-L", "2", "-J", "bytes_in,bytes_out"]):
            text, err = _nettop(args)
            if parse_nettop(text):
                break
    sm = parse_nettop(text)
    if len(sm) < 1:
        tot = net_total()
        return {"apps": [], "total": tot, "secs": secs,
                "error": "macOS không cho Spotless Mac xem lưu lượng theo từng app ở đây"
                         + (f" (nettop báo: {err[:120]})" if err else " (lệnh nettop không trả về dữ liệu)") + ".",
                "hint": "Thường là do app chạy trong môi trường bị giới hạn. Cách xem theo app không cần quyền gì thêm: "
                        "mở Giám sát hoạt động → thẻ Mạng. Dưới đây là tổng lưu lượng của máy từ lúc khởi động."}
    first, last = sm[0], sm[-1]
    groups = groups if groups is not None else proc_snapshot()
    out = []
    for g in groups:
        tin = tout = din = dout = 0
        for p in g["procs"]:
            a, b = last.get(p["pid"], (0, 0))
            c, dd = first.get(p["pid"], (0, 0))
            tin += a
            tout += b
            din += max(0, a - c)
            dout += max(0, b - dd)
        if tin + tout < 64 * 1024:
            continue
        out.append({"key": g["key"], "label": g["label"], "system": g["system"], "browser": g["browser"],
                    "in": tin, "out": tout, "in_s": din / secs, "out_s": dout / secs,
                    "tip": net_tip(g, tin, tout)})
    out.sort(key=lambda x: -(x["in_s"] + x["out_s"] + (x["in"] + x["out"]) / 1e6))
    return {"apps": out[:20], "error": "", "secs": secs, "total": net_total(), "hint": ""}


def net_tip(g, tin, tout):
    n = (g["label"] + " " + (g.get("bid") or "")).lower()
    if g["browser"]:
        return ("Tab video, phim và mạng xã hội tải nền liên tục. Đóng tab không xem (tab Hoạt động → Xem tab) "
                "là cách giảm nhanh nhất.")
    for k, t in (("orbstack", "Container đang tải image hoặc gói. Dừng container không dùng bằng docker stop."),
                 ("docker", "Container đang tải image hoặc gói."),
                 ("backupd", "Time Machine đang sao lưu qua mạng."),
                 ("bird", "iCloud Drive đang đồng bộ."), ("cloudd", "Các app đang đồng bộ iCloud."),
                 ("fileprovider", "Ổ đám mây (iCloud, Google Drive, OneDrive, Dropbox) đang đồng bộ."),
                 ("softwareupdate", "macOS đang tải bản cập nhật."),
                 ("dropbox", "Dropbox đang đồng bộ."), ("drive", "Google Drive đang đồng bộ."),
                 ("onedrive", "OneDrive đang đồng bộ."), ("spotify", "Spotify đang tải nhạc."),
                 ("steam", "Steam đang tải game."), ("cloudflare", "Mọi lưu lượng mạng đi qua WARP nên nó luôn đứng đầu danh sách."),
                 ("claude", "Đang tải/gửi dữ liệu hội thoại hoặc tự cập nhật."),
                 ("android studio", "Gradle đang tải thư viện."), ("code", "Tiện ích hoặc bản cập nhật đang tải.")):
        if k in n:
            return t
    if tout > tin * 3 and tout > 50 * 1024 * 1024:
        return "App này tải LÊN nhiều hơn tải xuống: thường là đang sao lưu hoặc đồng bộ dữ liệu lên mây."
    return "Nếu bạn không chủ động tải gì, hãy xem app này có đang tự cập nhật hoặc đồng bộ nền không."


# ---- quyền riêng tư (TCC)
TCC_SERVICES = [
    ("kTCCServiceCamera", "Camera", "Privacy_Camera", "App có thể bật camera bất cứ lúc nào khi đang chạy."),
    ("kTCCServiceMicrophone", "Micro", "Privacy_Microphone", "App có thể thu âm khi đang chạy."),
    ("kTCCServiceScreenCapture", "Ghi màn hình", "Privacy_ScreenCapture",
     "App có thể nhìn và ghi lại toàn bộ màn hình, gồm cả nội dung cửa sổ app khác."),
    ("kTCCServiceAccessibility", "Trợ năng (điều khiển máy)", "Privacy_Accessibility",
     "Quyền mạnh nhất: app có thể bấm chuột, gõ phím và đọc nội dung mọi cửa sổ thay bạn."),
    ("kTCCServiceListenEvent", "Theo dõi bàn phím", "Privacy_ListenEvent",
     "App đọc được mọi phím bạn gõ, kể cả ngoài app đó."),
    ("kTCCServiceSystemPolicyAllFiles", "Toàn quyền truy cập ổ đĩa", "Privacy_AllFiles",
     "App đọc được mọi file, gồm cả Mail, Tin nhắn và dữ liệu của app khác."),
    ("kTCCServiceAppleEvents", "Điều khiển app khác", "Privacy_Automation",
     "App ra lệnh được cho app khác (gửi thư, mở tab, xóa file…)."),
    ("kTCCServiceSystemPolicyDesktopFolder", "Thư mục Màn hình nền", "Privacy_SystemPolicyDesktopFolder", ""),
    ("kTCCServiceSystemPolicyDocumentsFolder", "Thư mục Tài liệu", "Privacy_SystemPolicyDocumentsFolder", ""),
    ("kTCCServiceSystemPolicyDownloadsFolder", "Thư mục Tải về", "Privacy_SystemPolicyDownloadsFolder", ""),
    ("kTCCServicePhotos", "Ảnh", "Privacy_Photos", ""),
    ("kTCCServiceAddressBook", "Danh bạ", "Privacy_Contacts", ""),
    ("kTCCServiceCalendar", "Lịch", "Privacy_Calendars", ""),
    ("kTCCServiceReminders", "Lời nhắc", "Privacy_Reminders", ""),
    ("kTCCServiceLocation", "Vị trí", "Privacy_LocationServices", ""),
]
RISKY_SERVICES = {"kTCCServiceCamera", "kTCCServiceMicrophone", "kTCCServiceScreenCapture",
                  "kTCCServiceAccessibility", "kTCCServiceListenEvent", "kTCCServiceSystemPolicyAllFiles"}
_APPMAP = {}


def app_map():
    if not _APPMAP:
        bases = APP_DIRS + ["/System/Applications", "/Applications/Utilities", "/System/Library/CoreServices"]
        for base in list(bases):
            for n in listdir(base):
                p = os.path.join(base, n)
                if os.path.isdir(p) and not n.endswith(".app"):
                    bases.append(p)
        for base in bases:
            for n in listdir(base):
                if n.endswith(".app"):
                    p = os.path.join(base, n)
                    info = app_info(p)
                    bid = (info.get("CFBundleIdentifier") or "").lower()
                    if bid:
                        _APPMAP.setdefault(bid, (n[:-4], p))
    return _APPMAP


def read_tcc(path):
    """Đọc TCC.db ở chế độ chỉ đọc. Trả về (danh sách, lỗi)."""
    if not os.path.exists(path):
        return [], ""
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{path}?immutable=1", uri=True, timeout=3)
        cols = {r[1] for r in con.execute("PRAGMA table_info(access)")}
        auth = "auth_value" if "auth_value" in cols else ("allowed" if "allowed" in cols else None)
        if not auth:
            return [], ""
        extra = ", last_modified" if "last_modified" in cols else ""
        rows = con.execute(f"SELECT service, client, client_type, {auth}{extra} FROM access").fetchall()
        con.close()
    except Exception as e:
        return [], str(e)
    out = []
    for r in rows:
        out.append({"service": r[0], "client": r[1], "type": r[2], "auth": r[3],
                    "t": r[4] if len(r) > 4 else None})
    return out, ""


def privacy():
    user_db = os.path.join(LIB, "Application Support/com.apple.TCC/TCC.db")
    sys_db = "/Library/Application Support/com.apple.TCC/TCC.db"
    rows, err = read_tcc(user_db)
    srows, serr = read_tcc(sys_db)
    rows += srows
    if (err or serr) and not rows:
        return {"error": "Chưa đọc được danh sách quyền: cần cấp “Toàn quyền truy cập ổ đĩa” cho Spotless Mac.",
                "need_fda": True, "groups": [], "detail": (err or serr)[:200]}
    amap = app_map()
    by = {}
    for r in rows:
        allowed = r["auth"] in (2,) or (r["auth"] == 1 and r["service"] == "kTCCServiceAppleEvents")
        if not allowed:
            continue
        cid = (r["client"] or "").lower()
        name, path = amap.get(cid, (None, None))
        if not name:
            name = r["client"].split(".")[-1] if r["type"] == 0 else os.path.basename(r["client"] or "")
        by.setdefault(r["service"], []).append({"id": r["client"], "name": name, "path": path,
                                                "missing": r["type"] == 0 and cid not in amap and "/" not in (r["client"] or ""),
                                                "t": r["t"]})
    groups = []
    for svc, title, pane, why in TCC_SERVICES:
        apps = sorted(by.get(svc, []), key=lambda a: a["name"].lower())
        if not apps:
            continue
        groups.append({"service": svc, "title": title, "why": why, "risky": svc in RISKY_SERVICES,
                       "url": f"x-apple.systempreferences:com.apple.preference.security?{pane}", "apps": apps,
                       "missing": sum(1 for a in apps if a["missing"])})
    groups.sort(key=lambda g: (not g["risky"], g["title"]))
    other = sorted({r["service"] for r in rows} - {s for s, *_ in TCC_SERVICES})
    using = []
    for g in proc_snapshot():
        nm = g["label"].lower()
        if nm == "replayd" and g["cpu"] >= 0.5:
            using.append("Có app đang ghi hoặc chia sẻ màn hình (tiến trình replayd đang chạy).")
    return {"error": "", "need_fda": False, "groups": groups, "other": other, "using": using,
            "note": "Spotless Mac chỉ ĐỌC danh sách quyền; việc tắt quyền phải do bạn làm trong Cài đặt hệ thống "
                    "(macOS không cho app nào tự sửa quyền của app khác)."}


TOOLS["dev2"] = {"running": False, "step": "", "done": False, "data": None, "error": None, "at": None}
TOOL_FUNCS["dev2"] = scan_dev_deep


# ------------------------------------------------------------------ 007: tối ưu dung lượng (clone, chuyển ổ, nén, bản đồ, chưa mở, giải phóng)
CLONE_SUFFIX = ".donmac-clone-tmp"
MOVE_FOLDER = "Spotless Mac"
_FS = {}


def mount_of(path):
    p = os.path.realpath(path)
    while p != "/" and not os.path.ismount(p):
        p = os.path.dirname(p)
    return p


def fs_type(path):
    """Loại hệ thống tệp của volume chứa path (apfs, hfs, exfat…); "" nếu không đọc được."""
    mp = mount_of(path)
    if mp not in _FS:
        t = ""
        r = run(["diskutil", "info", "-plist", mp], 20)
        if r and r.returncode == 0:
            try:
                d = plistlib.loads(r.stdout.encode("utf-8"))
                t = str(d.get("FilesystemType") or d.get("FilesystemName") or "").lower()
            except Exception:
                t = ""
        _FS[mp] = "apfs" if "apfs" in t else t
    return _FS[mp]


def clone_file(src, dst):
    """Bản sao chia sẻ khối dữ liệu của APFS (clonefile của macOS): không tốn thêm dung lượng."""
    x = _libsys()
    if x:
        ctypes, lib = x
        try:
            fn = lib.clonefile
            fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
            if fn(src.encode("utf-8"), dst.encode("utf-8"), 0) == 0:
                return True
        except (AttributeError, OSError):
            pass
    r = run(["cp", "-c", src, dst], 300)
    return bool(r and r.returncode == 0)


def dedupe_clone(gids):
    """Gộp các bản trùng về cùng dữ liệu bằng clone của APFS: giữ nguyên mọi đường dẫn, vẫn lấy lại chỗ."""
    gids = [g for g in (gids or []) if isinstance(g, str)][:300]
    if not gids:
        return {"ok": False, "error": "Chưa chọn nhóm nào."}
    if fs_type(HOME) != "apfs":
        return {"ok": False, "error": "Ổ này không phải định dạng APFS nên không gộp bằng clone được. "
                                      "Cách duy nhất để lấy lại chỗ là xóa bớt bản trùng."}
    vol = mount_of(HOME)
    try:
        before = shutil.disk_usage(vol).free
    except OSError:
        before = None
    kept = set(kept_paths())
    done, freed_est, skipped = 0, 0, []
    for gid in gids:
        with LOCK:
            members = list(DUP_GROUPS.get(gid) or [])
            keep_id = DUP_KEEP.get(gid)
        if not members or keep_id not in ENTRIES:
            skipped.append("Một nhóm không còn trong kết quả quét; hãy quét lại.")
            continue
        keeper = ENTRIES[keep_id]["path"]
        try:
            kst = os.lstat(keeper)
            khash = hash_file(keeper)
        except OSError as e:
            skipped.append(f"{os.path.basename(keeper)}: {e}")
            continue
        for mid in members:
            if mid == keep_id or mid not in ENTRIES:
                continue
            p = ENTRIES[mid]["path"]
            name = os.path.basename(p)
            try:
                st = os.lstat(p)
            except OSError:
                skipped.append(f"{name}: không còn trên máy")
                continue
            if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
                skipped.append(f"{name}: không phải tệp thường")
                continue
            if st.st_dev != kst.st_dev:
                skipped.append(f"{name}: nằm ở ổ khác với bản giữ lại")
                continue
            if st.st_ino == kst.st_ino:
                continue  # đã dùng chung dữ liệu
            if st.st_size != kst.st_size or p in kept or keeper in kept:
                skipped.append(f"{name}: " + ("đang trong danh sách Luôn giữ" if p in kept else "dung lượng đã đổi"))
                continue
            try:
                if hash_file(p) != khash:
                    skipped.append(f"{name}: nội dung đã thay đổi, không còn trùng")
                    continue
            except OSError as e:
                skipped.append(f"{name}: {e}")
                continue
            tmp = p + CLONE_SUFFIX
            try:
                if os.path.lexists(tmp):
                    os.remove(tmp)
                if not clone_file(keeper, tmp):
                    skipped.append(f"{name}: máy không tạo được bản clone")
                    continue
                shutil.copystat(p, tmp)
                os.replace(tmp, p)
            except OSError as e:
                skipped.append(f"{name}: {e}")
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                continue
            done += 1
            freed_est += st.st_size
    real = None
    if before is not None and done:
        try:
            real = shutil.disk_usage(vol).free - before
        except OSError:
            real = None
    if done:
        log_history([{"t": int(time.time()), "label": f"Gộp {done} bản trùng bằng clone APFS", "size": freed_est,
                      "mode": "clone", "kind": "clone", "src": "clone", "batch": uuid.uuid4().hex[:12]}])
    return {"ok": done > 0, "done": done, "freed": freed_est, "real": real, "skipped": skipped[:20],
            "error": "" if done else "Không gộp được bản nào."}


# ---- chuyển sang ổ ngoài / nén
def external_volumes():
    out = []
    try:
        boot = os.stat("/").st_dev
    except OSError:
        boot = None
    for n in listdir("/Volumes"):
        p = os.path.join("/Volumes", n)
        try:
            if os.path.islink(p) or not os.path.isdir(p) or os.stat(p).st_dev == boot:
                continue
            u = shutil.disk_usage(p)
        except OSError:
            continue
        out.append({"name": n, "path": p, "free": u.free, "total": u.total, "writable": os.access(p, os.W_OK),
                    "fs": fs_type(p)})
    out.sort(key=lambda v: -v["free"])
    return out


def expand(p):
    p = (p or "").strip()
    if p.startswith("~"):
        p = HOME + p[1:]
    return os.path.realpath(p) if p else ""


def movable(path):
    """(được phép?, lý do) — chặn những chỗ chuyển đi sẽ làm hỏng máy hoặc hỏng app."""
    p = os.path.realpath(path)
    if not p.startswith(HOME + os.sep):
        return False, "Chỉ chuyển được thứ nằm trong thư mục nhà của bạn."
    if not os.path.exists(p):
        return False, "Không còn trên máy."
    if os.path.islink(path):
        return False, "Đây đã là một liên kết."
    if p.endswith(".app"):
        return False, "Đừng chuyển ứng dụng: macOS sẽ không mở được. Hãy gỡ nó ở tab Công cụ nếu không dùng."
    rel = p[len(HOME) + 1:]
    top = rel.split(os.sep)[0]
    if p in (DATA_DIR, TRASH) or p.startswith(DATA_DIR + os.sep) or p.startswith(TRASH + os.sep):
        return False, "Đây là dữ liệu của Spotless Mac hoặc Thùng rác."
    if rel.startswith("Library/") and not rel.startswith(("Library/Caches/", "Library/Developer/", "Library/Android/")):
        return False, ("Thư mục trong ~/Library là dữ liệu app đang chạy; chuyển đi dễ làm app lỗi. "
                       "Chỉ nên chuyển dữ liệu của bạn, hoặc Library/Caches, Library/Developer, Library/Android.")
    if top in ("Library",) and rel == top:
        return False, "Không chuyển cả thư mục Library."
    if p.endswith((".photoslibrary", ".tvlibrary", ".musiclibrary")) or "/Mobile Documents" in p or "/CloudStorage/" in p:
        return False, "Thư viện Ảnh/Nhạc và thư mục đám mây phải chuyển bằng chính app của chúng."
    return True, ""


def copy_tree(src, dst):
    """Chép nguyên vẹn (ditto giữ cả metadata và resource fork của macOS)."""
    cmd = ["ditto", src, dst] if shutil.which("ditto") else ["cp", "-a", src, dst]
    return run(cmd, 7200)


def count_bytes(path):
    n, b = 0, 0
    if os.path.isfile(path) and not os.path.islink(path):
        return 1, os.lstat(path).st_size
    for root, dirs, files in os.walk(path, followlinks=False):
        for f in files:
            n += 1
            try:
                b += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return n, b


def moved_list():
    c = load_cfg().get("moved")
    return [x for x in c if isinstance(x, dict)] if isinstance(c, list) else []


def _moved_save(rows):
    c = load_cfg()
    c["moved"] = rows[-200:]
    save_cfg(c)


def move_out(path, dest_root, step=None):
    """Chuyển một thư mục sang ổ khác rồi để lại liên kết ở chỗ cũ."""
    step = step or (lambda *_: None)
    path = expand(path)
    ok, why = movable(path)
    if not ok:
        return {"ok": False, "error": why}
    src = path
    if not dest_root or not os.path.isdir(dest_root) or not os.access(dest_root, os.W_OK):
        return {"ok": False, "error": "Ổ đích không ghi được. Hãy cắm ổ và chọn lại."}
    if os.path.realpath(dest_root).startswith(HOME + os.sep) or mount_of(dest_root) == mount_of(src):
        return {"ok": False, "error": "Ổ đích phải là một ổ khác, nếu không thì không lấy lại được chỗ nào."}
    rel = src[len(HOME) + 1:]
    dest = os.path.join(dest_root, MOVE_FOLDER, rel)
    if os.path.lexists(dest):
        return {"ok": False, "error": f"Ổ đích đã có sẵn “{home_short(dest)}”. Hãy đổi tên hoặc xóa nó trước."}
    step("Đang đo dung lượng…")
    n_src, b_src = count_bytes(src)
    try:
        if shutil.disk_usage(dest_root).free < b_src * 1.03 + 50 * MB:
            return {"ok": False, "error": "Ổ đích không đủ chỗ."}
    except OSError:
        pass
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    step(f"Đang chép {hd(b_src)} sang {os.path.basename(dest_root)}…")
    r = copy_tree(src, dest)
    if not r or r.returncode != 0:
        shutil.rmtree(dest, ignore_errors=True)
        return {"ok": False, "error": "Chép không thành công: " + ((r.stderr or "").strip()[:200] if r else "quá thời gian")}
    step("Đang kiểm tra bản chép…")
    n_dst, b_dst = count_bytes(dest)
    if n_dst != n_src or abs(b_dst - b_src) > max(4096, b_src * 0.001):
        shutil.rmtree(dest, ignore_errors=True)
        return {"ok": False, "error": f"Bản chép không khớp ({n_dst}/{n_src} tệp). Không đụng gì tới bản gốc."}
    step("Đang dọn bản gốc và tạo liên kết…")
    MOVED.clear()
    try:
        trashed = move_to_trash(src)
    except OSError as e:
        return {"ok": False, "error": f"Không chuyển được bản gốc vào Thùng rác: {e}. Bản chép vẫn nằm ở ổ đích."}
    pairs = [list(x) for x in MOVED]
    MOVED.clear()
    try:
        os.symlink(dest, src)
    except OSError as e:
        return {"ok": False, "error": f"Đã chép xong nhưng không tạo được liên kết: {e}. Bản gốc đang ở Thùng rác."}
    rows = moved_list()
    rows.append({"src": src, "dest": dest, "t": int(time.time()), "size": b_src, "n": n_src, "trash": trashed})
    _moved_save(rows)
    log_history([{"t": int(time.time()), "label": f"Chuyển {os.path.basename(src)} sang {os.path.basename(dest_root)}",
                  "size": b_src, "path": home_short(src), "mode": "trash", "kind": "moveout", "src": "moveout",
                  "batch": uuid.uuid4().hex[:12], "moved": pairs}])
    forget_path(src)
    return {"ok": True, "dest": dest, "size": b_src, "n": n_src,
            "note": "Bản gốc đang nằm trong Thùng rác — dọn Thùng rác thì mới thực sự lấy lại dung lượng."}


def move_back(src):
    """Đưa thư mục đã chuyển về lại ổ trong máy."""
    rows = moved_list()
    row = next((r for r in rows if r.get("src") == src), None)
    if not row:
        return {"ok": False, "error": "Không có ghi nhận về mục này."}
    dest = row["dest"]
    if not os.path.exists(dest):
        return {"ok": False, "error": "Không thấy bản ở ổ ngoài. Hãy cắm ổ rồi thử lại."}
    if os.path.lexists(src) and not os.path.islink(src):
        return {"ok": False, "error": "Chỗ cũ đã có thứ khác, không ghi đè."}
    try:
        if shutil.disk_usage(HOME).free < (row.get("size") or 0) * 1.03 + 50 * MB:
            return {"ok": False, "error": "Ổ trong máy không đủ chỗ để đưa về."}
    except OSError:
        pass
    tmp = src + ".donmac-back"
    r = copy_tree(dest, tmp)
    if not r or r.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        return {"ok": False, "error": "Chép về không thành công."}
    try:
        if os.path.islink(src):
            os.remove(src)
        os.replace(tmp, src)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    shutil.rmtree(dest, ignore_errors=True)
    _moved_save([r2 for r2 in rows if r2.get("src") != src])
    return {"ok": True, "note": "Đã đưa về máy và xóa bản trên ổ ngoài."}


def compress_estimate(path, sample=40):
    """Ước tính nén được bao nhiêu, bằng cách thử nén một ít tệp thật."""
    import zlib
    raw = comp = 0
    files = []
    if os.path.isfile(path):
        files = [path]
    else:
        for root, dirs, fs in os.walk(path, followlinks=False):
            for f in fs:
                files.append(os.path.join(root, f))
                if len(files) >= 400:
                    break
            if len(files) >= 400:
                break
    step = max(1, len(files) // sample)
    for p in files[::step][:sample]:
        try:
            with open(p, "rb") as f:
                b = f.read(1024 * 1024)
        except OSError:
            continue
        if not b:
            continue
        raw += len(b)
        comp += len(zlib.compress(b, 6))
    ratio = (comp / raw) if raw else 1.0
    n, total = count_bytes(path)
    return {"ratio": round(ratio, 3), "n": n, "size": total, "est": int(total * ratio),
            "save": int(total * (1 - ratio)), "sampled": raw}


def archive_list():
    c = load_cfg().get("archives")
    return [x for x in c if isinstance(x, dict)] if isinstance(c, list) else []


def compress_dir(path, dest_root=None, step=None):
    """Nén một thư mục thành .tar.gz rồi chuyển bản gốc vào Thùng rác."""
    step = step or (lambda *_: None)
    path = expand(path)
    ok, why = movable(path)
    if not ok:
        return {"ok": False, "error": why}
    src = path
    if not os.path.isdir(src):
        return {"ok": False, "error": "Chỉ nén được thư mục."}
    parent, name = os.path.dirname(src), os.path.basename(src)
    out_dir = dest_root if (dest_root and os.path.isdir(dest_root) and os.access(dest_root, os.W_OK)) else parent
    if out_dir != parent:
        out_dir = os.path.join(out_dir, MOVE_FOLDER)
        os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, name + ".tar.gz")
    if os.path.lexists(out):
        return {"ok": False, "error": f"Đã có sẵn {home_short(out)}."}
    n_src, b_src = count_bytes(src)
    step(f"Đang nén {n_src} tệp ({hd(b_src)})…")
    r = run(["tar", "-czf", out, "-C", parent, name], 7200)
    if not r or r.returncode != 0:
        try:
            os.remove(out)
        except OSError:
            pass
        return {"ok": False, "error": "Nén không thành công: " + ((r.stderr or "").strip()[:200] if r else "quá thời gian")}
    step("Đang kiểm tra tệp nén…")
    t = run(["tar", "-tzf", out], 3600)
    if not t or t.returncode != 0:
        try:
            os.remove(out)
        except OSError:
            pass
        return {"ok": False, "error": "Tệp nén đọc lại không được; đã bỏ và giữ nguyên bản gốc."}
    n_in = sum(1 for ln in t.stdout.splitlines() if ln and not ln.endswith("/"))
    if n_in < n_src:
        try:
            os.remove(out)
        except OSError:
            pass
        return {"ok": False, "error": f"Tệp nén chỉ có {n_in}/{n_src} tệp. Không đụng gì tới bản gốc."}
    csize = os.path.getsize(out)
    MOVED.clear()
    try:
        move_to_trash(src)
    except OSError as e:
        return {"ok": False, "error": f"Không chuyển được bản gốc vào Thùng rác: {e}. Tệp nén vẫn ở {home_short(out)}."}
    pairs = [list(x) for x in MOVED]
    MOVED.clear()
    rows = archive_list()
    rows.append({"src": src, "archive": out, "t": int(time.time()), "size": b_src, "csize": csize, "n": n_src})
    c = load_cfg()
    c["archives"] = rows[-200:]
    save_cfg(c)
    log_history([{"t": int(time.time()), "label": f"Nén {name}", "size": b_src - csize, "path": home_short(src),
                  "mode": "trash", "kind": "compress", "src": "compress", "batch": uuid.uuid4().hex[:12],
                  "moved": pairs}])
    forget_path(src)
    return {"ok": True, "archive": out, "size": b_src, "csize": csize, "save": b_src - csize,
            "note": "Bản gốc đang nằm trong Thùng rác — dọn Thùng rác thì mới thực sự lấy lại dung lượng."}


def extract_archive(src):
    row = next((r for r in archive_list() if r.get("src") == src), None)
    if not row or not os.path.exists(row.get("archive", "")):
        return {"ok": False, "error": "Không thấy tệp nén. Nếu nó ở ổ ngoài thì hãy cắm ổ."}
    if os.path.lexists(src):
        return {"ok": False, "error": "Chỗ cũ đã có thứ khác, không ghi đè."}
    parent = os.path.dirname(src)
    os.makedirs(parent, exist_ok=True)
    r = run(["tar", "-xzf", row["archive"], "-C", parent], 7200)
    if not r or r.returncode != 0 or not os.path.exists(src):
        return {"ok": False, "error": "Giải nén không thành công."}
    try:
        os.remove(row["archive"])
    except OSError:
        pass
    c = load_cfg()
    c["archives"] = [x for x in archive_list() if x.get("src") != src]
    save_cfg(c)
    return {"ok": True, "note": "Đã giải nén về chỗ cũ và xóa tệp nén."}


# ---- bản đồ dung lượng
TREE_CACHE = {}
TREE_TTL = 600


def tree_children(path, limit=80):
    """Các mục con của một thư mục kèm dung lượng, để vẽ bản đồ."""
    path = os.path.realpath(path or HOME)
    if not path.startswith(HOME) and path != "/" and not path.startswith("/Volumes/"):
        path = HOME
    hit = TREE_CACHE.get(path)
    if hit and time.time() - hit[0] < TREE_TTL:
        return hit[1]
    if not os.path.isdir(path):
        return {"path": path, "children": [], "total": 0, "error": "Không mở được thư mục này."}
    kids, files, denied = [], 0, 0
    for n in listdir(path):
        p = os.path.join(path, n)
        try:
            st = os.lstat(p)
        except OSError:
            denied += 1
            continue
        if stat.S_ISLNK(st.st_mode):
            continue
        if stat.S_ISDIR(st.st_mode):
            kids.append({"name": n, "path": p, "dir": True, "size": 0, "mtime": st.st_mtime})
        else:
            files += 1
            kids.append({"name": n, "path": p, "dir": False, "size": st.st_size, "mtime": st.st_mtime})
    dirs = [k for k in kids if k["dir"]]
    if dirs:
        sizes = du_many([k["path"] for k in dirs])
        for k, s in zip(dirs, sizes):
            k["size"] = s
    kids.sort(key=lambda k: -(k["size"] or 0))
    total = sum(k["size"] or 0 for k in kids)
    shown = kids[:limit]
    rest = total - sum(k["size"] or 0 for k in shown)
    res = {"path": path, "short": home_short(path), "children": shown, "total": total, "files": files,
           "denied": denied, "rest": rest, "more": max(0, len(kids) - len(shown)),
           "parent": os.path.dirname(path) if path not in ("/", HOME) else (HOME if path != HOME else ""),
           "root": HOME}
    TREE_CACHE[path] = (time.time(), res)
    return res


# ---- dung lượng có thể giải phóng
def reclaimable():
    try:
        u = shutil.disk_usage(HOME)
    except OSError:
        return {"error": "Không đọc được dung lượng ổ."}
    snaps = []
    r = run(["tmutil", "listlocalsnapshots", "/"], 20)
    if r and r.returncode == 0:
        snaps = [ln.strip() for ln in r.stdout.splitlines() if "com.apple.TimeMachine" in ln]
    trash = du(TRASH) if os.path.isdir(TRASH) else 0
    with LOCK:
        items = list(STATE["items"])
        scanned = STATE["scanned_at"]
    by = {}
    for i in items:
        if i.get("size"):
            by.setdefault(i["risk"], 0)
            by[i["risk"]] += i["size"]
    safe = by.get("safe", 0)
    rows = [{"k": "trash", "title": "Thùng rác", "size": trash, "now": True,
             "note": "Dọn Thùng rác là lấy lại ngay. Kiểm tra lại trước khi dọn vì không khôi phục được nữa."},
            {"k": "safe", "title": "Các mục “An toàn” trong lần quét gần nhất", "size": safe, "now": True,
             "note": "Bộ nhớ đệm, log, tệp cài đặt đã dùng xong… Máy tự tạo lại khi cần."},
            {"k": "review", "title": "Các mục “Xem lại”", "size": by.get("review", 0), "now": False,
             "note": "Cần bạn xem qua trước khi xóa."},
            {"k": "snap", "title": f"Ảnh chụp Time Machine trên máy ({len(snaps)})", "size": None, "now": False,
             "note": "macOS tự xóa khi ổ sắp đầy nên thường không cần đụng tới. Nó cũng là lý do Finder báo còn trống "
                     "nhiều hơn con số thật."}]
    return {"free": u.free, "total": u.total, "used": u.used, "trash": trash, "safe": safe,
            "snaps": len(snaps), "rows": rows, "scanned": scanned,
            "quick": trash + safe,
            "note": "Finder và Spotless Mac có thể báo hai con số trống khác nhau: Finder cộng thêm phần “có thể giải phóng” "
                    "(ảnh chụp Time Machine, bộ nhớ đệm iCloud) mà macOS sẽ tự dọn khi cần. Con số ở đây là chỗ trống thật."}

# ---- việc chạy nền có tiến độ (chuyển ổ, nén: mất vài phút)
JOB = {"running": False, "step": "", "kind": "", "target": "", "result": None, "at": None}


def start_job(kind, fn, *a):
    with LOCK:
        if JOB["running"]:
            return {"ok": False, "error": "Đang có một việc khác chạy; chờ nó xong đã."}
        JOB.update(running=True, step="Đang chuẩn bị…", kind=kind, target=a[0] if a else "", result=None,
                   at=time.time())

    def step(m):
        with LOCK:
            JOB["step"] = m

    def work():
        try:
            res = fn(*a, step=step)
        except Exception as e:
            res = {"ok": False, "error": str(e)}
        with LOCK:
            JOB.update(running=False, step="", result=res)
        if res.get("ok"):
            TREE_CACHE.clear()

    threading.Thread(target=work, daemon=True).start()
    return {"ok": True}


# ------------------------------------------------------------------ 008: kết thúc phiên làm việc
# (mẫu khớp trong tên + tham số dòng lệnh, nhóm, tên hiển thị, đây là gì, vì sao còn chạy, cách dừng)
SESSION_RULES = [
    (r"qemu-system|/emulator/emulator|emulator64|/Emulator\.app", "vm", "Máy ảo Android (Emulator)",
     "Điện thoại Android ảo do Android Studio mở.",
     "Thoát Android Studio KHÔNG tắt máy ảo: nó là tiến trình riêng, vẫn chạy cả hệ điều hành Android bên trong.",
     "Tắt hẳn. Lần sau mở lại mất 10–30 giây nhờ Quick Boot."),
    (r"com\.apple\.CoreSimulator|launchd_sim|SimulatorTrampoline|/Simulator\.app", "vm", "Simulator của Xcode",
     "iPhone/iPad ảo của Xcode.", "Simulator vẫn chạy nền sau khi bạn đóng Xcode.",
     "Tắt hẳn; dữ liệu trong simulator vẫn còn."),
    (r"com\.apple\.Virtualization\.VirtualMachine|\bvfkit\b|UTM|VirtualBoxVM|vmware-vmx|prl_vm_app", "vm", "Máy ảo",
     "Máy ảo đang chạy.", "Máy ảo chiếm RAM cố định kể cả khi bạn không dùng tới.",
     "Tắt trong app quản lý nó, hoặc buộc dừng ở đây."),
    (r"OrbStack|dockerd|com\.docker\.|docker-desktop|colima", "vm", "Docker / OrbStack",
     "Máy ảo Linux chạy container.", "Nó tự khởi động cùng máy và ở lại suốt phiên làm việc.",
     "Dừng container rồi thoát app."),
    (r"GradleDaemon|org\.gradle\.launcher\.daemon|gradle-launcher", "build", "Gradle daemon",
     "Tiến trình Java mà Gradle giữ lại để lần build sau nhanh hơn.",
     "Gradle cố tình giữ daemon sống 3 giờ sau khi build xong, kể cả khi đã thoát IDE.",
     "Dừng an toàn: lần build sau chỉ chậm hơn vài giây. Lệnh tương đương: ./gradlew --stop"),
    (r"KotlinCompileDaemon|kotlin-daemon", "build", "Kotlin compile daemon",
     "Trình biên dịch Kotlin giữ sẵn trong bộ nhớ.", "Cũng sống lâu sau khi build xong.",
     "Dừng an toàn, tự bật lại khi cần."),
    (r"SourceKitService|XCBBuildService|swift-frontend", "build", "Dịch vụ nền của Xcode",
     "Phân tích mã Swift và build.", "Còn lại sau khi đóng Xcode.", "Dừng an toàn."),
    (r"\bnode\b.*(vite|webpack|next|nuxt|react-scripts|nodemon|metro|expo|ng serve|turbopack|watchman)", "build",
     "Máy chủ dev (Node)", "Dev server hoặc trình theo dõi tệp của dự án web.",
     "Nó chạy trong terminal, đóng cửa sổ IDE không tắt nó.", "Dừng an toàn: chạy lại bằng npm run dev."),
    (r"\bdart\b|flutter_tools|\bjava\b.*(Metals|bsp)", "build", "Công cụ build khác",
     "Tiến trình build hoặc phân tích mã của dự án.", "Còn sót sau phiên làm việc.", "Dừng an toàn."),
    (r"(^|/)(esbuild|tsserver|typescript-language-server|pyright|rust-analyzer|gopls|clangd|jdtls)", "build",
     "Language server", "Trình gợi ý mã của trình soạn thảo.", "Còn chạy sau khi đóng cửa sổ dự án.",
     "Dừng an toàn, trình soạn thảo tự mở lại khi cần."),
]
SESSION_CATS = {
    "stuck": ("Tiến trình bị kẹt", "Đang đốt CPU vô ích — làm nóng máy và hao pin nhiều nhất."),
    "vm": ("Máy ảo còn chạy", "Chiếm RAM cố định và giữ CPU bận kể cả khi bạn không nhìn tới."),
    "build": ("Công cụ build còn sót", "Daemon và dev server sống lâu hơn phiên làm việc của bạn."),
    "orphan": ("Tiến trình mồ côi", "App chính đã thoát nhưng tiến trình con vẫn còn."),
    "idle": ("App nặng đang rảnh", "Vẫn mở nhưng không dùng tới; đóng đi để máy nhẹ và mát hơn."),
}
CAT_ORDER = ["stuck", "vm", "build", "orphan", "idle"]


def proc_args(text=None):
    out = {}
    for ln in (text if text is not None else ps_text("pid=,args=")).splitlines():
        p = ln.strip().split(None, 1)
        if len(p) == 2 and p[0].isdigit():
            out[int(p[0])] = p[1]
    return out


def _match_rule(hay):
    for pat, cat, label, what, why, how in SESSION_RULES:
        if re.search(pat, hay, re.I):
            return cat, label, what, why, how
    return None


def session_scan(groups=None, args_text=None, mem=None, docker_n=None):
    """Tìm những gì còn sót lại sau một phiên làm việc: máy ảo, daemon build, tiến trình mồ côi, tiến trình kẹt."""
    mem = mem if mem is not None else mem_summary()
    groups = groups if groups is not None else proc_snapshot(mem=mem)
    args = proc_args(args_text)
    items, seen = [], set()
    for g in groups:
        if g.get("self"):
            continue
        procs = [p for p in g["procs"] if p.get("killable")]
        stuck = [p for p in g["procs"] if any(f["lv"] == "bad" for f in p["flags"]) and p.get("killable")]
        if stuck:
            for p in stuck:
                items.append({"key": f"p:{p['pid']}", "cat": "stuck", "label": p["name"],
                              "owner": p.get("owner") or g["label"], "procs": [[p["pid"], p["name"]]],
                              "mem": p["mem"], "cpu": p["cpu"], "quit": "",
                              "what": "Bộ thu báo cáo sự cố của app dùng lõi Chromium/Electron.",
                              "why": f"Đang dùng {p['cpu']:.0f}% CPU dù lẽ ra gần như 0%: nó bị kẹt vòng lặp.",
                              "how": "Buộc dừng an toàn — app chủ vẫn chạy bình thường.", "on": True})
                seen.add(p["pid"])
        hay = " ".join(filter(None, [g["label"], g.get("bid") or ""]
                             + [p["name"] for p in g["procs"]]
                             + [args.get(p["pid"], "") for p in g["procs"]]))
        hit = _match_rule(hay)
        pids = [p["pid"] for p in procs if p["pid"] not in seen]
        if g["system"] and not hit:
            continue
        bundle = g.get("bundle")
        main_alive = (not bundle) or any(p["path"].startswith(bundle + "/Contents/MacOS/") for p in g["procs"])
        if hit and pids:
            cat, label, what, why, how = hit
            items.append({"key": g["key"], "cat": cat, "label": label if label not in g["label"] else g["label"],
                          "owner": g["label"] if label != g["label"] else "",
                          "procs": [[p["pid"], p["name"]] for p in g["procs"] if p["pid"] in pids],
                          "mem": g["mem"], "cpu": g["cpu"],
                          "quit": g["bundle"] if g.get("can_quit") and main_alive else "",
                          "what": what, "why": why, "how": how, "on": True})
            seen.update(pids)
        elif bundle and not main_alive and pids and not g["system"]:
            items.append({"key": g["key"], "cat": "orphan", "label": g["label"], "owner": "",
                          "procs": [[p["pid"], p["name"]] for p in g["procs"] if p["pid"] in pids], "mem": g["mem"],
                          "cpu": g["cpu"], "quit": "",
                          "what": f"Tiến trình con của {g['label']}.",
                          "why": "Bạn đã thoát app nhưng các tiến trình này vẫn còn, vẫn giữ RAM.",
                          "how": "Buộc dừng an toàn: app chính không còn chạy nữa.", "on": True})
            seen.update(pids)
        elif g.get("can_quit") and main_alive and g["mem"] >= GB and g.get("idle") and not g["system"]:
            items.append({"key": g["key"], "cat": "idle", "label": g["label"], "owner": "",
                          "procs": [], "mem": g["mem"], "cpu": g["cpu"], "quit": g["bundle"],
                          "what": f"Ứng dụng {g['label']} đang mở.",
                          "why": f"Giữ {hd(g['mem'])} RAM nhưng gần như không dùng CPU — có vẻ bạn đã xong việc với nó.",
                          "how": "Thoát như bấm ⌘Q: app sẽ hỏi lưu nếu còn tài liệu chưa lưu.", "on": False})
    if docker_n is None:
        docker_n = 0
        if shutil.which("docker"):
            r = run(["docker", "ps", "-q"], 30)
            docker_n = len([x for x in (r.stdout.splitlines() if r and r.returncode == 0 else []) if x.strip()])
    if docker_n:
        items.append({"key": "cmd:docker", "cat": "vm", "label": f"{docker_n} container Docker đang chạy",
                      "owner": "", "procs": [], "mem": 0, "cpu": 0, "quit": "", "cmd": True,
                      "what": "Container trong máy ảo Docker/OrbStack.",
                      "why": "Container chạy tiếp cho tới khi bạn dừng, kể cả khi đã đóng terminal.",
                      "how": "Dừng bằng docker stop; dữ liệu trong volume vẫn còn.", "on": True})
    order = {c: i for i, c in enumerate(CAT_ORDER)}
    items.sort(key=lambda x: (order.get(x["cat"], 9), -(x["cpu"] or 0), -(x["mem"] or 0)))
    picked = [x for x in items if x["on"]]
    return {"items": items, "mem": mem, "cats": SESSION_CATS,
            "free_mem": sum(x["mem"] for x in picked), "free_cpu": round(sum(x["cpu"] for x in picked), 1),
            "n_on": len(picked), "ncpu": os.cpu_count() or 1, "t": time.time()}


def end_session(keys, step=None):
    """Dừng những gì người dùng đã chọn, rồi đo lại RAM để biết thực sự giải phóng được bao nhiêu."""
    step = step or (lambda *_: None)
    keys = [k for k in (keys or []) if isinstance(k, str)][:80]
    if not keys:
        return {"ok": False, "error": "Chưa chọn mục nào."}
    before = (mem_summary() or {}).get("used")
    scan = session_scan()
    by = {x["key"]: x for x in scan["items"]}
    done, failed = [], []
    for k in keys:
        it = by.get(k)
        if not it:
            failed.append(f"{k}: không còn trong danh sách, có thể đã tự tắt")
            continue
        name = it["label"]
        step(f"Đang dừng {name}…")
        if it.get("cmd"):
            r = run(["sh", "-c", "docker stop $(docker ps -q)"], 180)
            (done if (r and r.returncode == 0) else failed).append(name if (r and r.returncode == 0)
                                                                   else f"{name}: không dừng được")
            continue
        if it["quit"]:
            res = app_quit(it["quit"])
            if res.get("ok"):
                done.append(name)
                continue
            failed.append(f"{name}: {res.get('error', 'không thoát được')}")
            continue
        okn = 0
        for pid, nm in it.get("procs") or []:
            if proc_kill(pid, nm).get("ok"):
                okn += 1
        if okn:
            done.append(name + (f" ({okn} tiến trình)" if okn > 1 else ""))
        else:
            failed.append(f"{name}: không dừng được")
    step("Đang đo lại bộ nhớ…")
    time.sleep(2.5)
    after = (mem_summary() or {}).get("used")
    freed = (before - after) if (before and after and before > after) else 0
    if done:
        watch_log("session", f"Kết thúc phiên: đã dừng {len(done)} mục ({', '.join(done[:6])})"
                             + (f", giải phóng {hd(freed)} RAM" if freed else ""))
    return {"ok": bool(done), "done": done, "failed": failed[:12], "freed": freed,
            "error": "" if done else "Không dừng được mục nào."}


# ------------------------------------------------------------------ web
class Handler(BaseHTTPRequestHandler):
    server_version = "DonMac/" + VERSION

    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def _query(self):
        from urllib.parse import parse_qs, urlsplit
        return {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}

    def _send_file(self, fp, ctype):
        try:
            total = os.path.getsize(fp)
            f = open(fp, "rb")
        except OSError:
            return self._json({"error": "not found"}, 404)
        with f:
            start, end, code = 0, total - 1, 200
            m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if m and total:
                a, b = m.group(1), m.group(2)
                if a:
                    start, end = int(a), (int(b) if b else total - 1)
                elif b:
                    start, end = max(0, total - int(b)), total - 1
                end = min(end, total - 1)
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{total}")
                    self.end_headers()
                    return
                code = 206
            length = max(0, end - start + 1) if total else 0
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "private, max-age=300")
            self.send_header("X-Content-Type-Options", "nosniff")
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.end_headers()
            f.seek(start)
            left = length
            try:
                while left > 0:
                    chunk = f.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _authed(self):
        return secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            page = PAGE.replace("__TOKEN__", TOKEN).replace("__VERSION__", VERSION).replace(
                "__CATS__", json.dumps([{"id": c, "title": t, "desc": d} for c, t, d in CATEGORIES], ensure_ascii=False))
            self._send(200, page, "text/html; charset=utf-8")
        elif self.path == "/api/status":
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            LAST_PING[0] = time.time()
            self._json(status())
        elif self.path.startswith("/api/tab?"):
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            name = self._query().get("name", "")
            if name not in TABS:
                return self._json({"error": "not found"}, 404)
            with LOCK:
                self._json({"running": STATE["running"], "scanned": STATE["scanned_at"] is not None,
                            "entries": TABS[name]})
        elif self.path.startswith("/api/toolres?"):
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            name = self._query().get("name", "")
            if name not in TOOLS:
                return self._json({"error": "not found"}, 404)
            with LOCK:
                self._json(dict(TOOLS[name], fda=has_fda()))
        elif self.path == "/api/machine":
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            self._json({"machine": machine_info(), "security": security_info(), "startup": startup_items()})
        elif self.path.split("?")[0] in ("/api/power", "/api/checks", "/api/startup", "/api/watch", "/api/thermal", "/api/net",
                           "/api/privacy", "/api/undo") or self.path.startswith("/api/trends"):
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            if self.path.startswith("/api/power"):
                return self._json(power_page(self._query().get("light") == "1"))
            if self.path == "/api/checks":
                return self._json({"checks": opt_checks()})
            if self.path == "/api/startup":
                return self._json(startup_manage())
            if self.path == "/api/watch":
                return self._json(watch_get())
            if self.path == "/api/thermal":
                return self._json(thermal())
            if self.path == "/api/net":
                return self._json(net_apps())
            if self.path == "/api/privacy":
                return self._json(privacy())
            if self.path == "/api/undo":
                return self._json({"batches": undo_list()})
            try:
                days = int(self._query().get("days", "7"))
            except ValueError:
                days = 7
            return self._json(trends(max(1, min(days, 60))))
        elif self.path == "/api/session":
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            self._json(session_scan())
        elif self.path == "/api/reclaim":
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            self._json(reclaimable())
        elif self.path == "/api/space":
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            with LOCK:
                job = dict(JOB)
            self._json({"volumes": external_volumes(), "moved": moved_list(), "archives": archive_list(), "job": job})
        elif self.path == "/api/job":
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            with LOCK:
                self._json(dict(JOB))
        elif self.path.startswith("/api/tree"):
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            self._json(tree_children(expand(self._query().get("path") or HOME)))
        elif self.path == "/api/activity":
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            self._json(activity())
        elif self.path == "/api/settings":
            if not self._authed():
                return self._json({"error": "forbidden"}, 403)
            self._json({"schedule": schedule_get(), "kept": [{"path": p, "short": home_short(p)} for p in kept_paths()],
                        "history": read_history(300), "darwin": sys.platform == "darwin", "version": VERSION})
        elif self.path.startswith("/api/file?") or self.path.startswith("/api/thumb?"):
            q = self._query()
            if not secrets.compare_digest(q.get("t", ""), TOKEN):
                return self._json({"error": "forbidden"}, 403)
            e = ENTRIES.get(q.get("id", ""))
            if not e or e["is_dir"]:
                return self._json({"error": "not found"}, 404)
            if self.path.startswith("/api/thumb?"):
                t = thumb_for(e, 512 if q.get("s") == "512" else 1024)
                if not t:
                    return self._json({"error": "no thumbnail"}, 404)
                return self._send_file(t, "image/png")
            if not os.path.isfile(e["path"]):
                return self._json({"error": "not found"}, 404)
            ext = os.path.splitext(e["path"])[1].lower()
            ctype = {".heic": "image/heic", ".heif": "image/heif", ".m4a": "audio/mp4", ".mov": "video/quicktime",
                     ".flac": "audio/flac", ".webp": "image/webp", ".avif": "image/avif", ".md": "text/plain"}.get(ext) \
                or mimetypes.guess_type(e["path"])[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("image/svg+xml", "text/html", "application/xhtml+xml"):
                ctype = "text/plain; charset=utf-8"  # không để file HTML/SVG chạy script trong app
            self._send_file(e["path"], ctype)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        path, _, query = self.path.partition("?")
        if path == "/api/bye":  # sendBeacon khi đóng tab: không gửi được header nên dùng query
            if secrets.compare_digest(query, "t=" + TOKEN):
                BYE_AT[0] = time.time()
            return self._json({"ok": True})
        if not self._authed():
            return self._json({"error": "forbidden"}, 403)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._json({"error": "bad request"}, 400)
        LAST_PING[0] = time.time()
        if path == "/api/ping":
            self._json({"ok": True})
        elif path == "/api/scan":
            start_scan()
            self._json({"ok": True})
        elif path == "/api/delete":
            mode = "permanent" if body.get("mode") == "permanent" else "trash"
            self._json({"results": do_delete(list(body.get("ids", [])), mode)})
        elif path == "/api/reveal":
            it = item_by_id(body.get("id"))
            if it and it.get("path") and os.path.lexists(it["path"]):
                run(["open", "-R", it["path"]], 10)
            self._json({"ok": True})
        elif path == "/api/tool":
            self._json({"ok": start_tool(str(body.get("name", "")))})
        elif path == "/api/keep":
            paths = []
            for i in body.get("ids", []):
                it = item_by_id(i)
                if it and it.get("path"):
                    paths.append(it["path"])
            self._json({"ok": True, "n": keep_set(paths, True)})
        elif path == "/api/unkeep":
            cur = set(kept_paths())
            self._json({"ok": True, "n": keep_set([p for p in body.get("paths", []) if p in cur], False)})
        elif path == "/api/schedule":
            self._json(schedule_set(bool(body.get("enabled")), body.get("min_mb", 200), body.get("weekday", 0),
                                    body.get("hour", 10)))
        elif path == "/api/history_clear":
            clear_history()
            self._json({"ok": True})
        elif path == "/api/browse":
            res = browse(body.get("id"))
            if res is None:
                return self._json({"error": "not found"}, 404)
            self._json(res)
        elif path == "/api/text":
            e = ENTRIES.get(body.get("id"))
            if not e or e["is_dir"] or not os.path.isfile(e["path"]):
                return self._json({"error": "not found"}, 404)
            self._json(read_text(e))
        elif path == "/api/quicklook":
            e = ENTRIES.get(body.get("id"))
            self._json({"ok": bool(e) and quicklook(e)})
        elif path == "/api/open_fda":
            run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"], 10)
            self._json({"ok": True})
        elif path == "/api/reveal_app":
            if bundle_path():
                run(["open", "-R", bundle_path()], 10)
            self._json({"ok": True})
        elif path == "/api/proc_kill":
            self._json(proc_kill(body.get("pid"), str(body.get("name", "")), bool(body.get("force"))))
        elif path == "/api/app_quit":
            self._json(app_quit(str(body.get("bundle", "")), bool(body.get("force"))))
        elif path == "/api/tabs":
            self._json(browser_tabs(str(body.get("bid", "")), bool(body.get("measure"))))
        elif path == "/api/tab_act":
            self._json(tab_action(str(body.get("bid", "")), str(body.get("win", "")), str(body.get("id", "")),
                                  body.get("idx"), str(body.get("url", "")), str(body.get("action", ""))))
        elif path == "/api/tabs_close":
            self._json(tabs_close_many(str(body.get("bid", "")), list(body.get("tabs", []))))
        elif path == "/api/undo_do":
            self._json(undo_batch(str(body.get("batch", ""))))
        elif path == "/api/watch_set":
            self._json(watch_set(**{k: v for k, v in body.items()
                                    if k in ("enabled", "stuck", "auto_kill", "battery", "slowcharge", "heat", "pressure",
                                             "disk", "metrics", "cpu", "minutes", "disk_gb")}))
        elif path == "/api/menu_set":
            self._json(menu_set(bool(body.get("enabled"))))
        elif path == "/api/agent_toggle":
            self._json(agent_toggle(str(body.get("file", "")), bool(body.get("enable"))))
        elif path == "/api/login_toggle":
            self._json(login_toggle(str(body.get("name", "")), str(body.get("path", "")), bool(body.get("enable"))))
        elif path == "/api/move_app":
            self._json(move_app(str(body.get("src", ""))))
        elif path == "/api/open_url":
            u = str(body.get("url", ""))
            if u.startswith("x-apple.systempreferences:"):
                run(["open", u], 10)
            self._json({"ok": True})
        elif path == "/api/end_session":
            self._json(end_session(list(body.get("keys", []))))
        elif path == "/api/reveal_path":
            p = expand(str(body.get("path", "")))
            if p.startswith(HOME) and os.path.lexists(p):
                run(["open", "-R", p], 10)
            self._json({"ok": True})
        elif path == "/api/dedupe_clone":
            self._json(dedupe_clone(list(body.get("gids", []))))
        elif path == "/api/compress_est":
            p = expand(str(body.get("path", "")))
            ok, why = movable(p)
            self._json(dict(compress_estimate(p), path=p) if ok else {"error": why})
        elif path == "/api/move_out":
            self._json(start_job("move", move_out, str(body.get("path", "")), str(body.get("dest", ""))))
        elif path == "/api/compress":
            self._json(start_job("compress", compress_dir, str(body.get("path", "")), str(body.get("dest", "")) or None))
        elif path == "/api/move_back":
            self._json(move_back(str(body.get("src", ""))))
        elif path == "/api/extract":
            self._json(extract_archive(str(body.get("src", ""))))
        elif path == "/api/open_automation":
            run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation"], 10)
            self._json({"ok": True})
        elif path == "/api/open_orbstack":
            run(["open", "-a", "OrbStack"], 10)
            self._json({"ok": True})
        elif path == "/api/restart":
            run(["osascript", "-e", 'tell application "loginwindow" to «event aevtrrst»'], 30)
            self._json({"ok": True})
        elif path == "/api/quit":
            self._json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        else:
            self._json({"error": "not found"}, 404)


def watchdog(server):
    """Ở chế độ app: tự tắt khi tab đóng (hoặc lâu không thấy trình duyệt)."""
    while True:
        time.sleep(2)
        if BUSY[0]:
            continue
        now = time.time()
        closed = BYE_AT[0] and now - BYE_AT[0] > 8 and LAST_PING[0] < BYE_AT[0]
        if closed or now - LAST_PING[0] > 300:
            server.shutdown()
            return


PAGE = r"""<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Spotless Mac</title>
<style>
:root{--bg:#f5f5f7;--card:#fff;--text:#1d1d1f;--muted:#6e6e73;--line:#e5e5ea;--alt:#f7f7f9;--accent:#0a84ff;
--sel:#0a64d6;--seltext:#fff;--danger:#ff3b30;--safe:#1f9d55;--safe-bg:#e3f6ea;--review:#b26a00;--review-bg:#fff2d6;
--careful:#c4271f;--careful-bg:#fde5e3;--seg:#e3e3e8}
@media (prefers-color-scheme:dark){:root{--bg:#1c1c1e;--card:#2c2c2e;--text:#f5f5f7;--muted:#98989d;--line:#3a3a3c;
--alt:#323234;--sel:#0a5fcc;--safe:#4cd47b;--safe-bg:#1d3a28;--review:#ffc15e;--review-bg:#3d3018;--careful:#ff7b72;
--careful-bg:#45201e;--seg:#3a3a3c}}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 -apple-system,BlinkMacSystemFont,"SF Pro Text",sans-serif;
display:flex;flex-direction:column;overflow:hidden}
.top{padding:20px 24px 0;max-width:1400px;width:100%;margin:0 auto}
header{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}
h1{font-size:24px;margin:0;letter-spacing:-.02em}
h1 small{font-size:12px;color:var(--muted);font-weight:500;margin-left:6px}
.disk{background:var(--card);border-radius:12px;padding:10px 14px;min-width:260px;font-size:13px}
.bar{height:6px;border-radius:3px;background:var(--line);overflow:hidden;margin-top:6px}
.bar>div{height:100%;background:var(--accent)}
.seg{display:flex;background:var(--seg);border-radius:9px;padding:2px;margin:16px 0 14px;width:max-content;max-width:100%;overflow-x:auto}
.seg button{background:none;border-radius:7px;padding:6px 16px;font-weight:500;white-space:nowrap}
.seg button.on{background:var(--accent);color:#fff}
.main{flex:1;min-height:0;max-width:1400px;width:100%;margin:0 auto;padding:0 24px}
.view{height:100%;display:none}.view.on{display:flex;flex-direction:column}
#v-suggest{overflow:auto;padding-bottom:20px}
button{font:inherit;border:0;border-radius:8px;padding:7px 13px;cursor:pointer;background:var(--card);color:var(--text)}
button:hover{filter:brightness(.96)}
button:disabled{opacity:.45;cursor:default;filter:none}
button.primary{background:var(--danger);color:#fff;font-weight:600}
button.link{background:none;color:var(--accent);padding:3px 6px}
button.small{padding:5px 11px;font-size:13px;background:var(--accent);color:#fff;margin-left:8px}
.tools{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 14px}
.warn,.sys{border-radius:12px;padding:10px 14px;margin-bottom:10px}
.warn{background:var(--review-bg);color:var(--review)}
.sys{background:var(--card);color:var(--muted)}.sys.hot{background:var(--review-bg);color:var(--review)}
.progress{background:var(--card);border-radius:14px;padding:22px;text-align:center;color:var(--muted)}
.spin{display:inline-block;width:14px;height:14px;border:2px solid var(--line);border-top-color:var(--accent);
border-radius:50%;animation:s 1s linear infinite;vertical-align:-2px;margin-right:8px}
@keyframes s{to{transform:rotate(360deg)}}
section{background:var(--card);border-radius:14px;margin-bottom:14px;overflow:hidden}
.sh{display:flex;align-items:center;gap:12px;padding:14px 16px;cursor:pointer;user-select:none}
.sh h2{font-size:15px;margin:0}.sh .desc{color:var(--muted);font-size:12.5px}
.sh .total{margin-left:auto;font-weight:600;white-space:nowrap}
.chev{transition:transform .15s;color:var(--muted)}
section.closed .chev{transform:rotate(-90deg)}section.closed .rows{display:none}
.row{display:grid;grid-template-columns:24px 1fr auto auto;gap:12px;align-items:center;padding:10px 16px;border-top:1px solid var(--line)}
.row .name{font-weight:500;word-break:break-word}
.path{color:var(--muted);font-size:12px;word-break:break-all}
.size{font-variant-numeric:tabular-nums;font-weight:600;text-align:right;white-space:nowrap}
.size.unk{color:var(--muted);font-weight:500}
.badge{font-size:11px;font-weight:600;border-radius:6px;padding:2px 7px;white-space:nowrap}
.b-safe{color:var(--safe);background:var(--safe-bg)}.b-review{color:var(--review);background:var(--review-bg)}
.b-careful{color:var(--careful);background:var(--careful-bg)}
input[type=checkbox]{width:16px;height:16px;accent-color:var(--accent);cursor:pointer;margin:0}
button.badge{border:0;cursor:pointer;font:inherit;font-size:11px;font-weight:600;padding:3px 8px}
button.badge:hover{filter:brightness(.95)}
.why{font-size:12px;color:var(--accent);background:none;padding:2px 4px;font-weight:600}
.adv{margin:0 16px 12px 52px;padding:12px 14px;border-radius:10px;background:var(--alt);font-size:13px;border-left:3px solid var(--review)}
.adv.adv-safe{border-left-color:var(--safe)}.adv.adv-careful{border-left-color:var(--careful)}
.adv p{margin:0 0 8px}.adv .g{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:8px}
.adv h4{margin:0 0 3px;font-size:12.5px}.adv .g p{margin:0;color:var(--muted)}
.adv .tip{margin:0;color:var(--text)}
.adv .when{margin:6px 0 0;padding:6px 8px;border-radius:6px;background:rgba(127,127,127,.12)}
.pv .adv{margin:12px 0 0;border-radius:10px}.pv .adv .g{grid-template-columns:1fr}
.pvsec{margin-top:14px;padding-top:12px;border-top:1px solid var(--line)}
.pvsec h4{margin:0 0 6px;font-size:13px;display:flex;gap:8px;align-items:center}
.dot{width:8px;height:8px;border-radius:50%;flex:none;display:inline-block}
.d-safe{background:var(--safe)}.d-review{background:#f5a623}.d-careful{background:var(--careful)}
.tr.sel .dot{box-shadow:0 0 0 1.5px #fff}
.crumbs select{font:inherit;font-size:12.5px;margin-left:10px;padding:2px 4px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--text)}
.crumbs .lnote{color:var(--review);font-size:12px;margin-left:10px}
.legend{display:flex;gap:12px;font-size:12px;color:var(--muted);margin-left:12px}.legend span{display:flex;gap:5px;align-items:center}
@media (max-width:700px){.adv{margin-left:16px}.adv .g{grid-template-columns:1fr}}
.onb{background:var(--card);border-radius:14px;padding:22px 24px}
.onb h2{margin:0 0 8px;font-size:19px}.onb p,.onb li{color:var(--muted)}.onb li{margin:6px 0}.onb b{color:var(--text)}
.onb .btns{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:14px}.onb .btns .small{margin-left:0}
.empty{background:var(--card);border-radius:14px;padding:28px;text-align:center;color:var(--muted)}
/* ---- bảng kiểu macOS ---- */
.split{flex:1;min-height:0;display:flex;gap:14px;padding-bottom:14px}
.tablecard{flex:1;min-width:0;background:var(--card);border-radius:12px;display:flex;flex-direction:column;overflow:hidden}
.crumbs{display:flex;flex-wrap:wrap;gap:2px;align-items:center;padding:9px 12px;border-bottom:1px solid var(--line);font-size:13px}
.crumbs button{background:none;padding:2px 6px;border-radius:6px;color:var(--accent)}
.crumbs button:last-child{color:var(--text);font-weight:600}
.crumbs .sep{color:var(--muted)}
.crumbs .stat{margin-left:auto;color:var(--muted);font-size:12px}
.thead,.tr{display:grid;grid-template-columns:30px minmax(160px,1fr) minmax(90px,170px) 128px 92px;align-items:center}
.thead{font-size:12px;font-weight:600;color:var(--muted);border-bottom:1px solid var(--line);user-select:none}
.thead>div{padding:7px 8px;cursor:pointer;white-space:nowrap}.thead>div:first-child{cursor:default}
.thead .r,.tr .r{text-align:right}
.thead .on{color:var(--text)}
.tbody{flex:1;overflow:auto;outline:none}
.tr{font-size:13px;cursor:default;user-select:none}
.tr:nth-child(even){background:var(--alt)}
.tr>div{padding:5px 8px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tr>div:first-child,.thead>div:first-child{padding:5px 0 5px 10px;overflow:visible;text-overflow:clip}
.tr .nm{display:flex;align-items:center;gap:7px}.tr .nm span{overflow:hidden;text-overflow:ellipsis}
.tr .ic{font-size:15px;width:18px;text-align:center;flex:none}
.tr .go{margin-left:auto;color:var(--muted);flex:none;padding-left:6px}
.tr.sel{background:var(--sel)!important;color:var(--seltext)}.tr.sel .go,.tr.sel .mut{color:var(--seltext)}
.tr.lock{opacity:.62}
.mut{color:var(--muted)}
.b-info{color:var(--accent);background:rgba(10,132,255,.13)}.b-mute{color:var(--muted);background:var(--alt)}
.amem>div{cursor:pointer}.alg button{font:inherit;font-size:12.5px;background:none;padding:2px 6px;border-radius:6px;color:var(--text)}
.alg button.on{background:var(--alt);font-weight:600}.alg button:hover{background:var(--alt)}
.mpanel{background:var(--alt);border-radius:10px;padding:10px 12px;margin-top:10px;font-size:13px}.mpanel p{margin:0 0 6px}
.mpanel .ans{font-weight:600;margin:4px 0 8px}.vt{font-size:12px;color:var(--muted)}
.astats{display:flex;flex-wrap:wrap;gap:4px 18px;font-size:12.5px;color:var(--muted);margin:4px 0 8px}.astats b{color:var(--text);font-weight:600}
.verd{border-radius:10px;padding:8px 12px;margin:6px 0 8px;font-size:13px;background:var(--alt)}.verd .badge{margin-right:6px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 8px}.chips span{background:var(--alt);border-radius:12px;padding:3px 10px;font-size:12px}
.trend{font-size:11px;margin-left:4px}.trend.up{color:var(--careful)}.trend.dn{color:var(--safe)}
.pflow{display:grid;grid-template-columns:1fr auto 1fr auto 1fr;gap:10px;align-items:center;margin:10px 0}
.pflow .bx{background:var(--alt);border-radius:10px;padding:10px 12px;text-align:center}.pflow .bx b{display:block;font-size:20px}
.pflow .ar{color:var(--muted);font-size:20px}.bigpct{font-size:30px;font-weight:700;margin-right:10px}
.ock{display:grid;grid-template-columns:14px 1fr auto;gap:10px;padding:10px 0;border-top:1px solid var(--line);align-items:start}.ock:first-of-type{border-top:0}
.ock .dot{margin-top:6px}.ock p{margin:2px 0;font-size:13px}.ock .fx{color:var(--muted);font-size:12.5px}
.wopt{display:grid;grid-template-columns:auto 1fr;gap:8px 12px;align-items:center;font-size:13px;margin:8px 0}
.wopt input[type=number]{width:70px;font:inherit;padding:3px 6px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--text)}
.chart{width:100%;height:auto;display:block}.chart .ln{fill:none;stroke-width:2}.chart text{font-size:11px;fill:var(--muted)}
.chart .gr{stroke:var(--line);stroke-width:1}.wbars{display:flex;gap:6px;align-items:flex-end;height:120px;margin-top:8px}
.wbars div{flex:1;background:var(--accent);border-radius:4px 4px 0 0;min-height:2px;position:relative}
.wbars span{position:absolute;bottom:-18px;left:50%;transform:translateX(-50%);font-size:10.5px;color:var(--muted);white-space:nowrap}
.spmap{width:100%;height:auto;display:block;margin:8px 0;border-radius:8px;background:var(--alt)}
.spcell.dir{cursor:pointer}.spcell:hover rect{fill-opacity:1}.spcell text{pointer-events:none;font-family:inherit}
.spcrumb{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:13px;margin:4px 0}
.spdot{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:6px}
.wopt input[type=text],.wopt select{font:inherit;padding:5px 8px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--text);min-width:120px}
.atools{align-items:center}.atools input[type=search]{font:inherit;padding:6px 10px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--text);min-width:220px}
.amem{display:flex;height:12px;border-radius:6px;overflow:hidden;background:var(--line);margin:8px 0 6px}
.amem>div{height:100%}.c-app{background:#0a84ff}.c-wired{background:#ff9f0a}.c-comp{background:#bf5af2}
.alg{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:12.5px}.alg i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px}
.apress{display:flex;align-items:center;gap:8px;font-weight:600}.apress .dot{width:11px;height:11px}
.sug{display:flex;gap:10px;align-items:flex-start;padding:8px 0;border-top:1px solid var(--line);font-size:13px}.sug:first-of-type{border-top:0}
.sug .tx{flex:1}.sug button{margin-left:0;white-space:nowrap}
.ahead,.arow{display:grid;grid-template-columns:18px minmax(0,1fr) 92px 92px 72px;gap:8px;align-items:center;padding:7px 8px;font-size:13px}
.ahead{color:var(--muted);font-weight:600;font-size:12px}.ahead .r,.arow .r{text-align:right;font-variant-numeric:tabular-nums}
.arow{border-top:1px solid var(--line);cursor:pointer}.arow:hover{background:var(--alt)}.arow.sys .an{color:var(--muted)}
.arow .an{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.arow .caret{color:var(--muted);transition:transform .15s}.arow.open .caret{transform:rotate(90deg)}
.arow .abar{grid-column:2/-1;height:3px;background:var(--line);border-radius:2px;overflow:hidden}.arow .abar>div{height:100%;background:var(--accent)}
.arow.hot .acpu{color:var(--careful);font-weight:600}
.adet{padding:2px 8px 14px 34px}.adet .adv{margin:6px 0 10px}.adet .btns{display:flex;gap:8px;flex-wrap:wrap;margin:6px 0 10px}.adet .btns button{margin-left:0}
.aflag{font-size:12.5px;border-radius:8px;padding:6px 10px;margin:4px 0}.aflag.bad{background:var(--careful-bg);color:var(--careful)}.aflag.warn{background:var(--review-bg);color:var(--review)}
.mini tr.bad td{background:var(--careful-bg)}.mini td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.pinfo td{font-size:12px;color:var(--muted);border-top:0!important;padding-top:0!important}
.tabsbox{background:var(--alt);border-radius:10px;padding:10px 12px;margin:4px 0 12px}
.tabrow{display:grid;grid-template-columns:24px minmax(0,1fr) 150px auto;gap:10px;align-items:center;padding:7px 0;border-top:1px solid var(--line);font-size:13px}
.tabrow:first-of-type{border-top:0}.tabrow .tt{overflow:hidden}.tabrow .tt b{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tabrow .tt .mut{font-size:12px}.tabrow .sz{text-align:right;font-variant-numeric:tabular-nums}.tabrow .sz .bar{margin-top:4px}
.tabrow.cl{background:linear-gradient(90deg,var(--review-bg),transparent);border-radius:6px}.tabrow .rk{color:var(--muted);text-align:center}
.tabrow .why{font-size:12px;color:var(--muted);margin-top:2px}.tabrow .rs{font-size:12px;color:var(--review);font-weight:600}
.grp{padding:12px 10px 5px;font-weight:700;font-size:13px;display:flex;gap:9px;align-items:center;border-bottom:1px solid var(--line)}
.grp .mut{font-weight:500;margin-left:auto}
.more{padding:10px;text-align:center;color:var(--muted);font-size:12px}
.tempty{padding:40px;text-align:center;color:var(--muted)}
/* ---- khung xem trước ---- */
.pv{width:340px;flex:none;background:var(--card);border-radius:12px;display:flex;flex-direction:column;overflow:hidden}
.pv.hide{display:none}
.pvbox{height:300px;flex:none;background:var(--alt);display:flex;align-items:center;justify-content:center;overflow:hidden;position:relative}
.pvbox img{max-width:100%;max-height:100%;object-fit:contain}
.pvbox iframe{width:100%;height:100%;border:0;background:#fff}
.pvbox video{max-width:100%;max-height:100%}
.pvbox audio{width:90%}
.pvbox pre{margin:0;padding:12px;width:100%;height:100%;overflow:auto;font:11.5px/1.45 ui-monospace,Menlo,monospace;white-space:pre-wrap;word-break:break-word;align-self:stretch}
.pvbox .big{font-size:72px}
.pvbox .note{position:absolute;bottom:8px;left:0;right:0;text-align:center;font-size:12px;color:var(--muted)}
.pvinfo{padding:14px 16px;overflow:auto;flex:1}
.pvinfo h3{margin:0 0 4px;font-size:15px;word-break:break-word}
.pvinfo .k{color:var(--muted)}
.pvinfo dl{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;margin:12px 0;font-size:12.5px}
.pvinfo dt{color:var(--muted)}.pvinfo dd{margin:0;word-break:break-all}
.pvbtns{display:flex;gap:8px;flex-wrap:wrap}
.pvbtns button{background:var(--seg)}
/* ---- thanh dưới ---- */
.foot{background:color-mix(in srgb,var(--card) 92%,transparent);backdrop-filter:blur(14px);border-top:1px solid var(--line)}
.foot .in{max-width:1400px;margin:0 auto;padding:10px 24px;display:flex;gap:14px;align-items:center;flex-wrap:wrap}
.sel{font-weight:600}
.mode{display:flex;gap:14px;color:var(--muted);font-size:13px}.mode label{cursor:pointer}
.foot .right{margin-left:auto;display:flex;gap:8px}
.foot .right button:not(.primary){background:var(--seg)}
.toast{position:fixed;top:16px;left:50%;transform:translateX(-50%);background:var(--text);color:var(--bg);
padding:12px 18px;border-radius:12px;max-width:min(640px,92vw);box-shadow:0 8px 30px rgba(0,0,0,.25);display:none;z-index:9}
@media (max-width:860px){.split{flex-direction:column}.pv{width:auto;flex:none;max-height:45%}.pvbox{height:180px}
.thead,.tr{grid-template-columns:30px 1fr 110px 80px}.thead .c-kind,.tr .c-kind{display:none}}
@media (max-width:600px){.row{grid-template-columns:24px 1fr auto}.row .badge{display:none}.thead,.tr{grid-template-columns:30px 1fr 80px}.thead .c-used,.tr .c-used{display:none}}
/* ---- 003: công cụ + máy & cài đặt ---- */
.subseg{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 14px}
.subseg button{background:var(--card);border-radius:18px;padding:5px 14px;font-weight:500}
.subseg button.on{background:var(--accent);color:#fff}
#v-tools,#v-machine,#v-activity,#v-optim,#v-space{overflow:auto;padding-bottom:24px}
.tinfo{margin-bottom:12px}.tinfo h2{margin:0 0 3px;font-size:17px}.tinfo p{margin:0;color:var(--muted)}
.tbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 12px;background:var(--card);border-radius:12px;padding:10px 12px}
.tbar .sum{font-weight:600;margin:0 6px}.tbar .grow{margin-left:auto;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.tbar label{color:var(--muted);font-size:13px;cursor:pointer}
.th{width:34px;height:34px;object-fit:cover;border-radius:6px;vertical-align:middle;margin-right:8px;background:var(--alt)}
.row.two{grid-template-columns:24px 1fr auto auto}
.badge.keep{color:var(--safe);background:var(--safe-bg)}
.sgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:10px;padding:12px 16px 16px}
.scard{display:block;background:var(--alt);border-radius:10px;padding:8px;cursor:pointer;position:relative;font-size:12px}
.scard img{width:100%;height:110px;object-fit:cover;border-radius:6px;display:block;background:var(--line);margin-bottom:6px}
.scard input{position:absolute;top:14px;left:14px}
.scard .mut{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.card{background:var(--card);border-radius:14px;padding:14px 16px;margin-bottom:14px}
.card h2{margin:0 0 8px;font-size:15px}.card p.k{color:var(--muted);margin:0 0 8px;font-size:12.5px}
.kv{display:grid;grid-template-columns:auto 1fr;gap:5px 14px;font-size:13px}.kv dt{color:var(--muted)}.kv dd{margin:0}
.mini{width:100%;border-collapse:collapse;font-size:12.5px}.mini td,.mini th{padding:5px 6px;text-align:left;border-top:1px solid var(--line)}
.mini th{color:var(--muted);font-weight:600;border-top:0}.mini .r{text-align:right}
.secrow{display:grid;grid-template-columns:12px 230px 1fr;gap:10px;align-items:start;padding:7px 0;border-top:1px solid var(--line);font-size:13px}
.secrow:first-of-type{border-top:0}.secrow .hint{color:var(--muted);font-size:12px;grid-column:3}
.sched{display:flex;gap:10px;flex-wrap:wrap;align-items:center}.sched select,.sched input[type=number]{font:inherit;padding:3px 6px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--text)}
.sched input[type=number]{width:80px}
.bar.mem{height:8px}
</style>
</head>
<body>
<div class="top">
  <header>
    <div><h1>Spotless Mac<small>v__VERSION__</small></h1></div>
    <div class="disk" id="disk">…</div>
  </header>
  <div class="seg" id="tabs">
    <button data-tab="suggest" class="on">Đề xuất</button>
    <button data-tab="big">Tệp lớn</button>
    <button data-tab="downloads">Bản tải về</button>
    <button data-tab="browse">Trình duyệt tệp</button>
    <button data-tab="tools">Công cụ</button>
    <button data-tab="space">Dung lượng</button>
    <button data-tab="activity">Hoạt động</button>
    <button data-tab="optim">Pin &amp; tối ưu</button>
    <button data-tab="machine">Máy &amp; cài đặt</button>
  </div>
</div>
<div class="main">
  <div class="view on" id="v-suggest">
    <div class="tools">
      <button id="rescan">↻ Quét lại</button>
      <button id="pickSafe">Chọn tất cả mục “An toàn”</button>
      <button id="clear">Bỏ chọn</button>
      <button id="quit" style="margin-left:auto">Thoát</button>
    </div>
    <div id="sys"></div>
    <div id="warns"></div>
    <div id="list"></div>
  </div>
  <div class="view" id="v-tools">
    <div class="subseg" id="tsub">
      <button data-tool="apps" class="on">Gỡ app</button>
      <button data-tool="dupes">Trùng lặp</button>
      <button data-tool="orphans">Dữ liệu mồ côi</button>
      <button data-tool="similar">Ảnh giống</button>
      <button data-tool="ai">Dấu vết AI</button>
      <button data-tool="dev2">Dọn sâu (lập trình)</button>
    </div>
    <div id="tool-body"></div>
  </div>
  <div class="view" id="v-activity">
    <div class="tools atools">
      <div class="subseg" style="margin:0"><button data-asort="mem">Theo RAM</button><button data-asort="cpu">Theo CPU</button></div>
      <input id="aq" type="search" placeholder="Tìm app hoặc tiến trình…">
      <label class="mut"><input type="checkbox" id="asys"> Ẩn tiến trình hệ thống</label>
      <label class="mut" title="Đo thưa hơn và bỏ phép đo tốn CPU nhất, để chính Spotless Mac nhẹ đi"><input type="checkbox" id="alight"> Chế độ tiết kiệm</label>
      <span class="mut" id="astamp"></span>
      <button id="assion" style="margin-left:auto">🏁 Kết thúc phiên</button>
      <button id="apause">⏸ Tạm dừng</button>
    </div>
    <div id="a-sum"></div><div id="a-sug"></div><div id="a-list"></div>
  </div>
  <div class="view" id="v-space">
    <div class="subseg">
      <button data-spsub="map">🗺 Bản đồ dung lượng</button>
      <button data-spsub="move">📦 Chuyển &amp; nén</button>
      <button data-spsub="reclaim">♻️ Có thể giải phóng</button>
    </div>
    <div id="sp-body"></div>
  </div>
  <div class="view" id="v-optim">
    <div class="subseg" id="osub">
      <button data-osub="power">🔋 Pin &amp; sạc</button>
      <button data-osub="checks">✅ Kiểm tra nhanh</button>
      <button data-osub="startup">🚀 Khởi động cùng máy</button>
      <button data-osub="watch">👀 Theo dõi nền &amp; thanh menu</button>
      <button data-osub="thermal">🌡 Nhiệt độ</button>
      <button data-osub="net">🌐 Mạng</button>
      <button data-osub="priv">🔒 Quyền riêng tư</button>
      <button data-osub="undo">↩︎ Hoàn tác</button>
      <button data-osub="trends">📈 Lịch sử</button>
    </div>
    <div id="o-body"></div>
  </div>
  <div class="view" id="v-machine">
    <div id="m-sched"></div><div id="m-keep"></div><div id="m-hist"></div>
    <div id="m-machine"></div><div id="m-sec"></div><div id="m-start"></div>
  </div>
  <div class="view" id="v-table">
    <div class="split">
      <div class="tablecard">
        <div class="crumbs" id="crumbs"></div>
        <div class="thead" id="thead"></div>
        <div class="tbody" id="tbody" tabindex="0"></div>
      </div>
      <div class="pv" id="pv"></div>
    </div>
  </div>
</div>
<div class="foot"><div class="in">
  <div class="sel" id="sel">Chưa chọn mục nào</div>
  <div class="mode">
    <label><input type="radio" name="mode" value="trash" checked> Chuyển vào Thùng rác</label>
    <label><input type="radio" name="mode" value="permanent"> Xóa vĩnh viễn</label>
  </div>
  <div class="right">
    <button id="tglPv" title="Ẩn/hiện khung xem trước">◧ Xem trước</button>
    <button id="keepBtn" disabled title="Không đề xuất và không cho xóa các mục này nữa">🔒 Luôn giữ</button>
    <button id="reveal" disabled>Hiển thị trong Finder</button>
    <button class="primary" id="go" disabled>Xóa…</button>
  </div>
</div></div>
<div class="toast" id="toast"></div>
<script>
const TOKEN="__TOKEN__", CATS=__CATS__;
const RISK={safe:["An toàn","b-safe"],review:["Xem lại","b-review"],careful:["Cẩn thận","b-careful"]};
const ALWAYS_PERM=new Set(["cmd","admin_cmd","empty_trash","clear_dir"]);
const ICON={dir:"📁",image:"🖼️",pdf:"📕",video:"🎬",audio:"🎵",text:"📝",thumb:"📄",none:"📄"};
const ICON_EXT={dmg:"💿",iso:"💿",pkg:"📦",zip:"🗜️",rar:"🗜️","7z":"🗜️",gz:"🗜️",tar:"🗜️",app:"🧩",docx:"📘",doc:"📘",xlsx:"📗",xls:"📗",pptx:"📙",ppt:"📙"};
const GROUPS=[["old1y","Cũ hơn 1 năm"],["old3m","Cũ hơn 3 tháng"],["recent","Gần đây"]];
const MAX_ROWS=3000;
let tab="suggest", items=[], selected=new Set(), closed=new Set(), openWhy=new Set(), busy=false, dead=false, native=false, scanning=false, fda=true, libScanned=true;
let thr=50e6;try{thr=+localStorage.getItem("donmac.thr")||50e6}catch(e){}
function adviceHTML(a,risk){
  if(!a)return "";
  return `<div class="adv adv-${risk||"review"}">${a.what?`<p><b>Đây là gì:</b> ${esc(a.what)}</p>`:""}
    <div class="g"><div><h4>✅ Xóa được</h4><p>${esc(a.ok)}</p></div><div><h4>⚠️ Vì sao nên cân nhắc</h4><p>${esc(a.keep)}</p></div></div>
    ${a.when?`<p class="when"><b>🕒 Nên xóa khi nào:</b> ${esc(a.when)}</p>`:""}
    ${a.tip?`<p class="tip">💡 ${esc(a.tip)}</p>`:""}</div>`;
}
const T={big:{list:[],sort:["size",-1],sel:new Set(),anchor:null,loaded:false},
  downloads:{list:[],sort:["size",-1],sel:new Set(),anchor:null,loaded:false},
  browse:{list:[],sort:["size",-1],sel:new Set(),anchor:null,loaded:false,dir:null,crumbs:[],pending:0}};
let pvOn=true;try{pvOn=localStorage.getItem("donmac.pv")!=="0"}catch(e){}
const $=id=>document.getElementById(id);
const host=m=>{try{window.webkit.messageHandlers.donmac.postMessage(m);return true}catch(e){return false}};
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
function human(n){if(n==null)return "Không rõ";const u=["B","KB","MB","GB","TB"];let i=0;n=+n;while(n>=1000&&i<4){n/=1000;i++}
  return (i<2?Math.round(n):n.toFixed(n>=100?0:(n>=10?1:2))).toString().replace(".",",")+" "+u[i]}
const home=p=>p?p.replace(/^\/Users\/[^/]+/,"~"):"";
const date=t=>t?new Date(t*1000).toLocaleDateString("vi-VN"):"";
function macDate(t){if(!t)return "—";const d=new Date(t*1000),p=n=>String(n).padStart(2,"0");
  return `${p(d.getHours())}:${p(d.getMinutes())} ${d.getDate()}/${d.getMonth()+1}/${String(d.getFullYear()).slice(2)}`}
const fileURL=(e,kind="file")=>`/api/${kind}?id=${e.id}&t=${encodeURIComponent(TOKEN)}`;
function icon(e){if(e.is_dir&&!e.name.endsWith(".app"))return ICON.dir;const x=(e.name.split(".").pop()||"").toLowerCase();return ICON_EXT[x]||ICON[e.preview]||"📄"}
function goneScreen(){dead=true;document.body.innerHTML='<div class="top"><h1>Spotless Mac đã tắt</h1><p class="mut">Mở lại app Spotless Mac để dùng tiếp.</p></div>'}
async function api(path,body){
  if(dead)return {};
  try{const r=await fetch(path,{method:body===undefined?"GET":"POST",
    headers:{"X-Token":TOKEN,"Content-Type":"application/json"},body:body===undefined?undefined:JSON.stringify(body)});
    return await r.json();}catch(e){goneScreen();throw e}
}
function toast(html,ms=6000){const t=$("toast");t.innerHTML=html;t.style.display="block";
  clearTimeout(t._h);t._h=setTimeout(()=>t.style.display="none",ms)}

/* ================= Tab Đề xuất (giữ từ v3) ================= */
function renderDisk(d){if(!d)return;const used=d.total-d.free;
  $("disk").innerHTML=`<b>${human(d.free)}</b> còn trống / ${human(d.total)}<div class="bar"><div style="width:${(used/d.total*100).toFixed(1)}%"></div></div>`}
function renderSys(s){
  if(!s||s.uptime_days==null){$("sys").innerHTML="";return}
  const d=s.uptime_days, sw=s.swap_gb||0, hot=d>=3||sw>=2;
  const up=d<1?`${Math.max(1,Math.round(d*24))} giờ`:`${Math.floor(d)} ngày`;
  $("sys").innerHTML=`<div class="sys ${hot?"hot":""}">${hot?"⚠️ ":""}Máy đã chạy liên tục <b>${up}</b> · swap đang dùng <b>${sw.toFixed(1).replace(".",",")} GB</b>.
    ${hot?"Khởi động lại thường giải phóng nhiều GB “Dữ liệu hệ thống”.<button class='small' id='restart'>Khởi động lại…</button>":""}</div>`;
}
function renderOnboard(){
  $("list").innerHTML=`<div class="onb"><h2>🔐 Cấp quyền một lần là xong</h2>
  <p>macOS không cho app nào tự cấp quyền cho chính nó. Bạn chỉ cần bật <b>Toàn quyền truy cập ổ đĩa</b> cho Spotless Mac <b>một lần</b>. Từ đó app quét được mọi thư mục mà không hỏi lại nữa.</p>
  <ol><li>Bấm <b>Mở Cài đặt</b>.</li>
  <li>Bấm nút <b>+</b> ở cuối danh sách, chọn <b>Spotless Mac</b> trong thư mục Ứng dụng, rồi bật công tắc. Cách khác: bấm <b>Hiện Spotless Mac trong Finder</b> rồi kéo icon vào danh sách.</li>
  <li>Khi macOS hỏi <b>Thoát &amp; mở lại</b>, bấm đồng ý (hoặc bấm <b>Mở lại Spotless Mac</b>).</li></ol>
  <div class="btns"><button class="small" data-act="open_fda">Mở Cài đặt</button>
  <button class="small" data-act="reveal_app">Hiện Spotless Mac trong Finder</button>
  <button class="small" id="relaunch">Mở lại Spotless Mac</button>
  <button class="link" id="skip">Bỏ qua, quét luôn (macOS sẽ hỏi từng thư mục)</button></div></div>`;
}
function renderSuggest(){
  const list=$("list");
  if(!items.length){list.innerHTML='<div class="empty">Không còn gì đáng kể để dọn 🎉</div>';renderFoot();return}
  let html="";
  for(const c of CATS){
    const rows=items.filter(i=>i.cat===c.id); if(!rows.length)continue;
    const total=rows.reduce((a,b)=>a+(b.size||0),0), all=rows.every(r=>selected.has(r.id));
    html+=`<section class="${closed.has(c.id)?"closed":""}">
      <div class="sh" data-toggle="${c.id}">
        <input type="checkbox" data-catbox="${c.id}" ${all?"checked":""} title="Chọn cả nhóm">
        <div><h2>${esc(c.title)} <span class="chev">▾</span></h2><div class="desc">${esc(c.desc)}</div></div>
        <div class="total">${total?human(total):""}</div></div><div class="rows">`;
    for(const r of rows){
      const [rl,rc]=RISK[r.risk]||RISK.review;
      const showPath=r.path&&r.kind!=="empty_trash";
      const meta=[r.note, showPath?home(r.path):"", r.mtime&&r.kind!=="app"?"Sửa lần cuối "+date(r.mtime):""].filter(Boolean).join(" · ");
      const op=openWhy.has(r.id);
      html+=`<label class="row"><input type="checkbox" data-id="${r.id}" ${selected.has(r.id)?"checked":""}>
        <div><div class="name">${esc(r.label)}</div><div class="path">${esc(meta)}
        ${r.path&&(r.kind==="path"||r.kind==="app")?` <button class="link" data-reveal="${r.id}">Hiện trong Finder</button>`:""}
        ${r.advice?` <button class="link why" data-why="${r.id}">${op?"Ẩn giải thích ▴":"Vì sao? ▾"}</button>`:""}</div></div>
        <button class="badge ${rc}" data-why="${r.id}" title="Bấm để xem nên xóa hay không">${rl}${r.advice?(op?" ▴":" ▾"):""}</button><span class="size ${r.size==null?"unk":""}">${human(r.size)}</span></label>
        ${op?adviceHTML(r.advice,r.risk):""}`;
    }
    html+="</div></section>";
  }
  list.innerHTML=html; renderFoot();
}
async function refresh(){
  const s=await api("/api/status"); if(!s.disk)return;
  renderDisk(s.disk); renderSys(s.sys); native=s.native; fda=s.fda; libScanned=s.library_scanned;
  $("warns").innerHTML=(s.warnings||[]).map(w=>{
    let b="";
    if(w.includes("Toàn quyền"))b="<button class='small' data-act='open_fda'>Mở cài đặt quyền</button>";
    if(w.includes("OrbStack"))b="<button class='small' data-act='open_orbstack'>Mở OrbStack</button>";
    return `<div class="warn">${esc(w)}${b}</div>`}).join("");
  const wasScanning=scanning; scanning=s.running;
  if(s.native&&!s.fda&&!s.running&&!s.scanned_at){renderOnboard();renderFoot();return}
  if(s.running){
    $("list").innerHTML=`<div class="progress"><span class="spin"></span>${esc(s.step)}<br><small>Lần đầu có thể mất 1–3 phút.</small></div>`;
    if(tab==="big"||tab==="downloads")renderTable();
    renderFoot(); setTimeout(refresh,700); return;
  }
  items=s.items; const ids=new Set(items.map(i=>i.id));
  selected=new Set([...selected].filter(i=>ids.has(i))); renderSuggest();
  if(wasScanning||!T.big.loaded){T.big.loaded=false;T.downloads.loaded=false;if(tab==="big"||tab==="downloads")loadTab(tab)}
}

/* ================= Các tab kiểu macOS ================= */
const COLS=[["name","Tên",""],["kind","Loại","c-kind"],["used","Truy cập sau cùng","c-used"],["size","Kích cỡ","r"]];
const cur=()=>T[tab];
function sorted(list){
  const [k,d]=cur().sort;
  const val=e=>k==="name"?e.name.toLowerCase():k==="kind"?(e.kind||"").toLowerCase():(e[k]??-1);
  return list.slice().sort((a,b)=>{const x=val(a),y=val(b);return (x<y?-1:x>y?1:0)*d||a.name.localeCompare(b.name)});
}
let usedf="all";try{usedf=localStorage.getItem("donmac.usedf")||"all"}catch(e){}
const YEAR=365*86400;
function usedOk(e){
  if(usedf==="all")return true;
  if(usedf==="never")return !!e.never;
  const u=e.used||0,age=(Date.now()/1000)-u;
  return e.never||(u>0&&age>=(usedf==="y2"?2*YEAR:YEAR));
}
function baseList(){const t=cur();return tab==="big"?t.list.filter(e=>(e.size||0)>=thr&&usedOk(e)):t.list}
function visibleOrder(){
  const t=cur(); if(tab!=="downloads")return sorted(baseList()).slice(0,MAX_ROWS);
  const out=[];for(const [g] of GROUPS)out.push(...sorted(t.list.filter(e=>e.group===g)));return out.slice(0,MAX_ROWS);
}
async function loadTab(name){
  const t=T[name];
  if(name==="browse"){await openDir(t.dir?t.dir.id:null,true);return}
  const r=await api("/api/tab?name="+name); if(!r.entries)return;
  if(r.running||!r.scanned){t.list=[];t.loaded=false;renderTable();return}
  t.list=r.entries; t.loaded=true;
  const ids=new Set(t.list.map(e=>e.id)); t.sel=new Set([...t.sel].filter(i=>ids.has(i)));
  renderTable();
}
async function openDir(id,keepSel){
  const t=T.browse;
  const r=await api("/api/browse",{id}); if(!r.children){toast("Không mở được thư mục này");return}
  const same=t.dir&&r.dir.id===t.dir.id;
  t.dir=r.dir;t.crumbs=r.crumbs;t.list=r.children;t.pending=r.pending;t.loaded=true;
  if(!(same&&keepSel)){t.sel=new Set();t.anchor=null;$("tbody").scrollTop=0}
  else{const ids=new Set(t.list.map(e=>e.id));t.sel=new Set([...t.sel].filter(i=>ids.has(i)))}
  renderTable();
  clearTimeout(t._poll); if(t.pending>0&&tab==="browse")t._poll=setTimeout(()=>openDir(t.dir.id,true),1000);
}
function renderCrumbs(){
  const c=$("crumbs");
  if(tab==="browse"){
    const t=T.browse;
    c.style.display="flex";
    c.innerHTML=t.crumbs.map((x,i)=>`${i?'<span class="sep">›</span>':""}<button data-crumb="${x.id??""}">${esc(x.name)}</button>`).join("")+
      `<span class="stat">${t.pending?`<span class="spin"></span>Đang tính dung lượng ${t.pending} thư mục…`:`${t.list.length} mục`}</span>`;
  }else{
    const t=cur(), L=baseList(), tot=L.reduce((a,b)=>a+(b.size||0),0);
    c.style.display="flex";
    const thrSel=tab==="big"?`<select id="thr" title="Ngưỡng dung lượng">${[[10e6,"≥ 10 MB"],[50e6,"≥ 50 MB"],[100e6,"≥ 100 MB"],[500e6,"≥ 500 MB"],[1e9,"≥ 1 GB"]].map(([v,l])=>`<option value="${v}" ${v==thr?"selected":""}>${l}</option>`).join("")}</select>`:"";
    const usedSel=tab==="big"?`<select id="usedf" title="Lọc theo lần mở gần nhất">${[["all","Mọi lần mở"],["y1","Hơn 1 năm không mở"],["y2","Hơn 2 năm không mở"],["never","Chưa mở bao giờ"]].map(([v,l])=>`<option value="${v}" ${v===usedf?"selected":""}>${l}</option>`).join("")}</select>`:"";
    const lnote=tab==="big"&&!libScanned?`<span class="lnote" title="Bật Toàn quyền truy cập ổ đĩa để quét cả ~/Library (dữ liệu app, Containers)">⚠️ Chưa quét ~/Library (chưa có quyền)</span>`:"";
    c.innerHTML=`<b>${tab==="big"?"Tệp lớn":"Bản tải về"}</b>${thrSel}${usedSel}${lnote}<span class="legend"><span><i class="dot d-safe"></i>An toàn</span><span><i class="dot d-review"></i>Xem lại</span><span><i class="dot d-careful"></i>Cẩn thận</span></span><span class="stat">${t.loaded?`${L.length} mục · ${human(tot)}`:""}</span>`;
  }
}
function renderTable(){
  if(tab==="suggest")return;
  renderCrumbs();
  const t=cur(), [sk,sd]=t.sort;
  $("thead").innerHTML=`<div></div>`+COLS.map(([k,l,cls])=>`<div class="${cls} ${sk===k?"on":""}" data-sort="${k}">${l}${sk===k?(sd<0?" ▾":" ▴"):""}</div>`).join("");
  const body=$("tbody");
  if(!t.loaded){
    body.innerHTML=scanning||tab!=="browse"?`<div class="tempty"><span class="spin"></span>Đang quét… danh sách sẽ hiện khi quét xong.</div>`:`<div class="tempty"><span class="spin"></span>Đang mở…</div>`;
    renderPreview();renderFoot();return;
  }
  if(!t.list.length){body.innerHTML=`<div class="tempty">${tab==="big"?"Không có tệp nào từ 50 MB trở lên 🎉":tab==="downloads"?"Thư mục Tải về trống":"Thư mục trống"}</div>`;renderPreview();renderFoot();return}
  const row=e=>`<div class="tr ${t.sel.has(e.id)?"sel":""} ${e.deletable?"":"lock"}" data-rid="${e.id}" title="${esc(home(e.path))}">
    <div><input type="checkbox" data-ck="${e.id}" ${t.sel.has(e.id)?"checked":""} ${e.deletable?"":"disabled title='Mục được bảo vệ'"}></div>
    <div class="nm"><i class="dot d-${e.risk||"review"}" title="${(RISK[e.risk]||RISK.review)[0]}"></i><span class="ic">${icon(e)}</span><span>${esc(e.name)}</span>${e.is_dir&&tab==="browse"?'<span class="go">›</span>':""}</div>
    <div class="c-kind mut">${esc(e.kind||"")}</div><div class="c-used mut">${e.never?'<span title="Spotlight chưa từng ghi nhận lần mở nào">chưa mở bao giờ</span>':macDate(e.used)}</div>
    <div class="r">${e.size==null?(e.is_dir?'<span class="mut">…</span>':"—"):human(e.size)}</div></div>`;
  let html="";
  if(tab==="downloads"){
    let n=0;
    for(const [g,label] of GROUPS){
      const rows=sorted(t.list.filter(e=>e.group===g)); if(!rows.length)continue;
      const all=rows.every(e=>t.sel.has(e.id)||!e.deletable), tot=rows.reduce((a,b)=>a+(b.size||0),0);
      html+=`<div class="grp"><input type="checkbox" data-grp="${g}" ${all?"checked":""}>${label}<span class="mut">${rows.length} mục · ${human(tot)}</span></div>`;
      for(const e of rows){if(n++<MAX_ROWS)html+=row(e)}
    }
  }else{
    const rows=sorted(baseList()); html=rows.slice(0,MAX_ROWS).map(row).join("");
    if(!rows.length)html=`<div class="tempty">Không có tệp nào ≥ ${human(thr)}. Thử hạ ngưỡng ở trên.</div>`;
    if(rows.length>MAX_ROWS)html+=`<div class="more">…và ${rows.length-MAX_ROWS} mục nhỏ hơn</div>`;
  }
  const st=body.scrollTop; body.innerHTML=html; body.scrollTop=st;
  renderPreview(); renderFoot();
}
function paintSel(){
  const t=cur();
  for(const r of document.querySelectorAll("#tbody .tr")){
    const on=t.sel.has(r.dataset.rid); r.classList.toggle("sel",on);
    const c=r.querySelector("input"); if(c)c.checked=on;
  }
  if(tab==="downloads")for(const g of document.querySelectorAll("[data-grp]")){
    const rows=t.list.filter(e=>e.group===g.dataset.grp); g.checked=rows.every(e=>t.sel.has(e.id)||!e.deletable);
  }
  renderPreview(); renderFoot();
}
function selEntries(){const t=cur();return t.list.filter(e=>t.sel.has(e.id))}
let pvFor=null;
function renderPreview(){
  const pv=$("pv"); pv.classList.toggle("hide",!pvOn||tab==="suggest");
  if(!pvOn||tab==="suggest")return;
  const sel=selEntries();
  const key=sel.length===1?sel[0].id+":"+sel[0].size:"n"+sel.length+":"+sel.reduce((a,b)=>a+(b.size||0),0);
  if(key===pvFor)return; pvFor=key;
  if(!sel.length){pv.innerHTML=`<div class="pvbox"><div class="big">🔍</div><div class="note">Chọn một mục để xem trước</div></div><div class="pvinfo"><p class="k">Nhấn <b>Space</b> để mở Quick Look, <b>⌘⌫</b> để xóa, <b>⇧/⌘-click</b> để chọn nhiều.</p></div>`;return}
  if(sel.length>1){const tot=sel.reduce((a,b)=>a+(b.size||0),0);
    pv.innerHTML=`<div class="pvbox"><div class="big">🗂️</div></div><div class="pvinfo"><h3>${sel.length} mục được chọn</h3><p class="k">Tổng dung lượng <b>${human(tot)}</b></p>
    <dl>${sel.slice(0,12).map(e=>`<dt>${icon(e)}</dt><dd>${esc(e.name)} · ${human(e.size)}</dd>`).join("")}${sel.length>12?`<dt></dt><dd class="k">…và ${sel.length-12} mục khác</dd>`:""}</dl></div>`;return}
  const e=sel[0]; let box="";
  switch(e.preview){
    case "image":box=`<img src="${fileURL(e)}" alt="" onerror="this.onerror=pvThumbFail;this.src='${fileURL(e,"thumb")}'">`;break;
    case "pdf":box=`<iframe src="${fileURL(e)}#view=FitH" title="PDF"></iframe>`;break;
    case "video":box=`<video src="${fileURL(e)}" controls preload="metadata"></video>`;break;
    case "audio":box=`<div class="big">🎵</div><audio src="${fileURL(e)}" controls preload="none" style="position:absolute;bottom:14px"></audio>`;break;
    case "text":box=`<pre id="pvtext">Đang tải…</pre>`;break;
    case "dir":box=`<div class="big" style="font-size:48px">📁</div>`;break;
    default:box=`<img src="${fileURL(e,"thumb")}" alt="" onerror="pvThumbFail.call(this)">`;
  }
  pv.innerHTML=`<div class="pvbox" id="pvbox" ${e.preview==="dir"?'style="height:120px"':""}>${box}</div><div class="pvinfo"><h3>${esc(e.name)}</h3><div class="k">${esc(e.kind||"")} · ${e.size==null?"đang tính…":human(e.size)}</div>
    <dl><dt>Vị trí</dt><dd>${esc(home(e.path))}</dd><dt>Sửa đổi</dt><dd>${macDate(e.mtime)}</dd><dt>Truy cập</dt><dd>${e.never?"Chưa mở bao giờ (Spotlight không có ghi nhận)":macDate(e.used)}</dd>
    ${e.deletable?"":`<dt>Ghi chú</dt><dd>🔒 ${e.kept?"Bạn đã đánh dấu Luôn giữ":"Mục được bảo vệ, không xóa được"}</dd>`}</dl>
    ${e.advice?`<div class="pvsec"><h4>Có nên xóa? <span class="badge ${(RISK[e.risk]||RISK.review)[1]}">${(RISK[e.risk]||RISK.review)[0]}</span></h4>${adviceHTML(e.advice,e.risk)}</div>`:""}
    <div class="pvbtns">${e.is_dir?(tab==="browse"?`<button data-open="${e.id}">Mở thư mục</button>`:""):`<button data-ql="${e.id}">Quick Look ␣</button>`}<button data-reveal2="${e.id}">Hiển thị trong Finder</button></div></div>`;
  if(e.preview==="text")api("/api/text",{id:e.id}).then(r=>{const p=$("pvtext");if(p)p.textContent=r.text!=null?(r.text||"(tệp trống)")+(r.truncated?"\n…":""):"Không đọc được tệp"}).catch(()=>{});
}
function pvThumbFail(){const b=this.parentNode;if(!b)return;const e=selEntries()[0];
  b.style.height="120px";b.innerHTML=`<div class="big" style="font-size:48px">${e?icon(e):"📄"}</div><div class="note">Không có bản xem trước</div>`}
function renderFoot(){
  if(tab==="tools"||tab==="machine"||tab==="activity"||tab==="optim"||tab==="space")return;
  const tableTab=tab!=="suggest";
  $("reveal").style.display=$("tglPv").style.display=tableTab?"":"none";
  if(!tableTab){
    let n=0,s=0;for(const it of items)if(selected.has(it.id)){n++;s+=it.size||0}
    $("sel").textContent=n?`Đã chọn ${n} mục · ${human(s)}${items.some(i=>selected.has(i.id)&&i.size==null)?" + phần không rõ":""}`:"Chưa chọn mục nào";
    $("go").disabled=!n||busy; $("keepBtn").disabled=!items.some(i=>selected.has(i.id)&&i.path); return;
  }
  const sel=selEntries(), del=sel.filter(e=>e.deletable), s=del.reduce((a,b)=>a+(b.size||0),0);
  $("sel").textContent=sel.length?`Đã chọn ${sel.length} mục · ${human(s)}${del.length<sel.length?` (${sel.length-del.length} mục được bảo vệ)`:""}`:"Chưa chọn mục nào";
  $("go").disabled=!del.length||busy; $("reveal").disabled=sel.length!==1; $("keepBtn").disabled=!sel.length;
}
function selectRow(id,ev){
  const t=cur(), order=visibleOrder().map(e=>e.id);
  if(ev&&ev.shiftKey&&t.anchor&&order.includes(t.anchor)){
    const a=order.indexOf(t.anchor),b=order.indexOf(id);
    if(!(ev.metaKey||ev.ctrlKey))t.sel=new Set();
    for(let i=Math.min(a,b);i<=Math.max(a,b);i++)t.sel.add(order[i]);
  }else if(ev&&(ev.metaKey||ev.ctrlKey)){t.sel.has(id)?t.sel.delete(id):t.sel.add(id);t.anchor=id}
  else{t.sel=new Set([id]);t.anchor=id}
  paintSel();
}
function moveSel(d){
  const t=cur(), order=visibleOrder().map(e=>e.id); if(!order.length)return;
  let i=t.anchor?order.indexOf(t.anchor):-1; i=Math.max(0,Math.min(order.length-1,i+d));
  t.sel=new Set([order[i]]);t.anchor=order[i];paintSel();
  const el=document.querySelector(`[data-rid="${order[i]}"]`); if(el)el.scrollIntoView({block:"nearest"});
}
function setTab(name){
  tab=name; for(const b of document.querySelectorAll("#tabs button"))b.classList.toggle("on",b.dataset.tab===name);
  const isTool=name==="tools",isMach=name==="machine",isAct=name==="activity",isOpt=name==="optim",isSp=name==="space";
  $("v-suggest").classList.toggle("on",name==="suggest"); $("v-table").classList.toggle("on",!isTool&&!isMach&&!isAct&&!isOpt&&!isSp&&name!=="suggest");
  $("v-tools").classList.toggle("on",isTool); $("v-machine").classList.toggle("on",isMach); $("v-activity").classList.toggle("on",isAct);
  $("v-optim").classList.toggle("on",isOpt); $("v-space").classList.toggle("on",isSp);
  document.querySelector(".foot").style.display=(isTool||isMach||isAct||isOpt||isSp)?"none":"";
  try{localStorage.setItem("donmac.tab",name)}catch(e){}
  pvFor=null;
  if(isTool){setTool(tool);return}
  if(isMach){loadMachine();return}
  if(isAct){loadActivity();return}
  if(isOpt){setOsub(OP.sub);return}
  if(isSp){setSpsub(SP.sub);return}
  if(name==="suggest"){renderSuggest();renderFoot();return}
  renderTable(); if(!T[name].loaded||name==="browse")loadTab(name);
  $("tbody").focus();
}
async function deleteSelected(){
  const mode=document.querySelector("input[name=mode]:checked").value;
  if(tab==="suggest")return deleteSuggest(mode);
  const del=selEntries().filter(e=>e.deletable); if(!del.length)return;
  const size=del.reduce((a,b)=>a+(b.size||0),0);
  const names=del.slice(0,5).map(e=>"• "+e.name).join("\n")+(del.length>5?`\n…và ${del.length-5} mục khác`:"");
  if(!confirm(`Xóa ${del.length} mục (${human(size)})?\n\n${names}\n\n`+(mode==="permanent"?"⚠️ XÓA VĨNH VIỄN, không khôi phục được.":"Các mục sẽ được chuyển vào Thùng rác.")))return;
  busy=true;renderFoot();$("go").textContent="Đang xóa…";
  let res;try{res=await api("/api/delete",{ids:del.map(e=>e.id),mode})}finally{busy=false;$("go").textContent="Xóa…"}
  const results=res.results||[], ok=results.filter(r=>r.ok), bad=results.filter(r=>!r.ok);
  let msg=`✅ Đã xóa ${ok.length} mục · ${human(ok.reduce((a,b)=>a+(b.size||0),0))}`;
  if(mode==="trash"&&ok.length)msg+="<br><small>Dung lượng được giải phóng sau khi dọn sạch Thùng rác (tab Đề xuất).</small>";
  if(bad.length)msg+="<br>⚠️ Chưa xóa được:<br>"+bad.map(b=>`• ${esc(b.label||b.id)}: ${esc(b.msg)}`).join("<br>");
  toast(msg,bad.length?14000:7000);
  const t=cur(); t.sel=new Set(); pvFor=null;
  for(const k of ["big","downloads"])T[k].loaded=false;
  if(tab==="browse")await openDir(t.dir?t.dir.id:null,false); else await loadTab(tab);
  api("/api/status").then(s=>{if(s.disk){renderDisk(s.disk);items=s.items;renderSuggest()}}).catch(()=>{});
}
async function deleteSuggest(mode){
  const chosen=items.filter(i=>selected.has(i.id));
  const size=chosen.reduce((a,b)=>a+(b.size||0),0);
  const perm=chosen.filter(i=>ALWAYS_PERM.has(i.kind)).length, apps=chosen.filter(i=>i.kind==="app").length, admin=chosen.filter(i=>i.kind==="admin_cmd").length;
  let msg=`Xóa ${chosen.length} mục (${human(size)})?\n\n`+(mode==="permanent"?"⚠️ XÓA VĨNH VIỄN, không khôi phục được.":"Các file/thư mục sẽ được chuyển vào Thùng rác.");
  if(mode==="trash"&&perm)msg+=`\n\nLưu ý: ${perm} mục (Docker, Homebrew, simulator, snapshot, Thùng rác, Logs…) luôn bị xóa vĩnh viễn.`;
  if(apps)msg+=`\n\n${apps} ứng dụng sẽ được chuyển vào Thùng rác. Hãy thoát các app đó trước.`;
  if(admin)msg+=`\n\nmacOS sẽ hỏi mật khẩu máy cho ${admin} mục.`;
  if(!confirm(msg))return;
  busy=true;renderFoot();$("go").textContent="Đang xóa…";
  let res;try{res=await api("/api/delete",{ids:chosen.map(i=>i.id),mode})}finally{busy=false;$("go").textContent="Xóa…"}
  const results=res.results||[], ok=results.filter(r=>r.ok), bad=results.filter(r=>!r.ok);
  for(const r of ok)selected.delete(r.id);
  let t=`✅ Đã xử lý ${ok.length} mục · ${human(ok.reduce((a,b)=>a+(b.size||0),0))}`;
  if(ok.some(r=>(r.msg||"").includes("Thùng rác")))t+="<br><small>Dung lượng được giải phóng sau khi dọn sạch Thùng rác (bấm Quét lại để thấy mục này).</small>";
  if(bad.length)t+="<br>⚠️ Chưa xóa được:<br>"+bad.map(b=>`• ${esc(b.label||b.id)}: ${esc(b.msg)}`).join("<br>");
  toast(t,bad.length?14000:8000); for(const k of ["big","downloads"])T[k].loaded=false; refresh();
}

/* ================= 003: Công cụ ================= */
const TINFO={
  apps:["Gỡ app cùng dữ liệu đi kèm","Liệt kê app đã cài, dung lượng gồm cả dữ liệu trong Library. Xóa sẽ chuyển app và dữ liệu đi kèm vào Thùng rác. Thoát app trước khi xóa."],
  dupes:["File trùng lặp","So sánh nội dung (không chỉ tên) các file từ 1 MB trong thư mục của bạn. Mỗi nhóm giữ lại 1 bản, các bản còn lại được tích sẵn. Quét có thể mất vài phút."],
  orphans:["Dữ liệu mồ côi","Thư mục trong Library mang mã kiểu com.hang.app nhưng không có ứng dụng tương ứng trong Ứng dụng. Mức “Xem lại”: bấm nhãn để đọc giải thích trước khi xóa."],
  ai:["Dấu vết của Claude, Codex, ChatGPT","Các công cụ AI để lại rất nhiều file thừa: phiên bản cũ sau mỗi lần tự cập nhật, transcript và nhật ký của từng phiên, ảnh/file đính kèm, máy ảo Cowork, cache của app. Mỗi mục có nhãn rủi ro và giải thích. Transcript/log cũ bị xóa vĩnh viễn (chỉ file cũ hơn số ngày ghi trên mục)."],
  dev2:["Dọn sâu cho công cụ lập trình","Đi sâu vào Gradle, Android SDK, máy ảo Android, Docker/OrbStack, Node.js và Python: tách từng phần bên trong để biết chính xác GB nằm ở đâu, bản nào cũ có thể bỏ. Mỗi mục đều nói rõ xóa rồi mất gì và cài lại bằng lệnh nào."],
  similar:["Ảnh giống nhau","Tìm ảnh trông giống nhau (cùng ảnh nhưng khác kích cỡ, chỉnh nhẹ…). Chỉ để bạn xem và tự chọn, không tích sẵn gì cả."]};
const CL={busy:false,res:null};
async function cloneDupes(gids){
  if(CL.busy)return;
  if(!confirm(`Gộp ${gids.length} nhóm bằng clone của APFS?\n\nKhông tệp nào bị xóa: mọi đường dẫn vẫn mở được như cũ, chỉ là các bản giống hệt nhau dùng chung dữ liệu trên ổ. Việc này không hoàn tác được nhưng cũng không mất gì.`))return;
  CL.busy=true;CL.res=null;renderTool();
  try{CL.res=await api("/api/dedupe_clone",{gids})}catch(e){CL.res={ok:false,error:"Không gộp được."}}
  CL.busy=false;renderTool();refresh();
  if(CL.res.ok)toast(`✅ Đã gộp ${CL.res.done} tệp · lấy lại ${human(CL.res.freed)}`);
}
const TL={};for(const k of ["apps","dupes","orphans","similar","ai","dev2"])TL[k]={data:null,sel:new Set(),started:false,running:false,step:"",error:null,at:null,open:new Set()};
let tool="apps", tmode="trash";
const flat=n=>{const d=TL[n].data;if(!d)return[];return d.rows?d.rows:(d.groups||[]).flatMap(g=>g.files)};
function setTool(n){
  tool=n;for(const b of document.querySelectorAll("#tsub button"))b.classList.toggle("on",b.dataset.tool===n);
  try{localStorage.setItem("donmac.tool",n)}catch(e){}
  if(!TL[n].started&&(n==="apps"||n==="orphans"||n==="ai"))startTool(n);else renderTool();
}
async function startTool(n){const t=TL[n];t.started=true;t.running=true;t.step="Đang bắt đầu…";t.error=null;renderTool();
  await api("/api/tool",{name:n});pollTool(n)}
async function pollTool(n){
  const r=await api("/api/toolres?name="+n),t=TL[n];if(!r||r.running===undefined)return;
  t.running=r.running;t.step=r.step||"";t.error=r.error||null;t.fda=r.fda;
  if(r.data){t.data=r.data;
    if(r.at!==t.at){t.at=r.at;t.sel=new Set();if(n==="dupes")for(const g of r.data.groups)for(const f of g.files)if(f.id!==g.keep&&f.deletable)t.sel.add(f.id)}
    const ids=new Set(flat(n).map(x=>x.id));t.sel=new Set([...t.sel].filter(i=>ids.has(i)))}
  if(n===tool)renderTool();
  if(r.running)setTimeout(()=>pollTool(n),800);
}
function toolBar(n,pick){
  const t=TL[n],f=flat(n),m=new Map(f.map(x=>[x.id,x])),sz=[...t.sel].reduce((a,i)=>a+((m.get(i)||{}).size||0),0);
  return `<div class="tbar"><button data-tstart="${n}">↻ Quét lại</button>${pick||""}<button data-tclear="${n}">Bỏ chọn</button>
    <span class="sum">${t.sel.size?`Đã chọn ${t.sel.size} mục · ${human(sz)}`:"Chưa chọn mục nào"}</span>
    <div class="grow"><label><input type="radio" name="tmode" value="trash" ${tmode==="trash"?"checked":""}> Thùng rác</label>
    <label><input type="radio" name="tmode" value="permanent" ${tmode==="permanent"?"checked":""}> Xóa vĩnh viễn</label>
    <button class="primary" data-tdel="${n}" ${t.sel.size?"":"disabled"}>Xóa…</button></div></div>`;
}
function renderTool(){
  if(tab!=="tools")return;
  const n=tool,t=TL[n],b=$("tool-body"),[title,desc]=TINFO[n];
  let h=`<div class="tinfo"><h2>${title}</h2><p>${desc}</p></div>`;
  if(t.running){b.innerHTML=h+`<div class="progress"><span class="spin"></span>${esc(t.step)}</div>`;return}
  if(t.error)h+=`<div class="warn">Lỗi khi quét: ${esc(t.error)}</div>`;
  if(!t.data){b.innerHTML=h+`<div class="tools"><button class="small" data-tstart="${n}" style="margin-left:0">Bắt đầu quét</button></div>`;return}
  h+=(n==="apps"||n==="orphans"||n==="ai"||n==="dev2")?rowsHTML(n,t.data):groupsHTML(n,t.data);
  b.innerHTML=h;
}
function rowHTML(n,r){
  const t=TL[n],[rl,rc]=RISK[r.risk]||RISK.review,op=t.open.has(r.id);
  let meta=[r.note];
  if(n==="apps"){meta.push(`app ${human(r.app_size)}`);if(r.left_size)meta.push(`dữ liệu đi kèm ${human(r.left_size)} (${r.leftovers.length} thư mục)`);meta.push(home(r.path))}
  let h=`<label class="row"><input type="checkbox" data-tid="${r.id}" ${t.sel.has(r.id)?"checked":""}>
    <div><div class="name">${esc(r.label)}${r.version?` <span class="mut">${esc(r.version)}</span>`:""}</div><div class="path">${esc(meta.filter(Boolean).join(" · "))}
    <button class="link" data-reveal="${r.id}">Hiện trong Finder</button> <button class="link why" data-twhy="${r.id}">${op?"Ẩn giải thích ▴":"Vì sao? ▾"}</button></div></div>
    <button class="badge ${rc}" data-twhy="${r.id}">${rl}${op?" ▴":" ▾"}</button><span class="size">${human(r.size)}</span></label>`;
  if(op){h+=adviceHTML(r.advice,r.risk);
    const L=r.leftovers||r.locations||(r.extra&&r.extra.length?r.extra.map(home):null);
    if(L&&L.length)h+=`<div class="adv" style="margin-top:-6px"><p><b>${n==="apps"?"Dữ liệu đi kèm sẽ được chuyển cùng:":(n==="ai"?"Cùng được xóa:":"Các vị trí:")}</b></p><div class="path">${L.map(esc).join("<br>")}</div></div>`}
  return h;
}
function rowsHTML(n,d){
  const t=TL[n],rows=d.rows;
  let h="";
  if(n==="orphans"&&d.limited)h+=`<div class="warn">Chưa có “Toàn quyền truy cập ổ đĩa” nên chưa thấy hết dữ liệu (Containers, Group Containers…). <button class="small" data-act="open_fda">Mở cài đặt quyền</button></div>`;
  if(!rows.length)return h+`<div class="empty">${n==="apps"?"Không có ứng dụng nào để gỡ.":n==="ai"?"Không thấy dấu vết đáng kể nào của Claude, Codex, ChatGPT 🎉":n==="dev2"?"Không thấy cache lập trình nào đáng kể 🎉":"Không thấy dữ liệu mồ côi nào 🎉"}</div>`;
  const pick=(n==="apps")?`<button data-tpick="${n}">Chọn app lâu không mở</button>`:(n==="ai"||n==="dev2")?`<button data-tpick="${n}">Chọn mục “An toàn”</button>`:"";
  if(n==="dev2")h+=`<p class="mut" style="margin:0 0 10px">Tổng ${human(d.total||0)} trong ${rows.length} mục. Các mục “An toàn” đều tự tải/tạo lại được.</p>`;
  h+=toolBar(n,pick);
  const grouped=rows.some(r=>r.group);
  const sets=grouped?[...new Set(rows.map(r=>r.group||"Khác"))].map(g=>[g,rows.filter(r=>(r.group||"Khác")===g)]):[[null,rows]];
  for(const [g,rs] of sets)
    h+="<section>"+(g?`<div class="sh" style="cursor:default"><input type="checkbox" data-tgrp="${esc(g)}" ${rs.every(r=>t.sel.has(r.id))?"checked":""} title="Chọn cả nhóm"><h2>${esc(g)}</h2><div class="total">${human(rs.reduce((a,b)=>a+(b.size||0),0))}</div></div>`:"")+`<div class="rows">`+rs.map(r=>rowHTML(n,r)).join("")+"</div></section>";
  return h;
}
function groupsHTML(n,d){
  const t=TL[n];
  if(d.unavailable)return `<div class="warn">${esc(d.unavailable)}</div>`;
  if(!d.groups.length)return `<div class="empty">${n==="dupes"?"Không thấy file trùng lặp nào 🎉":"Không thấy ảnh nào giống nhau."}</div>`;
  const pick=n==="dupes"?`<button data-tpick="dupes">Chọn lại tự động</button>`:`<button data-tpick="similarAll">Chọn tất cả ảnh</button><button data-tpick="similarRest">Chọn tất cả trừ ảnh lớn nhất mỗi nhóm</button>`;
  let h=`<p class="mut" style="margin:0 0 10px">${n==="dupes"?`${d.groups.length} nhóm · có thể thu hồi ${human(d.wasted)} (đã xét ${d.scanned} file)`:`${d.groups.length} nhóm ảnh giống nhau (đã xét ${d.checked} ảnh)`}</p>`+toolBar(n,pick);
  if(n==="dupes")h+=`<div class="verd" style="margin:0 0 12px"><b>⧉ Không muốn xóa bản nào?</b> Ổ định dạng APFS cho phép nhiều tệp dùng chung một khối dữ liệu.
    Gộp bằng clone sẽ <b>giữ nguyên mọi đường dẫn</b>, mở file nào cũng được, mà vẫn lấy lại khoảng <b>${human(d.wasted)}</b>. Không có gì bị xóa.
    <button class="small" style="margin-left:0" id="cloneAll" ${CL.busy?"disabled":""}>${CL.busy?"Đang gộp…":"Gộp tất cả "+d.groups.length+" nhóm"}</button>
    ${CL.res?`<div class="aflag ${CL.res.ok?"warn":"bad"}" style="margin-top:8px">${CL.res.ok?`✅ Đã gộp ${CL.res.done} tệp, lấy lại khoảng ${human(CL.res.freed)}${CL.res.real&&CL.res.real>0?` (đo được ${human(CL.res.real)} trống thêm)`:""}.`:"⚠️ "+esc(CL.res.error||"")}
      ${CL.res.skipped&&CL.res.skipped.length?`<div class="mut">Bỏ qua ${CL.res.skipped.length}: ${esc(CL.res.skipped.slice(0,3).join("; "))}</div>`:""}</div>`:""}</div>`;
  for(const g of d.groups){
    if(n==="dupes"){
      h+=`<section><div class="sh" style="cursor:default"><input type="checkbox" data-tgid="${g.gid}" ${g.files.filter(f=>f.id!==g.keep&&f.deletable).every(f=>t.sel.has(f.id))?"checked":""} title="Chọn các bản thừa trong nhóm (giữ lại bản đề xuất)"><h2>${g.files.length} bản giống nhau</h2><span class="desc">mỗi bản ${human(g.size)} · tick các bản muốn bỏ, luôn giữ lại ít nhất 1 bản · <button class="link" data-tclone="${g.gid}">⧉ Gộp nhóm này</button></span><div class="total">${human(g.wasted)}</div></div><div class="rows">`;
      for(const f of g.files){
        const th=f.preview==="image"?`<img class="th" loading="lazy" src="${fileURL(f)}" onerror="this.style.display='none'">`:"";
        h+=`<label class="row"><input type="checkbox" data-tid="${f.id}" ${t.sel.has(f.id)?"checked":""} ${f.deletable?"":"disabled"}>
          <div><div class="name">${th}${esc(f.name)}</div><div class="path">${esc(home(f.path))} · sửa ${esc(macDate(f.mtime))}
          <button class="link" data-reveal="${f.id}">Hiện trong Finder</button>${f.preview!=="none"&&f.preview!=="dir"?` <button class="link" data-ql="${f.id}">Xem nhanh</button>`:""}</div></div>
          <span>${f.id===g.keep?'<span class="badge keep">Đề xuất giữ</span>':(f.kept?"🔒 Luôn giữ":"")}</span><span class="size">${human(f.size)}</span></label>`}
      h+="</div></section>";
    }else{
      h+=`<section><div class="sh" style="cursor:default"><input type="checkbox" data-tgid="${g.gid}" ${g.files.filter(f=>f.deletable).every(f=>t.sel.has(f.id))?"checked":""} title="Chọn tất cả ảnh trong nhóm"><h2>${g.files.length} ảnh giống nhau</h2><span class="desc">ảnh lớn nhất ở đầu · tick các ảnh muốn bỏ</span><div class="total">${human(g.size)}</div></div><div class="sgrid">`;
      for(const f of g.files)h+=`<label class="scard"><input type="checkbox" data-tid="${f.id}" ${t.sel.has(f.id)?"checked":""} ${f.deletable?"":"disabled"}>
        <img loading="lazy" src="${fileURL(f)}" alt="" onerror="this.onerror=null;this.src='${fileURL(f,"thumb")}'" data-ql="${f.id}"><span class="mut">${esc(f.name)}</span><span class="mut">${human(f.size)} · ${esc(macDate(f.mtime))}</span></label>`;
      h+="</div></section>";
    }
  }
  return h;
}
async function toolDelete(n){
  const t=TL[n],m=new Map(flat(n).map(x=>[x.id,x])),ids=[...t.sel].filter(i=>m.has(i));if(!ids.length)return;
  const size=ids.reduce((a,i)=>a+(m.get(i).size||0),0);
  const names=ids.slice(0,5).map(i=>"• "+(m.get(i).label||m.get(i).name)).join("\n")+(ids.length>5?`\n…và ${ids.length-5} mục khác`:"");
  let msg=`Xóa ${ids.length} mục (${human(size)})?\n\n${names}\n\n`+(tmode==="permanent"?"⚠️ XÓA VĨNH VIỄN, không khôi phục được.":"Các mục sẽ được chuyển vào Thùng rác.");
  if(n==="apps")msg+="\n\nHãy thoát các app này trước khi xóa.";
  const pr=ids.filter(i=>m.get(i).kind==="prune_old").length;
  if(pr&&tmode==="trash")msg+=`\n\nLưu ý: ${pr} mục (transcript, nhật ký, ảnh cũ…) luôn bị xóa vĩnh viễn, chỉ các file cũ hơn số ngày ghi trên mục.`;
  if(n==="ai")msg+="\n\nNên thoát Claude, Codex, ChatGPT trước khi xóa.";
  if(!confirm(msg))return;
  let res;try{res=await api("/api/delete",{ids,mode:tmode})}catch(e){return}
  const results=res.results||[],ok=results.filter(r=>r.ok),bad=results.filter(r=>!r.ok);
  let out=`✅ Đã xóa ${ok.length} mục · ${human(ok.reduce((a,b)=>a+(b.size||0),0))}`;
  if(bad.length)out+="<br>⚠️ Chưa xóa được:<br>"+bad.map(b=>`• ${esc(b.label||b.id)}: ${esc(b.msg)}`).join("<br>");
  toast(out,bad.length?14000:7000);
  t.sel=new Set();for(const k of ["big","downloads"])T[k].loaded=false;
  await pollTool(n);api("/api/status").then(s=>{if(s.disk){renderDisk(s.disk);items=s.items;renderSuggest()}}).catch(()=>{});
}

/* ================= 004: Hoạt động ================= */
let LIGHT=false;try{LIGHT=localStorage.getItem("donmac.light")==="1"}catch(e){}
let AWAY=false;
const idle=()=>AWAY||document.hidden;
const every=ms=>LIGHT?Math.round(ms*2.5):ms;
for(const ev of ["visibilitychange","blur","focus"])window.addEventListener(ev,()=>{
  const was=AWAY;AWAY=document.hidden||!document.hasFocus();
  if(was&&!AWAY){if(tab==="activity")pollActivity();if(tab==="optim"&&OP.sub)setOsub(OP.sub)}
});
const AC={data:null,sort:"mem",open:new Set(),tabs:{},timer:null,paused:false,hideSys:false,q:"",more:false,downAt:0,busy:false,memOpen:"app"};
const VB={close:"b-careful",maybe:"b-review",using:"b-info",keep:"b-mute",sys:"b-mute",fix:"b-careful",self:"b-mute"};
const vbadge=v=>v?`<span class="badge ${VB[v.v]||"b-mute"}">${esc(v.label)}</span>`:"";
const trendH=t=>t==null||Math.abs(t)<30e6?"":`<span class="trend ${t>0?"up":"dn"}">${t>0?"↑":"↓"} ${human(Math.abs(t))}/phút</span>`;
const MEMINFO={
  app:["Ứng dụng","RAM mà các app và tiến trình đang giữ để chạy: tab, tài liệu, dữ liệu đang mở. Đây là phần bạn giảm được bằng cách đóng app/tab."],
  wired:["Hệ thống giữ cố định","Nhân macOS, driver, bộ nhớ đồ họa và RAM cấp cho máy ảo đang chạy. Phần này không nén, không đẩy ra ổ đĩa được. Không giải phóng trực tiếp; tắt máy ảo (OrbStack, Docker, Android Emulator) sẽ giảm."],
  comp:["Đã nén","RAM lâu không dùng được macOS nén lại để nhường chỗ cho app khác. Nén ít là bình thường; nén nhiều (vài GB) nghĩa là RAM đang thiếu, CPU phải tốn công nén/giải nén nên máy hơi chậm. Đóng app rảnh sẽ giảm."],
  cache:["Bộ nhớ đệm file","File vừa đọc được giữ lại trong RAM để mở lại nhanh hơn. Đây không phải RAM “bị chiếm”: macOS tự bỏ ngay khi app cần chỗ. Không cần làm gì."],
  swap:["Swap","Phần RAM bị đẩy tạm ra ổ SSD khi thiếu. Vài GB trên máy 16 GB là chuyện thường; nếu nó tăng liên tục và máy chậm thì nên đóng app. Khởi động lại máy sẽ xóa sạch swap."]};
try{AC.sort=localStorage.getItem("donmac.asort")||"mem";AC.hideSys=localStorage.getItem("donmac.asys")==="1"}catch(e){}
const PRESS={normal:["Bình thường","d-safe","RAM đủ dùng. “Đã dùng” cao không có nghĩa là xấu: macOS cố tình dùng RAM trống làm bộ nhớ đệm cho nhanh. Điều cần xem là Áp lực bộ nhớ."],
  warn:["Cao","d-review","RAM sắp không đủ: macOS đang nén bộ nhớ và đẩy ra ổ đĩa (swap). Đóng bớt app/tab nặng để máy mượt lại."],
  critical:["Quá tải","d-careful","RAM không đủ: máy sẽ giật, lag. Đóng ngay các app/tab nặng nhất bên dưới."]};
function loadActivity(){
  $("asys").checked=AC.hideSys;$("alight").checked=LIGHT;
  if(!AC.data)$("a-sum").innerHTML=`<div class="card"><span class="spin"></span>Đang đọc hoạt động của máy…</div>`;
  if(AC.timer)clearInterval(AC.timer);
  pollActivity();
  AC.timer=setInterval(()=>{if(tab!=="activity"||dead){clearInterval(AC.timer);AC.timer=null;return}if(!AC.paused&&!idle())pollActivity()},every(3500));
}
async function pollActivity(){
  if(AC.busy)return;AC.busy=true;
  try{const r=await api("/api/activity");if(r&&r.groups){AC.data=r;
    const go=()=>{if(SS.open)return;if(Date.now()-AC.downAt<700)return setTimeout(go,300);renderActivity()};go()}}catch(e){}
  AC.busy=false;
}
const gkey=k=>(AC.data?AC.data.groups:[]).find(g=>g.key===k);
function infoBox(i,risk){
  if(!i)return"";
  return `<div class="adv adv-${risk}"><p><b>Đây là gì:</b> ${esc(i.what)}</p>
    <div class="g"><div><h4>📈 Vì sao tốn RAM/CPU</h4><p>${esc(i.why)}</p></div><div><h4>✅ Nên làm gì</h4><p>${esc(i.act)}</p></div></div>
    ${i.when?`<p class="when"><b>🕒 Nên đóng khi nào:</b> ${esc(i.when)}</p>`:""}</div>`;
}
function renderActivity(){
  const r=AC.data;if(!r)return;
  if(AC.pendingTabs){const k=AC.pendingTabs;AC.pendingTabs=null;if(r.groups.some(g=>g.key===k)){loadTabs(k,false);return}}
  for(const b of document.querySelectorAll("[data-asort]"))b.classList.toggle("on",b.dataset.asort===AC.sort);
  $("apause").textContent=AC.paused?"▶ Tiếp tục":"⏸ Tạm dừng";
  $("astamp").textContent=AC.paused?"Đã tạm dừng":(LIGHT?"Tiết kiệm: cập nhật ~9 giây":"Cập nhật mỗi 3,5 giây")+" · dừng khi bạn chuyển sang app khác";
  const m=r.mem;
  if(m){const P=PRESS[m.pressure]||PRESS.normal,w=x=>(x/m.total*100).toFixed(1)+"%";
    $("a-sum").innerHTML=`<div class="card"><h2 class="apress"><span class="dot ${P[1]}"></span>Áp lực bộ nhớ: ${P[0]}</h2>
      <p class="k">${P[2]}</p>
      <div class="amem"><div class="c-app" data-amem="app" title="Ứng dụng" style="width:${w(m.app)}"></div><div class="c-wired" data-amem="wired" title="Hệ thống giữ cố định" style="width:${w(m.wired)}"></div><div class="c-comp" data-amem="comp" title="Đã nén" style="width:${w(m.compressed)}"></div></div>
      <div class="alg"><span style="padding:2px 0"><b>${human(m.used)}</b> / ${human(m.total)} đã dùng</span>
        ${[["app","c-app",m.app],["wired","c-wired",m.wired],["comp","c-comp",m.compressed],["cache","",m.cached],["swap","",m.swap_used]].map(([k,c,v])=>
          `<button data-amem="${k}" class="${AC.memOpen===k?"on":""}">${c?`<i class="${c}"></i>`:""}${MEMINFO[k][0]} ${human(v)} ▾</button>`).join("")}
        <span style="padding:2px 0">CPU tổng ${String(r.cpu).replace(".",",")}% (${r.ncpu} nhân)</span></div>
      ${AC.memOpen?memPanel(r,m):""}</div>`;
  }else $("a-sum").innerHTML=`<div class="card"><h2>Bộ nhớ</h2><p class="k">Chỉ đọc được số liệu RAM trên macOS. CPU tổng ${r.cpu}%.</p></div>`;
  const ic={bad:"⛔",warn:"⚠️",info:"💡"};
  $("a-sug").innerHTML=r.suggest.length?`<div class="card"><h2>Nên làm gì bây giờ</h2>${r.suggest.map(s=>{const a=s.act;let b="";
      if(a&&a.kind==="kill")b=`<button class="small" data-akill="${a.pid}" data-aname="${esc(a.name)}">${esc(a.label)}</button>`;
      if(a&&a.kind==="tabs")b=`<button class="small" data-atabs="${esc(a.key)}">${esc(a.label)}</button>`;
      if(a&&a.kind==="open")b=`<button class="small" data-aopen="${esc(a.key)}">${esc(a.label)}</button>`;
      return `<div class="sug"><span>${ic[s.lv]||"💡"}</span><span class="tx">${esc(s.t)}</span>${b}</div>`}).join("")}</div>`:"";
  if(SS.open){$("a-sug").innerHTML="";$("a-list").innerHTML=sessionHTML();return}
  const q=AC.q.trim().toLowerCase();
  let gs=r.groups.filter(g=>(!AC.hideSys||!g.system)&&(!q||g.label.toLowerCase().includes(q)||g.procs.some(p=>p.name.toLowerCase().includes(q))));
  gs=gs.slice().sort((a,b)=>AC.sort==="cpu"?b.cpu-a.cpu:b.mem-a.mem);
  const max=Math.max(1,...gs.map(g=>AC.sort==="cpu"?g.cpu:g.mem)),lim=AC.more?gs.length:50;
  const cpu=x=>String(x).replace(".",",")+"%";
  $("a-list").innerHTML=`<div class="card" style="padding:8px 8px 4px"><div class="ahead"><span></span><span>Ứng dụng / tiến trình (${gs.length})</span><span class="r">Tiến trình</span><span class="r">RAM</span><span class="r">CPU</span></div>
    ${gs.slice(0,lim).map(g=>{const op=AC.open.has(g.key),bad=g.flags.some(f=>f.lv==="bad"),pct=(AC.sort==="cpu"?g.cpu:g.mem)/max*100;
      return `<div class="arow ${op?"open":""} ${g.system?"sys":""} ${(g.cpu>=80||bad)?"hot":""}" data-agrp="${esc(g.key)}">
        <span class="caret">▸</span><span class="an">${esc(g.label)} ${vbadge(g.verdict)}
          ${g.browser?`<span class="badge b-safe">trình duyệt</span>`:""}${g.owner?` <span class="mut">· mở bởi ${esc(g.owner)}</span>`:""}</span>
        <span class="r mut">${g.n}</span><span class="r">${human(g.mem)}${trendH(g.trend)}</span><span class="r acpu">${cpu(g.cpu)}</span>
        <div class="abar"><div style="width:${pct.toFixed(1)}%"></div></div></div>${op?groupDetail(g):""}`}).join("")}
    ${gs.length>lim?`<div style="padding:8px"><button class="link" id="amore">Hiện thêm ${gs.length-lim} mục</button></div>`:""}</div>`;
}
function memPanel(r,m){
  const k=AC.memOpen,[t,d]=MEMINFO[k];
  if(k!=="app")return `<div class="mpanel"><p><b>${t}</b></p><p>${d}</p>${k==="wired"?wiredHint(r):""}</div>`;
  const us=r.groups.filter(g=>!g.system&&!g.self),sum=us.reduce((a,g)=>a+g.mem,0),top=us.slice(0,12),mx=Math.max(1,...top.map(g=>g.mem));
  const cl=us.filter(g=>g.verdict.v==="close"),mb=us.filter(g=>g.verdict.v==="maybe");
  const save=cl.reduce((a,g)=>a+g.mem,0),save2=mb.reduce((a,g)=>a+g.mem,0);
  const ans=m.pressure==="normal"
    ?`Chưa bắt buộc: Áp lực bộ nhớ bình thường nên RAM còn đủ. ${cl.length?`Tuy vậy ${cl.map(g=>g.label).join(", ")} đang rảnh mà giữ ${human(save)}, đóng đi máy sẽ thoáng hơn.`:"Chỉ đóng nếu máy chậm."}`
    :`Có: máy đang thiếu RAM. ${cl.length?`Đóng ${cl.map(g=>g.label).join(", ")} lấy lại khoảng ${human(save)}.`:"Đóng bớt các app lớn dưới đây mà bạn không dùng."}`;
  return `<div class="mpanel"><p><b>Ứng dụng ${human(m.app)} gồm những gì?</b> ${d}</p>
    <p class="ans">Có nên đóng không? ${esc(ans)}${save2?` Nếu cần thêm, các app “Có thể đóng” giữ thêm ${human(save2)}.`:""}</p>
    <table class="mini"><tr><th>App</th><th class="r">RAM</th><th style="width:22%"></th><th>Có nên đóng?</th><th></th></tr>
    ${top.map(g=>`<tr><td><b>${esc(g.label)}</b>${trendH(g.trend)}</td><td class="num">${human(g.mem)}</td><td><div class="bar" style="margin:0"><div style="width:${(g.mem/mx*100).toFixed(0)}%"></div></div></td>
      <td>${vbadge(g.verdict)}<div class="vt">${esc(g.verdict.t)}</div></td><td class="r"><button class="link" data-aopen="${esc(g.key)}">Chi tiết</button></td></tr>`).join("")}</table>
    <p class="vt" style="margin-top:6px">Tổng RAM của các app (${human(sum)}) có thể khác con số Ứng dụng vì mỗi app được tính cả phần đã bị nén, giống cột Bộ nhớ của Giám sát hoạt động.</p></div>`;
}
function wiredHint(r){
  const vm=r.groups.filter(g=>/qemu|virtualization|orbstack|docker|emulator|vmware|parallels|utm/i.test(g.label+" "+(g.bid||"")));
  return vm.length?`<p>Máy ảo đang chạy: <b>${vm.map(g=>esc(g.label)+" "+human(g.mem)).join(", ")}</b>. Tắt chúng khi không dùng sẽ giảm phần này.</p>`:"";
}
function groupDetail(g){
  const risk=g.flags.some(f=>f.lv==="bad")?"careful":g.system?"safe":"review";
  const tot=AC.data.mem?AC.data.mem.total:0;
  let h=`<div class="adet"><div class="verd"><b>Có nên đóng?</b> ${vbadge(g.verdict)}${esc(g.verdict.t)}</div>
    ${g.flags.map(f=>`<div class="aflag ${f.lv}">${f.lv==="bad"?"⛔":"⚠️"} ${esc(f.t)}</div>`).join("")}
    <div class="astats"><span>RAM <b>${human(g.mem)}</b>${tot?` (${(g.mem/tot*100).toFixed(1).replace(".",",")}% RAM máy)`:""}</span>
      <span>CPU lúc này <b>${String(g.cpu).replace(".",",")}%</b></span><span>CPU trung bình <b>${String(g.avg).replace(".",",")}%</b></span>
      <span>Đã chạy <b>${dur(g.etime)}</b></span><span><b>${g.n}</b> tiến trình</span>
      <span>Xu hướng RAM <b>${g.trend==null?"đang theo dõi…":(Math.abs(g.trend)<30e6?"ổn định":(g.trend>0?"tăng ":"giảm ")+human(Math.abs(g.trend))+"/phút")}</b></span>
      ${g.idle?`<span><b>Đang rảnh</b> (gần như không dùng CPU)</span>`:""}</div>
    ${g.trend!=null&&g.trend>100e6?`<div class="aflag warn">⚠️ RAM đang tăng đều ${human(g.trend)}/phút. Nếu cứ tăng mãi khi bạn không làm gì, app có thể bị rò rỉ bộ nhớ: thoát và mở lại app sẽ lấy lại RAM.</div>`:""}
    ${g.breakdown.length?`<div class="chips">${g.breakdown.map(b=>`<span>${esc(b.label)}: <b>${human(b.mem)}</b> (${b.n})</span>`).join("")}</div>`:""}
    ${infoBox(g.info,risk)}<div class="btns">`;
  if(g.browser)h+=`<button class="small" data-atabs="${esc(g.key)}">🔍 Xem tab nào nặng nhất</button>`;
  if(g.can_quit)h+=`<button class="small" data-aquit="${esc(g.key)}">Thoát ${esc(g.label)}</button><button class="small" style="background:var(--danger)" data-aquit="${esc(g.key)}" data-force="1">Buộc thoát</button>`;
  h+=`</div>`;
  if(g.browser&&AC.tabs[g.key])h+=tabsHTML(g);
  h+=`<table class="mini"><tr><th>Tiến trình</th><th>Loại</th><th class="r">PID</th><th class="r">RAM</th><th class="r">CPU</th><th class="r" title="CPU trung bình từ lúc tiến trình chạy">CPU TB</th><th class="r">Đã chạy</th><th></th></tr>
    ${g.procs.map(p=>`<tr class="${p.flags.some(f=>f.lv==="bad")?"bad":""}"><td>${esc(p.name)}${p.flags.map(f=>`<div class="mut" style="color:var(--${f.lv==="bad"?"careful":"review"})">${esc(f.t)}</div>`).join("")}</td>
      <td class="mut">${esc(p.tlabel||(p.user!==g.procs[0].user?p.user:""))}</td><td class="num mut">${p.pid}</td>
      <td class="num">${p.exact?"":"≈"}${human(p.mem)}</td><td class="num">${String(p.cpu).replace(".",",")}%</td><td class="num mut">${String(p.avg).replace(".",",")}%</td>
      <td class="num mut">${dur(p.etime)}</td><td class="r">${p.killable?`<button class="link" data-akill="${p.pid}" data-aname="${esc(p.name)}">Buộc dừng</button>`:""}</td></tr>
      ${p.info?`<tr class="pinfo"><td colspan="8">${esc(p.info.what)} ${esc(p.info.act)}</td></tr>`:""}`).join("")}</table>
    ${g.n>g.procs.length?`<p class="mut">… và ${g.n-g.procs.length} tiến trình nhỏ hơn.</p>`:""}
    <p class="mut" style="font-size:11.5px;word-break:break-all">${esc(g.bundle||g.procs[0].path)}</p></div>`;
  return h;
}
function tabsHTML(g){
  const t=AC.tabs[g.key];
  if(t.loading)return `<div class="tabsbox"><span class="spin"></span>${t.measure?"Đang đo bộ nhớ từng tab (có thể mất vài chục giây)…":"Đang đọc danh sách tab…"}</div>`;
  if(t.error)return `<div class="tabsbox"><b>${esc(t.error)}</b>${t.hint?`<p class="mut">${esc(t.hint)}</p>`:""}${t.perm?`<button class="small" style="margin-left:0" data-act="open_automation">Mở cài đặt Tự động hóa</button>`:""}</div>`;
  const mx=Math.max(1,...t.tabs.map(x=>x.score));
  return `<div class="tabsbox"><p style="margin:0 0 6px"><b>${t.count} tab</b> · ${esc(t.browser)} dùng tổng ${human(t.total)} qua ${t.n_renderers} tiến trình trang web${t.renderers.length?` (nặng nhất: ${t.renderers.slice(0,4).map(human).join(", ")})`:""}${t.ext_mem?` · tiện ích mở rộng ${human(t.ext_mem)}`:""}${t.gpu_mem?` · đồ họa ${human(t.gpu_mem)}`:""}.</p>
    <p class="mut" style="margin:0 0 8px;font-size:12.5px">${t.measured?"Con số là bộ nhớ JavaScript đo trực tiếp trong từng tab: phần lớn nhất nhưng chưa gồm ảnh/video đang giải mã, nên RAM thật cao hơn một chút.":`Ước tính: chia ${human(t.render_total||0)} RAM của các tiến trình trang web theo loại trang (video, phim, mạng xã hội nặng hơn trang thường). macOS không cho biết tab nào ứng với tiến trình nào, nên muốn số chính xác hãy bấm Đo.`}
      ${t.can_measure&&!t.measured?` <button class="link" data-ameasure="${esc(g.key)}">📏 Đo chính xác từng tab</button>`:""}${t.measured?` <button class="link" data-ameasure="${esc(g.key)}">↻ Đo lại</button>`:""}</p>
    ${t.n_close?`<div class="verd"><b>Gợi ý:</b> đóng <b>${t.n_close} tab</b> được đánh dấu “Nên đóng” (tab đang xem không bị đụng tới), lấy lại khoảng <b>${human(t.close_mem)}</b>.
      <button class="small" data-aclose="${esc(g.key)}" data-amode="close">Đóng ${t.n_close} tab nên đóng</button></div>`:""}
    ${t.sites&&t.sites.length?`<div class="chips">${t.sites.map(x=>`<span><b>${esc(x.site)}</b>: ${x.n} tab ≈ ${human(x.mem)}${x.closable?` <button class="link" style="padding:0 2px" data-aclose="${esc(g.key)}" data-amode="site" data-asite="${esc(x.site)}">Đóng ${x.closable} tab${x.active?" (giữ tab đang xem)":""}</button>`:""}</span>`).join("")}</div>`:""}
    ${t.js_off?`<div class="aflag warn">Chưa đo được: ${esc(t.browser)} đang tắt quyền chạy JavaScript từ AppleScript. Bật bằng menu <b>Xem → Nhà phát triển → Cho phép JavaScript từ Apple Events</b> (View → Developer → Allow JavaScript from Apple Events), rồi bấm Đo lại. Spotless Mac chỉ đọc con số bộ nhớ, không đọc nội dung trang. Lưu ý: tab đang ngủ (Tiết kiệm bộ nhớ) có thể bị đánh thức khi đo.</div>`:""}
    ${t.tabs.map((x,i)=>`<div class="tabrow ${x.close?"cl":""}"><span class="rk">${i+1}</span>
      <div class="tt"><b>${esc(x.title||x.url||"(không tên)")}</b><span class="mut">${esc(x.host)}</span>
        ${x.active?` <span class="badge b-safe">đang xem</span>`:""}${x.dup?` <span class="badge b-review">mở trùng</span>`:""}${x.loading?` <span class="badge b-review">đang tải</span>`:""}
        <div class="why">${esc(x.why)}</div>${x.close?`<div class="rs">👉 Nên đóng: ${esc(x.reason)}</div>`:""}</div>
      <div class="sz" title="Khoảng thường gặp cho loại trang này: ${human(x.lo)}–${human(x.hi)}">${x.heap!=null?human(x.heap):(t.measured?`<span class="mut">chưa đo được</span>`:`≈ ${human(x.est)} <span class="mut" style="font-size:11px">ước tính</span>`)}<div class="bar"><div style="width:${Math.max(2,x.score/mx*100).toFixed(0)}%"></div></div></div>
      <div style="white-space:nowrap"><button class="link" data-atabact="focus" data-akey="${esc(g.key)}" data-ai="${i}">Chuyển tới</button><button class="link" style="color:var(--danger)" data-atabact="close" data-akey="${esc(g.key)}" data-ai="${i}">Đóng tab</button></div></div>`).join("")}</div>`;
}
async function loadTabs(key,measure){
  const g=gkey(key);if(!g)return;
  AC.open.add(key);AC.tabs[key]={loading:true,measure};renderActivity();
  try{AC.tabs[key]=await api("/api/tabs",{bid:g.bid,measure})}catch(e){AC.tabs[key]={error:"Không đọc được tab."}}
  renderActivity();
}
document.addEventListener("pointerdown",()=>{AC.downAt=Date.now()},true);
document.addEventListener("input",e=>{if(e.target.id==="aq"){AC.q=e.target.value;renderActivity()}});
document.addEventListener("change",e=>{
  const sk=e.target.closest("[data-sskey]");
  if(sk){SS.sel=SS.sel||new Set();e.target.checked?SS.sel.add(sk.dataset.sskey):SS.sel.delete(sk.dataset.sskey);renderActivity();return}
  if(e.target.id==="alight"){LIGHT=e.target.checked;try{localStorage.setItem("donmac.light",LIGHT?"1":"0")}catch(_){}
    OP.power=null;toast(LIGHT?"Đã bật chế độ tiết kiệm":"Đã tắt chế độ tiết kiệm");if(tab==="activity")loadActivity();return}
  if(e.target.id==="asys"){AC.hideSys=e.target.checked;try{localStorage.setItem("donmac.asys",AC.hideSys?"1":"0")}catch(_){}renderActivity()}});
document.addEventListener("click",async e=>{
  if(tab!=="activity")return;
  const so=e.target.closest("[data-asort]");if(so){AC.sort=so.dataset.asort;try{localStorage.setItem("donmac.asort",AC.sort)}catch(_){}renderActivity();return}
  if(e.target.closest("#assion")){loadSession();return}
  if(e.target.closest("#ssClose")){SS.open=false;SS.sel=null;renderActivity();return}
  if(e.target.closest("#ssAll")){SS.sel=new Set((SS.data.items||[]).map(x=>x.key));renderActivity();return}
  if(e.target.closest("#ssNone")){SS.sel=new Set();renderActivity();return}
  if(e.target.closest("#ssGo")){
    const keys=[...(SS.sel||[])];if(!keys.length)return;
    const names=(SS.data.items||[]).filter(x=>SS.sel.has(x.key));
    if(!confirm(`Dừng ${keys.length} mục?\n\n${names.slice(0,10).map(x=>"• "+x.label).join("\n")}${keys.length>10?"\n…":""}\n\nApp có tài liệu chưa lưu sẽ hỏi bạn trước khi thoát.`))return;
    SS.busy=true;SS.res=null;renderActivity();
    try{SS.res=await api("/api/end_session",{keys})}catch(_){SS.res={ok:false,error:"Không thực hiện được."}}
    SS.busy=false;
    try{SS.data=await api("/api/session")}catch(_){}
    SS.sel=new Set((SS.data.items||[]).filter(x=>x.on).map(x=>x.key));
    renderActivity();pollActivity();
    if(SS.res.ok)toast(`✅ Đã dừng ${SS.res.done.length} mục${SS.res.freed?` · giải phóng ${human(SS.res.freed)}`:""}`);
    return}
  if(e.target.closest("#apause")){AC.paused=!AC.paused;if(!AC.paused)pollActivity();renderActivity();return}
  if(e.target.closest("#amore")){AC.more=true;renderActivity();return}
  const mm=e.target.closest("[data-amem]");if(mm){AC.memOpen=AC.memOpen===mm.dataset.amem?"":mm.dataset.amem;renderActivity();return}
  const k=e.target.closest("[data-akill]");
  if(k){const pid=+k.dataset.akill,name=k.dataset.aname;let p=null;for(const g of AC.data.groups)for(const x of g.procs)if(x.pid===pid)p=x;
    const note=p&&p.info&&p.info.close==="ok"?p.info.act:"Chương trình sẽ bị tắt ngay; dữ liệu chưa lưu trong nó sẽ mất. Nếu là tiến trình phụ của một app, phần tương ứng của app (ví dụ một tab) sẽ báo lỗi.";
    if(!confirm(`Buộc dừng “${name}” (PID ${pid})?\n\n${note}`))return;
    const r=await api("/api/proc_kill",{pid,name});toast(r.ok?`✅ Đã dừng ${esc(name)}`:`⚠️ ${esc(r.error||"Không dừng được")}`);pollActivity();return}
  const qt=e.target.closest("[data-aquit]");
  if(qt){const g=gkey(qt.dataset.aquit);if(!g)return;const force=qt.dataset.force==="1";
    if(!confirm(force?`Buộc thoát ${g.label}?\n\nApp bị tắt ngay, dữ liệu chưa lưu sẽ mất. Chỉ dùng khi app treo hoặc không chịu thoát.`:`Thoát ${g.label}?\n\nGiống bấm ⌘Q: app sẽ hỏi lưu nếu còn tài liệu chưa lưu.`))return;
    const r=await api("/api/app_quit",{bundle:g.bundle,force});toast(r.ok?`✅ Đã yêu cầu ${esc(g.label)} thoát`:`⚠️ ${esc(r.error||"Không thoát được")}`);setTimeout(pollActivity,1500);return}
  const tb=e.target.closest("[data-atabs]");if(tb){loadTabs(tb.dataset.atabs,false);setTimeout(()=>{const el=document.querySelector(`[data-agrp="${CSS.escape(tb.dataset.atabs)}"]`);if(el)el.scrollIntoView({block:"start",behavior:"smooth"})},50);return}
  const cm=e.target.closest("[data-aclose]");
  if(cm){const key=cm.dataset.aclose,t=AC.tabs[key],g=gkey(key);if(!t||!g)return;
    const list=t.tabs.filter(x=>!x.active&&(cm.dataset.amode==="close"?x.close:((x.host||"").replace(/^www\./,"")===cm.dataset.asite)));
    if(!list.length)return;
    if(!confirm(`Đóng ${list.length} tab?\n\n${list.slice(0,12).map(x=>"• "+(x.title||x.host)).join("\n")}${list.length>12?"\n…":""}\n\nMở lại tab vừa đóng bằng ⌘⇧T trong trình duyệt (hoặc Lịch sử).`))return;
    const r=await api("/api/tabs_close",{bid:g.bid,tabs:list.map(x=>({win:x.win,id:x.id,idx:x.idx,url:x.url}))});
    toast(r.ok?`✅ Đã đóng ${r.done} tab${r.fail?` (${r.fail} tab không đóng được)`:""}`:`⚠️ ${esc(r.error||"Không đóng được")}`);
    await loadTabs(key,false);setTimeout(pollActivity,1500);return}
  const ms=e.target.closest("[data-ameasure]");if(ms){loadTabs(ms.dataset.ameasure,true);return}
  const ta=e.target.closest("[data-atabact]");
  if(ta){const key=ta.dataset.akey,t=AC.tabs[key],g=gkey(key),x=t&&t.tabs&&t.tabs[+ta.dataset.ai];if(!x||!g)return;
    const r=await api("/api/tab_act",{bid:g.bid,win:x.win,id:x.id,idx:x.idx,url:x.url,action:ta.dataset.atabact});
    if(!r.ok){toast(`⚠️ ${esc(r.error||"Không thực hiện được")}`);return}
    if(ta.dataset.atabact==="close"){t.tabs.splice(+ta.dataset.ai,1);t.count--;
      for(const y of t.tabs)if(y.win===x.win&&y.idx>x.idx&&!t.can_measure)y.idx--;
      toast(`Đã đóng tab “${esc(x.title||x.host)}”. Mở lại bằng ⌘⇧T trong trình duyệt.`);renderActivity();setTimeout(pollActivity,1200)}
    return}
  const op=e.target.closest("[data-aopen]");if(op){AC.open.add(op.dataset.aopen);renderActivity();const el=document.querySelector(`[data-agrp="${CSS.escape(op.dataset.aopen)}"]`);if(el)el.scrollIntoView({block:"start",behavior:"smooth"});return}
  const gr=e.target.closest("[data-agrp]");if(gr){const k2=gr.dataset.agrp;AC.open.has(k2)?AC.open.delete(k2):AC.open.add(k2);renderActivity();return}
});

/* ---- 008: kết thúc phiên làm việc */
const SS={open:false,data:null,sel:null,busy:false,res:null};
async function loadSession(){
  SS.open=true;SS.res=null;SS.data=null;renderActivity();
  try{SS.data=await api("/api/session")}catch(e){SS.data={items:[],error:1}}
  if(SS.data&&!SS.sel)SS.sel=new Set(SS.data.items.filter(x=>x.on).map(x=>x.key));
  renderActivity();
}
function sessionHTML(){
  if(!SS.data)return `<div class="card"><span class="spin"></span>Đang tìm những gì còn sót lại sau phiên làm việc…</div>`;
  const d=SS.data,items=d.items||[];
  const sel=SS.sel||new Set();
  const pick=items.filter(x=>sel.has(x.key));
  const mem=pick.reduce((a,x)=>a+(x.mem||0),0),cpu=pick.reduce((a,x)=>a+(x.cpu||0),0);
  let h=`<div class="card"><h2>🏁 Kết thúc phiên làm việc</h2>
    <p class="k">Thoát một app không có nghĩa là mọi thứ nó mở đã tắt: máy ảo, daemon build và tiến trình con thường sống tiếp,
      giữ RAM và làm nóng máy. Đây là những thứ còn sót lại — tick cái nào cần dừng rồi bấm một nút.</p>
    ${items.length?`<div class="verd"><b>Chọn ${pick.length}/${items.length} mục</b> · giải phóng khoảng <b style="color:var(--safe)">${human(mem)}</b> RAM${cpu>=5?` và <b>${num(cpu,0)}%</b> CPU (máy sẽ mát hơn)`:""}.
      <button class="small" style="margin-left:0" id="ssGo" ${SS.busy?"disabled":""}>${SS.busy?"Đang dừng…":"Dừng "+pick.length+" mục đã chọn"}</button>
      <button class="link" id="ssAll">Chọn tất cả</button><button class="link" id="ssNone">Bỏ chọn</button>
      <button class="link" id="ssClose">Đóng</button></div>`
    :`<p class="mut">Không còn gì sót lại 🎉 Máy đang sạch sau phiên làm việc. <button class="link" id="ssClose">Đóng</button></p>`}
    ${SS.res?`<div class="aflag ${SS.res.ok?"warn":"bad"}">${SS.res.ok?`✅ Đã dừng: ${esc(SS.res.done.join(", "))}.${SS.res.freed?` Giải phóng ${esc(human(SS.res.freed))} RAM.`:""}`:"⚠️ "+esc(SS.res.error||"")}
      ${SS.res.failed&&SS.res.failed.length?`<div class="mut">Không dừng được: ${esc(SS.res.failed.join("; "))}</div>`:""}</div>`:""}</div>`;
  for(const c of ["stuck","vm","build","orphan","idle"]){
    const rows=items.filter(x=>x.cat===c);
    if(!rows.length)continue;
    const [title,note]=d.cats[c];
    h+=`<div class="card"><h2>${esc(title)}</h2><p class="k">${esc(note)}</p>
      ${rows.map(x=>`<label class="ock" style="grid-template-columns:18px 1fr auto;cursor:pointer">
        <input type="checkbox" data-sskey="${esc(x.key)}" ${sel.has(x.key)?"checked":""}>
        <div><b>${esc(x.label)}</b>${x.owner?` <span class="mut">· của ${esc(x.owner)}</span>`:""}
          ${x.quit?`<span class="badge b-info">thoát app</span>`:x.cmd?`<span class="badge b-info">lệnh</span>`:`<span class="badge b-review">buộc dừng</span>`}
          <p>${esc(x.what)} ${esc(x.why)}</p><p class="fx">👉 ${esc(x.how)}</p></div>
        <div class="r" style="white-space:nowrap">${x.mem?`<b>${human(x.mem)}</b>`:""}${x.cpu>=1?`<div class="mut">${num(x.cpu,0)}% CPU</div>`:""}</div></label>`).join("")}</div>`;
  }
  return h;
}

/* ================= 005: Pin & tối ưu ================= */
const OP={sub:"power",timer:null,power:null,checks:null,startup:null,watch:null,trends:null,days:7,menuBusy:false};
try{OP.sub=localStorage.getItem("donmac.osub")||"power"}catch(e){}
const LV={ok:["d-safe","Ổn"],info:["d-review","Gợi ý"],warn:["d-review","Nên sửa"],bad:["d-careful","Cần sửa"]};
const num=(x,d=1)=>x==null?"—":Number(x).toFixed(d).replace(".",",");
const spinCard=t=>`<div class="card"><span class="spin"></span>${t}</div>`;
function setOsub(n){
  OP.sub=n;try{localStorage.setItem("donmac.osub",n)}catch(e){}
  for(const b of document.querySelectorAll("[data-osub]"))b.classList.toggle("on",b.dataset.osub===n);
  if(OP.timer){clearInterval(OP.timer);OP.timer=null}
  const load={power:()=>api("/api/power"+(LIGHT?"?light=1":"")).then(r=>{OP.power=r}),checks:()=>api("/api/checks").then(r=>{OP.checks=r}),
    startup:()=>api("/api/startup").then(r=>{OP.startup=r}),watch:()=>api("/api/watch").then(r=>{OP.watch=r}),
    thermal:()=>api("/api/thermal").then(r=>{OP.thermal=r}),net:()=>api("/api/net").then(r=>{OP.net=r}),
    priv:()=>api("/api/privacy").then(r=>{OP.priv=r}),undo:()=>api("/api/undo").then(r=>{OP.undo=r}),
    trends:()=>api("/api/trends?days="+OP.days).then(r=>{OP.trends=r})}[n];
  renderOsub();
  load().then(renderOsub).catch(()=>{});
  if(n==="power"||n==="thermal"||n==="net")OP.timer=setInterval(()=>{if(tab!=="optim"||OP.sub!==n||dead){clearInterval(OP.timer);OP.timer=null;return}
    if(Date.now()-AC.downAt<800||idle())return;load().then(()=>{if(OP.sub===n)renderOsub()}).catch(()=>{})},every(8000));
}
function renderOsub(){
  const f={power:renderPower,checks:renderChecks,startup:renderStartup,watch:renderWatch,trends:renderTrends,
    thermal:renderThermal,net:renderNet,priv:renderPriv,undo:renderUndo}[OP.sub];
  $("o-body").innerHTML=f();
}
function renderPower(){
  const p=OP.power;if(!p)return spinCard("Đang đọc pin và mức tiêu thụ điện (vài giây)…");
  const b=p.battery;let h="";
  if(!b)h+=`<div class="card"><h2>Pin & sạc</h2><p class="k">Không đọc được pin: máy này không có pin (Mac để bàn) hoặc không phải macOS.</p></div>`;
  else{
    const st=b.lv==="bad"?"b-careful":b.lv==="warn"?"b-review":b.lv==="ok"?"b-safe":"b-info";
    const flowOut=b.batt_w>=0?`+${num(b.batt_w)}W vào pin`:`${num(b.batt_w)}W rút từ pin`;
    h+=`<div class="card"><h2 style="display:flex;align-items:center"><span class="bigpct">${b.pct??"?"}%</span>
        <span class="badge ${st}">${b.connected?(b.charging?"Đang sạc":b.full?"Đã đầy":"Cắm sạc, không sạc"):"Đang dùng pin"}</span></h2>
      <div class="verd" style="background:var(--${b.lv==="bad"?"careful-bg":b.lv==="warn"?"review-bg":"alt"})">${esc(b.verdict)}</div>
      <div class="pflow"><div class="bx"><span class="mut">Củ sạc</span><b>${b.connected?(b.adapter_w?b.adapter_w+"W":"?"):"—"}</b><span class="mut">${b.connected?(b.in_w!=null?"đang cấp "+num(b.in_w)+"W":"tối đa"):"không cắm"}</span></div>
        <span class="ar">→</span><div class="bx"><span class="mut">Máy đang dùng</span><b>${b.sys_w!=null?num(b.sys_w)+"W":"?"}</b><span class="mut">CPU, màn hình, ổ, mạng…</span></div>
        <span class="ar">${b.batt_w>=0?"→":"←"}</span><div class="bx"><span class="mut">Pin</span><b style="color:var(--${b.batt_w<-0.4?"careful":"safe"})">${flowOut}</b><span class="mut">${b.temp?"nhiệt độ "+num(b.temp,0)+"°C":""}</span></div></div>
      ${p.charger_advice?`<p class="k" style="margin:4px 0 0">🔌 ${esc(p.charger_advice)}${b.adapter?` <span class="mut">(${esc(b.adapter)})</span>`:""}</p>`:""}
      ${p.tips.map(t=>`<div class="aflag warn">💡 ${esc(t)}</div>`).join("")}</div>`;
  }
  h+=runtimeHTML(p);
  const apps=p.apps||[];const mx=Math.max(1,...apps.map(a=>a.energy));
  h+=`<div class="card"><h2>App tốn điện nhất lúc này</h2><p class="k">Chỉ số “Tác động năng lượng” giống cột cùng tên trong Giám sát hoạt động: tổng hợp CPU, GPU, đánh thức máy, mạng, ổ đĩa. Càng cao càng hao pin và nóng máy. Đo trong 1 giây, tự cập nhật mỗi 6 giây.</p>
    ${apps.length?`<table class="mini"><tr><th>App</th><th class="r">Năng lượng</th><th style="width:18%"></th><th class="r">CPU</th><th class="r">RAM</th><th>Nên làm gì</th><th></th></tr>
    ${apps.map(a=>`<tr class="${a.stuck?"bad":""}"><td><b>${esc(a.label)}</b> ${vbadge(a.verdict)}</td><td class="num">${num(a.energy)}</td>
      <td><div class="bar" style="margin:0"><div style="width:${(a.energy/mx*100).toFixed(0)}%;${a.stuck?"background:var(--careful)":""}"></div></div></td>
      <td class="num">${num(a.cpu)}%</td><td class="num">${human(a.mem)}</td><td class="vt" style="max-width:340px">${a.stuck?"Có tiến trình bị kẹt: buộc dừng ở tab Hoạt động. ":""}${esc(a.system?"Thành phần macOS, không cần đóng.":a.tip)}</td>
      <td class="r"><button class="link" data-goact="${esc(a.key)}">Chi tiết</button></td></tr>`).join("")}</table>`
    :p.light?`<p class="mut">Chế độ tiết kiệm đang bật nên Spotless Mac không chạy phép đo năng lượng (mỗi lần đo tốn khoảng 1 giây CPU).
      <button class="link" id="measEnergy">Đo một lần ngay</button></p>`
    :`<p class="mut">Không đọc được (chỉ có trên macOS) hoặc máy đang rất rảnh.</p>`}</div>`;
  if(b){
    const hp=b.health;
    h+=`<div class="card"><h2>Sức khỏe pin</h2><dl class="kv">
      <dt>Dung lượng tối đa</dt><dd>${hp!=null?`<b>${hp}%</b> so với lúc mới<div class="bar mem"><div style="width:${hp}%;background:var(--${hp>=80?"safe":hp>=70?"review":"careful"})"></div></div>`:"—"}</dd>
      <dt>Số lần sạc</dt><dd><b>${b.cycles??"—"}</b> / khoảng 1000 lần thiết kế</dd>
      <dt>Tình trạng</dt><dd>${esc(b.condition||"—")}</dd>
      ${b.design_mah?`<dt>Dung lượng</dt><dd>${b.max_mah||"?"} mAh hiện tại / ${b.design_mah} mAh thiết kế</dd>`:""}
      <dt>Chế độ nguồn điện thấp</dt><dd>${p.low_power==null?"—":p.low_power?"Đang bật":"Đang tắt"} <button class="link" data-ourl="x-apple.systempreferences:com.apple.preference.battery">Mở cài đặt Pin</button></dd></dl>
      <p class="k" style="margin-top:10px">${hp!=null?(hp>=80?`Pin còn tốt. Pin MacBook được thiết kế giữ khoảng 80% sau 1000 lần sạc; ${hp}% ở ${b.cycles||"?"} lần sạc là bình thường.`:hp>=70?"Pin đã chai: thời gian dùng pin ngắn hơn rõ. Vẫn dùng được; khi macOS báo “Nên bảo dưỡng” thì cân nhắc thay pin.":"Pin chai nhiều: nên thay pin tại trung tâm bảo hành."):""}
      Giữ pin bền: bật Sạc pin tối ưu, tránh để máy nóng khi sạc (không sạc trên chăn, gối), không cần xả cạn pin.</p></div>`;
  }
  return h;
}
const dur2=m=>{m=Math.max(0,Math.round(m));return m>=60?`${Math.floor(m/60)} giờ ${m%60} phút`:`${m} phút`};
function runtimeHTML(p){
  const r=p.runtime,b=p.battery;if(!r)return "";
  const head=r.on_battery?`Pin còn dùng được khoảng`:`Nếu rút sạc ngay bây giờ, pin dùng được khoảng`;
  return `<div class="card"><h2>Pin dùng được bao lâu</h2>
    <p class="k">${head} <b style="font-size:17px">${dur2(r.mins)}</b> với đúng những gì bạn đang mở lúc này (${num(r.draw)}W).
      ${r.mac_mins?`macOS ước tính ${dur2(r.mac_mins)} — hai con số lệch nhau là bình thường, vì macOS tính theo mức dùng trung bình vài phút trước.`:""}</p>
    <div class="pflow" style="grid-template-columns:repeat(3,1fr)">
      <div class="bx"><span class="mut">Điện còn trong pin</span><b>${num(r.wh_left)} Wh</b><span class="mut">trên ${num(r.wh_full)} Wh khi đầy</span></div>
      <div class="bx"><span class="mut">Đang tiêu thụ</span><b>${num(r.draw)}W</b><span class="mut">máy rảnh chỉ tốn ~${num(r.base)}W</span></div>
      <div class="bx"><span class="mut">Nếu chỉ để màn hình sáng</span><b>${dur2(r.screen)}</b><span class="mut">đóng hết app nặng</span></div></div>
    ${r.items.length?`<p class="k" style="margin:10px 0 4px"><b>Đóng cái gì thì được thêm bao lâu?</b> Phần điện cố định (màn hình, macOS) khoảng ${num(r.base)}W — ${esc(r.base_src)} — phần còn lại chia cho các app theo mức tiêu thụ của chúng.</p>
      <table class="mini"><tr><th>Đóng app</th><th class="r">Đang ngốn</th><th class="r">Pin dùng thêm</th><th></th></tr>
      ${r.items.map(i=>`<tr><td><b>${esc(i.label)}</b>${i.procs?` <span class="mut">${i.procs} tiến trình${i.browser?" (mỗi tab là một tiến trình)":""}</span>`:""}</td>
        <td class="num">${num(i.watts)}W</td><td class="num" style="color:var(--safe)">+${dur2(i.gain)}</td>
        <td class="r">${i.browser?`<button class="link" data-ttabs="${esc(i.key)}">Xem tab</button>`:`<button class="link" data-goact="${esc(i.key)}">Chi tiết</button>`}</td></tr>`).join("")}
      ${r.all.n>1?`<tr><td><b>Đóng cả ${r.all.n} app trên</b></td><td class="num">${num(r.all.watts)}W</td><td class="num" style="color:var(--safe)">+${dur2(r.all.gain)}</td><td class="r mut">còn ${dur2(r.all.mins)}</td></tr>`:""}</table>`:""}
    <p class="k" style="margin-top:8px">Đây là ước tính theo mức tiêu thụ ngay lúc này, nên nó đổi liên tục. Độ sáng màn hình là thứ ảnh hưởng mạnh nhất sau app: giảm vài nấc thường được thêm 30–60 phút.</p></div>`;
}
function renderChecks(){
  const c=OP.checks;if(!c)return spinCard("Đang kiểm tra cài đặt…");
  const bad=c.checks.filter(x=>x.lv==="bad"||x.lv==="warn").length;
  return `<div class="card"><h2>Kiểm tra nhanh (${bad?bad+" mục nên sửa":"mọi thứ ổn"})</h2><p class="k">Các cài đặt và thói quen làm máy tốn RAM, tốn pin hoặc chậm. Spotless Mac chỉ đọc; những gì cần đổi bạn tự bấm trong app tương ứng (có hướng dẫn).</p>
    ${c.checks.map(x=>`<div class="ock"><span class="dot ${(LV[x.lv]||LV.info)[0]}"></span><div><b>${esc(x.title)}</b> <span class="badge ${x.lv==="ok"?"b-safe":x.lv==="bad"?"b-careful":x.lv==="warn"?"b-review":"b-mute"}">${(LV[x.lv]||LV.info)[1]}</span>
      <p>${esc(x.text)}</p>${x.fix?`<p class="fx">👉 ${esc(x.fix)}</p>`:""}</div>
      <div>${x.action?(x.action.kind==="move_app"?`<button class="small" data-omove="${esc(x.action.src)}">${esc(x.action.label)}</button>`:x.action.kind==="open"?`<button class="small" data-ourl="${esc(x.action.url)}">${esc(x.action.label)}</button>`:x.action.kind==="sub"?`<button class="small" data-gosub="${esc(x.action.sub)}">${esc(x.action.label)}</button>`:""):""}</div></div>`).join("")}</div>`;
}
function renderStartup(){
  const s=OP.startup;if(!s)return spinCard("Đang đọc các mục khởi động cùng máy…");
  const ag=s.agents,lg=s.login||{items:[]};
  return `<div class="card"><h2>Ứng dụng mở khi đăng nhập (${lg.items.length})</h2><p class="k">App tự mở mỗi lần bạn đăng nhập. Bỏ khỏi danh sách thì app không tự mở nữa; bạn vẫn mở tay được, và thêm lại được ở đây.</p>
    ${lg.error?`<div class="aflag warn">${esc(lg.error)}</div>`:""}
    ${lg.items.length?`<table class="mini">${lg.items.map(x=>`<tr><td><b>${esc(x.name)}</b>${x.name&&x.what&&x.name!==x.label?` <span class="mut">· ${esc(x.what)}</span>`:""}<div class="mut">${esc(x.path)}</div></td><td class="r"><button class="link" style="color:var(--danger)" data-ologin="${esc(x.name)}" data-opath="${esc(x.path)}">Bỏ khỏi đăng nhập</button></td></tr>`).join("")}</table>`:`<span class="mut">Không có app nào.</span>`}
    ${(lg.removed||[]).length?`<p class="k" style="margin-top:8px">Đã bỏ bởi Spotless Mac:</p><table class="mini">${lg.removed.map(x=>`<tr><td>${esc(x.name)}<div class="mut">${esc(x.path)}</div></td><td class="r"><button class="link" data-ologin="${esc(x.name)}" data-oenable="1">Thêm lại</button></td></tr>`).join("")}</table>`:""}
    <p class="k" style="margin-top:8px">macOS còn có mục “Cho phép chạy nền” cho từng app: <button class="link" data-ourl="x-apple.systempreferences:com.apple.LoginItems-Settings.extension">Mở Cài đặt → Mục đăng nhập</button></p></div>
  <div class="card"><h2>Chương trình chạy nền (${ag.length})</h2><p class="k">LaunchAgent/Daemon do app cài, chạy ngầm mỗi lần mở máy (trình cập nhật, VPN, Docker…). Mục của bạn (trong ~/Library) tắt được ngay; Spotless Mac cất bản sao để <b>Bật lại</b> bất cứ lúc nào. Mục toàn hệ thống cần quyền quản trị: tắt trong Cài đặt → Mục đăng nhập.</p>
    <table class="mini"><tr><th>Mục</th><th>Là gì / có nên tắt</th><th></th></tr>
    ${ag.map(x=>`<tr style="${x.enabled?"":"opacity:.65"}"><td><b>${esc(x.name||x.label)}</b>${x.name?`<div class="mut">${esc(x.label)}</div>`:""}
      ${x.broken?`<span class="badge b-review">không còn chương trình</span> `:""}<span class="badge ${x.scope==="user"?"b-info":"b-mute"}">${x.scope==="user"?"của bạn":"toàn hệ thống"}</span>${x.enabled?"":` <span class="badge b-mute">đã tắt</span>`}
      <div class="mut" style="font-size:11.5px;word-break:break-all">${esc(x.program||"")}</div></td>
      <td class="vt" style="max-width:380px">${esc(x.what)} ${esc(x.broken?"Chương trình không còn trên máy: dấu vết app đã gỡ, tắt đi là an toàn.":x.advice)}</td>
      <td class="r" style="white-space:nowrap">${x.can_toggle?`<button class="link" ${x.enabled?'style="color:var(--danger)"':""} data-oagent="${esc(x.file)}" data-oenable="${x.enabled?"":"1"}">${x.enabled?"Tắt":"Bật lại"}</button>`:(x.id?`<button class="link" data-reveal="${x.id}">Hiện trong Finder</button>`:"")}</td></tr>`).join("")}</table></div>`;
}
function renderWatch(){
  const w=OP.watch;if(!w)return spinCard("Đang đọc cài đặt…");
  const ck=(k,t,d)=>`<label style="display:contents"><input type="checkbox" data-wk="${k}" ${w[k]?"checked":""}><span><b>${t}</b><div class="vt">${d}</div></span></label>`;
  return `<div class="card"><h2>Theo dõi nền ${w.installed?`<span class="badge b-safe">đang chạy</span>`:`<span class="badge b-mute">đang tắt</span>`}</h2>
    <p class="k">Một tác vụ rất nhẹ chạy mỗi phút kể cả khi Spotless Mac đóng: phát hiện tiến trình bị kẹt, pin tụt hoặc sạc chậm, máy nóng bị hạ xung, thiếu RAM và sắp hết dung lượng, rồi gửi thông báo macOS. Đồng thời ghi lịch sử ổ đĩa, RAM, pin mỗi 30 phút cho mục Lịch sử.</p>
    ${w.darwin?"":`<p class="mut">Chỉ dùng được trên macOS.</p>`}
    <div class="wopt">${ck("enabled","Bật theo dõi nền","Tắt là gỡ hẳn tác vụ nền.")}
      ${ck("stuck","Báo tiến trình ngốn CPU",`Khi một chương trình dùng ≥ <input type="number" data-wn="cpu" min="30" max="400" value="${w.cpu}">% CPU (crashpad: ≥ 20%) liên tục ≥ <input type="number" data-wn="minutes" min="1" max="60" value="${w.minutes}"> phút.`)}
      ${ck("auto_kill","Tự buộc dừng crashpad_handler bị kẹt","Chỉ áp dụng cho bộ báo cáo sự cố (an toàn: app chủ vẫn chạy). Các chương trình khác chỉ báo, không tự tắt.")}
      ${ck("battery","Báo pin tụt khi đang cắm sạc","Máy dùng nhiều điện hơn củ sạc cấp được, nên pin vẫn hao dù đang cắm.")}
      ${ck("slowcharge","Báo sạc chậm","Pin có lên nhưng rất chậm (dưới 3W vào pin) vì máy đang ngốn điện. Bỏ qua lúc macOS cố ý giữ pin ở 80%.")}
      ${ck("heat","Báo máy nóng","Khi macOS ép CPU chạy chậm lại vì nhiệt, hoặc máy ấm kéo dài. Thông báo nói luôn app nào đang đốt CPU.")}
      ${ck("pressure","Báo máy thiếu RAM","Khi Áp lực bộ nhớ vàng/đỏ kéo dài.")}
      ${ck("disk","Báo sắp hết dung lượng",`Khi ổ còn dưới <input type="number" data-wn="disk_gb" min="1" max="500" value="${w.disk_gb}"> GB trống. Thông báo kèm nhóm đang chiếm nhiều nhất ở lần quét gần nhất.`)}
      ${ck("metrics","Ghi lịch sử ổ đĩa, RAM, pin","Mỗi 30 phút một dòng nhỏ, giữ 60 ngày.")}</div>
    <button class="small" style="margin-left:0" id="wsave">Lưu</button></div>
  <div class="card"><h2>Biểu tượng trên thanh menu ${w.menu_installed?`<span class="badge b-safe">đang hiện</span>`:""}</h2>
    <p class="k">Biểu tượng nhỏ cạnh đồng hồ: <b>●</b>/<b>◐</b>/<b>◉</b> là Áp lực bộ nhớ (ổn/cao/quá tải) kèm % CPU; hiện <b>⚠︎</b> khi có tiến trình kẹt và <b>⚡︎</b> khi pin tụt dù cắm sạc. Bấm vào để xem RAM, pin, app nặng nhất và buộc dừng tiến trình kẹt bằng một cú bấm. Lần đầu bật cần biên dịch khoảng 10–30 giây.</p>
    <button class="small" style="margin-left:0" id="wmenu" ${OP.menuBusy?"disabled":""}>${OP.menuBusy?"Đang biên dịch…":w.menu_installed?"Ẩn biểu tượng":"Hiện biểu tượng trên thanh menu"}</button>
    ${OP.menuErr?`<div class="aflag bad">${esc(OP.menuErr)}</div>`:""}</div>
  <div class="card"><h2>Nhật ký theo dõi</h2>${w.log.length?`<table class="mini">${w.log.map(x=>`<tr><td class="mut" style="white-space:nowrap">${esc(when(x.t))}</td><td>${{kill:"✅",stuck:"⚠️",battery:"🔋",slow:"🐢",heat:"🌡",pressure:"🧠",disk:"💾"}[x.kind]||"•"} ${esc(x.text)}</td></tr>`).join("")}</table>`:`<span class="mut">Chưa có sự kiện nào.</span>`}</div>`;
}
function lineChart(pts,o={}){
  if(pts.length<2)return `<p class="mut">Chưa đủ dữ liệu.</p>`;
  const W=760,H=o.h||150,L=56,R=10,T=10,B=22,fmt=o.fmt||human;
  const xs=pts.map(p=>p[0]),ys=pts.map(p=>p[1]);
  const x0=Math.min(...xs),x1=Math.max(...xs)||x0+1;let y0=o.min??Math.min(...ys),y1=o.max??Math.max(...ys);if(y1===y0){y1+=1;y0-=1}
  const X=x=>L+(x-x0)/((x1-x0)||1)*(W-L-R),Y=y=>T+(1-(y-y0)/(y1-y0))*(H-T-B);
  const d=pts.map((p,i)=>(i?"L":"M")+X(p[0]).toFixed(1)+" "+Y(p[1]).toFixed(1)).join(" ");
  const ticks=[y0,(y0+y1)/2,y1];
  const dfmt=t=>new Date(t*1000).toLocaleDateString("vi-VN",{day:"2-digit",month:"2-digit"});
  return `<svg class="chart" viewBox="0 0 ${W} ${H}">${ticks.map(t=>`<line class="gr" x1="${L}" x2="${W-R}" y1="${Y(t)}" y2="${Y(t)}"/><text x="${L-6}" y="${Y(t)+4}" text-anchor="end">${esc(fmt(t))}</text>`).join("")}
    <path class="ln" d="${d}" stroke="${o.color||"var(--accent)"}"/><text x="${L}" y="${H-5}">${dfmt(x0)}</text><text x="${W-R}" y="${H-5}" text-anchor="end">${dfmt(x1)}</text></svg>`;
}
function renderTrends(){
  const t=OP.trends;if(!t)return spinCard("Đang đọc lịch sử…");
  const m=t.metrics;
  const seg=`<div class="subseg" style="margin:0 0 10px">${[7,30,60].map(d=>`<button data-odays="${d}" class="${OP.days===d?"on":""}">${d} ngày</button>`).join("")}</div>`;
  let h=seg;
  if(m.length<2)h+=`<div class="card"><h2>Chưa có đủ dữ liệu</h2><p class="k">Lịch sử được ghi mỗi 30 phút khi Spotless Mac mở, hoặc liên tục nếu bật <b>Theo dõi nền</b> (mục bên cạnh). Quay lại sau vài giờ là có biểu đồ.</p><button class="small" style="margin-left:0" data-gosub="watch">Bật theo dõi nền</button></div>`;
  else{
    const pj=t.proj;
    h+=`<div class="card"><h2>Dung lượng ổ trống</h2>${pj?`<p class="k">${pj.per_day<0?`Ổ đầy thêm khoảng <b>${human(-pj.per_day)}/ngày</b> trong 7 ngày qua${pj.days_left?`; giữ tốc độ này thì <b>hết chỗ sau khoảng ${Math.round(pj.days_left)} ngày</b>`:""}.`:`Ổ trống tăng hoặc ổn định trong 7 ngày qua (${human(pj.per_day)}/ngày).`}</p>`:""}
      ${lineChart(m.map(r=>[r.t,r.free]),{min:0})}</div>`;
    const mm=m.filter(r=>r.mem_used!=null);
    if(mm.length>1)h+=`<div class="card"><h2>RAM đã dùng và swap</h2><p class="k">Đường xanh: RAM đã dùng; đường tím: swap (RAM tràn ra ổ đĩa). Swap tăng đều qua nhiều ngày là dấu hiệu nên khởi động lại máy hoặc đóng bớt app chạy lâu.</p>
      ${lineChart(mm.map(r=>[r.t,r.mem_used]),{min:0,max:mm[0].mem_total})}${lineChart(mm.map(r=>[r.t,r.swap||0]),{min:0,color:"#bf5af2",h:110})}</div>`;
    const bb=m.filter(r=>r.batt!=null);
    if(bb.length>1)h+=`<div class="card"><h2>Pin</h2>${lineChart(bb.map(r=>[r.t,r.batt]),{min:0,max:100,fmt:v=>Math.round(v)+"%",color:"#30d158",h:120})}</div>`;
  }
  if(t.growth.length)h+=`<div class="card"><h2>Ổ đầy lên vì đâu (giữa 2 lần quét gần nhất)</h2><p class="k">${esc(when(t.last_scan_pair[0]))} → ${esc(when(t.last_scan_pair[1]))}</p>
    <table class="mini">${t.growth.map(g=>`<tr><td>${esc(g.title)}</td><td class="num" style="color:var(--${g.delta>0?"careful":"safe"})">${g.delta>0?"+":"−"}${human(Math.abs(g.delta))}</td></tr>`).join("")}</table></div>`;
  if(t.freed.length){const mx=Math.max(1,...t.freed.map(w=>w.size));
    h+=`<div class="card"><h2>Đã dọn theo tuần</h2><p class="k">Tổng ${human(t.freed.reduce((a,w)=>a+w.size,0))} trong ${t.freed.length} tuần có dọn dẹp.</p>
      <div class="wbars">${t.freed.map(w=>`<div title="${esc(human(w.size))} · ${w.n} mục" style="height:${Math.max(2,w.size/mx*100)}%"><span>${new Date(w.t*1000).toLocaleDateString("vi-VN",{day:"2-digit",month:"2-digit"})}</span></div>`).join("")}</div><div style="height:20px"></div></div>`}
  return h;
}
document.addEventListener("click",async e=>{
  const gs=e.target.closest("[data-gosub]");if(gs){if(tab!=="optim")setTab("optim");setOsub(gs.dataset.gosub);return}
  if(tab!=="optim")return;
  const os=e.target.closest("[data-osub]");if(os){setOsub(os.dataset.osub);return}
  const ga=e.target.closest("[data-goact]");if(ga){AC.open.add(ga.dataset.goact);setTab("activity");return}
  const ou=e.target.closest("[data-ourl]");if(ou){api("/api/open_url",{url:ou.dataset.ourl});return}
  if(e.target.closest("#measEnergy")){OP.power=await api("/api/power");renderOsub();return}
  const tk=e.target.closest("[data-tkill]");
  if(tk){if(!confirm(`Buộc dừng “${tk.dataset.tname}” (PID ${tk.dataset.tkill})?\n\nTiến trình này đang bị kẹt và đốt CPU. App chủ vẫn chạy bình thường.`))return;
    const r=await api("/api/proc_kill",{pid:+tk.dataset.tkill,name:tk.dataset.tname});
    toast(r.ok?`✅ Đã dừng ${esc(tk.dataset.tname)}`:`⚠️ ${esc(r.error||"Không dừng được")}`);OP.thermal=null;setOsub("thermal");return}
  const tq=e.target.closest("[data-tquit]");
  if(tq){if(!confirm(`Thoát ${tq.dataset.tlabel}?\n\nGiống bấm ⌘Q: app sẽ hỏi lưu nếu còn tài liệu chưa lưu.`))return;
    const r=await api("/api/app_quit",{bundle:tq.dataset.tquit});
    toast(r.ok?`✅ Đã yêu cầu ${esc(tq.dataset.tlabel)} thoát`:`⚠️ ${esc(r.error||"Không thoát được")}`);
    setTimeout(()=>{OP.thermal=null;if(OP.sub==="thermal")setOsub("thermal")},1500);return}
  const tt=e.target.closest("[data-ttabs]");
  if(tt){AC.pendingTabs=tt.dataset.ttabs;setTab("activity");return}
  const ud=e.target.closest("[data-oundo]");
  if(ud){if(!confirm("Đưa các mục của lần dọn này từ Thùng rác về chỗ cũ?\n\nMục nào đã bị dọn khỏi Thùng rác, hoặc chỗ cũ đã có tệp khác, sẽ được bỏ qua."))return;
    const r=await api("/api/undo_do",{batch:ud.dataset.oundo});
    toast(r.ok?`✅ Đã khôi phục ${r.done} mục (${esc(human(r.size))})`+(r.skipped.length?`, bỏ qua ${r.skipped.length}`:""):`⚠️ ${esc(r.error||"Không hoàn tác được")}`);
    if(r.skipped&&r.skipped.length)alert("Bỏ qua:\n\n"+r.skipped.join("\n"));
    OP.undo=null;setOsub("undo");refresh();return}
  const od=e.target.closest("[data-odays]");if(od){OP.days=+od.dataset.odays;OP.trends=null;setOsub("trends");return}
  const om=e.target.closest("[data-omove]");
  if(om){if(!confirm(`Chuyển app này vào thư mục Ứng dụng?\n\n${om.dataset.omove}\n\nHãy thoát app trước (⌘Q).`))return;
    const r=await api("/api/move_app",{src:om.dataset.omove});toast(r.ok?`✅ Đã chuyển vào ${esc(r.dest)}. Mở lại app từ thư mục Ứng dụng.`:`⚠️ ${esc(r.error)}`);setOsub("checks");return}
  const oa=e.target.closest("[data-oagent]");
  if(oa){const en=!!oa.dataset.oenable;
    if(!en&&!confirm(`Tắt “${oa.dataset.oagent}”?\n\nChương trình này sẽ không tự chạy cùng máy nữa. Spotless Mac cất bản sao để bạn Bật lại bất cứ lúc nào.`))return;
    const r=await api("/api/agent_toggle",{file:oa.dataset.oagent,enable:en});toast(r.ok?(en?"✅ Đã bật lại":"✅ Đã tắt"):`⚠️ ${esc(r.error||"Không thực hiện được")}`);setOsub("startup");return}
  const ol=e.target.closest("[data-ologin]");
  if(ol){const en=!!ol.dataset.oenable;
    if(!en&&!confirm(`Bỏ “${ol.dataset.ologin}” khỏi danh sách mở khi đăng nhập?\n\nApp không bị gỡ; bạn thêm lại được ở đây.`))return;
    const r=await api("/api/login_toggle",{name:ol.dataset.ologin,path:ol.dataset.opath||"",enable:en});toast(r.ok?"✅ Xong":`⚠️ ${esc(r.error||"Không thực hiện được")}`);setOsub("startup");return}
  if(e.target.closest("#wsave")){const b={};for(const c of document.querySelectorAll("[data-wk]"))b[c.dataset.wk]=c.checked;
    for(const n of document.querySelectorAll("[data-wn]"))b[n.dataset.wn]=+n.value;
    OP.watch=await api("/api/watch_set",b);toast(OP.watch.enabled?"✅ Đã bật theo dõi nền":"Đã tắt theo dõi nền");renderOsub();return}
  if(e.target.closest("#wmenu")){const on=!OP.watch.menu_installed;OP.menuBusy=on;OP.menuErr="";renderOsub();
    const r=await api("/api/menu_set",{enabled:on});OP.menuBusy=false;OP.watch=r;
    if(!r.ok&&r.error)OP.menuErr=r.error+(r.detail?" "+r.detail:"");else toast(on?"✅ Biểu tượng đã hiện trên thanh menu":"Đã ẩn biểu tượng");
    renderOsub();return}
});
document.addEventListener("input",e=>{if(e.target.matches("[data-wn]"))e.stopPropagation()});
document.addEventListener("input",e=>{if(e.target.id==="spsrc")SP.pick=e.target.value});
document.addEventListener("change",e=>{if(e.target.id==="spdest")SP.dest=e.target.value});

/* ---- 006: nhiệt độ, mạng, quyền riêng tư, hoàn tác */
function renderThermal(){
  const t=OP.thermal;if(!t)return spinCard("Đang đọc tình trạng nhiệt…");
  const C={ok:["d-safe","Mát"],warn:["d-review","Hơi nóng"],bad:["d-careful","Nóng, đang bị chậm lại"],info:["d-review","Không đọc được"]}[t.lv];
  return `<div class="card"><h2 class="apress"><span class="dot ${C[0]}"></span>${C[1]}</h2>
    <div class="verd">${esc(t.msg)}</div>
    <div class="pflow" style="grid-template-columns:repeat(3,1fr)">
      <div class="bx"><span class="mut">Nhiệt độ pin</span><b>${t.temp!=null?num(t.temp,0)+"°C":"—"}</b><span class="mut">${t.temp!=null?(t.temp>=37?"nóng":t.temp>=33?"ấm":"bình thường"):"không đọc được"}</span></div>
      <div class="bx"><span class="mut">Tốc độ CPU</span><b style="color:var(--${t.speed!=null&&t.speed<100?"careful":"text"})">${t.speed!=null?t.speed+"%":"n/a"}</b><span class="mut">${t.speed==null?"chip Apple không báo":t.speed<100?"đang bị hạ xung":"không bị hạ"}</span></div>
      <div class="bx"><span class="mut">Nhân CPU dùng được</span><b>${t.avail!=null?t.avail+"/"+t.ncpu:t.ncpu}</b><span class="mut">${t.kernel_task>=50?"kernel_task "+num(t.kernel_task,0)+"%":"bình thường"}</span></div></div>
    ${t.tips.map(x=>`<div class="aflag ${t.lv==="bad"?"bad":"warn"}">💡 ${esc(x)}</div>`).join("")}
    <p class="k" style="margin-top:8px">${esc(t.note)}</p></div>
  ${heatHTML(t)}`;
}
function heatHTML(t){
  const S=t.sources||[];
  if(!S.length)return `<div class="card"><h2>Nguồn nhiệt</h2><p class="k">Không app nào đang bắt CPU chạy nhiều. Máy nóng lúc này nhiều khả năng do môi trường (phòng nóng, nắng, kê trên chăn gối) hoặc đang sạc.</p></div>`;
  const mx=Math.max(1,...S.map(x=>x.cpu));
  return `<div class="card"><h2>Nóng ở đâu — và đóng gì</h2>
    <p class="k">Xếp theo CPU đang dùng; CPU là thứ sinh nhiệt chính. Tổng CPU của máy lúc này ${num(t.cpu)}% (${t.ncpu} nhân). Bấm ngay nút bên phải để xử lý, không cần sang tab khác.</p>
    ${S.map(h=>`<div class="ock" style="grid-template-columns:1fr auto">
      <div><b>${esc(h.label)}</b> <span class="badge ${h.kill?"b-careful":h.system?"b-mute":"b-info"}">${h.kill?"có tiến trình kẹt":h.system?"thành phần macOS":"app của bạn"}</span>
        <div class="astats" style="margin:4px 0 6px"><span>CPU lúc này <b>${num(h.cpu)}%</b></span>${h.avg?`<span>trung bình <b>${num(h.avg)}%</b></span>`:""}
          <span>chiếm <b>${num(h.share,0)}%</b> phần CPU đang bị dùng</span>${h.hot_proc?`<span>tiến trình nặng nhất: <b>${esc(h.hot_proc)}</b></span>`:""}</div>
        <div class="bar" style="margin:0 0 6px"><div style="width:${(h.cpu/mx*100).toFixed(0)}%;background:var(--${h.kill?"careful":"accent"})"></div></div>
        ${h.why?`<p class="vt">${esc(h.why)}</p>`:""}${h.act?`<p class="fx">👉 ${esc(h.act)}</p>`:""}</div>
      <div style="display:flex;flex-direction:column;gap:6px;align-items:stretch;min-width:150px">
        ${h.kill?`<button class="small" style="margin-left:0;background:var(--danger)" data-tkill="${h.kill.pid}" data-tname="${esc(h.kill.name)}">Buộc dừng ${esc(h.kill.name)}</button>`:""}
        ${h.browser?`<button class="small" style="margin-left:0" data-ttabs="${esc(h.key)}">Xem tab nặng nhất</button>`:""}
        ${h.can_quit?`<button class="small" style="margin-left:0" data-tquit="${esc(h.bundle)}" data-tlabel="${esc(h.label)}">Thoát ${esc(h.label)}</button>`:""}
        <button class="link" data-goact="${esc(h.key)}">Xem tiến trình</button></div></div>`).join("")}</div>`;
}
function renderNet(){
  const n=OP.net;if(!n)return spinCard("Đang đo lưu lượng mạng (vài giây)…");
  const tot=n.total?`<div class="card"><h2>Tổng lưu lượng của máy</h2><p class="k">Từ lúc khởi động máy, cộng mọi card mạng (${esc((n.total.ifaces||[]).join(", ")||"—")}).</p>
    <div class="pflow" style="grid-template-columns:repeat(2,1fr)"><div class="bx"><span class="mut">Đã tải xuống</span><b>${human(n.total.in)}</b></div>
    <div class="bx"><span class="mut">Đã tải lên</span><b>${human(n.total.out)}</b></div></div></div>`:"";
  if(n.error)return `<div class="card"><h2>Mạng theo app</h2><div class="aflag warn">${esc(n.error)}</div>${n.hint?`<p class="k">${esc(n.hint)}</p>`:""}</div>`+tot;
  const mx=Math.max(1,...n.apps.map(a=>a.in_s+a.out_s));
  const sp=v=>human(v)+"/giây";
  return `<div class="card"><h2>App dùng mạng nhiều nhất</h2>
    <p class="k">“Đang tải” là tốc độ đo trong 1 giây vừa rồi; “Tổng” là lượng dữ liệu app đã truyền từ lúc nó được mở. Tự cập nhật mỗi 6 giây. Dữ liệu lấy từ lệnh nettop của macOS, chỉ tính các tiến trình của bạn.</p>
    ${n.apps.length?`<table class="mini"><tr><th>App</th><th class="r">Đang tải xuống</th><th class="r">Đang tải lên</th><th style="width:16%"></th><th class="r">Tổng xuống</th><th class="r">Tổng lên</th><th>Vì sao</th></tr>
    ${n.apps.map(a=>`<tr><td><b>${esc(a.label)}</b>${a.system?` <span class="badge b-mute">hệ thống</span>`:""}</td>
      <td class="num">${a.in_s>=1024?sp(a.in_s):"—"}</td><td class="num">${a.out_s>=1024?sp(a.out_s):"—"}</td>
      <td><div class="bar" style="margin:0"><div style="width:${((a.in_s+a.out_s)/mx*100).toFixed(0)}%"></div></div></td>
      <td class="num">${human(a.in)}</td><td class="num">${human(a.out)}</td><td class="vt" style="max-width:300px">${esc(a.tip)}</td></tr>`).join("")}</table>`
    :`<p class="mut">Không app nào đang dùng mạng đáng kể.</p>`}</div>`+tot;
}
function renderPriv(){
  const p=OP.priv;if(!p)return spinCard("Đang đọc danh sách quyền…");
  if(p.error)return `<div class="card"><h2>Quyền riêng tư</h2><p class="k">${esc(p.error)}</p>
    <button class="small" style="margin-left:0" data-act="open_fda">Mở cài đặt quyền</button>
    <p class="mut" style="margin-top:8px">Spotless Mac chỉ đọc file danh sách quyền của macOS để liệt kê; không sửa được quyền của app nào.</p></div>`;
  const miss=p.groups.reduce((a,g)=>a+g.missing,0);
  return `<div class="card"><h2>Quyền riêng tư</h2><p class="k">${esc(p.note)}</p>
    ${miss?`<div class="aflag warn">⚠️ Có ${miss} mục là app đã gỡ nhưng quyền vẫn còn. Nên bỏ khỏi danh sách cho gọn.</div>`:""}
    ${(p.using||[]).map(u=>`<div class="aflag warn">👁 ${esc(u)}</div>`).join("")}</div>
  ${p.groups.map(g=>`<div class="card"><h2>${esc(g.title)} ${g.risky?`<span class="badge b-careful">quyền mạnh</span>`:""} <span class="mut" style="font-weight:400;font-size:13px">${g.apps.length} app</span></h2>
    ${g.why?`<p class="k">${esc(g.why)}</p>`:""}
    <table class="mini">${g.apps.map(a=>`<tr><td><b>${esc(a.name)}</b>${a.missing?` <span class="badge b-review">app đã gỡ</span>`:""}<div class="mut">${esc(a.id)}</div></td>
      <td class="r mut">${a.t?esc(when(a.t)):""}</td></tr>`).join("")}</table>
    <button class="small" style="margin-left:0;margin-top:8px" data-ourl="${esc(g.url)}">Mở cài đặt ${esc(g.title)}</button></div>`).join("")}`;
}
function renderUndo(){
  const u=OP.undo;if(!u)return spinCard("Đang đọc các lần dọn…");
  const bs=u.batches;
  return `<div class="card"><h2>Hoàn tác lần dọn</h2>
    <p class="k">Những mục được chuyển vào Thùng rác có thể đưa về đúng chỗ cũ. Mục đã xóa vĩnh viễn, lệnh dọn (docker prune, brew cleanup) và Thùng rác đã dọn sạch thì không hoàn tác được.</p>
    ${bs.length?`<table class="mini"><tr><th>Lần dọn</th><th>Gồm</th><th class="r">Dung lượng</th><th class="r">Khôi phục được</th><th></th></tr>
    ${bs.map(b=>`<tr><td style="white-space:nowrap">${esc(when(b.t))}<div class="mut">${b.src==="auto"?"Tự động":b.src==="undo"?"Hoàn tác":"Thủ công"}</div></td>
      <td>${b.n} mục<div class="mut">${esc(b.labels.join(", "))}${b.n>b.labels.length?"…":""}</div></td>
      <td class="num">${human(b.size)}</td>
      <td class="num">${b.undone?`<span class="badge b-safe">đã hoàn tác</span>`:b.can?`${b.can} mục · ${human(b.can_size)}`:`<span class="mut">—</span>`}
        ${b.gone?`<div class="mut">${b.gone} đã rời Thùng rác</div>`:""}${b.blocked?`<div class="mut">${b.blocked} chỗ cũ đã có tệp khác</div>`:""}</td>
      <td class="r">${b.can&&!b.undone?`<button class="small" style="margin-left:0" data-oundo="${esc(b.batch)}">Hoàn tác</button>`:""}</td></tr>`).join("")}</table>`
    :`<span class="mut">Chưa có lần dọn nào ghi lại được đường dẫn (tính năng này có từ bản 6.1).</span>`}</div>`;
}

/* ================= 007: Dung lượng ================= */
const SP={sub:"map",tree:null,path:null,hist:[],space:null,reclaim:null,busy:false,est:{},timer:null};
try{SP.sub=localStorage.getItem("donmac.spsub")||"map"}catch(e){}
function setSpsub(n){
  SP.sub=n;try{localStorage.setItem("donmac.spsub",n)}catch(e){}
  for(const b of document.querySelectorAll("[data-spsub]"))b.classList.toggle("on",b.dataset.spsub===n);
  if(SP.timer){clearInterval(SP.timer);SP.timer=null}
  renderSpace();
  if(n==="map")loadTree(SP.path||null);
  else if(n==="move")api("/api/space").then(r=>{SP.space=r;renderSpace();if(r.job&&r.job.running)watchJob()});
  else api("/api/reclaim").then(r=>{SP.reclaim=r;renderSpace()});
}
function renderSpace(){$("sp-body").innerHTML={map:mapHTML,move:moveHTML,reclaim:reclaimHTML}[SP.sub]();}
/* --- bản đồ dung lượng --- */
async function loadTree(path){
  SP.tree=null;renderSpace();
  const q=path?"?path="+encodeURIComponent(path):"";
  try{SP.tree=await api("/api/tree"+q)}catch(e){SP.tree={error:"Không đọc được thư mục."}}
  if(SP.tree&&SP.tree.path)SP.path=SP.tree.path;
  renderSpace();
}
function squarify(items,x,y,w,h,out){
  if(!items.length)return out;
  if(items.length===1){out.push({...items[0],x,y,w,h});return out}
  const tot=items.reduce((a,i)=>a+i.v,0);
  let i=0,acc=0;const half=tot/2;
  while(i<items.length-1&&acc+items[i].v<half){acc+=items[i].v;i++}
  const a=items.slice(0,i||1),b=items.slice(i||1);
  const av=a.reduce((s,i2)=>s+i2.v,0)/tot;
  if(w>=h){squarify(a,x,y,w*av,h,out);squarify(b,x+w*av,y,w*(1-av),h,out)}
  else{squarify(a,x,y,w,h*av,out);squarify(b,x,y+h*av,w,h*(1-av),out)}
  return out;
}
const SPC=["#0a84ff","#30d158","#ff9f0a","#bf5af2","#ff375f","#64d2ff","#ffd60a","#5e5ce6","#ff6482","#40c8e0"];
function mapHTML(){
  const t=SP.tree;
  if(!t)return spinCard("Đang đo dung lượng từng thư mục…");
  if(t.error)return `<div class="card"><h2>Bản đồ dung lượng</h2><p class="k">${esc(t.error)}</p></div>`;
  const kids=(t.children||[]).filter(k=>(k.size||0)>0);
  const crumbs=[];let p=t.path;
  while(p&&p.length>=t.root.length){crumbs.unshift({name:p===t.root?"Thư mục nhà":p.split("/").pop(),path:p});if(p===t.root)break;p=p.slice(0,p.lastIndexOf("/"))||"/"}
  let h=`<div class="card"><h2>Bản đồ dung lượng</h2>
    <p class="k">Mỗi ô là một mục; ô càng to càng chiếm nhiều chỗ. Bấm vào thư mục để đi sâu vào trong. Tổng <b>${human(t.total)}</b>${t.denied?` · ${t.denied} mục không có quyền đọc`:""}.</p>
    <div class="spcrumb">${crumbs.map((c,i)=>`<button class="link" data-sppath="${esc(c.path)}">${esc(c.name)}</button>${i<crumbs.length-1?"<span>›</span>":""}`).join("")}
      ${t.parent?`<button class="link" style="margin-left:auto" data-sppath="${esc(t.parent)}">↑ Lên một cấp</button>`:""}</div>`;
  if(!kids.length)return h+`<p class="mut">Thư mục này trống hoặc không đọc được.</p></div>`;
  const items=kids.map((k,i)=>({...k,v:k.size,c:SPC[i%SPC.length]}));
  const boxes=squarify(items,0,0,1000,520,[]);
  h+=`<svg class="spmap" viewBox="0 0 1000 520">${boxes.map(b=>{
    const big=b.w>70&&b.h>26,med=b.w>44&&b.h>16;
    return `<g class="spcell${b.dir?" dir":""}" ${b.dir?`data-sppath="${esc(b.path)}"`:""} data-spsel="${esc(b.path)}">
      <rect x="${b.x+1}" y="${b.y+1}" width="${Math.max(0,b.w-2)}" height="${Math.max(0,b.h-2)}" rx="4" fill="${b.c}" fill-opacity="${b.dir?0.82:0.5}"></rect>
      ${med?`<text x="${b.x+8}" y="${b.y+17}" fill="#fff" font-size="11">${esc(b.name.length>24?b.name.slice(0,23)+"…":b.name)}</text>`:""}
      ${big?`<text x="${b.x+8}" y="${b.y+31}" fill="#fff" font-size="10.5" opacity=".85">${human(b.size)}</text>`:""}
      <title>${esc(b.name)} — ${human(b.size)}${b.dir?" (bấm để mở)":""}</title></g>`}).join("")}</svg>
    ${t.more?`<p class="mut">Còn ${t.more} mục nhỏ hơn (${human(t.rest)}) không vẽ ra.</p>`:""}</div>
  <div class="card"><h2>Danh sách</h2><table class="mini"><tr><th>Mục</th><th class="r">Dung lượng</th><th style="width:20%"></th><th class="r">Sửa lần cuối</th><th></th></tr>
    ${kids.slice(0,30).map((k,i)=>`<tr><td><span class="spdot" style="background:${SPC[i%SPC.length]}"></span>${k.dir?"📁":"📄"} <b>${esc(k.name)}</b></td>
      <td class="num">${human(k.size)}</td><td><div class="bar" style="margin:0"><div style="width:${(k.size/Math.max(1,kids[0].size)*100).toFixed(0)}%"></div></div></td>
      <td class="num mut">${esc(date(k.mtime))}</td>
      <td class="r" style="white-space:nowrap">${k.dir?`<button class="link" data-sppath="${esc(k.path)}">Mở</button>`:""}<button class="link" data-spreveal="${esc(k.path)}">Finder</button>${k.dir?`<button class="link" data-spmove="${esc(k.path)}">Chuyển/nén</button>`:""}</td></tr>`).join("")}</table></div>`;
  return h;
}
/* --- chuyển & nén --- */
function moveHTML(){
  const s=SP.space;
  if(!s)return spinCard("Đang tìm ổ cắm ngoài…");
  const job=s.job&&s.job.running?s.job:null;
  const vols=s.volumes||[];
  let h=`<div class="card"><h2>Chuyển sang ổ khác hoặc nén lại</h2>
    <p class="k">Hai cách lấy lại chỗ mà không xóa gì: <b>chuyển</b> thư mục nặng sang ổ cắm ngoài rồi để lại một liên kết ở chỗ cũ (mọi app vẫn mở được như thường khi có cắm ổ), hoặc <b>nén</b> thành một tệp .tar.gz. Cả hai đều kiểm tra lại bản mới trước khi đụng tới bản gốc, và bản gốc chỉ được chuyển vào Thùng rác chứ không xóa thẳng.</p>
    ${vols.length?`<table class="mini"><tr><th>Ổ đang cắm</th><th class="r">Còn trống</th><th class="r">Dung lượng</th><th></th></tr>
      ${vols.map(v=>`<tr><td><b>${esc(v.name)}</b> <span class="mut">${esc(v.fs||"")}</span></td><td class="num">${human(v.free)}</td><td class="num mut">${human(v.total)}</td>
        <td class="r">${v.writable?`<span class="badge b-safe">ghi được</span>`:`<span class="badge b-review">chỉ đọc</span>`}</td></tr>`).join("")}</table>`
    :`<div class="aflag warn">Chưa cắm ổ ngoài nào. Cắm ổ vào rồi bấm Làm mới. Vẫn nén được ngay trên ổ trong máy.</div>`}
    <div class="wopt" style="grid-template-columns:auto 1fr auto auto;margin-top:10px">
      <span>Thư mục</span><input id="spsrc" type="text" placeholder="~/Documents/du-an-cu" value="${esc(SP.pick||"")}">
      <select id="spdest"><option value="">Nén tại chỗ / chọn ổ…</option>${vols.filter(v=>v.writable).map(v=>`<option value="${esc(v.path)}" ${SP.dest===v.path?"selected":""}>${esc(v.name)}</option>`).join("")}</select>
      <span><button class="small" style="margin-left:0" id="spest">Ước tính</button></span></div>
    ${SP.est&&SP.est.size?`<div class="verd"><b>${esc(SP.est.name||"")}</b>: ${SP.est.n} tệp, ${human(SP.est.size)}. Nén lại còn khoảng <b>${human(SP.est.est)}</b> — tiết kiệm <b style="color:var(--safe)">${human(SP.est.save)}</b>.</div>`:""}
    ${SP.est&&SP.est.error?`<div class="aflag bad">${esc(SP.est.error)}</div>`:""}
    <div class="btns"><button class="small" style="margin-left:0" id="spdo" ${job?"disabled":""}>Chuyển sang ổ đã chọn</button>
      <button class="small" style="margin-left:0" id="spzip" ${job?"disabled":""}>Nén thành .tar.gz</button>
      <button class="link" id="sprefresh">Làm mới</button></div>
    ${job?`<div class="aflag warn"><span class="spin"></span> ${esc(job.step||"Đang làm…")} — ${esc(home(job.target||""))}</div>`:""}
    ${SP.jobres?`<div class="aflag ${SP.jobres.ok?"warn":"bad"}">${SP.jobres.ok?"✅ "+esc(SP.jobres.note||"Xong."):"⚠️ "+esc(SP.jobres.error||"")}</div>`:""}</div>`;
  if((s.moved||[]).length)h+=`<div class="card"><h2>Đã chuyển sang ổ ngoài (${s.moved.length})</h2>
    <table class="mini"><tr><th>Thư mục</th><th>Đang nằm ở</th><th class="r">Dung lượng</th><th></th></tr>
    ${s.moved.map(m=>`<tr><td><b>${esc(home(m.src))}</b><div class="mut">${esc(date(m.t))}</div></td><td class="mut">${esc(m.dest)}</td><td class="num">${human(m.size)}</td>
      <td class="r"><button class="link" data-spback="${esc(m.src)}">Đưa về máy</button></td></tr>`).join("")}</table>
    <p class="k">Khi rút ổ, liên kết ở chỗ cũ sẽ tạm không mở được — cắm lại là bình thường.</p></div>`;
  if((s.archives||[]).length)h+=`<div class="card"><h2>Đã nén (${s.archives.length})</h2>
    <table class="mini"><tr><th>Thư mục</th><th>Tệp nén</th><th class="r">Trước → sau</th><th></th></tr>
    ${s.archives.map(a=>`<tr><td><b>${esc(home(a.src))}</b><div class="mut">${esc(date(a.t))}</div></td><td class="mut">${esc(home(a.archive))}</td>
      <td class="num">${human(a.size)} → ${human(a.csize)}</td><td class="r"><button class="link" data-spex="${esc(a.src)}">Giải nén về chỗ cũ</button></td></tr>`).join("")}</table></div>`;
  return h;
}
async function watchJob(){
  if(SP.busy)return;SP.busy=true;
  while(true){
    await new Promise(r=>setTimeout(r,1200));
    let j;try{j=await api("/api/job")}catch(e){break}
    if(SP.space)SP.space.job=j;
    if(!j.running){SP.jobres=j.result;SP.busy=false;
      try{SP.space=await api("/api/space")}catch(e){}
      if(tab==="space")renderSpace();refresh();return}
    if(tab==="space"&&SP.sub==="move")renderSpace();
  }
  SP.busy=false;
}
/* --- có thể giải phóng --- */
function reclaimHTML(){
  const r=SP.reclaim;
  if(!r)return spinCard("Đang tính…");
  if(r.error)return `<div class="card"><h2>Có thể giải phóng</h2><p class="k">${esc(r.error)}</p></div>`;
  return `<div class="card"><h2>Dung lượng có thể giải phóng</h2>
    <div class="pflow" style="grid-template-columns:repeat(3,1fr)">
      <div class="bx"><span class="mut">Trống thật bây giờ</span><b>${human(r.free)}</b><span class="mut">trên ${human(r.total)}</span></div>
      <div class="bx"><span class="mut">Lấy lại được ngay</span><b style="color:var(--safe)">${human(r.quick)}</b><span class="mut">Thùng rác + mục An toàn</span></div>
      <div class="bx"><span class="mut">Sau khi dọn</span><b>${human(r.free+r.quick)}</b><span class="mut">ước tính</span></div></div>
    <table class="mini" style="margin-top:10px"><tr><th>Nguồn</th><th class="r">Dung lượng</th><th>Ghi chú</th></tr>
    ${r.rows.map(x=>`<tr><td><b>${esc(x.title)}</b> ${x.now?`<span class="badge b-safe">lấy ngay được</span>`:""}</td>
      <td class="num">${x.size==null?"—":human(x.size)}</td><td class="vt">${esc(x.note)}</td></tr>`).join("")}</table>
    ${r.scanned?"":`<div class="aflag warn">Chưa quét lần nào nên chưa biết có bao nhiêu mục An toàn. Bấm Quét ở tab Đề xuất.</div>`}
    <p class="k" style="margin-top:8px">${esc(r.note)}</p>
    <div class="btns"><button class="small" style="margin-left:0" data-gotab="suggest">Mở tab Đề xuất để dọn</button></div></div>`;
}
document.addEventListener("click",async e=>{
  const gt=e.target.closest("[data-gotab]");if(gt){setTab(gt.dataset.gotab);return}
  if(tab!=="space")return;
  const sb=e.target.closest("[data-spsub]");if(sb){setSpsub(sb.dataset.spsub);return}
  const pp=e.target.closest("[data-sppath]");if(pp){loadTree(pp.dataset.sppath);return}
  const rv=e.target.closest("[data-spreveal]");if(rv){api("/api/reveal_path",{path:rv.dataset.spreveal});return}
  const mv=e.target.closest("[data-spmove]");if(mv){SP.pick=mv.dataset.spmove;SP.est=null;setSpsub("move");return}
  const bk=e.target.closest("[data-spback]");
  if(bk){if(!confirm("Đưa thư mục này về lại ổ trong máy?\n\nCần đủ chỗ trống; bản trên ổ ngoài sẽ bị xóa sau khi chép xong."))return;
    const r=await api("/api/move_back",{src:bk.dataset.spback});toast(r.ok?"✅ "+esc(r.note):"⚠️ "+esc(r.error));SP.space=await api("/api/space");renderSpace();return}
  const ex=e.target.closest("[data-spex]");
  if(ex){if(!confirm("Giải nén về chỗ cũ?\n\nTệp nén sẽ bị xóa sau khi giải nén xong."))return;
    const r=await api("/api/extract",{src:ex.dataset.spex});toast(r.ok?"✅ "+esc(r.note):"⚠️ "+esc(r.error));SP.space=await api("/api/space");renderSpace();return}
  if(e.target.closest("#sprefresh")){SP.space=await api("/api/space");renderSpace();return}
  if(e.target.closest("#spest")){const p=$("spsrc").value.trim();SP.pick=p;SP.dest=$("spdest").value;if(!p)return;
    SP.est={};renderSpace();const r=await api("/api/compress_est",{path:p});
    SP.est=r.error?{error:r.error}:{...r,name:p};renderSpace();return}
  const go=e.target.closest("#spdo"),zip=e.target.closest("#spzip");
  if(go||zip){const p=$("spsrc").value.trim()||SP.pick||"",d=$("spdest").value||SP.dest||"";SP.pick=p;SP.dest=d;
    if(!p){toast("Hãy nhập đường dẫn thư mục");return}
    if(go&&!d){toast("Chọn ổ đích trước");return}
    const msg=go?`Chuyển “${p}” sang ổ đã chọn và để lại liên kết ở chỗ cũ?\n\nBản gốc sẽ được chuyển vào Thùng rác sau khi bản chép được kiểm tra khớp.`
      :`Nén “${p}” thành .tar.gz?\n\nBản gốc sẽ được chuyển vào Thùng rác sau khi tệp nén được kiểm tra đọc lại được.`;
    if(!confirm(msg))return;
    SP.jobres=null;
    const r=await api(go?"/api/move_out":"/api/compress",{path:p,dest:d});
    if(!r.ok){toast("⚠️ "+esc(r.error||"Không bắt đầu được"));return}
    SP.space=await api("/api/space");renderSpace();watchJob();return}
});

/* ================= 003: Máy & cài đặt ================= */
const dur=s=>{if(s==null)return"—";const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);return (d?d+" ngày ":"")+(h?h+" giờ ":"")+m+" phút"};
const when=t=>t?new Date(t*1000).toLocaleString("vi-VN"):"";
const DAYS=["Chủ nhật","Thứ hai","Thứ ba","Thứ tư","Thứ năm","Thứ sáu","Thứ bảy"];
async function loadMachine(){
  $("m-machine").innerHTML=$("m-sec").innerHTML=$("m-start").innerHTML=`<div class="card"><span class="spin"></span>Đang đọc thông tin máy…</div>`;
  api("/api/settings").then(renderSettings).catch(()=>{});
  api("/api/machine").then(renderMachine).catch(()=>{});
}
function renderSettings(s){
  const c=s.schedule;
  $("m-sched").innerHTML=`<div class="card"><h2>Dọn tự động theo lịch</h2>
    <p class="k">Chạy nền, chỉ dọn mục <b>An toàn</b> (bộ nhớ đệm, nhật ký, file cài đặt đã cài app, cache công cụ), chuyển vào Thùng rác. Bỏ qua mục “Luôn giữ”. Mỗi lần chạy được ghi vào Lịch sử. Tác vụ nền không có quyền Toàn quyền truy cập ổ đĩa nên có thể bỏ qua vài mục trong Library.</p>
    ${s.darwin?`<div class="sched"><label><input type="checkbox" id="schEn" ${c.enabled?"checked":""}> Bật</label> mỗi
      <select id="schDay">${DAYS.map((d,i)=>`<option value="${i}" ${i===c.weekday?"selected":""}>${d}</option>`).join("")}</select> lúc
      <select id="schHour">${[...Array(24).keys()].map(h=>`<option value="${h}" ${h===c.hour?"selected":""}>${h}:17</option>`).join("")}</select>
      khi tổng ≥ <input type="number" id="schMb" min="10" step="50" value="${c.min_mb}"> MB <button class="small" id="schSave">Lưu</button>
      <span class="mut">${c.installed?"✅ Lịch đang chạy":"Chưa cài lịch"}</span></div>`:`<p class="mut">Chỉ dùng được trên macOS.</p>`}</div>`;
  $("m-keep").innerHTML=`<div class="card"><h2>🔒 Luôn giữ (${s.kept.length})</h2>
    <p class="k">Spotless Mac không đề xuất và không cho xóa các mục này. Chọn mục ở tab bất kỳ rồi bấm “Luôn giữ” để thêm.</p>
    ${s.kept.length?`<table class="mini">${s.kept.map(k=>`<tr><td>${esc(k.short)}</td><td class="r"><button class="link" data-unkeep="${esc(k.path)}">Bỏ giữ</button></td></tr>`).join("")}</table>`:`<span class="mut">Chưa có mục nào.</span>`}</div>`;
  const h=s.history,tot=h.filter(x=>x.mode!=="x").reduce((a,b)=>a+(b.size||0),0);
  $("m-hist").innerHTML=`<div class="card"><h2>Lịch sử dọn dẹp</h2>
    ${h.length?`<p class="k">${h.length} mục gần nhất · tổng ${human(tot)}. <button class="link" data-gosub="undo">Hoàn tác một lần dọn</button> · <button class="link" id="histClear">Xóa lịch sử</button></p>
    <table class="mini"><tr><th>Thời gian</th><th>Mục</th><th>Cách xóa</th><th>Nguồn</th><th class="r">Dung lượng</th></tr>
    ${h.slice(0,100).map(x=>`<tr><td>${esc(when(x.t))}</td><td>${esc(x.label)}<div class="mut">${esc(x.path||"")}</div></td><td>${x.mode==="permanent"?"Vĩnh viễn":"Thùng rác"}</td><td>${x.src==="auto"?"Tự động":"Thủ công"}</td><td class="r">${human(x.size)}</td></tr>`).join("")}</table>`
    :`<span class="mut">Chưa có lần dọn nào được ghi lại.</span>`}</div>`;
}
function renderMachine(r){
  const m=r.machine,mem=m.mem,pct=mem?Math.round(mem.used/mem.total*100):0;
  $("m-machine").innerHTML=`<div class="card"><h2>Trạng thái máy</h2><dl class="kv">
    <dt>CPU</dt><dd>${m.cores||"?"} nhân · tải trung bình ${m.load?m.load.join(" / "):"—"}</dd>
    <dt>RAM</dt><dd>${mem?`${human(mem.used)} / ${human(mem.total)} (${pct}%)<div class="bar mem"><div style="width:${pct}%"></div></div>`:"—"}</dd>
    <dt>Đã chạy</dt><dd>${dur(m.uptime)}</dd><dt>Pin</dt><dd>${m.battery?`${m.battery.percent}% · ${esc(m.battery.state)}`:"Không có / không đọc được"}</dd></dl>
    ${m.procs.length?`<table class="mini" style="margin-top:10px"><tr><th>Tiến trình ngốn nhiều CPU</th><th class="r">CPU</th><th class="r">RAM</th></tr>${m.procs.map(p=>`<tr><td>${esc(p.name)}</td><td class="r">${p.cpu}%</td><td class="r">${human(p.mem)}</td></tr>`).join("")}</table>`:""}</div>`;
  const dot={ok:"d-safe",warn:"d-careful",unknown:"d-review"};
  $("m-sec").innerHTML=`<div class="card"><h2>Bảo mật cơ bản (chỉ xem)</h2><p class="k">Spotless Mac không thay đổi cài đặt hệ thống và không phải phần mềm diệt virus.</p>
    ${r.security.map(x=>`<div class="secrow"><span class="dot ${dot[x.state]}" style="margin-top:6px"></span><b>${esc(x.label)}</b><span>${esc(x.value)}</span>${x.state==="warn"?`<span class="hint">${esc(x.hint)}</span>`:""}</div>`).join("")}</div>`;
  $("m-start").innerHTML=`<div class="card"><h2>Mục tự khởi động (${r.startup.length})</h2><p class="k">Xem giải thích và tắt/bật từng mục ở tab <b>Pin &amp; tối ưu → Khởi động cùng máy</b>.</p><button class="small" style="margin-left:0" data-gosub="startup">Mở</button></div>`;
}
async function keepSelected(){
  const ids=tab==="suggest"?items.filter(i=>selected.has(i.id)&&i.path).map(i=>i.id):selEntries().map(e=>e.id);
  if(!ids.length)return;
  if(!confirm(`Luôn giữ ${ids.length} mục?\n\nSpotless Mac sẽ không đề xuất và không cho xóa chúng nữa. Bạn bỏ giữ được trong tab “Máy & cài đặt”.`))return;
  await api("/api/keep",{ids});toast("🔒 Đã đánh dấu Luôn giữ");
  selected=new Set();for(const k of ["big","downloads","browse"])T[k].sel=new Set();pvFor=null;
  for(const k of ["big","downloads"])T[k].loaded=false;
  if(tab==="browse")await openDir(T.browse.dir?T.browse.dir.id:null,false);else if(tab!=="suggest")await loadTab(tab);
  refresh();
}
document.addEventListener("click",async e=>{
  const tw=e.target.closest("[data-twhy]");
  if(tw){e.preventDefault();e.stopPropagation();const o=TL[tool].open,id=tw.dataset.twhy;o.has(id)?o.delete(id):o.add(id);renderTool();return}
  const ts=e.target.closest("[data-tool]");if(ts){setTool(ts.dataset.tool);return}
  const st=e.target.closest("[data-tstart]");if(st){TL[st.dataset.tstart].sel=new Set();startTool(st.dataset.tstart);return}
  const tc=e.target.closest("[data-tclear]");if(tc){TL[tc.dataset.tclear].sel=new Set();renderTool();return}
  const tcl=e.target.closest("[data-tclone]");if(tcl){cloneDupes([tcl.dataset.tclone]);return}
  if(e.target.closest("#cloneAll")){const d=TL.dupes.data;if(d&&d.groups)cloneDupes(d.groups.map(g=>g.gid));return}
  const td=e.target.closest("[data-tdel]");if(td){toolDelete(td.dataset.tdel);return}
  const tp=e.target.closest("[data-tpick]");
  if(tp){const n=tp.dataset.tpick,t=TL[n==="similarAll"||n==="similarRest"?"similar":n];t.sel=new Set();
    if(n==="apps")for(const r of t.data.rows)if(r.risk==="safe")t.sel.add(r.id);
    if(n==="ai"||n==="dev2")for(const r of t.data.rows)if(r.risk==="safe")t.sel.add(r.id);
    if(n==="dupes")for(const g of t.data.groups)for(const f of g.files)if(f.id!==g.keep&&f.deletable)t.sel.add(f.id);
    if(n==="similarAll")for(const g of TL.similar.data.groups)for(const f of g.files)if(f.deletable)TL.similar.sel.add(f.id);
    if(n==="similarRest")for(const g of TL.similar.data.groups)g.files.forEach((f,i)=>{if(i>0&&f.deletable)TL.similar.sel.add(f.id)});
    renderTool();return}
  const uk=e.target.closest("[data-unkeep]");if(uk){await api("/api/unkeep",{paths:[uk.dataset.unkeep]});for(const k of ["big","downloads"])T[k].loaded=false;api("/api/settings").then(renderSettings);refresh();return}
  if(e.target.id==="histClear"){if(confirm("Xóa toàn bộ lịch sử dọn dẹp?")){await api("/api/history_clear",{});api("/api/settings").then(renderSettings)}return}
  if(e.target.id==="schSave"){const r=await api("/api/schedule",{enabled:$("schEn").checked,min_mb:+$("schMb").value||200,weekday:+$("schDay").value,hour:+$("schHour").value});
    toast(r.enabled?(r.installed?"✅ Đã bật dọn tự động":"Đã lưu, nhưng chưa cài được lịch"):"Đã tắt dọn tự động");api("/api/settings").then(renderSettings);return}
});
document.addEventListener("change",e=>{
  const t=e.target;
  if(t.name==="tmode"){tmode=t.value;return}
  if(t.dataset.tgid||t.dataset.tgrp){
    const T0=TL[tool],d=T0.data;let fs=[];
    if(t.dataset.tgid){const g=d.groups.find(x=>x.gid===t.dataset.tgid);if(g)fs=g.files.filter(f=>f.deletable&&(tool!=="dupes"||f.id!==g.keep))}
    else fs=d.rows.filter(r=>(r.group||"Khác")===t.dataset.tgrp);
    for(const f of fs)t.checked?T0.sel.add(f.id):T0.sel.delete(f.id);
    renderTool();return}
  if(t.dataset.tid){const s=TL[tool].sel;t.checked?s.add(t.dataset.tid):s.delete(t.dataset.tid);renderTool()}
});

/* ================= Sự kiện ================= */
document.addEventListener("click",async e=>{
  const wy=e.target.closest("[data-why]");
  if(wy){e.preventDefault();e.stopPropagation();const id=wy.dataset.why;openWhy.has(id)?openWhy.delete(id):openWhy.add(id);renderSuggest();return}
  const tb=e.target.closest("#tabs button"); if(tb){setTab(tb.dataset.tab);return}
  const rv=e.target.closest("[data-reveal],[data-reveal2]");
  if(rv){e.preventDefault();e.stopPropagation();api("/api/reveal",{id:rv.dataset.reveal||rv.dataset.reveal2});return}
  const ql=e.target.closest("[data-ql]"); if(ql){api("/api/quicklook",{id:ql.dataset.ql});return}
  const op=e.target.closest("[data-open]"); if(op){openDir(op.dataset.open);return}
  const cr=e.target.closest("[data-crumb]"); if(cr){openDir(cr.dataset.crumb||null);return}
  const so=e.target.closest("[data-sort]");
  if(so){const t=cur(),k=so.dataset.sort;t.sort=t.sort[0]===k?[k,-t.sort[1]]:[k,k==="name"||k==="kind"?1:-1];renderTable();return}
  const ck=e.target.closest("[data-ck]");
  if(ck){const t=cur();ck.checked?t.sel.add(ck.dataset.ck):t.sel.delete(ck.dataset.ck);t.anchor=ck.dataset.ck;paintSel();return}
  const gp=e.target.closest("[data-grp]");
  if(gp){const t=cur();for(const x of t.list)if(x.group===gp.dataset.grp&&x.deletable)gp.checked?t.sel.add(x.id):t.sel.delete(x.id);paintSel();return}
  const tr=e.target.closest(".tr"); if(tr){selectRow(tr.dataset.rid,e);return}
  const act=e.target.closest("[data-act]"); if(act){api("/api/"+act.dataset.act,{});return}
  if(e.target.id==="relaunch"){host("relaunch");return}
  if(e.target.id==="skip"){await api("/api/scan",{});refresh();return}
  if(e.target.id==="restart"){if(confirm("Khởi động lại máy? Hãy lưu công việc đang làm trước."))api("/api/restart",{});return}
  const cb=e.target.closest("[data-catbox]"); if(cb){e.stopPropagation();return}
  const tg=e.target.closest("[data-toggle]");
  if(tg){const c=tg.dataset.toggle;closed.has(c)?closed.delete(c):closed.add(c);renderSuggest()}
});
document.addEventListener("dblclick",e=>{
  const tr=e.target.closest(".tr"); if(!tr)return;
  const x=cur().list.find(v=>v.id===tr.dataset.rid); if(!x)return;
  if(x.is_dir&&tab==="browse")openDir(x.id); else if(!x.is_dir)api("/api/quicklook",{id:x.id});
});
document.addEventListener("change",e=>{
  const t=e.target;
  if(t.id==="usedf"){usedf=t.value;try{localStorage.setItem("donmac.usedf",usedf)}catch(_){}const T1=cur();const ok1=new Set(baseList().map(x=>x.id));T1.sel=new Set([...T1.sel].filter(i=>ok1.has(i)));pvFor=null;renderTable();return}
  if(t.id==="thr"){thr=+t.value;try{localStorage.setItem("donmac.thr",String(thr))}catch(_){}const T0=cur();const ok=new Set(baseList().map(x=>x.id));T0.sel=new Set([...T0.sel].filter(i=>ok.has(i)));pvFor=null;renderTable();return}
  if(t.dataset.id){t.checked?selected.add(t.dataset.id):selected.delete(t.dataset.id);renderSuggest()}
  if(t.dataset.catbox){for(const i of items)if(i.cat===t.dataset.catbox)t.checked?selected.add(i.id):selected.delete(i.id);renderSuggest()}
});
document.addEventListener("keydown",e=>{
  if(tab==="suggest"||tab==="tools"||tab==="machine"||tab==="activity"||tab==="optim"||tab==="space"||e.target.matches("input,textarea,select"))return;
  const meta=e.metaKey||e.ctrlKey, t=cur();
  if(meta&&(e.key==="Backspace"||e.key==="Delete")){e.preventDefault();if(!$("go").disabled)deleteSelected();return}
  if(meta&&e.key.toLowerCase()==="a"){e.preventDefault();t.sel=new Set(visibleOrder().filter(x=>x.deletable).map(x=>x.id));paintSel();return}
  if(e.key===" "&&!e.target.matches("button,video,audio")){e.preventDefault();const s=selEntries();if(s.length===1&&!s[0].is_dir)api("/api/quicklook",{id:s[0].id});return}
  if(e.key==="ArrowDown"){e.preventDefault();moveSel(1);return}
  if(e.key==="ArrowUp"){e.preventDefault();moveSel(-1);return}
  if(tab==="browse"&&e.key==="Enter"){const s=selEntries();if(s.length===1&&s[0].is_dir)openDir(s[0].id);return}
  if(tab==="browse"&&e.key==="Backspace"&&!meta){const c=T.browse.crumbs;if(c.length>1){e.preventDefault();openDir(c[c.length-2].id||null)}}
});
$("rescan").onclick=async()=>{await api("/api/scan",{});for(const k of ["big","downloads"])T[k].loaded=false;refresh()};
$("pickSafe").onclick=()=>{for(const i of items)if(i.risk==="safe")selected.add(i.id);renderSuggest()};
$("clear").onclick=()=>{selected.clear();renderSuggest()};
$("quit").onclick=async()=>{if(!confirm("Tắt Spotless Mac?"))return;if(native&&host("quit"))return;await api("/api/quit",{});goneScreen()};
$("go").onclick=deleteSelected;
$("keepBtn").onclick=keepSelected;
$("reveal").onclick=()=>{const s=selEntries();if(s.length===1)api("/api/reveal",{id:s[0].id})};
$("tglPv").onclick=()=>{pvOn=!pvOn;try{localStorage.setItem("donmac.pv",pvOn?"1":"0")}catch(e){}pvFor=null;renderPreview()};
setInterval(()=>{if(!dead)api("/api/ping",{}).catch(()=>{})},20000);
addEventListener("pagehide",()=>{try{navigator.sendBeacon("/api/bye?t="+TOKEN)}catch(e){}});
addEventListener("pageshow",e=>{if(e.persisted&&!dead)api("/api/ping",{}).catch(()=>{})});
refresh();
try{const sv=localStorage.getItem("donmac.tool");if(sv&&TL[sv])tool=sv;const saved=localStorage.getItem("donmac.tab");if(saved&&saved!=="suggest"&&(T[saved]||saved==="tools"||saved==="machine"||saved==="activity"||saved==="optim"||saved==="space"))setTab(saved)}catch(e){}
</script>
</body>
</html>
"""


# ------------------------------------------------------------------ cài app
ICON_B64 = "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"

SWIFT_SRC = r"""
import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?
    let outPipe = Pipe()
    let inPipe = Pipe()
    var buffer = ""
    var quitting = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        let cfg = WKWebViewConfiguration()
        cfg.userContentController.add(self, name: "donmac")
        web = WKWebView(frame: .zero, configuration: cfg)
        web.uiDelegate = self
        web.navigationDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1060, height: 800),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Spotless Mac"
        window.minSize = NSSize(width: 640, height: 480)
        window.contentView = web
        window.center()
        window.setFrameAutosaveName("DonMacMainWindow")
        window.makeKeyAndOrderFront(nil)
        web.loadHTMLString(Self.loadingHTML, baseURL: nil)
        startServer()
        NSApp.activate(ignoringOtherApps: true)
    }

    static let loadingHTML = "<html><body style='margin:0;height:100vh;display:flex;align-items:center;justify-content:center;font:15px -apple-system;color:#888;background:Canvas'><style>:root{color-scheme:light dark}</style>Đang khởi động Spotless Mac…</body></html>"

    func startServer() {
        guard let res = Bundle.main.resourcePath else { return }
        var candidates: [String] = []
        if let p = Bundle.main.object(forInfoDictionaryKey: "DonMacPython") as? String { candidates.append(p) }
        candidates += ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        guard let py = candidates.first(where: { FileManager.default.isExecutableFile(atPath: $0) }) else {
            showError("Không tìm thấy Python 3. Mở Terminal và chạy: xcode-select --install")
            return
        }
        let logPath = NSHomeDirectory() + "/Library/Logs/DonMac.log"
        FileManager.default.createFile(atPath: logPath, contents: nil)
        let p = Process()
        p.executableURL = URL(fileURLWithPath: py)
        let support = NSHomeDirectory() + "/Library/Application Support/DonMac/don_mac.py"
        let script = FileManager.default.fileExists(atPath: support) ? support : res + "/don_mac.py"
        p.arguments = [script, "--native"]
        p.standardOutput = outPipe
        p.standardInput = inPipe
        p.standardError = FileHandle(forWritingAtPath: logPath) ?? FileHandle.nullDevice
        outPipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            guard !d.isEmpty, let s = String(data: d, encoding: .utf8) else { return }
            DispatchQueue.main.async { self?.consume(s) }
        }
        p.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { self?.serverEnded() }
        }
        do {
            try p.run()
            server = p
        } catch {
            showError("Không chạy được Python: \(error.localizedDescription)")
        }
    }

    func consume(_ s: String) {
        buffer += s
        while let r = buffer.range(of: "\n") {
            let line = String(buffer[..<r.lowerBound])
            buffer = String(buffer[r.upperBound...])
            if line.hasPrefix("DONMAC_URL "), let u = URL(string: String(line.dropFirst(11))) {
                web.load(URLRequest(url: u))
            }
        }
    }

    func serverEnded() {
        if !quitting { NSApp.terminate(nil) }
    }

    func showError(_ msg: String) {
        let a = NSAlert()
        a.messageText = "Spotless Mac"
        a.informativeText = msg
        a.alertStyle = .critical
        a.runModal()
        NSApp.terminate(nil)
    }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        if let s = server, s.isRunning { s.terminate() }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    // Hộp thoại confirm()/alert() của trang
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert()
        a.messageText = "Spotless Mac"
        a.informativeText = message
        a.addButton(withTitle: "OK")
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert()
        a.messageText = "Spotless Mac"
        a.informativeText = message
        a.addButton(withTitle: "Đồng ý")
        a.addButton(withTitle: "Hủy")
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn) }
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let s = message.body as? String else { return }
        if s == "relaunch" { relaunch() }
        if s == "quit" { NSApp.terminate(nil) }
    }

    func relaunch() {
        let t = Process()
        t.executableURL = URL(fileURLWithPath: "/bin/sh")
        t.arguments = ["-c", "sleep 1; /usr/bin/open \"$0\"", Bundle.main.bundlePath]
        try? t.run()
        NSApp.terminate(nil)
    }

    @objc func rescan() {
        web.evaluateJavaScript("var b=document.getElementById('rescan'); if(b) b.click();", completionHandler: nil)
    }

    @objc func reloadPage() { web.reload() }

    func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        main.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Giới thiệu Spotless Mac", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Ẩn Spotless Mac", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Thoát Spotless Mac", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        let editItem = NSMenuItem()
        main.addItem(editItem)
        let edit = NSMenu(title: "Sửa")
        edit.addItem(withTitle: "Cắt", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Sao chép", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Dán", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Chọn tất cả", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit

        let viewItem = NSMenuItem()
        main.addItem(viewItem)
        let view = NSMenu(title: "Xem")
        let r1 = view.addItem(withTitle: "Quét lại", action: #selector(rescan), keyEquivalent: "r")
        r1.target = self
        let r2 = view.addItem(withTitle: "Tải lại giao diện", action: #selector(reloadPage), keyEquivalent: "R")
        r2.target = self
        viewItem.submenu = view

        let winItem = NSMenuItem()
        main.addItem(winItem)
        let win = NSMenu(title: "Cửa sổ")
        win.addItem(withTitle: "Thu nhỏ", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Đóng", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        NSApp.windowsMenu = win
        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
"""

LAUNCHER = """#!/bin/bash
# Bản dự phòng khi không biên dịch được app gốc: mở giao diện trong trình duyệt.
RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
SCRIPT="$HOME/Library/Application Support/DonMac/don_mac.py"
[ -f "$SCRIPT" ] || SCRIPT="$RES/don_mac.py"
for p in "__PY__" /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if [ -x "$p" ] && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 8))' 2>/dev/null; then
    exec "$p" "$SCRIPT" --app
  fi
done
osascript -e 'display alert "Spotless Mac cần Python 3" message "Mở Terminal và chạy: xcode-select --install" as critical'
"""


def compile_native(exe):
    """Biên dịch app gốc bằng Swift (có sẵn trong Command Line Tools, Homebrew cũng cần bộ này)."""
    import tempfile
    tmp = tempfile.mkdtemp(prefix="donmac-")
    src = os.path.join(tmp, "main.swift")
    with open(src, "w", encoding="utf-8") as f:
        f.write(SWIFT_SRC)
    cmd = ["xcrun", "swiftc", "-O", "-swift-version", "5", src, "-o", exe,
           "-framework", "Cocoa", "-framework", "WebKit"]
    print("   Đang biên dịch app (khoảng 10–30 giây)…")
    r = run(cmd, 600)
    shutil.rmtree(tmp, ignore_errors=True)
    if r and r.returncode == 0 and os.path.exists(exe):
        return True, ""
    return False, (r.stderr.strip()[-1500:] if r else "swiftc không chạy được")


SUPPORT_DIR = DATA_DIR


def install():
    """Cài/cập nhật. Code Python nằm ở ~/Library/Application Support/DonMac (ngoài app), nên khi chỉ
    cập nhật code thì app giữ nguyên chữ ký → macOS GIỮ quyền “Toàn quyền truy cập ổ đĩa” đã cấp."""
    if sys.platform != "darwin":
        sys.exit("Chỉ cài được trên macOS.")
    import hashlib
    with open(os.path.realpath(__file__), "rb") as f:
        me = f.read()  # đọc trước, phòng khi đang chạy từ chính bản cài cũ
    os.makedirs(SUPPORT_DIR, exist_ok=True)
    tmp = os.path.join(SUPPORT_DIR, ".don_mac.py.new")
    with open(tmp, "wb") as f:
        f.write(me)
    os.replace(tmp, os.path.join(SUPPORT_DIR, "don_mac.py"))

    shell_id = hashlib.sha256((SWIFT_SRC + LAUNCHER + ICON_B64 + sys.executable + "shell-1").encode()).hexdigest()[:16]
    targets = ["/Applications", os.path.join(HOME, "Applications")]
    existing = next((os.path.join(t, f"{APP_NAME}.app") for t in targets
                     if os.path.isdir(os.path.join(t, f"{APP_NAME}.app"))), None)
    same_shell = False
    if existing:
        try:
            with open(os.path.join(existing, "Contents", "Info.plist"), "rb") as f:
                same_shell = plistlib.load(f).get("DonMacShell") == shell_id
        except Exception:
            same_shell = False
    # tắt bản đang chạy (cả kiểu cũ lẫn mới)
    for pat in (r"Application Support/DonMac/don_mac\.py --(native|app)$",
                r"Contents/Resources/don_mac\.py --(native|app)$"):
        run(["pkill", "-f", pat], 10)
    time.sleep(0.8)
    if same_shell:
        print(f"✅ Đã cập nhật {APP_NAME} lên v{VERSION}. App giữ nguyên nên KHÔNG cần cấp lại quyền.")
        subprocess.run(["open", existing])
        return

    apps = next((t for t in targets if os.path.isdir(t) and os.access(t, os.W_OK)), targets[1])
    os.makedirs(apps, exist_ok=True)
    dest = os.path.join(apps, f"{APP_NAME}.app")
    for old in targets:
        for nm in (APP_NAME,) + LEGACY_APP_NAMES:
            o = os.path.join(old, f"{nm}.app")
            if os.path.exists(o):
                shutil.rmtree(o, ignore_errors=True)
    c = os.path.join(dest, "Contents")
    os.makedirs(os.path.join(c, "MacOS"))
    os.makedirs(os.path.join(c, "Resources"))
    exe = os.path.join(c, "MacOS", "DonMac")
    native, err = compile_native(exe)
    if not native:
        print("⚠️  Không biên dịch được app gốc, dùng bản mở trong trình duyệt.")
        print("   (Cài Command Line Tools bằng: xcode-select --install, rồi cài lại để có cửa sổ riêng.)")
        if err:
            print("   Chi tiết:", err.splitlines()[-1] if err.splitlines() else err)
        with open(exe, "w") as f:
            f.write(LAUNCHER.replace("__PY__", sys.executable))
    os.chmod(exe, 0o755)
    with open(os.path.join(c, "Info.plist"), "wb") as f:
        plistlib.dump({
            "CFBundleName": APP_NAME, "CFBundleDisplayName": APP_NAME, "CFBundleIdentifier": APP_BUNDLE_ID,
            "CFBundleExecutable": "DonMac", "CFBundleIconFile": "AppIcon", "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": "4", "CFBundleVersion": "4",
            "LSMinimumSystemVersion": "11.0", "LSUIElement": not native, "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.utilities",
            "NSHumanReadableCopyright": "Công cụ dọn dung lượng cá nhân",
            "NSAppleEventsUsageDescription": "Spotless Mac dùng Finder để chuyển ứng dụng vào Thùng rác.",
            "DonMacPython": sys.executable, "DonMacShell": shell_id if native else "fallback",
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True, "NSAllowsArbitraryLoadsInWebContent": True},
        }, f)
    with open(os.path.join(c, "Resources", "AppIcon.icns"), "wb") as f:
        f.write(base64.b64decode(ICON_B64))
    run(["xattr", "-cr", dest], 30)
    # Ký ad-hoc để macOS nhớ quyền đã cấp cho app (không phải cho python)
    run(["codesign", "--force", "--deep", "--sign", "-", "--identifier", APP_BUNDLE_ID, dest], 120)
    lsreg = ("/System/Library/Frameworks/CoreServices.framework/Frameworks/"
             "LaunchServices.framework/Support/lsregister")
    if os.path.exists(lsreg):
        run([lsreg, "-f", dest], 30)
    print(f"✅ Đã cài {APP_NAME} v{VERSION} vào {dest}" + (" (app gốc, cửa sổ riêng)" if native else ""))
    print("   Lần này cần bật lại “Toàn quyền truy cập ổ đĩa” MỘT LẦN; các bản cập nhật sau sẽ giữ quyền.")
    subprocess.run(["open", dest])


def main():
    if "--install" in sys.argv:
        return install()
    if "--watch" in sys.argv:  # LaunchAgent gọi mỗi phút
        watch_once()
        return
    if "--mini" in sys.argv:  # biểu tượng thanh menu đọc dữ liệu
        print(json.dumps(mini_status(), ensure_ascii=False))
        return
    if "--mini-act" in sys.argv:
        i = sys.argv.index("--mini-act")
        print(json.dumps(mini_act(sys.argv[i + 1] if i + 1 < len(sys.argv) else ""), ensure_ascii=False))
        return
    if "--menu-off" in sys.argv:
        menu_set(False)
        return
    if "--auto-clean" in sys.argv:  # chạy nền theo lịch: chỉ dọn mục An toàn, ghi lịch sử
        mb = 200
        if "--min-mb" in sys.argv:
            try:
                mb = int(sys.argv[sys.argv.index("--min-mb") + 1])
            except (ValueError, IndexError):
                pass
        return sys.exit(auto_clean("--dry-run" in sys.argv, mb))
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    if NATIVE:
        print("DONMAC_URL " + url, flush=True)

        def parent_watch():  # app gốc đóng → stdin hết → tắt server
            try:
                sys.stdin.read()
            except Exception:
                pass
            server.shutdown()
        threading.Thread(target=parent_watch, daemon=True).start()
        if has_fda():
            start_scan()
        server.serve_forever()
        return
    print(f"Spotless Mac đang chạy tại {url}")
    print("Nhấn Ctrl+C (hoặc nút “Thoát” trên trang) để tắt.")
    start_scan()
    if APP_MODE:
        threading.Thread(target=watchdog, args=(server,), daemon=True).start()
    threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    print("Đã tắt.")


if __name__ == "__main__":
    main()
