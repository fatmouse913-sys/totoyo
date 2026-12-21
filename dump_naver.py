import subprocess, time, re, html

URL = "https://m.blog.naver.com/cuckoo_official/224525405018"

def sh(cmd):
    return subprocess.run(["adb", "shell", cmd], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout or ""

sh(f"am start -W -a android.intent.action.VIEW -p com.nhn.android.search -d '{URL}'")
time.sleep(6)
sh("rm -f /sdcard/ui.xml && uiautomator dump /sdcard/ui.xml")
raw = sh("cat /sdcard/ui.xml")
print("LEN:", len(raw))
for attr in re.findall(r"<node\b([^>]+?)/?>", raw):
    d = {k: html.unescape(v) for k, v in re.findall(r'([\w-]+)="([^"]*)"', attr)}
    t = (d.get("text") or "").strip()
    cd = (d.get("content-desc") or "").strip()
    rid = d.get("resource-id") or ""
    b = d.get("bounds") or ""
    if len(t + cd) < 25 and any(k in (t + cd + rid) for k in ["이웃", "공감", "좋아요", "댓글", "sympathy", "comment", "buddy"]):
        print(f"{b} | {t!r} | {cd!r} | {rid}")
sh("am start -n com.termux/.app.TermuxActivity")
