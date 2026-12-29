import subprocess, time, re, html, os, json, base64, urllib.request, urllib.error

URL = "https://www.youtube.com/watch?v=jAgs7Y77WIE"
REPO = "fatmouse913-sys/totoyo"
TOKEN_FILE = os.path.expanduser("~/.gh_token")

def sh(cmd):
    return subprocess.run(["adb", "shell", cmd], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout or ""

def dump_nodes():
    sh("rm -f /sdcard/ui.xml && uiautomator dump /sdcard/ui.xml")
    raw = sh("cat /sdcard/ui.xml")
    out = []
    for attr in re.findall(r"<node\b([^>]+?)/?>", raw):
        d = {k: html.unescape(v) for k, v in re.findall(r'([\w-]+)="([^"]*)"', attr)}
        t = (d.get("text") or "").strip()
        cd = (d.get("content-desc") or "").strip()
        if not t and not cd:
            continue
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", d.get("bounds",""))
        if not m or int(m.group(2)) < 850:
            continue
        out.append(f"  {d.get('bounds','')} clk={d.get('clickable','')} t={t[:45]!r} cd={cd[:45]!r} rid={d.get('resource-id','')}")
    return len(raw), out

sh(f"am start -W -a android.intent.action.VIEW -p com.google.android.youtube -d '{URL}'")
time.sleep(6)
sh("input keyevent 127")
time.sleep(1.5)
l1, n1 = dump_nodes()
sh("input swipe 540 1750 540 900 350")
time.sleep(1.8)
l2, n2 = dump_nodes()
sh("am start -n com.termux/.app.TermuxActivity")

text = f"=== YT COMMENT AREA (before swipe xml={l1}) ===\n" + "\n".join(n1[:45]) + f"\n\n=== AFTER SWIPE (xml={l2}) ===\n" + "\n".join(n2[:45]) + "\n"
print(text)

if os.path.exists(TOKEN_FILE):
    token = open(TOKEN_FILE).read().strip()
    api = f"https://api.github.com/repos/{REPO}/contents/g82_yt_cmt_dump.txt"
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "g82-dump", "Content-Type": "application/json"}
    sha = None
    try:
        with urllib.request.urlopen(urllib.request.Request(api, headers=h), timeout=20) as r:
            sha = json.loads(r.read().decode()).get("sha")
    except urllib.error.HTTPError as e:
        if e.code != 404: raise
    payload = {"message": "yt comment area dump", "content": base64.b64encode(text.encode("utf-8")).decode("ascii"), "branch": "main"}
    if sha: payload["sha"] = sha
    with urllib.request.urlopen(urllib.request.Request(api, data=json.dumps(payload).encode("utf-8"), headers=h, method="PUT"), timeout=20) as r:
        print(f"[upload] HTTP {r.status}")
