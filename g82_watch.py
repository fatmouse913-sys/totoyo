import os, sys, json, time, base64, datetime, subprocess, urllib.request, urllib.error

REPO = "fatmouse913-sys/totoyo"
TOKEN_FILE = os.path.expanduser("~/.gh_token")
TRIGGER_PATH = "g82_trigger.txt"
ACK_PATH = "g82_trigger_ack.txt"
LAST_FILE = os.path.expanduser("~/g82_trigger_last.txt")
LOCK_FILE = os.path.expanduser("~/g82_watch.lock")
LOG_FILE = os.path.expanduser("~/g82.log")
FAIL_FILE = os.path.expanduser("~/fail_counts.json")
RUNNER = os.path.expanduser("~/run_g82.py")

TARGET_ARGS = {
    "insta": [],
    "naver": ["--queue", "g82_naver_queue.txt", "--report", "g82_naver_report.txt"],
    "yt": ["--queue", "g82_yt_queue.txt", "--report", "g82_yt_report.txt"],
}

def log(msg):
    line = f"[{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] [watch] {msg}"
    print(line, flush=True)

def read_token():
    try:
        if os.path.exists(TOKEN_FILE):
            return open(TOKEN_FILE, "r", encoding="utf-8").read().strip()
    except Exception:
        pass
    return ""

def gh_get(path, timeout=20):
    api = f"https://api.github.com/repos/{REPO}/contents/{path}?ref=main"
    headers = {
        "User-Agent": "g82-watch",
        "Accept": "application/vnd.github+json",
        "Cache-Control": "no-cache",
    }
    tk = read_token()
    if tk:
        headers["Authorization"] = f"Bearer {tk}"
    with urllib.request.urlopen(urllib.request.Request(api, headers=headers), timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    raw = base64.b64decode(data.get("content") or "").decode("utf-8", errors="replace")
    return raw, (data.get("sha") or "")

def gh_put(path, content, message, timeout=25):
    tk = read_token()
    if not tk:
        return False, "no_token"
    sha = ""
    try:
        _, sha = gh_get(path, timeout=15)
    except Exception:
        sha = ""
    api = f"https://api.github.com/repos/{REPO}/contents/{path}"
    body = {
        "message": message,
        "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        "branch": "main",
    }
    if sha:
        body["sha"] = sha
    req = urllib.request.Request(
        api,
        data=json.dumps(body).encode("utf-8"),
        method="PUT",
        headers={
            "User-Agent": "g82-watch",
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {tk}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return True, f"HTTP {r.status}"

def acquire_lock():
    if os.path.exists(LOCK_FILE):
        try:
            age = time.time() - os.path.getmtime(LOCK_FILE)
            if age < 1500:  # 25 minutes
                return False
        except Exception:
            pass
    try:
        with open(LOCK_FILE, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        return True
    except Exception:
        return False

def release_lock():
    try:
        if os.path.exists(LOCK_FILE):
            os.remove(LOCK_FILE)
    except Exception:
        pass

def main():
    if not acquire_lock():
        log("locked, skip")
        return
    try:
        try:
            raw, _ = gh_get(TRIGGER_PATH)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return
            log(f"fetch error HTTP {e.code}")
            return
        except Exception as e:
            log(f"fetch error {e}")
            return

        try:
            trig = json.loads(raw.strip()) if raw.strip() else {}
        except Exception as e:
            log(f"invalid trigger json: {e}")
            return

        tid = str(trig.get("id") or "").strip()
        if not tid:
            return

        last_id = ""
        if os.path.exists(LAST_FILE):
            try:
                last_id = open(LAST_FILE, "r", encoding="utf-8").read().strip()
            except Exception:
                last_id = ""
        if tid == last_id:
            return

        # Mark as handled before running to prevent loops
        with open(LAST_FILE, "w", encoding="utf-8") as f:
            f.write(tid)

        targets = trig.get("targets") or ["insta", "naver", "yt"]
        if isinstance(targets, str):
            targets = [t.strip() for t in targets.split(",") if t.strip()]
        reset_fails = bool(trig.get("reset_fails", True))

        started = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log(f"trigger id={tid} targets={targets} reset_fails={reset_fails}")

        if reset_fails and os.path.exists(FAIL_FILE):
            try:
                os.remove(FAIL_FILE)
                log("fail_counts.json removed")
            except Exception as e:
                log(f"fail_counts remove failed: {e}")

        results = {}
        with open(LOG_FILE, "a", encoding="utf-8") as lf:
            for t in targets:
                args = TARGET_ARGS.get(t)
                if args is None:
                    results[t] = "unknown_target"
                    continue
                cmd = [sys.executable, RUNNER] + args
                log(f"running {t}: {' '.join(cmd)}")
                try:
                    p = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT, timeout=900)
                    results[t] = f"rc={p.returncode}"
                except Exception as e:
                    results[t] = f"err={type(e).__name__}: {e}"[:120]
                log(f"finished {t}: {results[t]}")

        ended = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ack = {
            "id": tid,
            "started": started,
            "ended": ended,
            "targets": targets,
            "reset_fails": reset_fails,
            "results": results,
        }
        try:
            ok, detail = gh_put(ACK_PATH, json.dumps(ack, ensure_ascii=False, indent=2), f"chore: g82 trigger ack {tid}")
            log(f"ack uploaded ok={ok} ({detail})")
        except Exception as e:
            log(f"ack upload failed: {e}")
    finally:
        release_lock()

if __name__ == "__main__":
    main()
