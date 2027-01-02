import os, re, sys, time, json, html, base64, subprocess

UI_XML = "/sdcard/ui.xml"
ADB_IME = "com.android.adbkeyboard/.AdbIME"
DM_KEYWORDS = ["당첨", "축하", "선정", "기프티콘", "경품", "발송", "쿠폰", "수령", "winner", "congrat"]
LAST_NODES = []  # 마지막으로 성공한 uiautomator 덤프 노드 (run_g82.py 실패 덤프용)

def log(msg):
    print(f"[bot] {msg}", flush=True)

def adb(args, timeout=20):
    return subprocess.run(["adb"] + args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)

def shell(cmd, timeout=20):
    return adb(["shell", cmd], timeout=timeout)

def get_default_ime():
    r = shell("settings get secure default_input_method")
    return (r.stdout or "").strip()

def ime_input_text(text):
    prev = get_default_ime()
    if prev != ADB_IME:
        shell(f"ime enable {ADB_IME}")
        shell(f"ime set {ADB_IME}")
        time.sleep(0.5)
    b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
    r = shell(f"am broadcast -a ADB_INPUT_B64 --es msg '{b64}'")
    ok = (r.returncode == 0 and "Broadcast completed" in (r.stdout or ""))
    log(f"adb_ime_input ok={ok} out={(r.stdout or '').strip()[:60]}")
    time.sleep(0.8)
    if prev and prev != ADB_IME and prev != "null":
        shell(f"ime set {prev}")
    return ok

def ensure_awake():
    r = shell("dumpsys power | grep -E 'Display Power: state=' | head -n 1")
    pwr = (r.stdout or "").strip()
    if "OFF" in pwr or not pwr:
        shell("input keyevent 224")
        time.sleep(0.8)
    rk = shell("dumpsys window | grep -E 'isStatusBarKeyguard=|mDreamingLockscreen=|mShowingLockscreen=' | head -n 3")
    ks = (rk.stdout or "")
    if "true" in ks.lower():
        shell("wm dismiss-keyguard")
        time.sleep(0.5)
        shell("input swipe 540 1900 540 600 250")
        time.sleep(0.8)
    log(f"awake pwr={pwr[:40]}")

def open_url(url, pkg="com.instagram.android", wait=6):
    ensure_awake()
    log(f"open {url} (pkg={pkg})")
    r = shell(f"am start -W -a android.intent.action.VIEW -p {pkg} -d '{url}'")
    out_l = ((r.stdout or "") + " " + (r.stderr or "")).lower()
    if r.returncode != 0 or "unable to resolve" in out_l or "error:" in out_l:
        # Force explicit component/package retry without dropping to Naver in-app browser
        if pkg == "com.instagram.android":
            log(f"open_url_retry pkg={pkg} rc={r.returncode} out={out_l[:80].strip()}")
            r = shell(f"am start -W -a android.intent.action.VIEW -d '{url}' {pkg}")
            out_l = ((r.stdout or "") + " " + (r.stderr or "")).lower()
        if r.returncode != 0 or "unable to resolve" in out_l or "error:" in out_l:
            log(f"open_url_fallback_no_pkg rc={r.returncode}")
            r = shell(f"am start -W -a android.intent.action.VIEW -d '{url}'")
    time.sleep(wait)
    return r.returncode == 0

def get_focus():
    r = shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -n 2")
    return (r.stdout or "").replace("\n", " ").strip()[:100]

def back_to_termux():
    shell("am start -n com.termux/.app.TermuxActivity")

def key(code, wait=1.0):
    shell(f"input keyevent {code}")
    time.sleep(wait)

def tap(x, y, wait=1.2):
    shell(f"input tap {int(x)} {int(y)}")
    time.sleep(wait)

def center(bounds):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return ((x1 + x2) // 2, (y1 + y2) // 2)

def dump_nodes(retries=3, delay=1.8):
    global LAST_NODES
    for attempt in range(max(1, retries)):
        shell(f"rm -f {UI_XML}")
        shell(f"uiautomator dump {UI_XML}")
        r = shell(f"cat {UI_XML}")
        raw = r.stdout or ""
        if "<hierarchy" in raw:
            nodes = []
            for attr_str in re.findall(r"<node\b([^>]+?)/?>", raw):
                d = {}
                for k, v in re.findall(r'([\w-]+)="([^"]*)"', attr_str):
                    d[k] = html.unescape(v)
                nodes.append(d)
            if nodes:
                LAST_NODES = nodes
                return nodes
        if attempt + 1 < retries:
            time.sleep(delay)
    LAST_NODES = []
    return []

def summarize_hints(nodes, keywords, limit=8):
    hits = []
    kws = [k.lower() for k in keywords]
    for nd in nodes:
        rid = (nd.get("resource-id") or "").split("/")[-1]
        t = (nd.get("text") or "").strip()[:20]
        d = (nd.get("content-desc") or "").strip()[:20]
        cls = (nd.get("class") or "").split(".")[-1]
        blob = (rid + " " + t + " " + d + " " + cls).lower()
        if any(k in blob for k in kws):
            hits.append(f"{cls}:{rid}:{t}:{d}")
            if len(hits) >= limit:
                break
    return hits

def find_by_rid(nodes, rids):
    for n in nodes:
        rid = n.get("resource-id") or ""
        if rid in rids or any(rid.endswith(x) for x in rids):
            c = center(n.get("bounds"))
            if c:
                return n, c
    return None, None

def find_exact_label(nodes, labels):
    low = {x.lower() for x in labels}
    for n in nodes:
        t = (n.get("text") or "").strip().lower()
        d = (n.get("content-desc") or "").strip().lower()
        if (t in low) or (d in low):
            c = center(n.get("bounds"))
            if c:
                return n, c
    return None, None

def find_partial_label(nodes, include_terms, exclude_terms=None, y_min=None, y_max=None, clickable_only=False):
    inc = [x.lower() for x in include_terms]
    exc = [x.lower() for x in (exclude_terms or [])]
    for n in nodes:
        if clickable_only and n.get("clickable") != "true":
            continue
        t = (n.get("text") or "").strip().lower()
        d = (n.get("content-desc") or "").strip().lower()
        blob = (t + " " + d).strip()
        if not blob:
            continue
        if exc and any(e in blob for e in exc):
            continue
        if any(i in blob for i in inc):
            c = center(n.get("bounds"))
            if not c:
                continue
            if y_min is not None and c[1] < y_min:
                continue
            if y_max is not None and c[1] > y_max:
                continue
            return n, c
    return None, None

def do_like(nodes):
    n, c = find_by_rid(nodes, [
        "com.instagram.android:id/row_feed_button_like",
        "clips_like_button",
        "like_button",
    ])
    if not n:
        n, c = find_exact_label(nodes, ["좋아요", "like", "좋아요 취소", "unlike"])
    if not n:
        n, c = find_partial_label(nodes, ["좋아요", "like"], exclude_terms=["좋아요 수", "likes"])
    if not n or not c:
        log(f"insta_like_miss n={len(nodes)} hints={summarize_hints(nodes, ['like', '좋아요', 'heart'])}")
        return "miss", f"like_not_found(n={len(nodes)})"
    desc = ((n.get("content-desc") or "") + " " + (n.get("text") or "")).strip()
    if "취소" in desc or "unlike" in desc.lower() or n.get("selected") == "true":
        return "skip", "already_liked"
    tap(c[0], c[1], 1.0)
    return "ok", f"tap({c[0]},{c[1]})"

def do_follow(nodes):
    n, c = find_exact_label(nodes, ["팔로우", "follow", "팔로우하기"])
    if not n:
        n, c = find_partial_label(nodes, ["팔로우", "follow"], exclude_terms=["팔로잉", "following", "팔로워", "follower", "취소", "unfollow"])
    if n and c:
        tap(c[0], c[1], 1.2)
        return "ok", f"post_tap({c[0]},{c[1]})"
    n_already, _ = find_exact_label(nodes, ["팔로잉", "following"])
    if n_already:
        return "skip", "already_following"

    prof, pc = find_by_rid(nodes, [
        "com.instagram.android:id/row_feed_photo_profile_name",
        "com.instagram.android:id/row_feed_photo_profile_imageview",
        "clips_author_username",
        "clips_author_profile_pic",
    ])
    if not prof or not pc:
        for nd in nodes:
            rid = nd.get("resource-id") or ""
            if "profile" in rid or "username" in rid or "author" in rid:
                pc = center(nd.get("bounds"))
                if pc and pc[1] < 2100:
                    prof = nd
                    break
    if not prof or not pc:
        log(f"insta_follow_miss n={len(nodes)} hints={summarize_hints(nodes, ['profile', 'username', 'author', 'follow', '팔로우'])}")
        return "miss", f"profile_not_found(n={len(nodes)})"

    tap(pc[0], pc[1], 2.5)
    pnodes = dump_nodes(retries=3, delay=1.5)
    fn, fc = find_exact_label(pnodes, ["팔로우", "follow", "팔로우하기"])
    if not fn:
        fn, fc = find_partial_label(pnodes, ["팔로우", "follow"], exclude_terms=["팔로잉", "following", "팔로워", "follower", "취소", "unfollow"])
    if fn and fc:
        tap(fc[0], fc[1], 1.2)
        key(4, 1.5)
        return "ok", f"profile_tap({fc[0]},{fc[1]})"
    fa, _ = find_exact_label(pnodes, ["팔로잉", "following", "메시지", "message"])
    key(4, 1.5)
    if fa:
        return "skip", "already_following_profile"
    log(f"insta_profile_follow_miss pn={len(pnodes)} hints={summarize_hints(pnodes, ['follow', '팔로우', 'message', '메시지'])}")
    return "miss", f"follow_btn_not_found_on_profile(pn={len(pnodes)})"

def _find_comment_box(cnodes):
    box, bc = find_by_rid(cnodes, [
        "com.instagram.android:id/layout_comment_thread_edittext",
        "layout_comment_thread_edittext",
        "comment_composer_edittext",
        "comment_edittext",
    ])
    if box and bc:
        return box, bc, "rid"
    for nd in cnodes:
        cls = (nd.get("class") or "")
        if "EditText" in cls or "AutoCompleteTextView" in cls:
            c = center(nd.get("bounds"))
            if c:
                return nd, c, f"cls({cls.split('.')[-1]})"
    for nd in cnodes:
        txt = ((nd.get("text") or "") + " " + (nd.get("content-desc") or "")).lower()
        if any(k in txt for k in ["댓글 추가", "댓글을 추가", "댓글 입력", "댓글 달기", "add a comment", "대화 시작", "comment as"]):
            c = center(nd.get("bounds"))
            # Pick bottom-area composer (avoid top header or post icon)
            if c and c[1] > 1000:
                return nd, c, "hint"
    return None, None, ""

def do_comment(nodes, comment_text):
    if not comment_text:
        return "skip", "empty_text"
    n, c = find_by_rid(nodes, [
        "com.instagram.android:id/row_feed_button_comment",
        "clips_comment_button",
        "comment_button",
    ])
    if not n:
        n, c = find_exact_label(nodes, ["댓글 달기", "댓글", "comment"])
    if not n:
        n, c = find_partial_label(nodes, ["댓글", "comment"])
    if not n or not c:
        log(f"insta_comment_btn_miss n={len(nodes)} hints={summarize_hints(nodes, ['comment', '댓글', 'reply'])}")
        return "miss", f"comment_btn_not_found(n={len(nodes)})"
    tap(c[0], c[1], 3.0)

    box = bc = None
    how = ""
    cnodes = []
    for attempt in range(3):
        cnodes = dump_nodes()
        if any("igds_promo_dialog_headline" in (nd.get("resource-id") or "") or "리포스트했습니다" in (nd.get("text") or "") for nd in cnodes):
            dbtn, dbc = find_by_rid(cnodes, ["com.instagram.android:id/igds_headline_primary_action_button", "igds_headline_primary_action_button"])
            if not dbtn:
                dbtn, dbc = find_exact_label(cnodes, ["닫기", "확인", "나중에", "Close", "OK"])
            if dbtn and dbc:
                log(f"insta_dismiss_promo_dialog at {dbc}")
                tap(dbc[0], dbc[1], 1.5)
                nodes2 = dump_nodes(retries=2, delay=1.2)
                cn2, cc2 = find_by_rid(nodes2, [
                    "com.instagram.android:id/row_feed_button_comment",
                    "clips_comment_button",
                    "comment_button",
                ])
                if not cn2:
                    cn2, cc2 = find_exact_label(nodes2, ["댓글 달기", "댓글", "comment"])
                if cn2 and cc2:
                    tap(cc2[0], cc2[1], 2.5)
                continue
        box, bc, how = _find_comment_box(cnodes)
        if box and bc:
            break
        time.sleep(1.5)
    if not box or not bc:
        hints = []
        for nd in cnodes:
            rid = (nd.get("resource-id") or "").split("/")[-1]
            t = (nd.get("text") or "").strip()[:18]
            d = (nd.get("content-desc") or "").strip()[:18]
            cls = (nd.get("class") or "").split(".")[-1]
            if any(w in (rid + t + d + cls).lower() for w in ["edit", "comment", "댓글", "input", "post", "게시"]):
                hints.append(f"{cls}:{rid}:{t}:{d}")
        log(f"comment_box_miss cn={len(cnodes)} hints={hints[:6]}")
        if "com.instagram.android" in get_focus():
            key(4, 1.0)
        return "miss", f"comment_input_not_found(cn={len(cnodes)})"

    log(f"comment_box_found via={how} at={bc}")
    tap(bc[0], bc[1], 1.2)

    if not ime_input_text(comment_text):
        key(4, 1.0)
        key(4, 1.0)
        return "miss", "adb_ime_input_failed"

    pnodes = dump_nodes()
    post_btn, pbc = find_by_rid(pnodes, [
        "com.instagram.android:id/layout_comment_thread_post_button_icon",
        "com.instagram.android:id/layout_comment_thread_post_button",
        "layout_comment_thread_post_button_icon",
        "layout_comment_thread_post_button",
    ])
    if not post_btn:
        post_btn, pbc = find_exact_label(pnodes, ["게시", "post"])
    if not post_btn or not pbc:
        key(4, 1.0)
        key(4, 1.0)
        return "miss", f"post_btn_not_found(pn={len(pnodes)})"
    tap(pbc[0], pbc[1], 2.0)
    key(4, 1.0)
    return "ok", f"posted({comment_text[:20]})"

def check_dm_wins():
    hits = []
    seen = set()
    open_url("https://www.instagram.com/direct/inbox/", "com.instagram.android", wait=5)
    nodes = dump_nodes()
    for nd in nodes:
        for raw in ((nd.get("text") or ""), (nd.get("content-desc") or "")):
            s = raw.replace("\n", " ").strip()
            if not s or len(s) < 3:
                continue
            low = s.lower()
            if any(k in low for k in DM_KEYWORDS):
                s_short = s[:120]
                if s_short not in seen:
                    seen.add(s_short)
                    hits.append(s_short)
                    if len(hits) >= 10:
                        return hits
    return hits


def _scan_nodes_for_wins(nodes, limit=10):
    hits = []
    seen = set()
    for nd in nodes:
        for raw in ((nd.get("text") or ""), (nd.get("content-desc") or "")):
            s = raw.replace("\n", " ").strip()
            if not s or len(s) < 3:
                continue
            low = s.lower()
            if any(k in low for k in DM_KEYWORDS):
                s_short = s[:120]
                if s_short not in seen:
                    seen.add(s_short)
                    hits.append(s_short)
                    if len(hits) >= limit:
                        return hits
    return hits

def check_yt_wins():
    # Open YouTube app home and tap notification bell (알림 / Notifications)
    open_url("https://www.youtube.com/feed/subscriptions", "com.google.android.youtube", wait=5)
    nodes = dump_nodes(retries=3, delay=1.5)
    bell, bc = find_partial_label(nodes, ["알림", "notifications"], exclude_terms=["설정", "수신", "변경"], clickable_only=True)
    if bell and bc:
        tap(bc[0], bc[1], 3.0)
        nn = dump_nodes(retries=3, delay=1.5)
        return _scan_nodes_for_wins(nn)
    return _scan_nodes_for_wins(nodes)

def check_naver_wins():
    # Check Naver mobile notifications page inside Naver app
    hits = []
    open_url("https://m.blog.naver.com/MyBlog.naver", "com.nhn.android.search", wait=5)
    nodes = dump_nodes(retries=3, delay=1.5)
    hits.extend(_scan_nodes_for_wins(nodes))
    open_url("https://m.naver.com/my/", "com.nhn.android.search", wait=5)
    nodes2 = dump_nodes(retries=3, delay=1.5)
    for h in _scan_nodes_for_wins(nodes2):
        if h not in hits:
            hits.append(h)
    return hits[:10]

def _escape_inapp_browser_to_insta(nodes):
    """If an IG URL landed in Naver/Chrome in-app browser, tap '앱으로 이동' / 'Instagram 열기'."""
    focus = get_focus()
    if "com.instagram.android" in focus:
        return nodes, focus
    btn, bc = find_exact_label(nodes, ["앱으로 이동", "Instagram 열기", "앱에서 열기", "Open in app", "Open Instagram"])
    if not btn:
        btn, bc = find_partial_label(nodes, ["앱으로 이동", "Instagram 열기", "앱에서 열기"])
    if btn and bc:
        log(f"escape_browser tap '{btn.get('text') or btn.get('desc')}' at {bc} (focus={focus[:40]})")
        tap(bc[0], bc[1], wait=5.0)
        new_nodes = dump_nodes(retries=4, delay=2.0)
        return (new_nodes or nodes), get_focus()
    return nodes, focus

def run_insta_event(url, actions, comment_text=""):
    is_reel = ("/reel/" in url or "/reels/" in url)
    open_url(url, "com.instagram.android", wait=8 if is_reel else 6)
    res = {}
    nodes = dump_nodes(retries=4, delay=2.0)
    foc = get_focus()
    if "com.instagram.android" not in foc and ("launcher" in foc.lower() or "termux" in foc.lower()):
        log(f"insta_wrong_focus_retry focus={foc[:60]}")
        open_url(url, "com.instagram.android", wait=8 if is_reel else 6)
        nodes = dump_nodes(retries=4, delay=2.0)
        foc = get_focus()
    if not nodes:
        if "ClipsUrlHandler" in foc or "UrlHandler" in foc:
            log(f"insta_handler_wait focus={foc[:60]}")
            time.sleep(3.0)
            nodes = dump_nodes(retries=3, delay=1.8)
            foc = get_focus()
        if not nodes and is_reel:
            p_url = re.sub(r"/reels?/", "/p/", url)
            if p_url != url:
                log(f"insta_reel_handler_stuck -> reset & reopen as /p/: {p_url}")
                shell(f"am start -S -W -a android.intent.action.VIEW -p com.instagram.android -d '{p_url}'")
                time.sleep(8)
                nodes = dump_nodes(retries=4, delay=2.0)
                foc = get_focus()
        if not nodes:
            return {"dump": ("miss", f"0_nodes focus={foc}")}
    nodes, foc = _escape_inapp_browser_to_insta(nodes)
    if "com.instagram.android" not in foc:
        if any("페이지를 찾을 수 없습니다" in (n.get("text", "") or "") for n in nodes):
            return {"dump": ("miss", f"inapp_browser_not_found focus={foc[:60]}")}
        if "launcher" in foc.lower() or "termux" in foc.lower():
            return {"dump": ("miss", f"wrong_focus focus={foc[:60]}")}
    if "follow" in actions:
        res["follow"] = do_follow(nodes)
        nodes = dump_nodes(retries=3, delay=1.5)
    if "like" in actions:
        res["like"] = do_like(nodes)
        foc = get_focus()
        if "com.instagram.android" not in foc:
            log(f"insta_lost_focus_after_like focus={foc[:60]}")
            open_url(url, "com.instagram.android", wait=6)
        nodes = dump_nodes(retries=3, delay=1.2)
    if "comment" in actions:
        if not nodes:
            log("insta_empty_nodes_before_comment -> pause & redump")
            shell("input tap 540 960")
            time.sleep(1.5)
            nodes = dump_nodes(retries=3, delay=1.5)
        if not nodes:
            re_url = url if is_reel else re.sub(r"/reels?/", "/p/", url)
            log(f"insta_empty_nodes_before_comment -> reset & reopen {re_url}")
            shell(f"am start -S -W -a android.intent.action.VIEW -p com.instagram.android -d '{re_url}'")
            time.sleep(9)
            for _w in range(3):
                if "urlhandler" not in get_focus().lower():
                    break
                time.sleep(2.5)
            nodes = dump_nodes(retries=4, delay=2.0)
        if any("profile_header_container" in (nd.get("resource-id") or "") for nd in nodes):
            log("insta_landed_on_profile_before_comment -> reopen post")
            open_url(url, "com.instagram.android", wait=6)
            nodes = dump_nodes(retries=3, delay=1.5)
        res["comment"] = do_comment(nodes, comment_text)
    return res

def run_threads_event(url, actions, comment_text=""):
    open_url(url, "com.instagram.barcelona", wait=7)
    res = {}
    foc = get_focus()
    if "com.instagram.barcelona" not in foc:
        log(f"threads_wrong_focus_retry focus={foc[:60]}")
        shell(f"am start -W -f 0x10000000 -a android.intent.action.VIEW -p com.instagram.barcelona -d '{url}'")
        time.sleep(6)
        foc = get_focus()
    if "com.instagram.barcelona" not in foc:
        return {"dump": ("miss", f"wrong_focus focus={foc[:60]}")}
    nodes = dump_nodes(retries=4, delay=2.0)
    mh = re.search(r"/@([^/?#]+)", url)
    exp_h = mh.group(1).lower() if mh else ""
    def _threads_matches_author(nds):
        if not exp_h or not nds:
            return True
        bl = " ".join(((n.get("text") or "") + " " + (n.get("content-desc") or "")).lower() for n in nds)
        return exp_h in bl
    if nodes and exp_h and not _threads_matches_author(nodes):
        log(f"threads_wrong_post_retry expect={exp_h}")
        shell("am force-stop com.instagram.barcelona")
        time.sleep(1.0)
        shell(f"am start -S -W -a android.intent.action.VIEW -p com.instagram.barcelona -d '{url}'")
        time.sleep(8)
        nodes = dump_nodes(retries=4, delay=2.0)
        if nodes and not _threads_matches_author(nodes):
            return {"dump": ("miss", f"threads_wrong_post expect={exp_h}")}
    if not nodes:
        return {"dump": ("miss", f"0_nodes focus={get_focus()}")}

    if "follow" in actions:
        fn, fc = find_exact_label(nodes, ["팔로우", "follow", "팔로우하기"])
        if not fn:
            fn, fc = find_partial_label(nodes, ["팔로우", "follow"], exclude_terms=["팔로잉", "following", "팔로워", "follower", "취소", "unfollow"])
        if fn and fc:
            tap(fc[0], fc[1], 1.2)
            res["follow"] = ("ok", f"tap({fc[0]},{fc[1]})")
            nodes = dump_nodes(retries=3, delay=1.5)
        else:
            fa, _ = find_exact_label(nodes, ["팔로잉", "following"])
            if not fa:
                fa, _ = find_partial_label(nodes, ["팔로잉", "following"])
            if fa:
                res["follow"] = ("skip", "already_following")
            else:
                # Retry once after scrolling slightly up / re-dumping in case PermalinkScreen header wasn't settled
                shell("input swipe 540 600 540 1200 250")
                time.sleep(1.2)
                nodes = dump_nodes(retries=2, delay=1.2)
                fn, fc = find_exact_label(nodes, ["팔로우", "follow", "팔로우하기"])
                if not fn:
                    fn, fc = find_partial_label(nodes, ["팔로우", "follow"], exclude_terms=["팔로잉", "following", "팔로워", "follower", "취소", "unfollow"])
                if fn and fc:
                    tap(fc[0], fc[1], 1.2)
                    res["follow"] = ("ok", f"tap_retry({fc[0]},{fc[1]})")
                    nodes = dump_nodes(retries=3, delay=1.5)
                else:
                    log(f"threads_follow_miss n={len(nodes)} hints={summarize_hints(nodes, ['follow', '팔로우', 'profile', 'avatar'])}")
                    res["follow"] = ("miss", f"follow_not_found(n={len(nodes)})")

    if nodes and exp_h and not _threads_matches_author(nodes):
        log(f"threads_drifted_before_like expect={exp_h}")
        res["like"] = ("miss", f"threads_wrong_post expect={exp_h}")
        res["comment"] = ("miss", f"threads_wrong_post expect={exp_h}")
        return res

    if "like" in actions:
        ln, lc = find_by_rid(nodes, ["feed_post_ufi_like_button", "like_button"])
        if not ln:
            ln, lc = find_exact_label(nodes, ["좋아요", "like", "좋아요 취소", "unlike"])
        if not ln:
            ln, lc = find_partial_label(nodes, ["좋아요", "like"], exclude_terms=["좋아요 수", "likes"])
        if ln and lc and lc[1] >= 2250:
            # Scroll up slightly so the UFI bar clears the Android navigation bar
            shell("input swipe 540 1700 540 1000 300")
            time.sleep(1.2)
            nodes = dump_nodes(retries=2, delay=1.0)
            ln, lc = find_by_rid(nodes, ["feed_post_ufi_like_button", "like_button"])
            if not ln:
                ln, lc = find_exact_label(nodes, ["좋아요", "like", "좋아요 취소", "unlike"])
            if not ln:
                ln, lc = find_partial_label(nodes, ["좋아요", "like"], exclude_terms=["좋아요 수", "likes"])
        if ln and lc and lc[1] >= 2250:
            log(f"threads_like_in_navbar_skip ({lc[0]},{lc[1]})")
            res["like"] = ("miss", f"like_in_navbar({lc[0]},{lc[1]})")
        elif ln and lc:
            desc = ((ln.get("content-desc") or "") + " " + (ln.get("text") or "")).strip()
            if "취소" in desc or "unlike" in desc.lower() or ln.get("selected") == "true":
                res["like"] = ("skip", "already_liked")
            else:
                tap(lc[0], lc[1], 1.0)
                res["like"] = ("ok", f"tap({lc[0]},{lc[1]})")
                foc = get_focus()
                if "com.instagram.barcelona" not in foc:
                    log(f"threads_lost_focus_after_like focus={foc[:60]}")
                    shell(f"am start -W -f 0x10000000 -a android.intent.action.VIEW -p com.instagram.barcelona -d '{url}'")
                    time.sleep(5)
                nodes = dump_nodes(retries=3, delay=1.2)
        else:
            log(f"threads_like_miss n={len(nodes)} hints={summarize_hints(nodes, ['like', '좋아요', 'heart', 'ufi'])}")
            res["like"] = ("miss", f"like_not_found(n={len(nodes)})")

    if "repost" in actions:
        rn, rc = find_by_rid(nodes, ["feed_post_ufi_repost_button", "repost_button"])
        if not rn:
            rn, rc = find_partial_label(nodes, ["리포스트", "repost"], exclude_terms=["취소"])
        if rn and rc:
            tap(rc[0], rc[1], 1.5)
            snodes = dump_nodes(retries=3, delay=1.2)
            confirm, cc = find_exact_label(snodes, ["리포스트", "repost"])
            if confirm and cc:
                tap(cc[0], cc[1], 1.2)
                res["repost"] = ("ok", f"tap({cc[0]},{cc[1]})")
            else:
                key(4, 0.8)
                res["repost"] = ("miss", "repost_confirm_not_found")
        else:
            res["repost"] = ("miss", "repost_btn_not_found")

    if "comment" in actions:
        if not comment_text:
            res["comment"] = ("skip", "empty_text")
        else:
            cn, cc = find_by_rid(nodes, ["feed_post_ufi_reply_button", "reply_button", "comment_button"])
            if not cn:
                cn, cc = find_exact_label(nodes, ["답글", "댓글", "reply", "comment"])
            if not cn:
                cn, cc = find_partial_label(nodes, ["답글", "댓글", "reply", "comment"], exclude_terms=["답글 보기", "답글 작성"])
            if not cn or not cc:
                log(f"threads_reply_btn_miss n={len(nodes)} hints={summarize_hints(nodes, ['reply', 'comment', '답글', '댓글', 'ufi'])}")
                res["comment"] = ("miss", f"reply_btn_not_found(n={len(nodes)})")
            else:
                tap(cc[0], cc[1], 2.0)
                box = bc = None
                cnodes = []
                for _ in range(3):
                    cnodes = dump_nodes(retries=2, delay=1.2)
                    # Skip DM message-request box ("메시지 요청을 보낼 대상" / "messaging_send_button")
                    has_dm_box = any(
                        "messaging_send_button" in (n.get("resource-id") or "")
                        or "Threads 채팅에 보내기" in (n.get("content-desc") or "")
                        or "메시지 요청을 보낼 대상" in (n.get("text") or "")
                        for n in cnodes
                    )
                    if not has_dm_box:
                        for nd in cnodes:
                            cls = (nd.get("class") or "")
                            if "EditText" in cls or "AutoCompleteTextView" in cls:
                                bc = center(nd.get("bounds"))
                                if bc:
                                    box = nd
                                    break
                    if not box:
                        box, bc = find_partial_label(cnodes, ["답글 추가", "답글 입력", "답글 달기", "reply"], exclude_terms=["채팅", "메시지"], y_min=300)
                    if box and bc:
                        break
                    time.sleep(1.2)
                if not box or not bc:
                    log(f"threads_reply_input_miss cn={len(cnodes)} hints={summarize_hints(cnodes, ['edit', 'reply', '답글', 'input'])}")
                    key(4, 1.0)
                    res["comment"] = ("miss", f"reply_input_not_found(cn={len(cnodes)})")
                else:
                    tap(bc[0], bc[1], 1.0)
                    # Guard again right before typing: never type reply text into a DM message-request box
                    pre_nodes = dump_nodes(retries=1, delay=0.5)
                    if any(
                        "messaging_send_button" in (n.get("resource-id") or "")
                        or "Threads 채팅에 보내기" in (n.get("content-desc") or "")
                        or "메시지 요청을 보낼 대상" in (n.get("text") or "")
                        for n in pre_nodes
                    ):
                        log("threads_abort_before_input_dm_box")
                        key(4, 1.0)
                        res["comment"] = ("miss", "dm_box_guard")
                    elif not ime_input_text(comment_text):
                        key(4, 1.0); key(4, 1.0)
                        res["comment"] = ("miss", "adb_ime_input_failed")
                    else:
                        pnodes = dump_nodes(retries=4, delay=1.5)
                        if len(pnodes) <= 2:
                            log(f"yt_cmt_post_empty_retry pn={len(pnodes)}")
                            time.sleep(2.0)
                            pnodes = dump_nodes(retries=4, delay=1.8)
                        pb, pbc = find_exact_label(pnodes, ["게시", "post", "답글 달기", "올리기", "게시하기", "답글"])
                        if not pb:
                            # Do NOT match messaging_send_button (DM chat send button)
                            pb, pbc = find_by_rid(pnodes, ["post_button", "submit_button", "composer_post_button"])
                        if not pb:
                            pb, pbc = find_partial_label(pnodes, ["게시", "올리기", "post"], exclude_terms=["취소", "cancel", "게시물", "채팅", "메시지"], clickable_only=True)
                        if not pb or not pbc:
                            log(f"threads_post_btn_miss pn={len(pnodes)} hints={summarize_hints(pnodes, ['post', 'submit', 'send', '게시', '올리', '답글', 'button'])}")
                            key(4, 1.0); key(4, 1.0)
                            res["comment"] = ("miss", f"post_btn_not_found(pn={len(pnodes)})")
                        else:
                            tap(pbc[0], pbc[1], 2.0)
                            key(4, 1.0)
                            res["comment"] = ("ok", f"posted({comment_text[:20]})")
    return res


def run_youtube_event(url, actions, comment_text=""):
    res = {}
    if not open_url(url, "com.google.android.youtube", wait=6):
        return {a: ("miss", "open_failed") for a in actions}
    foc = get_focus()
    if "com.google.android.youtube" not in foc:
        log(f"yt_wrong_focus_retry focus={foc[:60]}")
        shell(f"am start -S -W -a android.intent.action.VIEW -p com.google.android.youtube -d '{url}'")
        time.sleep(7)
        foc = get_focus()
    if "com.google.android.youtube" not in foc:
        return {"dump": ("miss", f"yt_wrong_focus focus={foc[:60]}")}
    # Pause video so uiautomator dump doesn't block on active playback surface
    shell("input keyevent 127")
    time.sleep(1.5)
    nodes = dump_nodes(retries=3, delay=1.5)
    if not nodes:
        shell("input keyevent 127")
        time.sleep(1.2)
        nodes = dump_nodes(retries=3, delay=1.5)

    # Dismiss any stale YouTube bottom sheet (e.g. comment sheet left open from previous video)
    for _ in range(2):
        has_sheet = any((nd.get("resource-id") or "").endswith((":id/design_bottom_sheet", ":id/interstitials_container")) for nd in nodes)
        has_like = find_partial_label(nodes, ["이 동영상에 좋아요 표시", "좋아요 표시", "like this video"], exclude_terms=["안함", "취소", "dislike", "unlike"], clickable_only=True)[0] is not None
        if has_sheet and not has_like:
            log("yt_dismiss_stale_sheet -> key(4)")
            key(4, 1.2)
            nodes = dump_nodes(retries=2, delay=1.0)
        else:
            break

    if "sub" in actions or "follow" in actions:
        ak = "sub" if "sub" in actions else "follow"
        already, _ = find_partial_label(nodes, ["구독 중", "subscribed"], exclude_terms=["구독자"])
        if already:
            res[ak] = ("ok", "already_sub")
        else:
            sn, sc = find_partial_label(
                nodes,
                ["을(를) 구독합니다", "구독합니다", "subscribe to"],
                exclude_terms=["구독 중", "구독자", "subscribed"],
                clickable_only=True,
            )
            if not sn:
                sn, sc = find_exact_label(nodes, ["구독", "subscribe"])
            if not sn:
                # G82 YouTube Litho/Elements sometimes omits the subscribe label while keeping it on the same row as Like.
                ln_row, lc_row = find_partial_label(
                    nodes,
                    ["이 동영상에 좋아요 표시", "좋아요 표시", "like this video"],
                    exclude_terms=["안함", "취소", "dislike", "unlike"],
                    clickable_only=True,
                )
                if not ln_row:
                    ln_row, lc_row = find_exact_label(nodes, ["좋아요", "like"])
                if lc_row:
                    like_cy = lc_row[1]
                    cands = []
                    for nd in nodes:
                        if nd.get("clickable") != "true":
                            continue
                        b = nd.get("bounds") or ""
                        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b)
                        if not m:
                            continue
                        x1, y1, x2, y2 = map(int, m.groups())
                        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
                        txt = ((nd.get("text") or "") + " " + (nd.get("content-desc") or "")).lower()
                        if any(skip in txt for skip in ("채널", "구독자", "구독 중", "subscribed", "좋아요", "싫어요", "공유")):
                            continue
                        if x2 <= 420 and (x2 - x1) >= 80 and abs(cy - like_cy) <= 55:
                            cands.append((abs(cx - 188), cx, cy, nd))
                    if cands:
                        cands.sort(key=lambda t: t[0])
                        sn, sc = cands[0][3], (cands[0][1], cands[0][2])
                        log(f"yt_sub_row_node -> {sc} (like_cy={like_cy})")
                    else:
                        sc = (188, like_cy)
                        sn = ln_row
                        log(f"yt_sub_geom_tap -> {sc} (like_cy={like_cy})")
            if sn and sc:
                tap(sc[0], sc[1], 1.5)
                res[ak] = ("ok", f"tap({sc[0]},{sc[1]})")
            else:
                log(f"yt_sub_miss n={len(nodes)} hints={summarize_hints(nodes, ['구독', 'subscribe'])}")
                res[ak] = ("miss", f"sub_not_found(n={len(nodes)})")

    if "like" in actions:
        ln, lc = find_partial_label(
            nodes,
            ["이 동영상에 좋아요 표시", "좋아요 표시", "like this video"],
            exclude_terms=["안함", "취소", "dislike", "unlike"],
            clickable_only=True,
        )
        if not ln:
            ln, lc = find_exact_label(nodes, ["좋아요", "like"])
        if ln and lc:
            tap(lc[0], lc[1], 1.2)
            res["like"] = ("ok", f"tap({lc[0]},{lc[1]})")
        else:
            log(f"yt_like_miss n={len(nodes)} hints={summarize_hints(nodes, ['좋아요', 'like'])}")
            res["like"] = ("miss", f"like_not_found(n={len(nodes)})")

    if "comment" in actions:
        if not comment_text:
            res["comment"] = ("skip", "empty_text")
        else:
            cn, cc = find_partial_label(nodes, ["댓글", "comments", "comment"], exclude_terms=["좋아요", "구독", "비디오"], y_min=900, clickable_only=False)
            if not cn or not cc:
                # YouTube Litho/Elements leaves the comments preview strip unlabeled in XML.
                # On G82, it sits directly below the action bar (좋아요/싫어요/공유/추가 작업): y_bar_bottom + ~130px.
                bar_node, _ = find_partial_label(nodes, ["동영상에 싫어요 표시", "좋아요 표시", "공유", "추가 작업"], clickable_only=True)
                if bar_node:
                    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bar_node.get("bounds") or "")
                    if m:
                        bar_bottom = int(m.group(4))
                        cn, cc = bar_node, (540, bar_bottom + 130)
                        log(f"yt_cmt_geom_tap bar_bottom={bar_bottom} -> {cc}")
            if not cn or not cc:
                log(f"yt_cmt_open_miss n={len(nodes)} hints={summarize_hints(nodes, ['댓글', 'comment', '공유'])}")
                res["comment"] = ("miss", f"cmt_section_not_found(n={len(nodes)})")
            else:
                shell("input keyevent 127")
                time.sleep(0.8)
                tap(cc[0], cc[1], 2.5)
                cnodes = dump_nodes(retries=4, delay=1.6)
                if len(cnodes) <= 2:
                    log(f"yt_cmt_sheet_empty_retry cn={len(cnodes)}")
                    shell("input keyevent 127")
                    time.sleep(2.5)
                    cnodes = dump_nodes(retries=5, delay=2.0)
                box, bc = find_partial_label(cnodes, ["댓글 추가", "add a comment", "댓글 입력"], clickable_only=False)
                if not box:
                    for nd in cnodes:
                        if "EditText" in (nd.get("class") or ""):
                            bc = center(nd.get("bounds"))
                            if bc:
                                box = nd
                                break
                if not box and any("watch_list" in (nd.get("resource-id") or "") for nd in cnodes):
                    log(f"yt_cmt_still_watch_retry tap={cc}")
                    shell("input keyevent 127")
                    time.sleep(0.8)
                    tap(cc[0], cc[1], 3.0)
                    cnodes = dump_nodes(retries=4, delay=1.8)
                    box, bc = find_partial_label(cnodes, ["댓글 추가", "add a comment", "댓글 입력"], clickable_only=False)
                    if not box:
                        for nd in cnodes:
                            if "EditText" in (nd.get("class") or ""):
                                bc = center(nd.get("bounds"))
                                if bc:
                                    box = nd
                                    break
                if not box or not bc:
                    log(f"yt_cmt_box_miss cn={len(cnodes)} hints={summarize_hints(cnodes, ['댓글', 'comment', 'edit'])}")
                    key(4, 1.0)
                    res["comment"] = ("miss", f"cmt_box_not_found(cn={len(cnodes)})")
                else:
                    tap(bc[0], bc[1], 1.2)
                    if not ime_input_text(comment_text):
                        key(4, 1.0); key(4, 1.0)
                        res["comment"] = ("miss", "adb_ime_input_failed")
                    else:
                        pnodes = dump_nodes(retries=3, delay=1.2)
                        # Dismiss YouTube bottom-sheet confirmation (e.g. "확인" dialog on campaign/info videos) if it covers the send button
                        if any("design_bottom_sheet" in (nd.get("resource-id") or "") for nd in pnodes):
                            ok_nd, ok_c = find_partial_label(pnodes, ["확인", "계속", "ok", "continue"], clickable_only=True)
                            if ok_nd and ok_c:
                                log(f"yt_cmt_dismiss_sheet -> {ok_c}")
                                tap(ok_c[0], ok_c[1], 1.5)
                                pnodes = dump_nodes(retries=2, delay=1.0)
                        sb, sbc = find_partial_label(pnodes, ["댓글 보내기", "보내기", "send", "댓글 게시", "작성", "올리기", "등록", "submit", "post"], exclude_terms=["취소", "cancel", "댓글 추가"], clickable_only=True)
                        if not sb:
                            sb, sbc = find_by_rid(pnodes, ["send_button", "comment_send_button", "submit_button"])
                        if not sb:
                            # Fallback: paper-plane send icon sits directly to the right of the EditText on the same row
                            edit_nd = next((nd for nd in pnodes if "EditText" in (nd.get("class") or "")), None)
                            if edit_nd:
                                em = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", edit_nd.get("bounds") or "")
                                if em:
                                    ex2, ey1, ey2 = int(em.group(3)), int(em.group(2)), int(em.group(4))
                                    ecy = (ey1 + ey2) // 2
                                    cands = []
                                    for nd in pnodes:
                                        if nd.get("clickable") != "true":
                                            continue
                                        nm = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", nd.get("bounds") or "")
                                        if not nm:
                                            continue
                                        nx1, ny1, nx2, ny2 = map(int, nm.groups())
                                        ncx, ncy = (nx1 + nx2) // 2, (ny1 + ny2) // 2
                                        if ncx >= ex2 - 20 and abs(ncy - ecy) < 120:
                                            cands.append((ncx, ncy, nd))
                                    if cands:
                                        cands.sort(key=lambda t: -t[0])
                                        sbc = (cands[0][0], cands[0][1])
                                        sb = cands[0][2]
                                        log(f"yt_cmt_send_right_of_edit -> {sbc}")
                        if not sb or not sbc:
                            log(f"yt_cmt_send_miss pn={len(pnodes)} hints={summarize_hints(pnodes, ['보내기', 'send', '게시', 'comment', '작성', '등록', 'image', 'button'])}")
                            key(4, 1.0); key(4, 1.0)
                            res["comment"] = ("miss", f"send_btn_not_found(pn={len(pnodes)})")
                        else:
                            tap(sbc[0], sbc[1], 2.0)
                            key(4, 1.0)
                            res["comment"] = ("ok", f"posted({comment_text[:20]})")
    return res


def run_naver_event(url, actions, comment_text=""):
    res = {}
    m_url = re.search(r"blog\.naver\.com/([^/?#]+)/(\d+)", url or "")
    target_blog_id = m_url.group(1).lower() if m_url else ""
    target_post_id = m_url.group(2) if m_url else ""

    def _naver_page_mismatch(nds):
        wv_title = ""
        is_blog_home = False
        splugin_blogs = set()
        for nd in nds:
            rid = (nd.get("rid") or "").strip()
            if not wv_title and "WebView" in (nd.get("class") or "") and (nd.get("text") or "").strip():
                wv_title = (nd.get("text") or "").strip()
            if rid == "contentslist_block":
                is_blog_home = True
            if rid.startswith("__splugin_") and rid != "__splugin_":
                ms = re.match(r"__splugin_([^_]+)_(\d+)", rid)
                if ms:
                    splugin_blogs.add(ms.group(1).lower())
        if is_blog_home:
            return f"blog_home({wv_title[:30]})"
        if target_blog_id and splugin_blogs and target_blog_id not in splugin_blogs:
            return f"wrong_blog({','.join(sorted(splugin_blogs))[:25]}|{wv_title[:25]})"
        return ""

    # Close stale Naver InAppBrowser tabs/pages (and leftover YouTube miniplayer) before opening the target post
    shell("am force-stop com.google.android.youtube")
    shell("am force-stop com.nhn.android.search")
    time.sleep(1.0)
    if not open_url(url, "com.nhn.android.search", wait=8):
        return {a: ("miss", "open_failed") for a in actions}
    nodes = dump_nodes(retries=3, delay=1.8)
    # Guard against another app (e.g. YouTube) staying in the foreground
    def _is_naver_fg(nds):
        return any("com.nhn.android.search" in (nd.get("resource-id") or nd.get("rid") or "") for nd in nds)
    if not _is_naver_fg(nodes):
        log("naver_fg_guard: reopening url in com.nhn.android.search")
        open_url(url, "com.nhn.android.search", wait=10)
        nodes = dump_nodes(retries=3, delay=1.8)
        if not _is_naver_fg(nodes):
            return {a: ("miss", "naver_not_foreground") for a in actions}
    if len(nodes) < 80:
        time.sleep(3.5)
        shell("input swipe 540 1600 540 1100 300")
        time.sleep(2.0)
        nodes = dump_nodes(retries=3, delay=1.8)

    mismatch = _naver_page_mismatch(nodes)
    if mismatch:
        log(f"naver_page_mismatch_retry {mismatch} target={target_blog_id}/{target_post_id}")
        shell("am force-stop com.nhn.android.search")
        time.sleep(1.0)
        open_url(url, "com.nhn.android.search", wait=9)
        nodes = dump_nodes(retries=3, delay=1.8)
        mismatch = _naver_page_mismatch(nodes)
        if mismatch:
            log(f"naver_page_mismatch_abort {mismatch}")
            return {a: ("miss", f"wrong_page:{mismatch}") for a in actions}

    if "follow" in actions:
        already, _ = find_partial_label(nodes, ["이웃 중", "이웃관리", "서로이웃 중"])
        if not already:
            for nd in nodes:
                t = (nd.get("text") or "").strip()
                d = (nd.get("desc") or "").strip()
                if t == "이웃" or d == "이웃":
                    c = center(nd.get("bounds"))
                    if c and c[0] >= 700 and c[1] <= 450:
                        already = nd
                        break
        if already:
            res["follow"] = ("ok", "already_neighbor")
        else:
            fn, fc = find_exact_label(nodes, ["이웃추가"])
            if not fn:
                fn, fc = find_partial_label(nodes, ["이웃추가"], exclude_terms=["취소"], clickable_only=True)
            if fn and fc:
                tap(fc[0], fc[1], 2.0)
                fnodes = dump_nodes(retries=3, delay=1.2)
                has_buddy_form = any(
                    nd.get("rid") == "buddyAddForm"
                    or "이웃으로 추가합니다" in (nd.get("text") or "")
                    or "이웃으로 추가합니다" in (nd.get("desc") or "")
                    or "이웃을 선택해 주세요" in (nd.get("text") or "")
                    or "서로이웃 신청" in (nd.get("text") or "")
                    for nd in fnodes
                )
                if has_buddy_form:
                    ok_btn, ok_c = find_exact_label(fnodes, ["확인"])
                    if ok_btn and ok_c:
                        tap(ok_c[0], ok_c[1], 2.0)
                        log(f"naver_follow_confirm tap({ok_c[0]},{ok_c[1]})")
                        res["follow"] = ("ok", f"tap_confirm({fc[0]},{fc[1]}->{ok_c[0]},{ok_c[1]})")
                        nodes = dump_nodes(retries=3, delay=1.5)
                        # Close Naver's "이웃추가 완료" confirmation page to return to the blog post
                        if any(
                            "이웃추가 완료" in (nd.get("text") or "")
                            or "이웃으로 추가하였습니다" in (nd.get("text") or "")
                            or "이웃으로 추가하였습니다" in (nd.get("desc") or "")
                            for nd in nodes
                        ):
                            close_c = None
                            for nd in nodes:
                                if nd.get("clickable") and (nd.get("desc") or "") == "닫기":
                                    bc = center(nd.get("bounds"))
                                    if bc and bc[0] <= 220 and bc[1] <= 300:
                                        close_c = bc
                                        break
                            if close_c:
                                log(f"naver_buddy_done_close tap({close_c[0]},{close_c[1]})")
                                tap(close_c[0], close_c[1], 1.8)
                            else:
                                log("naver_buddy_done_close key_back")
                                key(4, 1.8)
                            nodes = dump_nodes(retries=3, delay=1.5)
                    else:
                        log("naver_buddy_confirm_not_found -> back with fg guard")
                        key(4, 1.5)
                        res["follow"] = ("miss", "buddy_confirm_not_found")
                        nodes = dump_nodes(retries=3, delay=1.2)
                        if not _is_naver_fg(nodes):
                            log("naver_fg_lost_after_back -> reopen url")
                            open_url(url, "com.nhn.android.search", wait=8)
                            nodes = dump_nodes(retries=3, delay=1.8)
                else:
                    res["follow"] = ("ok", f"tap({fc[0]},{fc[1]})")
                    nodes = fnodes or nodes
            else:
                log(f"naver_follow_miss n={len(nodes)} hints={summarize_hints(nodes, ['이웃', 'buddy'])}")
                res["follow"] = ("miss", f"follow_not_found(n={len(nodes)})")

    def _find_visible_cmt_btn(nds):
        candidates = []
        for nd in nds:
            if not nd.get("clickable"):
                continue
            rid = (nd.get("rid") or "").strip()
            if rid.startswith("SE-"):
                continue
            txt = f"{nd.get('text') or ''} {nd.get('desc') or ''}".strip()
            if "댓글" not in txt:
                continue
            if any(ex in txt for ex in ["댓글이벤트", "댓글 이벤트", "#댓글", "남겨주세요", "공감", "대댓글", "댓글로", "댓글을", "건강상담"]):
                continue
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", nd.get("bounds") or "")
            if not m:
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            if y2 - y1 < 30 or y1 >= 2250:
                continue
            # Prefer exact/counter comment buttons and bottom bar position
            is_clean_cmt = bool(re.match(r"^댓글(\s*쓰기)?(\s*\d+[\d,]*)?$", txt))
            score = 0
            if is_clean_cmt:
                score += 100
            if "com.nhn.android.search" in rid or "comment" in rid.lower() or "cmt" in rid.lower():
                score += 50
            if y1 >= 1900:
                score += 30
            if len(txt) <= 10:
                score += 15
            candidates.append((score, y1, nd, ((x1 + x2) // 2, (y1 + y2) // 2)))
        if not candidates:
            return None, None
        candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return candidates[0][2], candidates[0][3]

    def _ensure_naver_fg(cur_nodes, stage=""):
        if _is_naver_fg(cur_nodes):
            return cur_nodes
        log(f"naver_fg_lost_at_{stage} -> reopen url")
        shell("am force-stop com.google.android.youtube")
        open_url(url, "com.nhn.android.search", wait=8)
        return dump_nodes(retries=3, delay=1.8)

    nodes = _ensure_naver_fg(nodes, "before_like")
    if "like" in actions:
        ln, lc = find_partial_label(nodes, ["공감", "sympathy"], exclude_terms=["취소"], clickable_only=True)
        if ln and lc:
            tap(lc[0], lc[1], 1.2)
            res["like"] = ("ok", f"tap({lc[0]},{lc[1]})")
        else:
            # Fallback: on Naver mobile blog bottom bar, the heart/sympathy button sits immediately left of '댓글 N'
            cn_bar, cc_bar = _find_visible_cmt_btn(nodes)
            if not cn_bar:
                shell("input swipe 540 1850 540 850 350")
                time.sleep(1.5)
                nodes = dump_nodes(retries=2, delay=1.2)
                ln, lc = find_partial_label(nodes, ["공감", "sympathy"], exclude_terms=["취소"], clickable_only=True)
                if ln and lc:
                    tap(lc[0], lc[1], 1.2)
                    res["like"] = ("ok", f"tap_after_scroll({lc[0]},{lc[1]})")
                else:
                    cn_bar, cc_bar = _find_visible_cmt_btn(nodes)
            if "like" not in res:
                if cn_bar and cc_bar:
                    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", cn_bar.get("bounds") or "")
                    if m:
                        lx = max(60, int(m.group(1)) - 110)
                        ly = cc_bar[1]
                        # Guard against Naver bottom toolbar Home button (x<185, y>=2130)
                        home_hit = any(
                            "홈 버튼" in (nd.get("desc") or "") and nd.get("bounds")
                            and (lambda b: b and b[0] <= lx <= b[2] and b[1] <= ly <= b[3])(
                                tuple(map(int, re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", nd["bounds"]).groups()))
                                if re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", nd["bounds"]) else None
                            )
                            for nd in nodes
                        )
                        if home_hit or (lx < 185 and ly >= 2130):
                            # Scroll up to 2 times to lift inline 공감 button above bottom toolbar (y<2100)
                            log(f"naver_like_overlap_scroll_retry ({lx},{ly})")
                            liked_retry = False
                            for sw_idx, (y1, y2) in enumerate([(1850, 900), (1900, 500)]):
                                shell(f"input swipe 540 {y1} 540 {y2} 320")
                                time.sleep(1.2)
                                nodes = dump_nodes(retries=2, delay=1.0)
                                ln2, lc2 = find_partial_label(nodes, ["공감", "sympathy"], exclude_terms=["취소"], clickable_only=True)
                                if not (ln2 and lc2):
                                    ln2, lc2 = find_partial_label(nodes, ["공감", "sympathy"], exclude_terms=["취소"], clickable_only=False)
                                if ln2 and lc2 and lc2[1] < 2100:
                                    tap(lc2[0], lc2[1], 1.2)
                                    res["like"] = ("ok", f"tap_after_overlap_scroll{sw_idx+1}({lc2[0]},{lc2[1]})")
                                    liked_retry = True
                                    break
                                cn2, cc2 = _find_visible_cmt_btn(nodes)
                                m2 = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", (cn2.get("bounds") or "")) if cn2 else None
                                if cn2 and cc2 and m2:
                                    lx2 = max(60, int(m2.group(1)) - 110)
                                    ly2 = cc2[1]
                                    if not (lx2 < 185 and ly2 >= 2130):
                                        tap(lx2, ly2, 1.2)
                                        res["like"] = ("ok", f"bar_left_after_scroll{sw_idx+1}({lx2},{ly2})")
                                        liked_retry = True
                                        break
                            if not liked_retry:
                                res["like"] = ("miss", f"like_btn_overlaps_home({lx},{ly})")
                        else:
                            tap(lx, ly, 1.2)
                            res["like"] = ("ok", f"bar_left_of_cmt({lx},{ly})")
                    else:
                        res["like"] = ("miss", "like_bar_bounds_fail")
                else:
                    log(f"naver_like_miss n={len(nodes)} hints={summarize_hints(nodes, ['공감', 'sympathy', '좋아요', 'like', '댓글'])}")
                    res["like"] = ("miss", f"like_not_found(n={len(nodes)})")

    if "comment" in actions:
        if not comment_text:
            res["comment"] = ("skip", "empty_text")
        else:
            # Re-dump after like tap so coordinates reflect current toolbar state and verify Naver is in foreground
            nodes = _ensure_naver_fg(dump_nodes(retries=2, delay=1.0), "before_comment")
            cn, cc = _find_visible_cmt_btn(nodes)
            if not cn or not cc:
                cn, cc = find_partial_label(nodes, ["댓글"], exclude_terms=["댓글이벤트", "댓글 이벤트", "#댓글", "남겨주세요", "대댓글", "댓글로", "댓글을"], clickable_only=True)
            if not cn or not cc:
                log(f"naver_cmt_btn_miss n={len(nodes)} hints={summarize_hints(nodes, ['댓글', 'comment'])}")
                res["comment"] = ("miss", f"cmt_btn_not_found(n={len(nodes)})")
            else:
                tap(cc[0], cc[1], 2.5)
                cnodes = dump_nodes(retries=3, delay=1.5)
                box, bc = None, None
                for nd in cnodes:
                    rid = (nd.get("rid") or "").lower()
                    if "EditText" in (nd.get("class") or "") and rid != "groupaddtext" and "search" not in rid and "query" not in rid:
                        bc = center(nd.get("bounds"))
                        if bc:
                            box = nd
                            break
                if not box:
                    box, bc = find_partial_label(cnodes, ["댓글을 입력", "댓글 작성", "댓글 남기기", "댓글 입력", "댓글을 남", "쓰기", "입력해"])
                if not box and len(cnodes) < 20:
                    time.sleep(2.5)
                    cnodes = dump_nodes(retries=3, delay=1.5)
                    for nd in cnodes:
                        if "EditText" in (nd.get("class") or "") and (nd.get("rid") or "") != "groupAddText":
                            bc = center(nd.get("bounds"))
                            if bc:
                                box = nd
                                break
                    if not box:
                        box, bc = find_partial_label(cnodes, ["댓글을 입력", "댓글 작성", "댓글 남기기", "댓글 입력", "댓글을 남", "쓰기", "입력해"])
                if not box and any((nd.get("rid") or "") == "_post_area" for nd in cnodes):
                    # First tap likely hit an in-body "댓글" link or missed the bottom bar; retry bottom toolbar button
                    log(f"naver_cmt_still_on_post cn={len(cnodes)}, retrying bottom toolbar")
                    retry_cn, retry_cc = _find_visible_cmt_btn(cnodes)
                    if retry_cn and retry_cc and (retry_cc[0], retry_cc[1]) != (cc[0], cc[1]):
                        tap(retry_cc[0], retry_cc[1], 2.8)
                    else:
                        shell("input swipe 540 1600 540 900 300")
                        time.sleep(1.2)
                        snodes = dump_nodes(retries=2, delay=1.0)
                        retry_cn, retry_cc = _find_visible_cmt_btn(snodes)
                        if retry_cn and retry_cc:
                            tap(retry_cc[0], retry_cc[1], 2.8)
                    cnodes = dump_nodes(retries=3, delay=1.5)
                    for nd in cnodes:
                        rid = (nd.get("rid") or "").lower()
                        if "EditText" in (nd.get("class") or "") and rid != "groupaddtext" and "search" not in rid and "query" not in rid:
                            bc = center(nd.get("bounds"))
                            if bc:
                                box = nd
                                break
                    if not box:
                        box, bc = find_partial_label(cnodes, ["댓글을 입력", "댓글 작성", "댓글 남기기", "댓글 입력", "댓글을 남", "쓰기", "입력해"])
                if not box or not bc:
                    log(f"naver_cmt_box_miss cn={len(cnodes)} hints={summarize_hints(cnodes, ['댓글', 'edit', '입력', '등록'])}")
                    key(4, 1.0)
                    res["comment"] = ("miss", f"cmt_box_not_found(cn={len(cnodes)})")
                else:
                    tap(bc[0], bc[1], 1.2)
                    if not ime_input_text(comment_text):
                        key(4, 1.0); key(4, 1.0)
                        res["comment"] = ("miss", "adb_ime_input_failed")
                    else:
                        pnodes = dump_nodes(retries=3, delay=1.2)
                        sb, sbc = find_exact_label(pnodes, ["등록", "작성", "올리기"])
                        if not sb:
                            sb, sbc = find_partial_label(pnodes, ["등록", "submit"], exclude_terms=["취소"], clickable_only=True)
                        if not sb or not sbc:
                            log(f"naver_cmt_send_miss pn={len(pnodes)} hints={summarize_hints(pnodes, ['등록', '작성', 'submit'])}")
                            key(4, 1.0); key(4, 1.0)
                            res["comment"] = ("miss", f"submit_btn_not_found(pn={len(pnodes)})")
                        else:
                            tap(sbc[0], sbc[1], 2.0)
                            key(4, 1.0)
                            res["comment"] = ("ok", f"posted({comment_text[:20]})")
    return res

def run_naver_open(url):
    ok = open_url(url, "com.nhn.android.search", wait=5)
    return {"open": ("ok", "opened") if ok else ("miss", "open_failed")}

if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "check_dm":
        res = check_dm_wins()
        back_to_termux()
        print("[DM]", json.dumps(res, ensure_ascii=False))
    elif len(sys.argv) >= 3 and sys.argv[1] == "test_insta":
        url = sys.argv[2]
        acts = [x.strip() for x in (sys.argv[3] if len(sys.argv) > 3 else "like").split(",") if x.strip()]
        txt = sys.argv[4] if len(sys.argv) > 4 else ""
        out = run_insta_event(url, acts, txt)
        back_to_termux()
        print("[TEST]", json.dumps(out, ensure_ascii=False))
    elif len(sys.argv) >= 3 and sys.argv[1] == "test_youtube":
        url = sys.argv[2]
        acts = [x.strip() for x in (sys.argv[3] if len(sys.argv) > 3 else "sub,like").split(",") if x.strip()]
        txt = sys.argv[4] if len(sys.argv) > 4 else ""
        out = run_youtube_event(url, acts, txt)
        back_to_termux()
        print("[TEST]", json.dumps(out, ensure_ascii=False))
    elif len(sys.argv) >= 3 and sys.argv[1] == "test_naver":
        url = sys.argv[2]
        acts = [x.strip() for x in (sys.argv[3] if len(sys.argv) > 3 else "follow,like").split(",") if x.strip()]
        txt = sys.argv[4] if len(sys.argv) > 4 else ""
        out = run_naver_event(url, acts, txt)
        back_to_termux()
        print("[TEST]", json.dumps(out, ensure_ascii=False))
    elif len(sys.argv) >= 3 and sys.argv[1] == "test_threads":
        url = sys.argv[2]
        acts = [x.strip() for x in (sys.argv[3] if len(sys.argv) > 3 else "like").split(",") if x.strip()]
        txt = sys.argv[4] if len(sys.argv) > 4 else ""
        out = run_threads_event(url, acts, txt)
        back_to_termux()
        print("[TEST]", json.dumps(out, ensure_ascii=False))
