import os, sys, json, time, base64, random, datetime, hashlib, shutil, importlib, urllib.request, urllib.error
sys.path.insert(0, os.path.expanduser("~"))

DONE_FILE = os.path.expanduser("~/done_urls.txt")
FAIL_FILE = os.path.expanduser("~/fail_counts.json")
MAX_FAILS = 2
LOG_FILE = os.path.expanduser("~/g82.log")
TOKEN_FILE = os.path.expanduser("~/.gh_token")
REPO = "fatmouse913-sys/totoyo"
REPORT_PATH = "g82_report.txt"
DEFAULT_MAX_PER_RUN = 10  # 인스타+스레드 합산 회차당 최대 10건
BOT_PATH = os.path.expanduser("~/bot.py")
BOT_BAK_PATH = os.path.expanduser("~/bot.py.bak")
BOT_STATE_FILE = os.path.expanduser("~/bot_update_state.json")
FAIL_DUMP_PATH = "g82_fail_dumps.txt"
MAX_FAIL_DUMPS = 3      # 회차당 실패 덤프 최대 3건
MAX_DUMP_NODES = 120    # 덤프 1건당 남길 노드 줄 수 상한

def log(msg):
    line = f"[{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)

def _read_token(token_file=TOKEN_FILE):
    try:
        if os.path.exists(token_file):
            return open(token_file, "r", encoding="utf-8").read().strip()
    except Exception:
        pass
    return ""

def _gh_contents_get(path, timeout=20):
    """GitHub Contents API(무캐시)로 텍스트 파일을 읽는다. 반환: (text, sha)"""
    api = f"https://api.github.com/repos/{REPO}/contents/{path}?ref=main"
    headers = {"User-Agent": "g82-runner", "Accept": "application/vnd.github+json", "Cache-Control": "no-cache"}
    tk = _read_token()
    if tk:
        headers["Authorization"] = f"Bearer {tk}"
    with urllib.request.urlopen(urllib.request.Request(api, headers=headers), timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    raw = base64.b64decode(data.get("content") or "").decode("utf-8", errors="replace")
    return raw, (data.get("sha") or "")

def auto_update_bot(bot_path=BOT_PATH, log_fn=None):
    """실행 전 GitHub의 최신 bot.py로 ~/bot.py를 갱신한다. 절대 예외를 밖으로 던지지 않는다.
    반환: {"status": same|updated|fetch_failed|syntax_error|rejected|write_failed, "detail": str, "sha": str}"""
    lg = log_fn or log
    info = {"status": "unknown", "detail": "", "sha": "", "prev_sha": ""}
    try:
        new_code, sha = _gh_contents_get("bot.py")
        info["sha"] = sha[:12]
    except Exception as e:
        info["status"] = "fetch_failed"
        info["detail"] = f"{type(e).__name__}: {e}"[:160]
        lg(f"[self-update] fetch bot.py failed, keep local ({info['detail']})")
        return info
    # 원격 본이 진짜 bot.py가 맞는지 최소 확인 (빈 파일/오류 페이지 방어)
    if len(new_code) < 1000 or "def run_insta_event" not in new_code:
        info["status"] = "rejected"
        info["detail"] = f"unexpected remote content len={len(new_code)}"
        lg(f"[self-update] remote bot.py looks wrong ({info['detail']}), keep local")
        return info
    try:
        compile(new_code, "bot.py", "exec")
    except SyntaxError as e:
        info["status"] = "syntax_error"
        info["detail"] = f"{e.msg} (line {e.lineno})"[:160]
        lg(f"[self-update] remote bot.py syntax error, keep local ({info['detail']})")
        return info
    try:
        old_code = open(bot_path, "r", encoding="utf-8").read() if os.path.exists(bot_path) else ""
    except Exception as e:
        old_code = ""
        lg(f"[self-update] could not read local bot.py: {e}")
    if old_code == new_code:
        info["status"] = "same"
        info["detail"] = f"sha={info['sha']}"
        lg(f"[self-update] bot.py up to date (sha={info['sha']})")
        return info
    # 내용이 다르면: 백업 -> 원자적 교체
    try:
        if os.path.exists(bot_path):
            shutil.copy2(bot_path, BOT_BAK_PATH)
            info["prev_sha"] = hashlib.sha256(old_code.encode("utf-8")).hexdigest()[:12]
        tmp = bot_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(new_code)
        try:
            os.replace(tmp, bot_path)
        except Exception:
            shutil.copyfile(tmp, bot_path)
            try:
                os.remove(tmp)
            except Exception:
                pass
        info["status"] = "updated"
        info["detail"] = f"sha={info['sha']} prev_local={info['prev_sha'] or '-'} bytes={len(new_code)}"
        lg(f"[self-update] bot.py updated: {info['detail']}")
    except Exception as e:
        info["status"] = "write_failed"
        info["detail"] = f"{type(e).__name__}: {e}"[:160]
        lg(f"[self-update] write failed, keep local ({info['detail']})")
        return info
    # 새 코드가 실제로 올라갔으므로 실패 횟수 초기화 (코드 문제로 skip_fail_limit에 걸린 항목 재시도)
    try:
        cleared = 0
        if os.path.exists(FAIL_FILE):
            try:
                raw_fails = open(FAIL_FILE, "r", encoding="utf-8").read()
                info["fail_counts_backup"] = raw_fails
                cleared = len(json.loads(raw_fails) or {})
            except Exception:
                cleared = 0
            with open(FAIL_FILE, "w", encoding="utf-8") as f:
                json.dump({}, f)
        info["fail_counts_reset"] = cleared
        lg(f"[self-update] fail_counts reset (cleared={cleared})")
    except Exception as e:
        lg(f"[self-update] fail_counts reset failed: {e}")
    try:
        with open(BOT_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "sha": info["sha"],
                "updated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "prev_local": info["prev_sha"],
                "fails_reset": info.get("fail_counts_reset", 0),
            }, f, ensure_ascii=False)
    except Exception:
        pass
    importlib.invalidate_caches()
    return info

# --- 실행 전 bot.py 자동 업데이트 (import bot 보다 먼저!) ---
# 테스트에서는 G82_SKIP_SELF_UPDATE=1 로 건너뛸 수 있다.
BOT_UPDATE = {"status": "skipped", "detail": "G82_SKIP_SELF_UPDATE=1", "sha": ""}
if os.environ.get("G82_SKIP_SELF_UPDATE") != "1":
    try:
        BOT_UPDATE = auto_update_bot()
    except Exception as _e:
        BOT_UPDATE = {"status": "error", "detail": f"{type(_e).__name__}: {_e}"[:160], "sha": ""}
        log(f"[self-update] unexpected error, keep local ({BOT_UPDATE['detail']})")

try:
    import bot
except Exception as _e:
    if BOT_UPDATE.get("status") == "updated" and os.path.exists(BOT_BAK_PATH):
        log(f"[self-update] import new bot.py failed ({_e}); restore ~/bot.py.bak and retry")
        shutil.copy2(BOT_BAK_PATH, BOT_PATH)
        try:
            if BOT_UPDATE.get("fail_counts_backup") is not None:
                with open(FAIL_FILE, "w", encoding="utf-8") as _f:
                    _f.write(BOT_UPDATE["fail_counts_backup"])
        except Exception as _e2:
            log(f"[self-update] fail_counts restore failed: {_e2}")
        BOT_UPDATE["status"] = "rolled_back"
        BOT_UPDATE["detail"] = f"import_failed({type(_e).__name__}: {_e})".replace("\n", " ")[:160]
        importlib.invalidate_caches()
        sys.modules.pop("bot", None)
        import bot
    else:
        raise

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

def upload_report(text, report_path=REPORT_PATH, message=None):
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
        "message": message or f"g82 report {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
        "branch": "main",
    }
    if sha:
        payload["sha"] = sha
    try:
        req = urllib.request.Request(api, data=json.dumps(payload).encode("utf-8"), headers=headers, method="PUT")
        with urllib.request.urlopen(req, timeout=20) as r:
            log(f"[report] uploaded {report_path} HTTP {r.status}")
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

def bot_update_summary():
    detail = str(BOT_UPDATE.get("detail", "")).replace("\n", " ").replace("\r", " ")
    return f"{BOT_UPDATE.get('status')}({detail})"

def _node_line(idx, nd):
    rid = (nd.get("resource-id") or "").strip()
    cls = (nd.get("class") or "").split(".")[-1]
    t = (nd.get("text") or "").replace("\n", " ").strip()[:80]
    cd = (nd.get("content-desc") or "").replace("\n", " ").strip()[:80]
    b = nd.get("bounds") or ""
    clk = 1 if nd.get("clickable") == "true" else 0
    return f"  {idx:03d} b={b} clk={clk} cls={cls} rid={rid} t={t!r} cd={cd!r}"

def summarize_fail_nodes(nodes, limit=MAX_DUMP_NODES):
    """uiautomator 덤프 노드에서 화면 파악에 필요한 핵심 노드만 추린다."""
    lines = []
    for i, nd in enumerate(nodes):
        if len(lines) >= limit:
            break
        rid = (nd.get("resource-id") or "").strip()
        t = (nd.get("text") or "").strip()
        cd = (nd.get("content-desc") or "").strip()
        clk = nd.get("clickable") == "true"
        if not (rid or t or cd or clk):
            continue
        lines.append(_node_line(i, nd))
    return lines

def make_fail_dump(kind, url, title, actions, summary):
    """실패한 항목의 직전 화면 덤프를 요약한 텍스트 블록을 만든다."""
    nodes = []
    try:
        nodes = list(getattr(bot, "LAST_NODES", None) or [])
    except Exception:
        nodes = []
    if not nodes:
        # bot.py가 저장한 마지막 덤프가 없으면(예: dump 0 nodes) 한 번 더 시도
        try:
            nodes = bot.dump_nodes(retries=1, delay=1.0) or []
        except Exception as e:
            log(f"[fail_dump] extra dump error: {e}")
    focus = ""
    try:
        focus = bot.get_focus()
    except Exception:
        pass
    out = [
        "=== FAIL ===",
        f"time={datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"kind={kind} | title={title} | url={url}",
        f"req={','.join(actions or [])}",
        f"result={summary}",
        f"focus={focus}",
    ]
    if nodes:
        total = len(nodes)
        lines = summarize_fail_nodes(nodes)
        more = " (truncated)" if len(lines) >= MAX_DUMP_NODES else ""
        out.append(f"nodes_total={total} nodes_kept={len(lines)}{more}")
        out.extend(lines)
    else:
        out.append("nodes_total=0 (dump empty - screen off/locked or app not rendered)")
    return "\n".join(out)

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
    fail_dumps = []
    log(f"bot_update={bot_update_summary()}")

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
                summary = " ".join(f"{k}={v[0]}({v[1]})" for k, v in res.items())
                failed = any(s == "miss" for s in statuses)
                if failed:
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
                if failed and len(fail_dumps) < MAX_FAIL_DUMPS:
                    try:
                        fail_dumps.append(make_fail_dump(kind, url, title, actions, summary))
                        log(f"[fail_dump] captured {kind} {url} ({len(fail_dumps)}/{MAX_FAIL_DUMPS})")
                    except Exception as e:
                        log(f"[fail_dump] collect error: {e}")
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
                    if len(fail_dumps) < MAX_FAIL_DUMPS:
                        try:
                            fail_dumps.append(make_fail_dump(kind, url, title, actions, summary))
                            log(f"[fail_dump] captured {kind} {url} ({len(fail_dumps)}/{MAX_FAIL_DUMPS})")
                        except Exception as e:
                            log(f"[fail_dump] collect error: {e}")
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

    # 실패 항목 UI 덤프 업로드 (최대 3건, 실패가 있을 때만)
    if fail_dumps:
        try:
            dump_header = "\n".join([
                f"# g82 failure UI dumps {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                f"queue={queue_path} report={report_path}",
                f"bot_update={bot_update_summary()}",
                f"run_fail={fail} dumped={len(fail_dumps)} (max {MAX_FAIL_DUMPS})",
            ])
            ch_tag = "insta"
            if "naver" in report_path:
                ch_tag = "naver"
            elif "yt" in report_path or "youtube" in report_path:
                ch_tag = "yt"
            ch_dump_path = f"g82_fail_dumps_{ch_tag}.txt"
            dump_body = dump_header + "\n" + "\n".join(fail_dumps) + "\n"
            upload_report(dump_body, ch_dump_path,
                          message=f"g82 fail dumps ({ch_tag}) {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}")
            upload_report(dump_body, FAIL_DUMP_PATH,
                          message=f"g82 fail dumps {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}")
        except Exception as e:
            log(f"[fail_dump] upload error: {e}")
    else:
        log("[fail_dump] no failed items this run; skip upload")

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
        f"bot_update={bot_update_summary()}",
        f"fail_dumps={len(fail_dumps)}",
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
