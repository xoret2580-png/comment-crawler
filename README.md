# 评论区爬虫工具集

轻量级知乎 + 小红书评论区爬虫工具。纯 Python 脚本，不需要 AI agent，不需要 Docker，不需要数据库。

## 优势

- **纯脚本，零依赖框架** — 没有复杂的配置文件，没有消息队列，pip 装完直接跑
- **不需要 AI agent** — 爬虫只负责采集，不夹带 AI 分析，数据干净可复用
- **交互式操作** — 输入关键词、数量，剩下的脚本自动完成
- **多关键词批量** — 一次输入多个关键词，逐个爬取，分开保存
- **报错实时汇总** — 爬完自动显示异常日志，不用自己翻控制台

## 项目结构

```
bili-crawler/
├── crawl-zhihu.py        # 知乎爬虫（交互式，批量关键词）
├── crawl-xhs.py          # 小红书爬虫 v2（搜索+评论+离线自测）
├── 可视化.py              # 词云 + IP 地图可视化（Streamlit）
├── data/                 # 爬取数据
│   ├── zhihu/
│   └── xhs/
└── README.md
```

## 快速开始

### 环境要求

- Python 3.11+
- uv 或 pip

```bash
# 安装依赖
uv pip install streamlit pyecharts wordcloud jieba matplotlib
```

### 知乎爬虫

依赖 MediaCrawler（会自动调用其爬虫引擎），只需要交互输入关键词即可：

```bash
python3 crawl-zhihu.py
```

按提示依次输入关键词、篇数、评论数，扫码登录后自动爬取。数据保存到 `data/zhihu/`。

### 小红书爬虫

基于 [Spider_XHS](https://github.com/cv-cat/Spider_XHS) 的 Web API 封装。首次运行会自动 `git clone` 并安装其依赖。

> ⚠️ 小红书已不让直接从 DevTools 复制 Cookie 使用，请改用下面的**浏览器扫码登录**获取 Cookie。

**方式 A：扫码 + 自动爬（最省事，你只需扫一下码）**

一条命令搞定登录和爬取——脚本开浏览器让你扫码，扫完自动接着爬，全程你只动那一下扫码：

```bash
pip install playwright && playwright install chromium   # 仅首次
python3 crawl-xhs.py --login --keyword "电压力锅" --count 10 --comments 30
```

**方式 B：先登录、后爬取（两步）**

```bash
pip install playwright && playwright install chromium   # 仅首次
python3 crawl-xhs.py --login                                  # 第1步：开浏览器扫码，Cookie 存到 ~/.xhs_cookie
python3 crawl-xhs.py --keyword "谷歌投放,GMC投放,独立站投放,底层逻辑,系统投放系统" --count 10 --comments 30   # 第2步：复用 Cookie 爬取
```

脚本会打开一个真实 Chrome 窗口，你在里面扫码 / 输密码登录小红书，登录成功后脚本自动把整包 Cookie 存到 `~/.xhs_cookie`，之后所有爬取都复用它（过期重跑 `--login` 即可）。

**非交互模式（适合定时任务 / 脚本调用）：**

```bash
python3 crawl-xhs.py --keyword "考研,护肤" --count 10 --comments 30 --cookie "你的cookie"
```

> 手动复制 Cookie 的方式仍然可用（`--cookie` 或交互粘贴），但如前所述，新版小红书多半会拒绝，建议优先用 `--login`。

**输出文件**（保存到 `~/Documents/bili-crawler/data/xhs/`）：
- `{关键词}_{日期}_notes.jsonl` — 笔记元数据（标题、描述、作者、点赞、IP 属地等）
- `{关键词}_{日期}_comments.jsonl` — 评论区（含二级评论），每条含 `content` / `ip_location`，可直接用于可视化

### 自测（无需网络 / Cookie）

内置离线自测，用模拟的 Spider_XHS 跑通「搜索→解析→评论→写文件」全链路，并校验输出结构与可视化兼容：

```bash
python3 crawl-xhs.py --selftest
```

### 可视化

```bash
uv run streamlit run 可视化.py
```

选择数据文件（已同时支持**知乎**与**小红书**），自动生成词云 + IP 属地分布地图。

## 注意事项

- 知乎爬虫第一次需要扫码登录，后续自动复用登录态
- 小红书爬虫依赖 Spider_XHS（首次自动安装；可用 `--no-bootstrap` 关闭自动安装，改用 `SPIDER_XHS_DIR` 环境变量指定已有路径）
- `--comments` 为「每篇笔记评论数上限」（0 表示不限制），超过会截断，避免单篇过载
- 建议每天不超过 50 篇内容，以免触发限流
- 小红书 Cookie 会过期，过期后重新复制即可
- 修改代码后建议先跑 `python3 crawl-xhs.py --selftest` 确认逻辑无误
