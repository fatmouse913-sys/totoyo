import subprocess, time, re, html

def sh(cmd):
    return subprocess.run(["adb", "shell", cmd], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout or ""

sh("monkey -p com.instagram.barcelona -c android.intent.category.LAUNCHER 1")
time.sleep(6)
sh("rm -f /sdcard/ui.xml && uiautomator dump /sdcard/ui.xml")
raw = sh("cat /sdcard/ui.xml")
print("LEN:", len(raw))
hits = 0
for attr in re.findall(r"<node\b([^>]+?)/?>", raw):
    d = {k: html.unescape(v) for k, v in re.findall(r'([\w-]+)="([^"]*)"', attr)}
    t = (d.get("text") or "").strip()
    cd = (d.get("content-desc") or "").strip()
    rid = d.get("resource-id") or ""
    b = d.get("bounds") or ""
    if len(t + cd) < 30 and any(k in (t + cd + rid).lower() for k in ["좋아요", "like", "답글", "reply", "팔로우", "follow", "리포스트", "repost"]):
        print(f"{b} | {t!r} | {cd!r} | {rid}")
        hits += 1
        if hits >= 15:
            break
sh("am start -n com.termux/.app.TermuxActivity")
