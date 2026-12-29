import subprocess, time, re, html, os, json, base64, urllib.request, urllib.error

NAVER_URL = "https://m.blog.naver.com/cuckoo_official/224525405018"
YT_URL = "https://www.youtube.com/watch?v=lcxo9XyvcF8"
REPO = "fatmouse913-sys/totoyo"
TOKEN_FILE = os.path.expanduser("~/.gh_token")

def sh(cmd):
    return subprocess.run(["adb", "shell", cmd], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout or ""

def dump_xml(compressed=False):
    flag = "--compressed " if compressed else ""
    sh("rm -f /sdcard/ui.xml")
    res = sh(f"uiautomator dump {flag}/sdcard/ui.xml")
    raw = sh("cat /sdcard/ui.xml")
    return raw, res.strip()[:120]

def parse_nodes(raw):
    nodes = []
    for attr in re.findall(r"<node\b([^>]+?)/?>", raw):
        d = {k: html.unescape(v) for k, v in re.findall(r'([\w-]+)="([^"]*)"', attr)}
        nodes.append(d)
    return nodes

def fmt(d):
    return f"  {d.get('bounds','')} clk={d.get('clickable','')} t={d.get('text','')!r} cd={d.get('content-desc','')!r} rid={d.get('resource-id','')}"

def dump_naver():
    out = ["=== NAVER BOTTOM BAR + COMMENT ==="]
    sh(f"am start -W -a android.intent.action.VIEW -p com.nhn.android.search -d '{NAVER_URL}'")
    time.sleep(8)
    raw, msg = dump_xml()
    nodes = parse_nodes(raw)
    out.append(f"xml_len={len(raw)} msg={msg}")
    # Bottom bar nodes (y1 >= 2050)
    bar = []
    for d in nodes:
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", d.get("bounds",""))
        if m and int(m.group(2)) >= 2050 and int(m.group(4)) <= 2300:
            if d.get("clickable") == "true" or d.get("text") or d.get("content-desc"):
                bar.append(fmt(d))
    out.append("--- bottom bar (y 2050..2300) ---")
    out.extend(bar[:35] if bar else ["  (none)"])
    # Try tapping comment button to inspect comment box
    cmt = next((d for d in nodes if d.get("clickable") == "true" and re.match(r"^댓글(\s*\d+)?$", (d.get("text") or "").strip())), None)
    if cmt:
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", cmt["bounds"])
        cx, cy = (int(m.group(1))+int(m.group(3)))//2, (int(m.group(2))+int(m.group(4)))//2
        out.append(f"--- tap comment at ({cx},{cy}) ---")
        sh(f"input tap {cx} {cy}")
        time.sleep(3)
        raw2, msg2 = dump_xml()
        out.append(f"after tap xml_len={len(raw2)} msg={msg2}")
        hits = []
        for d in parse_nodes(raw2):
            cls = d.get("class","")
            j = (d.get("text","")+" "+d.get("content-desc","")+" "+d.get("resource-id","")+" "+cls).lower()
            if any(k in j for k in ["edittext", "댓글", "등록", "입력", "작성", "write", "submit", "comment", "비밀"]):
                hits.append(fmt(d))
        out.extend(hits[:35] if hits else ["  (no hits)"])
    return "\n".join(out)

def dump_youtube():
    out = ["=== YOUTUBE ==="]
    sh(f"am start -W -a android.intent.action.VIEW -p com.google.android.youtube -d '{YT_URL}'")
    time.sleep(6)
    # Pause video so uiautomator dump stops blocking on playing surface
    sh("input keyevent 127")
    time.sleep(1.5)
    raw, msg = dump_xml(compressed=False)
    if len(raw) == 0:
        sh("input keyevent 127")
        time.sleep(1)
        raw, msg = dump_xml(compressed=True)
    if len(raw) == 0:
        # Try tapping player center then pause button
        sh("input tap 540 350")
        time.sleep(1)
        sh("input tap 540 350")
        time.sleep(1)
        raw, msg = dump_xml(compressed=True)
    focus = sh("dumpsys window | grep -E 'mCurrentFocus' | head -n 2").strip()
    out.append(f"focus={focus} xml_len={len(raw)} msg={msg}")
    nodes = parse_nodes(raw)
    hits = []
    for d in nodes:
        j = (d.get("text","")+" "+d.get("content-desc","")+" "+d.get("resource-id","")).lower()
        if any(k in j for k in ["구독", "좋아요", "댓글", "subscribe", "like", "comment"]):
            hits.append(fmt(d))
    out.extend(hits[:40] if hits else ["  (no keyword hits)"])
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
            return
    payload = {"message": "g82 ui dump v2 (yt paused + naver comment)", "content": base64.b64encode(text.encode("utf-8")).decode("ascii"), "branch": "main"}
    if sha:
        payload["sha"] = sha
    with urllib.request.urlopen(urllib.request.Request(api, data=json.dumps(payload).encode("utf-8"), headers=h, method="PUT"), timeout=20) as r:
        print(f"[upload] HTTP {r.status}")

result = dump_naver() + "\n\n" + dump_youtube() + "\n"
sh("am start -n com.termux/.app.TermuxActivity")
print(result)
upload(result)
