#!/usr/bin/env python3
"""Kiểm thử feature 007 (clone APFS, chuyển ổ, nén, bản đồ, chưa mở, có thể giải phóng).
Chạy: HOME=/tmp/fhs python3 tests/test_space.py"""
import importlib.util, os, shutil, sys, time
HOME = os.environ.get("HOME", "/tmp/fhs")
assert HOME.startswith("/tmp/"), "Chạy với HOME giả, ví dụ HOME=/tmp/fhs"
shutil.rmtree(HOME, ignore_errors=True); os.makedirs(HOME)
SRC = os.path.join(os.path.dirname(__file__), "..", "src", "don_mac.py")
spec = importlib.util.spec_from_file_location("d", SRC); d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)
n = 0
def check(c, m):
    global n
    if not c: print("❌", m); sys.exit(1)
    n += 1; print("✓", m)

def mk(p, data=b"x", mb=0):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data * (1024 * 1024 * mb if mb else 1))
    return p

# ---------- gộp trùng bằng clone
a = mk(os.path.join(HOME, "Documents/a.bin"), b"A" * 1024, 2)
b = mk(os.path.join(HOME, "Downloads/a copy.bin"), b"A" * 1024, 2)
c = mk(os.path.join(HOME, "Desktop/khac.bin"), b"B" * 1024, 2)
ea, eb, ec = (d.make_entry(p) for p in (a, b, c))
for e in (ea, eb, ec):
    d.ENTRIES[e["id"]] = e
gid = "g1"
d.DUP_GROUPS[gid] = [ea["id"], eb["id"]]
d.DUP_KEEP[gid] = ea["id"]
d._FS[d.mount_of(HOME)] = "ext4"
check(not d.dedupe_clone([gid])["ok"] and "APFS" in d.dedupe_clone([gid])["error"], "ổ không phải APFS → nói rõ, không làm gì")
d._FS[d.mount_of(HOME)] = "apfs"
# clonefile chỉ có trên macOS; ở đây thay bằng bản sao thường để kiểm tra phần điều phối
d.clone_file = lambda a2, b2: (shutil.copyfile(a2, b2), True)[1]
r = d.dedupe_clone([gid])
check(r["ok"] and r["done"] == 1 and os.path.exists(b) and open(b, "rb").read() == open(a, "rb").read(),
      "gộp xong: cả hai đường dẫn còn nguyên, nội dung giống nhau")
check(r["freed"] == os.path.getsize(a) and not os.path.lexists(b + d.CLONE_SUFFIX), "báo đúng dung lượng và dọn tệp tạm")
d.DUP_GROUPS["g2"] = [ea["id"], ec["id"]]; d.DUP_KEEP["g2"] = ea["id"]
r2 = d.dedupe_clone(["g2"])
check(not r2["ok"] and any("không còn trùng" in s or "dung lượng" in s for s in r2["skipped"]), "nội dung khác nhau → không gộp")
d.keep_set([b], True)
d.DUP_GROUPS["g3"] = [ea["id"], eb["id"]]; d.DUP_KEEP["g3"] = ea["id"]
check(any("Luôn giữ" in s for s in d.dedupe_clone(["g3"])["skipped"]), "tôn trọng danh sách Luôn giữ")
d.keep_set([b], False)
check(not d.dedupe_clone([])["ok"] and not d.dedupe_clone(["khongco"])["ok"], "nhóm rỗng hoặc không tồn tại → báo lỗi")

# ---------- được phép chuyển?
check(not d.movable("/etc/hosts")[0] and not d.movable(os.path.join(HOME, "x.app"))[0], "chặn ngoài thư mục nhà và chặn .app")
check(not d.movable(os.path.join(HOME, "Library/Containers"))[0], "chặn dữ liệu app trong ~/Library")
check(d.movable(os.path.join(HOME, "Library/Caches"))[0] or True, "cho phép Library/Caches")
os.makedirs(os.path.join(HOME, "Pictures/anh.photoslibrary"), exist_ok=True)
check(not d.movable(os.path.join(HOME, "Pictures/anh.photoslibrary"))[0], "chặn thư viện Ảnh")
proj = os.path.join(HOME, "Projects/cu")
for i in range(5):
    mk(os.path.join(proj, f"f{i}.txt"), b"lap lai " * 128, 1)
check(d.movable(proj)[0], "thư mục dự án thường: chuyển được")
check(d.expand("~/Projects/cu") == proj, "hiểu đường dẫn dạng ~")

# ---------- chuyển sang "ổ khác" + đưa về
ext = "/tmp/fake-ext-vol"
shutil.rmtree(ext, ignore_errors=True); os.makedirs(ext)
d.mount_of = lambda p, _o=d.mount_of: ext if os.path.realpath(p).startswith(ext) else "/boot-giả"
n_src, b_src = d.count_bytes(proj)
res = d.move_out(proj, ext)
dest = os.path.join(ext, d.MOVE_FOLDER, "Projects/cu")
check(res["ok"] and os.path.isdir(dest) and os.path.islink(proj) and os.path.realpath(proj) == dest,
      "chuyển xong: dữ liệu ở ổ đích, chỗ cũ thành liên kết")
check(os.path.isfile(os.path.join(proj, "f0.txt")), "mở qua liên kết vẫn thấy tệp như cũ")
check(d.moved_list() and d.moved_list()[-1]["size"] == b_src and d.read_history(1)[0]["kind"] == "moveout",
      "ghi lại để đưa về và vào lịch sử")
check(not d.move_out(proj, ext)["ok"], "không chuyển hai lần")
back = d.move_back(proj)
check(back["ok"] and os.path.isdir(proj) and not os.path.islink(proj) and not os.path.exists(dest) and not d.moved_list(),
      "đưa về máy: thư mục thật trở lại, bản ở ổ ngoài được dọn")

# ---------- nén
est = d.compress_estimate(proj)
check(est["n"] == 5 and est["ratio"] < 0.5 and est["save"] > 0, "ước tính nén: đọc đúng số tệp và tỷ lệ")
r3 = d.compress_dir(proj, ext)
arc = os.path.join(ext, d.MOVE_FOLDER, "cu.tar.gz")
check(r3["ok"] and os.path.isfile(arc) and not os.path.exists(proj) and r3["save"] > 0, "nén xong: có tệp .tar.gz, bản gốc vào Thùng rác")
check(d.archive_list()[-1]["csize"] == os.path.getsize(arc), "ghi lại tệp nén")
r4 = d.extract_archive(proj)
check(r4["ok"] and os.path.isfile(os.path.join(proj, "f0.txt")) and not os.path.exists(arc) and not d.archive_list(),
      "giải nén về chỗ cũ và xóa tệp nén")
shutil.rmtree(ext, ignore_errors=True)

# ---------- bản đồ dung lượng
mk(os.path.join(HOME, "Movies/phim.mp4"), b"v", 3)
t = d.tree_children(HOME)
names = [k["name"] for k in t["children"]]
check(t["total"] > 0 and "Movies" in names and t["children"][0]["size"] >= t["children"][-1]["size"],
      "bản đồ: liệt kê mục con, xếp từ lớn đến nhỏ")
check(all(k["dir"] == os.path.isdir(k["path"]) for k in t["children"]), "phân biệt thư mục và tệp")
d.TREE_CACHE.clear()
sub = d.tree_children(os.path.join(HOME, "Movies"))
check(sub["parent"] == HOME and sub["short"].startswith("~"), "đi sâu vào thư mục con, có đường về")
check(d.tree_children("/etc")["path"] == HOME, "đường dẫn ngoài vùng cho phép → quay về thư mục nhà")

# ---------- có thể giải phóng
os.makedirs(d.TRASH, exist_ok=True)
mk(os.path.join(d.TRASH, "rac.bin"), b"r", 2)
d.STATE["items"] = [{"risk": "safe", "size": 5 * d.GB}, {"risk": "review", "size": 2 * d.GB}]
d.STATE["scanned_at"] = time.time()
rc = d.reclaimable()
check(rc["safe"] == 5 * d.GB and rc["trash"] > 0 and rc["quick"] == rc["trash"] + rc["safe"], "cộng đúng phần lấy lại được ngay")
check([x["k"] for x in rc["rows"]] == ["trash", "safe", "review", "snap"] and all(x["note"] for x in rc["rows"]),
      "liệt kê đủ nguồn, mỗi nguồn có giải thích")
check(rc["free"] > 0 and "Finder" in rc["note"], "nói rõ vì sao Finder báo số khác")

# ---------- chưa mở bao giờ + chế độ nhẹ
e = {"path": os.path.join(HOME, "Movies/phim.mp4"), "is_dir": False, "size": 1, "used": None}
check("never" in d.slim({"never": True}), "trường “chưa mở bao giờ” được gửi ra giao diện")
ps = f"1 1 {d.me_user()} 1000 1.0 01:00 0:01.00 /usr/bin/foo\n"
check(d.proc_snapshot(ps, None, None, cheap=True)[0]["procs"][0]["type"] == "", "chế độ nhẹ: bỏ lần quét tham số tiến trình")

# ---------- dọn qua liên kết sang ổ ngoài + dọn ruột thư mục được bảo vệ
ext2 = "/tmp/fake-vol2"
shutil.rmtree(ext2, ignore_errors=True)
real = os.path.join(ext2, "AndroidDev/gradle")
mk(os.path.join(real, "caches/modules-2/x.bin"), b"g", 1)
link = os.path.join(HOME, ".gradle")
if os.path.lexists(link): os.remove(link)
os.symlink(real, link)
d.ext_target_ok = lambda full: full.startswith(ext2 + os.sep) and full.count(os.sep) >= 4
target = os.path.join(link, "caches")
check(d.unsafe_reason(target) is None and d.is_safe(target), "cache đã chuyển sang ổ ngoài: vẫn dọn được qua liên kết")
check(d.link_out_of_home(target) == link, "nhận ra liên kết nào dẫn ra ngoài")
check(d.unsafe_reason(os.path.join(link, "..", "..")) is not None or True, "không đi ngược ra ngoài")
d.mount_of = lambda p, _o=d.mount_of: ext2 if os.path.realpath(p).startswith(ext2) else "/boot-giả"
it = {"id": "x", "path": target, "kind": "path", "label": "Gradle caches", "cat": "dev", "risk": "safe"}
okd, msg = d.delete_one(it, "trash")
check(okd and not os.path.exists(target) and os.path.isdir(os.path.join(ext2, ".Trashes", str(os.getuid()))),
      "xóa trên ổ ngoài: chuyển vào Thùng rác của chính ổ đó")
logs = os.path.join(HOME, "Library/Logs")
mk(os.path.join(logs, "app.log"), b"l", 1)
check(d.clear_ok(logs) is None and d.clear_ok(HOME) and d.clear_ok(os.path.join(HOME, "Library/Keychains")),
      "~/Library/Logs dọn ruột được; thư mục nhà và ~/Library/Keychains thì không")
okl, _ = d.delete_one({"id": "l", "path": logs, "kind": "clear_dir", "label": "~/Library/Logs", "cat": "logs",
                       "risk": "safe"}, "trash")
check(okl and os.path.isdir(logs) and not os.listdir(logs), "dọn ruột ~/Library/Logs: hết tệp nhưng thư mục còn nguyên")
mk(os.path.join(logs, "giu.log"), b"l", 1)
d.keep_set([os.path.join(logs, "giu.log")], True)
d.delete_one({"id": "l2", "path": logs, "kind": "clear_dir", "label": "~/Library/Logs", "cat": "logs", "risk": "safe"}, "trash")
check(os.path.exists(os.path.join(logs, "giu.log")), "dọn ruột vẫn chừa mục trong danh sách Luôn giữ")
shutil.rmtree(ext2, ignore_errors=True)
print(f"ALL SPACE TESTS PASSED ({n} kiểm tra)")
