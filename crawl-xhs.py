#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
小红书评论区爬虫 v2

基于 Spider_XHS 的 Web API 封装，不需要浏览器，只需要 Cookie。
自动搜索关键词 → 提取笔记元数据 → 爬取评论区（含二级评论）→ 汇总保存为可视化兼容的 JSONL。

相比 v1 的改进：
  - 修正了 Spider_XHS 的 API 调用（search_some_note / get_note_all_comment 签名与返回结构）
  - 抓取并保存笔记元数据（标题、描述、作者、点赞、IP 属地等）
  - 评论区展平为「一级 + 二级」结构，每条评论均带 note 关联与 parent_id
  - 输出字段对齐 可视化.py（每条评论含 content / ip_location）
  - 自动安装 Spider_XHS（首次运行 git clone + pip install）
  - 支持非交互式参数（--keyword/--count/--comments/--cookie）便于定时任务
  - 内置离线自测：python3 crawl-xhs.py --selftest

首次使用：需要手动从浏览器复制 Cookie。
"""

import os
import re
import sys
import json
import time
import argparse
import subprocess
from datetime import datetime

HOME = os.path.expanduser("~")
OUTPUT_DIR = os.path.join(HOME, "Documents", "bili-crawler", "data", "xhs")
SPIDER_XHS_DIR = os.environ.get("SPIDER_XHS_DIR", os.path.join(HOME, "Documents", "Spider_XHS"))
COOKIE_CACHE = os.path.join(HOME, ".xhs_cookie")

# 请求之间的休眠（秒），降低风控概率
DEFAULT_SLEEP = 1.5
# 单篇笔记最多重试次数
MAX_RETRY = 3


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def print_banner():
    print("╔══════════════════════════════╗")
    print("║     小红书评论区爬虫 v2      ║")
    print("║   ⚠ 建议每天不超过 50 篇    ║")
    print("╚══════════════════════════════╝")
    print()


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# --------------------------------------------------------------------------- #
# Cookie 获取（缓存 + 交互）
# --------------------------------------------------------------------------- #
def get_cookie_from_cache_or_input():
    cached = ""
    if os.path.exists(COOKIE_CACHE):
        try:
            with open(COOKIE_CACHE, encoding="utf-8") as f:
                cached = f.read().strip()
        except Exception:
            cached = ""
        if cached:
            print(f"检测到已缓存的 Cookie（前20位: {cached[:20]}...）")
            if input("使用缓存的 Cookie？(y/n, 默认y): ").strip().lower() != "n":
                return cached

    print("\n请手动获取小红书 Cookie：")
    print("  1. 打开 Chrome，登录 https://www.xiaohongshu.com")
    print("  2. F12 打开开发者工具 → 应用(Application) → Cookie")
    print("  3. 右键复制所有 Cookie 字符串")
    cookie = input("粘贴 Cookie: ").strip()
    if not cookie:
        print("❌ Cookie 不能为空")
        sys.exit(1)

    try:
        with open(COOKIE_CACHE, "w", encoding="utf-8") as f:
            f.write(cookie)
    except Exception:
        pass
    return cookie


def cookies_to_header(cookies):
    """把 Playwright 的 cookie 列表转换成 Spider_XHS 需要的 `Cookie` 头字符串。"""
    parts = []
    for c in cookies or []:
        name = c.get("name")
        value = c.get("value", "")
        if name is None:
            continue
        parts.append(f"{name}={value}")
    return "; ".join(parts)


def browser_login(headless=False, timeout=180, save_path=COOKIE_CACHE):
    """用 Playwright 打开真实浏览器，让用户登录小红书，登录后抓取整包 Cookie 并保存。

    返回 Cookie 头字符串（Spider_XHS 可直接使用）。
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("❌ 未安装 Playwright。请先执行：")
        print("   pip install playwright && playwright install chromium")
        sys.exit(1)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            locale="zh-CN",
        )
        page = context.new_page()
        print("🌐 正在打开小红书登录页...")
        page.goto("https://www.xiaohongshu.com", wait_until="domcontentloaded")
        print("🔑 请在浏览器中登录（扫码 或 账号密码）。登录成功后会自动继续。")
        logged_in = False
        for _ in range(max(1, timeout // 2)):
            try:
                if any(c.get("name") == "web_session" for c in context.cookies()):
                    logged_in = True
                    break
            except Exception:
                pass
            time.sleep(2)
        if not logged_in:
            print("⚠ 等待登录超时，将尝试抓取当前已有的 Cookie（可能不完整）。")
        cookies = context.cookies()
        cookie_str = cookies_to_header(cookies)
        browser.close()

    if not cookie_str:
        print("❌ 未抓到任何 Cookie，登录可能未完成。")
        sys.exit(1)

    try:
        with open(save_path, "w", encoding="utf-8") as f:
            f.write(cookie_str)
        print(f"✅ 已保存 Cookie 到 {save_path}（{len(cookies)} 条）")
    except Exception as e:
        print(f"⚠ 保存 Cookie 失败: {e}")
    return cookie_str


# --------------------------------------------------------------------------- #
# Spider_XHS 引导（首次自动 clone + 安装依赖）
# --------------------------------------------------------------------------- #
def ensure_spider_xhs(auto=True):
    """确保 Spider_XHS 可导入；auto=True 时尝试自动安装。"""
    if os.path.isdir(SPIDER_XHS_DIR):
        if SPIDER_XHS_DIR not in sys.path:
            sys.path.insert(0, SPIDER_XHS_DIR)
        try:
            import spider.spider  # noqa: F401
            return True
        except Exception:
            pass

    if not auto:
        print("❌ 未找到 Spider_XHS，且已禁用自动安装。")
        print(f"   请先克隆并安装：cd ~/Documents && git clone https://github.com/cv-cat/Spider_XHS.git")
        return False

    print(f"⏬ 未找到 Spider_XHS，尝试克隆到 {SPIDER_XHS_DIR} ...")
    try:
        subprocess.run(
            ["git", "clone", "https://github.com/cv-cat/Spider_XHS.git", SPIDER_XHS_DIR],
            check=True,
        )
    except Exception as e:
        print(f"❌ 克隆失败: {e}")
        print("   请手动执行：cd ~/Documents && git clone https://github.com/cv-cat/Spider_XHS.git")
        return False

    req = os.path.join(SPIDER_XHS_DIR, "requirements.txt")
    if os.path.exists(req):
        print("📦 安装依赖（requests / loguru / retry / openpyxl）...")
        try:
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", req],
                check=True,
            )
        except Exception as e:
            print(f"⚠ 依赖安装失败（可手动安装）: {e}")

    if SPIDER_XHS_DIR not in sys.path:
        sys.path.insert(0, SPIDER_XHS_DIR)
    return True


def make_spider():
    from spider.spider import Data_Spider
    return Data_Spider()


# --------------------------------------------------------------------------- #
# 数据规整
# --------------------------------------------------------------------------- #
def extract_note_meta(item):
    """从搜索结果的一项（含 note_card）提取笔记元数据。"""
    nc = item.get("note_card", {}) or {}
    user = nc.get("user", {}) or {}
    ii = nc.get("interact_info", {}) or {}
    nid = item.get("id")
    xsec = item.get("xsec_token", "")
    url = f"https://www.xiaohongshu.com/explore/{nid}"
    if xsec:
        url += f"?xsec_token={xsec}"
    return {
        "note_id": nid,
        "xsec_token": xsec,
        "note_url": url,
        "title": nc.get("title", "") or "",
        "desc": nc.get("desc", "") or "",
        "note_type": nc.get("type", "") or "",
        "nickname": user.get("nickname", "") or "",
        "user_id": user.get("user_id", "") or "",
        "ip_location": nc.get("ip_location", "未知") or "未知",
        "liked_count": ii.get("liked_count", "") or "",
        "collected_count": ii.get("collected_count", "") or "",
        "comment_count": ii.get("comment_count", "") or "",
        "share_count": ii.get("share_count", "") or "",
        "tags": [t.get("name") for t in nc.get("tag_list", []) if isinstance(t, dict)],
        "upload_time": nc.get("time", "") or "",
    }


def normalize_comment(c, note_id, note_url, is_sub=False, parent_id=None):
    """把一条原始评论（一级或二级）规整为可视化兼容的结构。"""
    ui = c.get("user_info", {}) or {}
    ip = c.get("ip_location", "未知") or "未知"
    return {
        "note_id": c.get("note_id") or note_id,
        "note_url": c.get("note_url") or note_url,
        "comment_id": c.get("id"),
        "user_id": ui.get("user_id", "") or "",
        "nickname": ui.get("nickname", "") or "",
        "content": (c.get("content", "") or "").strip(),
        "like_count": c.get("like_count", 0) or 0,
        "create_time": c.get("create_time", "") or "",
        "ip_location": ip,
        "is_sub": is_sub,
        "parent_id": parent_id,
    }


# --------------------------------------------------------------------------- #
# 核心：单个关键词的爬取流程
# --------------------------------------------------------------------------- #
def crawl_keyword(keyword, note_count, comment_count, cookie, spider, out_dir, sleep=DEFAULT_SLEEP):
    """搜索 → 提取笔记 → 爬评论 → 写 JSONL。返回统计 dict。"""
    xhs = spider.xhs_apis
    print(f"\n  搜索关键词: {keyword}")
    try:
        success, msg, notes = xhs.search_some_note(keyword, note_count, cookie)
    except Exception as e:
        print(f"  ❌ 搜索异常: {e}")
        return {"keyword": keyword, "ok": False, "error": str(e)}

    if not success:
        print(f"  ❌ 搜索失败: {msg}")
        return {"keyword": keyword, "ok": False, "error": msg}

    note_items = [n for n in notes if isinstance(n, dict) and n.get("model_type") == "note"]
    print(f"  ✅ 搜索到 {len(note_items)} 篇笔记（共 {len(notes)} 条结果）")

    note_metas = [extract_note_meta(n) for n in note_items]
    all_comments = []
    errors = []
    handled = min(note_count, len(note_metas))

    for i, meta in enumerate(note_metas[:note_count], 1):
        url = meta["note_url"]
        title = meta["title"] or "无标题"
        print(f"  [{i}/{handled}] {title[:20]} ...")

        comments = None
        for attempt in range(1, MAX_RETRY + 1):
            try:
                csuccess, cmsg, comments = xhs.get_note_all_comment(url, cookie)
                if csuccess:
                    break
                print(f"    ⚠ 第{attempt}次失败: {cmsg}")
            except Exception as e:
                print(f"    ❌ 第{attempt}次异常: {e}")
            if attempt < MAX_RETRY:
                time.sleep(sleep)
        else:
            errors.append(f"{url}: 重试 {MAX_RETRY} 次仍失败")
            continue

        if comments is None:
            errors.append(f"{url}: 无返回")
            continue

        batch = []
        for c in comments or []:
            batch.append(normalize_comment(c, meta["note_id"], url, is_sub=False))
            for sub in (c.get("sub_comments") or []):
                batch.append(normalize_comment(sub, meta["note_id"], url, is_sub=True, parent_id=c.get("id")))

        # 评论数上限（0/负数表示不限制）
        if comment_count and comment_count > 0:
            batch = batch[:comment_count]

        all_comments.extend(batch)
        print(f"    ✅ +{len(batch)} 条评论（含二级）")
        if sleep:
            time.sleep(sleep)

    # 保存
    today = datetime.now().strftime("%Y-%m-%d")
    kw = re.sub(r"\W+", "_", keyword) or "kw"
    os.makedirs(out_dir, exist_ok=True)
    notes_path = os.path.join(out_dir, f"{kw}_{today}_notes.jsonl")
    comments_path = os.path.join(out_dir, f"{kw}_{today}_comments.jsonl")

    with open(notes_path, "w", encoding="utf-8") as f:
        for m in note_metas:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")
    with open(comments_path, "w", encoding="utf-8") as f:
        for c in all_comments:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")

    print(f"  ✅ 笔记元数据: {notes_path} ({len(note_metas)} 篇)")
    print(f"  ✅ 评论数据:   {comments_path} ({len(all_comments)} 条)")
    return {
        "keyword": keyword,
        "ok": True,
        "notes": len(note_metas),
        "comments": len(all_comments),
        "errors": errors,
    }


# --------------------------------------------------------------------------- #
# 离线自测（无需网络 / Cookie）
# --------------------------------------------------------------------------- #
def _fake_search_item(i):
    return {
        "id": f"note_{i}",
        "xsec_token": f"tok_{i}",
        "model_type": "note",
        "note_card": {
            "title": f"测试笔记标题{i}",
            "desc": f"这是第{i}篇测试笔记的描述",
            "type": "normal",
            "user": {"nickname": f"用户{i}", "user_id": f"uid_{i}", "avatar": ""},
            "interact_info": {"liked_count": "10", "collected_count": "5", "comment_count": "3", "share_count": "1"},
            "ip_location": "浙江",
            "time": 1700000000000 + i * 1000,
            "tag_list": [{"name": "测试"}],
        },
    }


def _fake_comment(note_id, i, sub=False, parent=None):
    return {
        "id": f"c_{note_id}_{i}",
        "note_id": note_id,
        "note_url": f"https://www.xiaohongshu.com/explore/{note_id}",
        "content": f"这是第{i}条{'回复' if sub else '评论'}，关于生活困扰的讨论。",
        "user_info": {"nickname": f"评论者{i}", "user_id": f"cuid_{i}", "image": ""},
        "ip_location": "北京" if i % 2 == 0 else "广东",
        "like_count": i,
        "create_time": 1700000000000 + i * 1000,
        "show_tags": [],
        "pictures": [],
        "sub_comment_has_more": False,
        "sub_comments": [],
    }


class _FakeXHS:
    def search_some_note(self, query, require_num, cookies_str, *a, **k):
        n = min(require_num, 3)
        return True, "ok", [_fake_search_item(i) for i in range(n)]

    def get_note_all_comment(self, url, cookies_str, *a, **k):
        note_id = url.rstrip("/").split("/")[-1].split("?")[0]
        comments = [_fake_comment(note_id, i) for i in range(2)]
        comments[0]["sub_comments"] = [_fake_comment(note_id, 99, sub=True, parent=comments[0]["id"])]
        return True, "ok", comments


class _FakeSpider:
    def __init__(self):
        self.xhs_apis = _FakeXHS()


def run_selftest():
    import tempfile
    import shutil

    print("🧪 运行离线自测（使用模拟 Spider_XHS，无需网络 / Cookie）...")
    out = tempfile.mkdtemp(prefix="xhs_selftest_")
    try:
        # note_count=3, comment_count=2（每篇上限2条）
        # 每篇模拟返回 2 条一级 + 1 条二级 = 3 条，截断到 2 → 总计 3×2=6
        spider = _FakeSpider()
        stats = crawl_keyword("测试话题", 3, 2, "fake-cookie", spider, out, sleep=0)
        assert stats.get("ok"), f"自测爬取失败: {stats}"

        files = os.listdir(out)
        notes_file = [f for f in files if f.endswith("_notes.jsonl")][0]
        comments_file = [f for f in files if f.endswith("_comments.jsonl")][0]

        notes, comments = [], []
        with open(os.path.join(out, notes_file), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    notes.append(json.loads(line))
        with open(os.path.join(out, comments_file), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    comments.append(json.loads(line))

        # 1) 笔记数量
        assert len(notes) == 3, f"期望 3 篇笔记，实际 {len(notes)}"
        # 2) 可视化兼容：每条评论都有 content 与 ip_location
        for c in comments:
            assert "content" in c and c["content"], "评论缺少 content"
            assert "ip_location" in c, "评论缺少 ip_location"
        # 3) 一级 + 二级评论都被捕获
        subs = [c for c in comments if c.get("is_sub")]
        assert subs, "未捕获二级评论"
        assert all(c["parent_id"] for c in subs), "二级评论缺少 parent_id"
        # 4) 每篇评论数上限生效（3 篇 × 上限2 = 6）
        assert len(comments) == 6, f"每篇评论数上限未生效: 期望6，实际 {len(comments)}"

        print(f"  ✅ 笔记 {len(notes)} 篇, 评论 {len(comments)} 条（含二级 {len(subs)} 条）")
        print(f"  ✅ 每条评论均含 content / ip_location（可视化兼容）")
        print(f"  ✅ 每篇评论数上限生效（3×2=6）")

        # 5) Cookie 序列化与存取（无需浏览器）
        fake = [{"name": "web_session", "value": "abc123"}, {"name": "a1", "value": "xyz=1"}]
        hdr = cookies_to_header(fake)
        assert hdr == "web_session=abc123; a1=xyz=1", f"Cookie 序列化错误: {hdr}"
        tmpc = os.path.join(out, "cookie_test.txt")
        with open(tmpc, "w", encoding="utf-8") as f:
            f.write(hdr)
        with open(tmpc, encoding="utf-8") as f:
            assert f.read() == hdr, "Cookie 存取异常"
        print(f"  ✅ Cookie 序列化与存取（{hdr}）")

        print("🎉 自测全部通过")
        return True
    except AssertionError as e:
        print(f"❌ 自测失败: {e}")
        return False
    finally:
        shutil.rmtree(out, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 参数解析
# --------------------------------------------------------------------------- #
def build_arg_parser():
    p = argparse.ArgumentParser(description="小红书评论区爬虫 v2")
    p.add_argument("--keyword", help="搜索关键词，多个用逗号隔开（非交互模式）")
    p.add_argument("--count", type=int, default=0, help="每个关键词爬取笔记数（默认10）")
    p.add_argument("--comments", type=int, default=0, help="每篇笔记评论数上限（默认30，0=不限制）")
    p.add_argument("--cookie", help="小红书 Cookie 字符串（非交互模式）")
    p.add_argument("--out-dir", default=OUTPUT_DIR, help="输出目录（默认 ~/Documents/bili-crawler/data/xhs）")
    p.add_argument("--no-bootstrap", action="store_true", help="禁用 Spider_XHS 自动安装")
    p.add_argument("--selftest", action="store_true", help="运行离线自测并退出")
    p.add_argument("--login", action="store_true", help="用浏览器扫码/登录获取 Cookie 并保存")
    p.add_argument("--headless", action="store_true", help="--login 时使用无头浏览器（扫码需可见窗口，一般不用）")
    return p


def main():
    args = build_arg_parser().parse_args()

    if args.selftest:
        ok = run_selftest()
        sys.exit(0 if ok else 1)

    # Cookie 获取：--login 开浏览器扫码；若同时带了 --keyword，扫完直接开爬（你只需扫码）
    if args.login:
        cookie = browser_login(headless=args.headless)
        print("\n✅ 登录完成，Cookie 已保存。")
        if not args.keyword:
            print("接下来可以正常爬，例如：")
            print("   python3 crawl-xhs.py --keyword 电压力锅 --count 10 --comments 30")
            sys.exit(0)
        print("🔄 扫码成功，马上开始爬取...")

    else:
        cookie = args.cookie or get_cookie_from_cache_or_input()

    print_banner()

    # 参数（非交互优先，否则交互）
    if args.keyword:
        kw_list = [k.strip() for k in args.keyword.split(",") if k.strip()]
        if not kw_list:
            print("❌ 关键词不能为空")
            sys.exit(1)
        note_count = args.count or 10
        comment_count = args.comments or 30
        print(f"\n📋 关键词:{kw_list} 笔记:{note_count} 评论上限:{comment_count}")
    else:
        raw = input("请输入搜索关键词（多个用逗号隔开）: ").strip()
        if not raw:
            print("❌ 关键词不能为空")
            sys.exit(1)
        kw_list = [k.strip() for k in raw.split(",") if k.strip()]
        note_count = int(input("每个关键词爬取笔记数（默认10）: ").strip() or "10")
        comment_count = int(input("每篇笔记评论数上限（默认30，0=不限制）: ").strip() or "30")
        print(f"\n📋 关键词:{kw_list} 笔记:{note_count} 评论上限:{comment_count}")
        if input("确认运行？(y/n): ").strip().lower() != "y":
            print("已取消")
            sys.exit(0)

    # 引导 Spider_XHS
    if not ensure_spider_xhs(auto=not args.no_bootstrap):
        sys.exit(1)
    spider = make_spider()

    out_dir = args.out_dir
    summary = []
    for i, kw in enumerate(kw_list, 1):
        print(f"\n═══════════ 第 {i}/{len(kw_list)} 个: {kw} ═══════════")
        summary.append(crawl_keyword(kw, note_count, comment_count, cookie, spider, out_dir))

    print(f"\n════════════════ 爬取汇总 ════════════════")
    for s in summary:
        if s.get("ok"):
            print(f"  ✅ {s['keyword']}: 笔记 {s['notes']} 篇 / 评论 {s['comments']} 条"
                  + (f"  ⚠异常 {len(s['errors'])}" if s.get("errors") else ""))
        else:
            print(f"  ❌ {s['keyword']}: {s.get('error')}")
    print(f"\n✅ 全部完成！数据目录: {out_dir}")


if __name__ == "__main__":
    main()
