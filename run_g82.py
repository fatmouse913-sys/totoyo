import os, sys, json, time, base64, random, datetime, urllib.request, urllib.error
sys.path.insert(0, os.path.expanduser("~"))
import bot

DONE_FILE = os.path.expanduser("~/done_urls.txt")
FAIL_FILE = os.path.expanduser("~/fail_counts.json")
MAX_FAILS = 2
LOG_FILE = os.path.expanduser("~/g82.log")
TOKEN_FILE = os.path.expanduser("~/.gh_token")
REPO = "fatmouse913-sys/totoyo"
REPORT_PATH = "g82_report.txt"
DEFAULT_MAX_PER_RUN = 10  # 인스타+스레드 합산 회차당 최대 10건

def log(msg):
    line = f"[{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)

def load_done():
    if not os.path.exists(DONE_FILE):
        return set()
    with open(DONE_FILE, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}

def save_done(key):
    with open(DONE_FILE, "a", encoding="utf-8") as f:
        f.write(key + "\n")

def load_fails():
    if not os.path.exists(FAIL_FILE):
        return {}
    try:
        with open(FAIL_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def save_fails(fails):
    with open(FAIL_FILE, "w", encoding="utf-8") as f:
        json.dump(fails, f, ensure_ascii=False, indent=2)

def fetch_queue(queue_path="g82_queue.txt"):
    api = f"https://api.github.com/repos/{REPO}/contents/{queue_path}"
    h = {"User-Agent": "g82-runner", "Accept": "application/vnd.github+json"}
    if os.path.exists(TOKEN_FILE):
        tk = open(TOKEN_FILE, "r", encoding="utf-8").read().strip()
        if tk:
            h["Authorization"] = f"Bearer {tk}"
    with urllib.request.urlopen(urllib.request.Request(api, headers=h), timeout=20) as r:
        return base64.b64decode(json.loads(r.read().decode())["content"]).decode("utf-8", errors="replace").splitlines()

def upload_report(text, report_path=REPORT_PATH):
    if not os.path.exists(TOKEN_FILE):
        log("[report] no ~/.gh_token, skip upload")
        return False
    token = open(TOKEN_FILE, "r", encoding="utf-8").read().strip()
    if not token:
        log("[report] empty ~/.gh_token, skip upload")
        return False
    api = f"https://api.github.com/repos/{REPO}/contents/{report_path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "g82-runner",
        "Content-Type": "application/json",
    }
    sha = None
    try:
        req = urllib.request.Request(api, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as r:
            sha = json.loads(r.read().decode()).get("sha")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            body = e.read().decode("utf-8", errors="replace")[:200]
            log(f"[report] get sha failed: HTTP {e.code} {body}")
            return False
    payload = {
        "message": f"g82 report {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
        "branch": "main",
    }
    if sha:
        payload["sha"] = sha
    try:
        req = urllib.request.Request(api, data=json.dumps(payload).encode("utf-8"), headers=headers, method="PUT")
        with urllib.request.urlopen(req, timeout=20) as r:
            log(f"[report] uploaded HTTP {r.status}")
            return True
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:200]
        log(f"[report] upload failed: HTTP {e.code} {body}")
        return False
    except Exception as e:
        log(f"[report] upload error: {e}")
        return False

def parse_line(line):
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    parts = line.split("|")
    if len(parts) < 4:
        return None
    kind = parts[0].strip()
    url = parts[1].strip()
    deadline = parts[2].strip()
    title = parts[3].strip()
    actions_raw = parts[4].strip() if len(parts) >= 5 else ""
    comment_text = parts[5].strip() if len(parts) >= 6 else ""
    actions = [a.strip().lower() for a in actions_raw.split(",") if a.strip()]
    return kind, url, deadline, title, actions, comment_text

def main():
    limit = DEFAULT_MAX_PER_RUN
    queue_path = "g82_queue.txt"
    report_path = REPORT_PATH
    if "--limit" in sys.argv:
        i = sys.argv.index("--limit")
        if i + 1 < len(sys.argv):
            limit = int(sys.argv[i + 1])
    if "--queue" in sys.argv:
        i = sys.argv.index("--queue")
        if i + 1 < len(sys.argv):
            queue_path = sys.argv[i + 1]
    if "--report" in sys.argv:
        i = sys.argv.index("--report")
        if i + 1 < len(sys.argv):
            report_path = sys.argv[i + 1]

    started = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    done = load_done()
    fails = load_fails()
    ok = fail = skipped = skip_fail_limit = no_spec = 0
    err = ""
    details = []
    dm_hits = []
    queue_lines = 0

    try:
        lines = fetch_queue(queue_path)
        items = [p for p in (parse_line(l) for l in lines) if p]
        queue_lines = len(items)
        bot.ensure_awake()
        log(f"start queue={queue_lines} done={len(done)} fails_tracked={len(fails)} limit={limit}")

        ran = 0
        for kind, url, deadline, title, actions, comment_text in items:
            if ran >= limit:
                break
            if url in done:
                skipped += 1
                continue
            if int(fails.get(url, 0)) >= MAX_FAILS:
                skip_fail_limit += 1
                continue
            if kind in ("insta", "threads"):
                if not actions:
                    no_spec += 1
                    continue
                fn = bot.run_insta_event if kind == "insta" else bot.run_threads_event
                res = fn(url, actions, comment_text)
                statuses = [v[0] for v in res.values()]
                if any(s == "miss" for s in statuses):
                    fail += 1
                    fails[url] = int(fails.get(url, 0)) + 1
                    save_fails(fails)
                    tag = f"PARTIAL/MISS(try={fails[url]})"
                else:
                    ok += 1
                    tag = "OK"
                    if url in fails:
                        del fails[url]
                        save_fails(fails)
                    save_done(url)
                    done.add(url)
                summary = " ".join(f"{k}={v[0]}({v[1]})" for k, v in res.items())
                line_out = f"[{tag}] {kind} {title[:24]} | {url} | req={','.join(actions)} | {summary}"
                log(line_out)
                details.append(line_out)
                ran += 1
                time.sleep(random.uniform(7, 13))
            elif kind in ("youtube", "naver"):
                if kind == "naver" and not actions:
                    res = bot.run_naver_open(url)
                    statuses = [res["open"][0]]
                    summary = f"open={res['open'][0]}({res['open'][1]})"
                else:
                    if not actions:
                        no_spec += 1
                        continue
                    fn = bot.run_youtube_event if kind == "youtube" else bot.run_naver_event
                    res = fn(url, actions, comment_text)
                    statuses = [v[0] for v in res.values()]
                    summary = " ".join(f"{k}={v[0]}({v[1]})" for k, v in res.items())
                if any(s == "miss" for s in statuses):
                    fail += 1
                    fails[url] = int(fails.get(url, 0)) + 1
                    save_fails(fails)
                    tag = f"PARTIAL/MISS(try={fails[url]})"
                else:
                    ok += 1
                    tag = "OK"
                    if url in fails:
                        del fails[url]
                        save_fails(fails)
                    save_done(url)
                    done.add(url)
                line_out = f"[{tag}] {kind} {title[:24]} | {url} | req={','.join(actions)} | {summary}"
                log(line_out)
                details.append(line_out)
                ran += 1
                time.sleep(random.uniform(6, 11))

        if "yt" in queue_path:
            log("checking youtube notifications for win keywords...")
            dm_hits = bot.check_yt_wins()
        elif "naver" in queue_path:
            log("checking naver blog notifications for win keywords...")
            dm_hits = bot.check_naver_wins()
        else:
            log("checking dm inbox for win keywords...")
            dm_hits = bot.check_dm_wins()
        log(f"dm_hits={len(dm_hits)}")
    except Exception as e:
        err = str(e)
        log(f"fatal error: {err}")

    ended = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log(f"end ok={ok} fail={fail} skip={skipped} skip_fail_limit={skip_fail_limit} no_spec={no_spec} dm_hits={len(dm_hits)} total_done={len(done)}")

    tail_lines = []
    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
            tail_lines = f.read().splitlines()[-30:]

    report = "\n".join([
        f"started={started}",
        f"ended={ended}",
        f"queue_lines={queue_lines}",
        f"ok={ok}",
        f"fail={fail}",
        f"skipped={skipped}",
        f"skip_fail_limit={skip_fail_limit}",
        f"no_spec={no_spec}",
        f"dm_hits={len(dm_hits)}",
        f"total_done={len(done)}",
        f"error={err}",
        "--- dm_check ---",
        *(dm_hits if dm_hits else ["(none)"]),
        "--- item_results (latest 40) ---",
        *details[-40:],
        "--- log_tail (latest 30) ---",
        *tail_lines,
    ]) + "\n"
    upload_report(report, report_path)

if __name__ == "__main__":
    main()
