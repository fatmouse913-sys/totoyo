import subprocess, time, re, html, os, json, base64, urllib.request, urllib.error

NAVER_URL = "https://m.blog.naver.com/cuckoo_official/224525405018"
YT_URL = "https://www.youtube.com/watch?v=lcxo9XyvcF8"
REPO = "fatmouse913-sys/totoyo"
TOKEN_FILE = os.path.expanduser("~/.gh_token")

def sh(cmd):
    return subprocess.run(["adb", "shell", cmd], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout or ""

def dump_app(label, url, pkg, keywords, scroll_down=False):
    out = [f"=== {label} ({pkg}) ===", f"url={url}"]
    sh(f"am start -W -a android.intent.action.VIEW -p {pkg} -d '{url}'")
    time.sleep(6)
    focus = sh("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -n 3").strip()
    out.append(f"focus={focus}")
    sh("rm -f /sdcard/ui.xml && uiautomator dump /sdcard/ui.xml")
    raw = sh("cat /sdcard/ui.xml")
    out.append(f"xml_len={len(raw)}")
    hits = []
    for attr in re.findall(r"<node\b([^>]+?)/?>", raw):
        d = {k: html.unescape(v) for k, v in re.findall(r'([\w-]+)="([^"]*)"', attr)}
        t = (d.get("text") or "").strip()
        cd = (d.get("content-desc") or "").strip()
        rid = d.get("resource-id") or ""
        b = d.get("bounds") or ""
        clk = d.get("clickable") or ""
        joined = (t + " " + cd + " " + rid).lower()
        if any(k.lower() in joined for k in keywords) and len(t + cd) < 80:
            hits.append(f"  {b} clk={clk} t={t!r} cd={cd!r} rid={rid}")
    out.extend(hits[:60] if hits else ["  (no keyword hits)"])
    if scroll_down:
        sh("input swipe 540 1600 540 700 350")
        time.sleep(2)
        sh("rm -f /sdcard/ui.xml && uiautomator dump /sdcard/ui.xml")
        raw2 = sh("cat /sdcard/ui.xml")
        out.append(f"--- after scroll xml_len={len(raw2)} ---")
        hits2 = []
        for attr in re.findall(r"<node\b([^>]+?)/?>", raw2):
            d = {k: html.unescape(v) for k, v in re.findall(r'([\w-]+)="([^"]*)"', attr)}
            t = (d.get("text") or "").strip()
            cd = (d.get("content-desc") or "").strip()
            rid = d.get("resource-id") or ""
            b = d.get("bounds") or ""
            clk = d.get("clickable") or ""
            joined = (t + " " + cd + " " + rid).lower()
            if any(k.lower() in joined for k in keywords) and len(t + cd) < 80:
                hits2.append(f"  {b} clk={clk} t={t!r} cd={cd!r} rid={rid}")
        out.extend(hits2[:60] if hits2 else ["  (no keyword hits)"])
    return "\n".join(out)

def upload(text):
    if not os.path.exists(TOKEN_FILE):
        print("[upload] no ~/.gh_token")
        return
    token = open(TOKEN_FILE, "r", encoding="utf-8").read().strip()
    api = f"https://api.github.com/repos/{REPO}/contents/g82_ui_dump.txt"
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "g82-dump", "Content-Type": "application/json"}
    sha = None
    try:
        with urllib.request.urlopen(urllib.request.Request(api, headers=h), timeout=20) as r:
            sha = json.loads(r.read().decode()).get("sha")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            print(f"[upload] sha err {e.code}")
            return
    payload = {"message": "g82 ui dump (yt+naver)", "content": base64.b64encode(text.encode("utf-8")).decode("ascii"), "branch": "main"}
    if sha:
        payload["sha"] = sha
    with urllib.request.urlopen(urllib.request.Request(api, data=json.dumps(payload).encode("utf-8"), headers=h, method="PUT"), timeout=20) as r:
        print(f"[upload] HTTP {r.status}")

parts = [
    dump_app("NAVER", NAVER_URL, "com.nhn.android.search", ["이웃", "공감", "좋아요", "댓글", "sympathy", "comment", "buddy", "like", "follow"], scroll_down=True),
    dump_app("YOUTUBE", YT_URL, "com.google.android.youtube", ["구독", "좋아요", "댓글", "subscribe", "like", "comment", "reply", "input"], scroll_down=False),
]
sh("am start -n com.termux/.app.TermuxActivity")
result = "\n\n".join(parts) + "\n"
print(result)
upload(result)
