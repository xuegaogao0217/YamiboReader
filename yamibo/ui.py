"""Tkinter UI for Yamibo Reader (browse / download / library / reader)."""

import io
import os
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageOps, ImageTk

from . import api, bookshelf, history, komiic, mangadex, manhuagui, updater
from .copy_manga import CopyMangaSource
from .config import Config, load_progress, save_progress
from .downloader import download_images, download_single, pack_cbz, safe_name
from .library import LocalSource, OnlineSource, scan_library
from .net import Client

APP_TITLE = "百合会漫画阅读器"
APP_VERSION = "1.2.33"
FONT = ("Microsoft YaHei UI", 10)


class App(tk.Tk):
    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.client = self._make_client()
        self._result_covers = {}
        self.downloads = None
        self.mdx_client = mangadex.MdxClient(Client(proxy=cfg.get("proxy"), timeout=30))
        self.copy_src = CopyMangaSource(proxy=cfg.get("proxy") or "")
        self.komiic_src = komiic.KomiicSource(proxy=cfg.get("proxy") or "")
        self.mhg_src = manhuagui.ManHuaGuiSource(proxy=cfg.get("proxy") or "")
        self.report_callback_exception = self._report_tk_error
        self.title(APP_TITLE)
        self.geometry("1060x760")
        self.minsize(900, 620)
        self.configure(bg="#f3f4f6")
        self._style()
        self._build()
        self.ui_queue = queue.Queue()
        self.after(120, self._drain_queue)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- infrastructure ----------
    def _make_client(self):
        return Client(cookie=self.cfg.get("cookie"), proxy=self.cfg.get("proxy"))

    def _style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(".", font=FONT)
        style.configure("TNotebook", background="#f3f4f6", borderwidth=0)
        style.configure("TNotebook.Tab", padding=(18, 8), font=FONT)
        style.configure("TButton", padding=(10, 5))
        style.configure("Treeview", rowheight=28, font=FONT)
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 10, "bold"))

    def _build(self):
        self.status = tk.StringVar(value="就绪")
        header = tk.Frame(self, bg="#0f766e", height=52)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text="  " + APP_TITLE + "  v" + APP_VERSION, bg="#0f766e", fg="white",
                 font=("Microsoft YaHei UI", 14, "bold")).pack(side="left", padx=10)

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.tab_browse = tk.Frame(self.nb, bg="#f3f4f6")
        self.tab_fav = tk.Frame(self.nb, bg="#f3f4f6")
        self.tab_library = tk.Frame(self.nb, bg="#f3f4f6")
        self.tab_shelf = tk.Frame(self.nb, bg="#f3f4f6")
        self.tab_history = tk.Frame(self.nb, bg="#f3f4f6")
        self.tab_settings = tk.Frame(self.nb, bg="#f3f4f6")
        self.nb.add(self.tab_browse, text="浏览 / 下载")
        self.nb.add(self.tab_fav, text="收藏")
        self.nb.add(self.tab_library, text="书库")
        self.nb.add(self.tab_shelf, text="书架")
        self.nb.add(self.tab_history, text="历史")
        self.nb.add(self.tab_settings, text="设置")
        self._build_browse()
        self._build_fav()
        self._build_library()
        self._build_shelf()
        self._build_history()
        self._build_settings()
        self.nb.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        bar = tk.Label(self, textvariable=self.status, anchor="w", bg="#e5e7eb",
                       fg="#374151", padx=10, pady=4)
        bar.pack(fill="x", side="bottom")

    def _apply_icon(self):
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        ico = base / "assets" / "app.ico"
        if ico.exists():
            try:
                self.iconbitmap(default=str(ico))
            except Exception:
                pass

    def _report_tk_error(self, exc, val, tb):
        try:
            import traceback
            from .config import appdata_dir
            with open(appdata_dir() / "tk-errors.log", "a", encoding="utf-8") as f:
                traceback.print_exception(exc, val, tb, file=f)
        except Exception:
            pass

    def submit(self, fn, on_ok=None, on_err=None):
        def worker():
            try:
                result = fn()
            except Exception as e:  # noqa: BLE001
                self.post(lambda: self._handle_err(e, on_err))
                return
            self.post(lambda: self._handle_ok(result, on_ok))

        threading.Thread(target=worker, daemon=True).start()

    def post(self, fn):
        try:
            self.ui_queue.put(fn)
        except Exception:
            pass

    def _drain_queue(self):
        while True:
            try:
                fn = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                pass
        try:
            self.after(120, self._drain_queue)
        except Exception:
            pass

    def _handle_ok(self, result, cb):
        if cb:
            cb(result)

    def _handle_err(self, e, cb):
        self.status.set("出错：" + str(e))
        if cb:
            cb(e)
        else:
            messagebox.showerror(APP_TITLE, str(e))

    def log(self, text):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    # ---------- browse / download tab ----------
    def _build_browse(self):
        root = self.tab_browse
        top = tk.Frame(root, bg="#f3f4f6")
        top.pack(fill="x", padx=6, pady=6)

        self.mode = tk.StringVar(value="search")
        ttk.Label(top, text="源：").pack(side="left")
        self.source_var = tk.StringVar(value="百合会")
        self.source_box = ttk.Combobox(
            top, textvariable=self.source_var, state="readonly", width=16,
            values=["百合会", "MangaDex（测试）", "拷贝漫画", "Komiic", "漫画柜"],
        )
        self.source_box.pack(side="left", padx=(2, 14))
        self.source_box.bind("<<ComboboxSelected>>", self._on_source_changed)
        ttk.Label(top, text="识别：").pack(side="left")
        self.recog_var = tk.StringVar(value="自动")
        self.recog_box = ttk.Combobox(
            top, textvariable=self.recog_var, state="readonly", width=9,
            values=["自动", "漫画", "小说", "普通帖子"])
        self.recog_box.pack(side="left", padx=(0, 12))
        ttk.Radiobutton(top, text="关键词搜索", value="search",
                        variable=self.mode, command=self._mode_changed).pack(side="left")
        ttk.Radiobutton(top, text="帖子 URL", value="url",
                        variable=self.mode, command=self._mode_changed).pack(side="left", padx=(12, 0))

        self.mode_box = tk.Frame(root, bg="#f3f4f6")
        self.mode_box.pack(fill="x", padx=6)
        self.search_frame = tk.Frame(self.mode_box, bg="#f3f4f6")
        self.url_frame = tk.Frame(self.mode_box, bg="#f3f4f6")
        self.search_frame.pack(fill="x")
        ttk.Label(self.search_frame, text="关键词：").pack(side="left")
        self.keyword = ttk.Entry(self.search_frame, width=40)
        self.keyword.pack(side="left", padx=4)
        self.keyword.bind("<Return>", lambda e: self.do_search())
        ttk.Button(self.search_frame, text="搜索", command=self.do_search).pack(side="left")
        ttk.Label(self.search_frame, text="  板块：").pack(side="left")
        self.section_var = tk.StringVar()
        self.section_box = ttk.Combobox(
            self.search_frame, textvariable=self.section_var,
            state="readonly", width=12, values=[])
        self.section_box.pack(side="left", padx=4)
        ttk.Button(self.search_frame, text="浏览", command=self.do_explore).pack(side="left")
        ttk.Button(self.search_frame, text="论坛板块",
                   command=self.open_forums).pack(side="left", padx=4)
        ttk.Label(self.search_frame, text="（论坛搜索需要登录 Cookie）",
                  foreground="#6b7280").pack(side="left", padx=8)

        self.combo_frame = tk.Frame(root, bg="#f3f4f6")
        ttk.Label(self.combo_frame, text="组合筛选：类型").pack(side="left")
        self.combo_type = ttk.Combobox(
            self.combo_frame, state="readonly", width=10,
            values=["全部"] + list(manhuagui.GENRES.keys()))
        self.combo_type.set("全部")
        self.combo_type.pack(side="left", padx=4)
        ttk.Label(self.combo_frame, text="地区").pack(side="left")
        self.combo_area = ttk.Combobox(
            self.combo_frame, state="readonly", width=8,
            values=["全部"] + list(manhuagui.AREAS.keys()))
        self.combo_area.set("全部")
        self.combo_area.pack(side="left", padx=4)
        ttk.Label(self.combo_frame, text="年份").pack(side="left")
        year_values = ["全部"] + [str(y) for y in range(2026, 2009, -1)] \
            + ["00年代", "90年代", "80年代", "更早"]
        self.combo_year = ttk.Combobox(
            self.combo_frame, state="readonly", width=8, values=year_values)
        self.combo_year.set("全部")
        self.combo_year.pack(side="left", padx=4)
        ttk.Button(self.combo_frame, text="组合浏览",
                   command=self.do_combo_explore).pack(side="left", padx=8)
        self.combo_frame.pack(fill="x", padx=6, pady=2, after=self.search_frame)
        self.combo_frame.pack_forget()

        self.url_frame = tk.Frame(root, bg="#f3f4f6")
        ttk.Label(self.url_frame, text="帖子 URL（每行一个）：").pack(anchor="w")
        self.url_text = tk.Text(self.url_frame, height=3, font=FONT)
        self.url_text.pack(fill="x", pady=2)
        row = tk.Frame(self.url_frame, bg="#f3f4f6")
        row.pack(fill="x")
        ttk.Button(row, text="从剪贴板粘贴", command=self._paste_urls).pack(side="left")
        ttk.Button(row, text="解析 URL", command=self.do_parse_urls).pack(side="left", padx=6)

        self.loading = ttk.Progressbar(root, mode="indeterminate")
        self.loading.pack(fill="x", padx=6, pady=4)

        cols = ("title", "tid", "note")
        self.results = ttk.Treeview(root, columns=cols, show="headings", selectmode="extended")
        self.results.heading("title", text="标题")
        self.results.heading("tid", text="帖子 ID")
        self.results.heading("note", text="备注")
        self.results.column("title", width=620)
        self.results.column("tid", width=100, anchor="center")
        self.results.column("note", width=200)
        self.results.pack(fill="both", expand=True, padx=6, pady=4)
        self.results.bind("<Double-1>", lambda e: self.online_selected())
        self.results.bind("<Button-3>", self._browse_menu)

        self.grid_frame = tk.Frame(root, bg="#f3f4f6")
        self.grid_canvas = tk.Canvas(self.grid_frame, bg="#f3f4f6", highlightthickness=0)
        gsb = ttk.Scrollbar(self.grid_frame, orient="vertical",
                            command=self.grid_canvas.yview)
        self.grid_canvas.configure(yscrollcommand=gsb.set)
        gsb.pack(side="right", fill="y")
        self.grid_canvas.pack(side="left", fill="both", expand=True)
        self.grid_inner = tk.Frame(self.grid_canvas, bg="#f3f4f6")
        self.grid_window = self.grid_canvas.create_window(
            (0, 0), window=self.grid_inner, anchor="nw")
        self.grid_inner.bind(
            "<Configure>",
            lambda e: self.grid_canvas.configure(scrollregion=self.grid_canvas.bbox("all")))
        self.grid_canvas.bind("<Configure>", self._grid_reflow)
        self.grid_cards = []
        self.grid_photos = []
        self._results_mode = "tree"

        self.actions = tk.Frame(root, bg="#f3f4f6")
        actions = self.actions
        actions.pack(fill="x", padx=6, pady=6)
        ttk.Button(actions, text="在线观看", command=self.online_selected).pack(side="left")
        ttk.Button(actions, text="下载选中", command=self.download_selected).pack(side="left", padx=6)
        ttk.Button(actions, text="全部下载", command=self.download_all).pack(side="left")
        ttk.Button(actions, text="下载管理",
                   command=self.show_downloads).pack(side="left", padx=6)
        ttk.Button(actions, text="清空结果", command=self.clear_results).pack(side="left", padx=6)
        ttk.Label(actions, text="系列名（下载时用）：", background="#f3f4f6").pack(side="left", padx=(18, 0))
        self.series_entry = ttk.Entry(actions, width=22)
        self.series_entry.pack(side="left", padx=4)

        self.log_text = tk.Text(root, height=6, font=("Consolas", 9), state="disabled")
        self.log_text.pack(fill="x", padx=6, pady=(0, 6))
        self._mode_changed()
        self._set_results_mode(self.source_var.get())

    def _mode_changed(self):
        is_search = self.mode.get() == "search"
        self.search_frame.pack_forget()
        self.url_frame.pack_forget()
        if is_search:
            self.search_frame.pack(fill="x")
        else:
            self.url_frame.pack(fill="x", pady=4)

    def _paste_urls(self):
        try:
            text = self.clipboard_get()
        except Exception:
            return
        self.url_text.delete("1.0", "end")
        self.url_text.insert("1.0", text)

    def clear_results(self):
        self.results.delete(*self.results.get_children())
        if hasattr(self, "grid_inner"):
            for w in self.grid_inner.winfo_children():
                w.destroy()
            self.grid_cards = []
            self.grid_photos = []

    def _add_result(self, tid, title, note=""):
        self.results.insert("", "end", values=(title or f"帖子 {tid}", tid, note))
        if getattr(self, "_results_mode", "tree") == "grid":
            self._add_grid_card(tid, title, note)

    def _set_results_mode(self, name):
        grid = name != "百合会"
        if grid == (self._results_mode == "grid"):
            return
        if grid:
            self.results.pack_forget()
            self.grid_frame.pack(fill="both", expand=True, padx=6, pady=4,
                                 before=self.actions)
            self._results_mode = "grid"
        else:
            self.grid_frame.pack_forget()
            self.results.pack(fill="both", expand=True, padx=6, pady=4,
                              before=self.actions)
            self._results_mode = "tree"

    def _grid_reflow(self, event=None):
        if not self.grid_cards:
            return
        width = self.grid_canvas.winfo_width() or 900
        cols = max(1, width // 170)
        for i, card in enumerate(self.grid_cards):
            card.grid(row=i // cols, column=i % cols, padx=6, pady=8, sticky="n")

    def _add_grid_card(self, tid, title, note=""):
        card = tk.Frame(self.grid_inner, bg="#ffffff", bd=1, relief="solid",
                        width=150, height=252)
        card.pack_propagate(False)
        cover = tk.Label(card, text="封面", bg="#e5e7eb",
                         width=130, height=170)
        cover.pack(pady=(6, 4))
        title_lbl = tk.Label(card, text=title or f"帖子 {tid}", bg="#ffffff",
                             wraplength=140, justify="center",
                             font=("Microsoft YaHei UI", 9))
        title_lbl.pack(fill="x", padx=2)
        meta_text = note or self.source_var.get()
        meta_lbl = tk.Label(card, text=meta_text,
                            fg="#6b7280", bg="#ffffff",
                            wraplength=140, justify="center",
                            font=("Microsoft YaHei UI", 8))
        meta_lbl.pack(fill="x", padx=2)
        src_name = self.source_var.get()
        for w in (card, cover, title_lbl, meta_lbl):
            w.bind("<Double-1>", lambda e, t=tid, n=title: self._open_result(t, n))
            w.bind("<Button-3>", lambda e, t=tid, n=title: self._grid_menu(e, t, n))
        self.grid_cards.append(card)
        self._grid_reflow()

        cover_url = self._result_covers.get(tid, "")
        if not cover_url:
            return

        def work():
            return self._cover_bytes(src_name, cover_url)

        def ok(data):
            if not data or not card.winfo_exists():
                return
            try:
                im = Image.open(io.BytesIO(data)).convert("RGB")
                im = ImageOps.fit(im, (130, 170), Image.LANCZOS)
                photo = ImageTk.PhotoImage(im)
            except Exception:
                return
            self.grid_photos.append(photo)
            cover.configure(image=photo, text="",
                            width=130, height=170)

        self.submit(work, on_ok=ok, on_err=lambda e: None)

    def _grid_menu(self, event, tid, title):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="打开",
                         command=lambda: self._open_result(tid, title))
        if self.source_var.get() != "百合会":
            menu.add_command(label="下载章节...",
                             command=lambda: self.download_other_chapters(tid, title))
            menu.add_command(label="加入书架",
                             command=lambda: self._add_shelf(tid, title))
        menu.add_command(label="复制 ID",
                         command=lambda: self._copy_to_clipboard(str(tid)))
        menu.tk_popup(event.x_root, event.y_root)

    def _copy_to_clipboard(self, text):
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
        except Exception:
            pass

    def _update_sections(self):
        mapping = {
            "MangaDex（测试）": ["热门", "最近更新", "高分"],
            "Komiic": ["热门", "最近更新"],
            "漫画柜": list(dict.fromkeys(
                ["最近更新", "排行榜"] + list(manhuagui.SECTIONS.keys()))),
            "拷贝漫画": [],
            "百合会": [],
        }
        values = mapping.get(self.source_var.get(), [])
        self.section_box.configure(values=values)
        self.section_var.set(values[0] if values else "")

    def _on_source_changed(self, event=None):
        self.clear_results()
        self._update_sections()
        self._set_results_mode(self.source_var.get())
        if self.source_var.get() == "漫画柜":
            self.combo_frame.pack(fill="x", padx=6, pady=2,
                                  after=self.search_frame)
        else:
            self.combo_frame.pack_forget()

    def do_combo_explore(self):
        if self.source_var.get() != "漫画柜":
            return
        genre = self.combo_type.get() or "全部"
        area = self.combo_area.get() or "全部"
        year = self.combo_year.get() or "全部"
        self.clear_results()
        self.loading.start(12)
        desc = " / ".join(x for x in (genre, area, year) if x != "全部") or "全部"
        self.status.set(f"组合浏览 漫画柜 · {desc}...")

        def work():
            return self._other_src("漫画柜").explore_combo(genre, area, year)

        def ok(items):
            self.loading.stop()
            if not items:
                self.status.set(f"组合浏览 {desc}：没有内容")
                return
            for it in items:
                self._result_covers[it["id"]] = it.get("cover") or ""
                self._add_result(it["id"], it["title"], f"漫画柜 · {desc}")
            self.status.set(f"漫画柜 · {desc}：{len(items)} 部")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def do_explore(self):
        name = self.source_var.get()
        if name == "百合会":
            self.status.set("百合会请用关键词搜索或帖子 URL")
            return
        section = self.section_var.get()
        if not section:
            self.status.set("这个源暂不支持板块浏览")
            return
        self.clear_results()
        self.loading.start(12)
        self.status.set(f"浏览 {name} · {section}...")

        def work():
            if name.startswith("MangaDex"):
                return mangadex.explore(self.mdx_client, section)
            if name == "拷贝漫画":
                return []
            return self._other_src(name).explore(section)

        def ok(items):
            self.loading.stop()
            if not items:
                self.status.set(f"{name} · {section} 暂时没有内容（或该源不可用）")
                return
            for it in items:
                self._result_covers[it["id"]] = it.get("cover") or ""
                self._add_result(it["id"], it["title"], section)
            self.status.set(f"{name} · {section}：{len(items)} 部")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def do_search(self):
        keyword = self.keyword.get().strip()
        if not keyword:
            return
        if self.source_var.get().startswith("MangaDex"):
            self.do_mdx_search(keyword)
            return
        if self.source_var.get() in ("拷贝漫画", "Komiic", "漫画柜"):
            self.do_other_search(self.source_var.get(), keyword)
            return
        self.status.set("搜索中...")
        self.loading.start(12)
        self.clear_results()

        def work():
            return api.search(self.client, keyword)

        self.submit(work, on_ok=self._on_search_ok, on_err=self._on_net_err)

    def do_mdx_search(self, keyword):
        self.status.set("搜索 MangaDex...")
        self.loading.start(12)
        self.clear_results()

        def work():
            return mangadex.search(self.mdx_client, keyword)

        def ok(items):
            self.loading.stop()
            if not items:
                self.status.set("MangaDex 没有搜到结果")
                return
            for it in items:
                self._result_covers[it["id"]] = it.get("cover") or ""
                note = " ".join(x for x in (str(it.get("year") or ""), it.get("status") or "") if x)
                self._add_result(it["id"], it["title"], note)
            self.status.set(f"MangaDex 搜索到 {len(items)} 个结果")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def _on_search_ok(self, items):
        self.loading.stop()
        if not items:
            self.status.set("没有搜到结果（可能需要登录 Cookie）")
            return
        for it in items:
            self._add_result(it["tid"], it["title"], "在线")
        self.status.set(f"搜索到 {len(items)} 个帖子")

    def _on_net_err(self, e):
        self.loading.stop()
        messagebox.showerror(APP_TITLE, f"网络错误：{e}\n\n如果论坛需要登录，请在“设置”里填入 Cookie。")

    def do_parse_urls(self):
        raw = self.url_text.get("1.0", "end").strip()
        if not raw:
            return
        tids = []
        for line in raw.splitlines():
            tid = api.extract_tid(line)
            if tid and tid not in tids:
                tids.append(tid)
        if not tids:
            messagebox.showwarning(APP_TITLE, "没有解析到帖子 ID")
            return
        self.clear_results()
        self.status.set("解析帖子信息...")

        def work():
            out = []
            for tid in tids:
                try:
                    info = api.thread_info(self.client, tid)
                    out.append((tid, info["subject"], f"{len(info['images'])} 张图"))
                except Exception as e:  # noqa: BLE001
                    out.append((tid, f"帖子 {tid}", f"失败：{e}"))
            return out

        self.submit(work, on_ok=self._on_urls_ok, on_err=self._on_net_err)

    def _on_urls_ok(self, items):
        for tid, title, note in items:
            self._add_result(tid, title, note)
        self.status.set(f"解析到 {len(items)} 个帖子")

    def _selected_rows(self):
        return [self.results.item(i, "values") for i in self.results.selection()]

    def online_selected(self):
        rows = self._selected_rows()
        if not rows:
            return
        self._open_result(rows[0][1], rows[0][0])

    def open_mdx(self, manga_id, title):
        self.status.set("加载 MangaDex 章节...")

        def work():
            return mangadex.chapters(self.mdx_client, manga_id)

        def ok(chapters):
            if not chapters:
                messagebox.showwarning(APP_TITLE, "这个条目没有可用章节")
                return
            self.status.set(f"{len(chapters)} 个章节")
            ChapterPicker(self, title, chapters,
                          on_pick=lambda ch: self.open_mdx_chapter(
                              title, ch, manga_id=manga_id, chapters=chapters))

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def open_mdx_chapter(self, title, chapter, start_page=0, manga_id=None,
                         chapters=None):
        cid = chapter.get("id")
        if not cid:
            return
        self.status.set("加载 MangaDex 图片...")
        label = chapter.get("label") or "章节"

        def work():
            return mangadex.pages(self.mdx_client, cid)

        def ok(urls):
            if not urls:
                messagebox.showwarning(APP_TITLE, "这一章没有图片")
                return
            total = len(urls)
            key = "mdx:" + str(cid)
            state = {"label": label, "chapter_id": cid,
                     "total": total, "key": key}

            def on_progress(page):
                cur = state
                history.upsert({
                    "key": cur["key"], "type": "mdx", "title": title,
                    "subtitle": cur["label"], "chapter_id": cur["chapter_id"],
                    "label": cur["label"], "page": page,
                    "total": cur["total"], "manga_id": manga_id,
                })
                self._shelf_progress("MangaDex（测试）", manga_id,
                                     cur["label"], cur["chapter_id"],
                                     page, cur["total"])

            history.upsert({
                "key": key, "type": "mdx", "title": title,
                "subtitle": label, "chapter_id": cid, "label": label,
                "page": start_page, "total": total, "manga_id": manga_id,
            })
            self._shelf_progress("MangaDex（测试）", manga_id, label, cid, start_page, total)
            source = OnlineSource(self.mdx_client, urls)
            if chapters:
                labels = [c["label"] for c in chapters]
                cid0 = chapter.get("id")
                start_idx = next(
                    (i for i, c in enumerate(chapters) if c["id"] == cid0), 0)

                def on_chapter(idx):
                    ch = chapters[idx]
                    urls2 = mangadex.pages(self.mdx_client, ch["id"])
                    state.update(label=ch["label"], chapter_id=ch["id"],
                                 total=len(urls2), key="mdx:" + str(ch["id"]))
                    history.upsert({
                        "key": state["key"], "type": "mdx", "title": title,
                        "subtitle": ch["label"], "chapter_id": ch["id"],
                        "label": ch["label"], "page": 0,
                        "total": len(urls2), "manga_id": manga_id,
                    })
                    self._shelf_progress("MangaDex（测试）", manga_id,
                                         ch["label"], ch["id"], 0, len(urls2))
                    return OnlineSource(self.mdx_client, urls2)

                ReaderWindow(self, f"{title} · {label}", labels, source,
                             start_page, on_progress, on_chapter=on_chapter,
                             start_chapter=start_idx)
            else:
                ReaderWindow(self, f"{title} · {label}", [label], source,
                             start_page, on_progress)
            self.status.set("已打开 MangaDex")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def open_online(self, tid, title, start_page=0, force=None):
        self.status.set("加载在线图片列表...")

        def work():
            return api.thread_info(self.client, tid)

        def ok(info):
            is_novel = force == "novel" or (
                force != "manga" and (
                    info.get("fid") == "55"
                    or bool(info.get("attachments"))
                    or (len(info["images"]) <= 1
                        and len(info.get("content") or "") > 500)
                )
            )
            if not is_novel and not info["images"]:
                if force == "manga":
                    messagebox.showwarning(APP_TITLE, "这个帖子没有可识别的图片")
                    return
                self.open_post(tid, title)
                return
            if not is_novel:
                self.status.set("加载漫画目录...")

                def load_manga():
                    return (api.manga_chapters(self.client, tid),
                            api.toc_chapters(self.client, tid),
                            api.series_chapters(self.client, tid))

                def show_manga(result):
                    chaps, toc, series = result
                    if not chaps and not toc and not series:
                        messagebox.showwarning(APP_TITLE, "没有识别到漫画章节")
                        return
                    key = "online:" + str(tid)
                    chapters = []
                    seen = set()
                    for group in (toc, series):
                        for c in group:
                            if c["tid"] in seen:
                                continue
                            seen.add(c["tid"])
                            chapters.append(c)
                    if str(tid) not in seen:
                        disp, skey = api._chapter_meta(info["subject"])
                        chapters.append({
                            "tid": str(tid), "label": disp,
                            "number": skey})
                    uniq = {}
                    for c in chapters:
                        key = (c.get("number"), c.get("label"))
                        if key not in uniq:
                            uniq[key] = c
                    chapters = list(uniq.values())
                    chapters.sort(key=lambda x: (x.get("number") or (9, 0),
                                                 x.get("label") or ""))
                    if len(chapters) > 1:
                        labels = [c["label"] for c in chapters]

                        def on_chapter(idx):
                            ctid = chapters[idx]["tid"]
                            return LazyOnlineSource(
                                self.client,
                                lambda: api.thread_info(self.client, ctid)["images"])

                        first = LazyOnlineSource(
                            self.client,
                            lambda: api.thread_info(self.client, chapters[0]["tid"])["images"])
                        ReaderWindow(self, info["subject"], labels, first, 0, None,
                                     on_chapter=on_chapter, tid=tid)
                        self.status.set(f"已打开漫画：{len(labels)} 章")
                        return
                    labels = [c["label"] for c in chaps]
                    if len(chaps) == 1:
                        images = chaps[0]["images"]
                        total = len(images)

                        def on_progress(page):
                            history.upsert({
                                "key": key, "type": "online", "tid": str(tid),
                                "title": info["subject"],
                                "subtitle": f"{page + 1}/{total}",
                                "page": page, "total": total,
                            })

                        history.upsert({
                            "key": key, "type": "online", "tid": str(tid),
                            "title": info["subject"],
                            "subtitle": f"{start_page + 1}/{total}",
                            "page": start_page, "total": total,
                        })
                        source = OnlineSource(self.client, images)
                        ReaderWindow(self, info["subject"], [info["subject"]],
                                     source, start_page, on_progress, tid=tid)
                        return

                    def on_chapter(idx):
                        return OnlineSource(self.client, chaps[idx]["images"])

                    ReaderWindow(
                        self, info["subject"], labels,
                        OnlineSource(self.client, chaps[0]["images"]),
                        0, None, on_chapter=on_chapter, tid=tid)
                    self.status.set(f"已打开漫画：{len(chaps)} 章")

                self.submit(load_manga, on_ok=show_manga, on_err=self._on_net_err)
                return

            # Novel / text thread (may also have a cover image)
            self.status.set("加载小说目录...")
            key = "novel:" + str(tid)

            def load_chapters():
                return self._novel_chapters(tid, info)

            def show_chapters(chapters):
                if not chapters:
                    messagebox.showwarning(APP_TITLE, "这个帖子没有可读的文字")
                    return
                total = len(chapters)
                start = max(0, min(int(start_page), total - 1))

                def on_chapter(idx):
                    history.upsert({
                        "key": key, "type": "novel", "tid": str(tid),
                        "title": info["subject"],
                        "subtitle": f"{chapters[idx]['title']}（{idx + 1}/{total}）",
                        "page": idx, "total": total,
                    })

                history.upsert({
                    "key": key, "type": "novel", "tid": str(tid),
                    "title": info["subject"],
                    "subtitle": f"{chapters[start]['title']}（{start + 1}/{total}）",
                    "page": start, "total": total,
                })
                NovelWindow(self, info["subject"], chapters, start,
                            on_chapter, tid=tid)
                self.status.set("已打开小说")

            self.submit(load_chapters, on_ok=show_chapters, on_err=self._on_net_err)

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def _novel_chapters(self, tid, info):
        if info.get("attachments"):
            chapters = api.attachment_chapters(self.client, tid, info)
            if chapters:
                return chapters
        toc = api.novel_toc(self.client, tid)
        if toc:
            return toc
        return api.novel_chapters(self.client, tid)

    def _other_src(self, name):
        if name == "拷贝漫画":
            return self.copy_src
        if name == "Komiic":
            return self.komiic_src
        return self.mhg_src

    def do_other_search(self, name, keyword):
        src = self._other_src(name)
        self.status.set(f"搜索 {name}...")
        self.loading.start(12)
        self.clear_results()

        def work():
            return src.search(keyword)

        def ok(items):
            self.loading.stop()
            if not items:
                self.status.set(f"{name} 没有搜到结果")
                return
            for it in items:
                self._result_covers[it["id"]] = it.get("cover") or ""
                self._add_result(it["id"], it["title"], it.get("sub") or name)
            self.status.set(f"{name} 搜索到 {len(items)} 个结果")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def download_other_chapters(self, tid, title):
        name = self.source_var.get()
        if name == "百合会":
            return
        self.status.set(f"加载 {name} 章节...")

        def work():
            if name.startswith("MangaDex"):
                return mangadex.chapters(self.mdx_client, tid)
            return self._other_src(name).chapters(tid)

        def ok(chapters):
            if not chapters:
                messagebox.showwarning(APP_TITLE, "这个条目没有可用章节")
                return

            def on_pick(ch):
                if name.startswith("MangaDex"):
                    self.open_mdx_chapter(title, ch, manga_id=tid)
                else:
                    self.open_other_chapter(
                        name, title, ch["label"], ch["id"], manga_id=tid)

            ChapterPicker(
                self, title, chapters, on_pick=on_pick, multi=True,
                on_multi=lambda picked: self._download_other(name, title, picked))

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def _download_other(self, name, title, chapters):
        if not chapters:
            return
        if not messagebox.askyesno(
                APP_TITLE, f"下载 {name}《{title}》的 {len(chapters)} 个章节？"):
            return
        root = (Path(self.cfg.get("download_dir")) / safe_name(name)
                / safe_name(title))
        pack = bool(self.cfg.get("pack_cbz"))
        keep = bool(self.cfg.get("keep_images"))
        self.status.set(f"下载 {len(chapters)} 个章节...")
        self.show_downloads()
        task = self.downloads.add(
            f"{name} · {title}（{len(chapters)}章）", len(chapters))

        def work():
            src = None if name.startswith("MangaDex") else self._other_src(name)
            results = []
            failures = []
            for idx, ch in enumerate(chapters, 1):
                if task["stop"].is_set():
                    raise RuntimeError("已取消")
                label = ch.get("label") or f"章节{idx}"
                self.post(lambda i=idx, l=label: self.status.set(
                    f"下载 {i}/{len(chapters)}：{l}"))
                self.downloads.update(
                    task["id"], idx - 1, len(chapters),
                    f"下载 {idx}/{len(chapters)}：{label}")
                if name.startswith("MangaDex"):
                    urls = mangadex.pages(self.mdx_client, ch["id"])
                    referer = None
                else:
                    res = src.pages(ch["id"])
                    if isinstance(res, tuple):
                        urls, referer = res
                    else:
                        urls, referer = res, None
                dest = root / safe_name(label)

                def progress(done, total, msg, l=label):
                    self.post(lambda: self.status.set(f"{l}：{msg}"))
                    self.downloads.update(
                        task["id"], done, total, f"{l}：{msg}")

                client = src.client if src is not None else self.mdx_client
                ok, failed = download_images(
                    client, urls, dest, 0.1, 0.3, progress,
                    stop_flag=task["stop"].is_set, referer=referer)
                if not ok:
                    raise RuntimeError("已取消")
                for page, url, _name in failed:
                    failures.append((label, str(dest), page, url, referer, client))
                cbz = None
                if ok and pack:
                    cbz = root / (safe_name(label) + ".cbz")
                    pack_cbz(dest, cbz)
                    if not keep:
                        for f in dest.iterdir():
                            f.unlink()
                        dest.rmdir()
                results.append((label, len(urls), len(failed), cbz or dest))
                self.downloads.update(
                    task["id"], idx, len(chapters),
                    f"完成 {idx}/{len(chapters)}")
            return results, failures

        def ok(payload):
            results, failures = payload
            self.downloads.finish(task["id"], "完成")
            self.status.set("章节下载完成")
            for label, total, failed, path in results:
                self.log(f"下载：{label}（{total - failed}/{total}）-> {path}")
            self.refresh_library()
            if failures:
                self.downloads.set_failed(
                    task["id"], failures,
                    retry=lambda: self._retry_other_failed(
                        task["id"], name, failures))
                pages = "、".join(f"{x[0]} 第{x[2]}页" for x in failures[:20])
                messagebox.showwarning(
                    APP_TITLE,
                    f"有 {len(failures)} 页失败：\n{pages}\n\n"
                    "可在「下载管理」选中任务后点「重试失败页」。")
            else:
                messagebox.showinfo(APP_TITLE, f"完成：{len(results)} 个章节")

        def err(e):
            cancelled = "取消" in str(e)
            self.downloads.finish(task["id"], "已取消" if cancelled else "失败")
            if not cancelled:
                messagebox.showerror(APP_TITLE, f"下载失败：{e}")

        self.submit(work, on_ok=ok, on_err=err)

    def _retry_other_failed(self, tid, name, failures):
        def work():
            remaining = []
            for label, dest, page, url, referer, client in failures:
                try:
                    data = (client.get_bytes(url, referer=referer)
                            if referer else client.get_bytes(url))
                    if data and len(data) > 256:
                        Path(dest).mkdir(parents=True, exist_ok=True)
                        (Path(dest) / f"{page:04d}.jpg").write_bytes(data)
                    else:
                        remaining.append((label, dest, page, url, referer, client))
                except Exception:
                    remaining.append((label, dest, page, url, referer, client))
            return remaining

        def ok(remaining):
            if remaining:
                self.downloads.set_failed(
                    tid, remaining,
                    retry=lambda: self._retry_other_failed(tid, name, remaining))
                messagebox.showwarning(APP_TITLE, f"仍有 {len(remaining)} 页失败")
            else:
                self.downloads.finish(tid, "重试完成")
                messagebox.showinfo(APP_TITLE, "失败页已全部重试成功")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def open_other(self, name, manga_id, title):
        src = self._other_src(name)
        self.status.set(f"加载 {name} 章节...")

        def work():
            return src.chapters(manga_id)

        def ok(chapters):
            if not chapters:
                messagebox.showwarning(APP_TITLE, "这个条目没有可用章节")
                return
            self.status.set(f"{name}：{len(chapters)} 个章节")
            ChapterPicker(self, title, chapters,
                          on_pick=lambda ch: self.open_other_chapter(
                              name, title, ch["label"], ch["id"],
                              manga_id=manga_id, chapters=chapters))

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def open_other_chapter(self, name, title, label, chapter_id, start_page=0,
                           manga_id=None, chapters=None):
        src = self._other_src(name)
        self.status.set(f"加载 {name} 图片...")
        if not manga_id and "|" in str(chapter_id):
            manga_id = str(chapter_id).split("|", 1)[0]

        def work():
            if name == "拷贝漫画":
                return src.pages(chapter_id), ""
            return src.pages(chapter_id)

        def ok(result):
            urls, referer = result
            if not urls:
                messagebox.showwarning(APP_TITLE, "这一章没有图片")
                return
            total = len(urls)
            key = f"other:{name}:{chapter_id}"
            state = {"label": label, "chapter_id": chapter_id,
                     "total": total, "key": key}

            def on_progress(page):
                cur = state
                history.upsert({
                    "key": cur["key"], "type": "other", "source": name,
                    "title": title, "subtitle": cur["label"],
                    "label": cur["label"],
                    "chapter_id": cur["chapter_id"], "page": page,
                    "total": cur["total"], "manga_id": manga_id,
                })
                self._shelf_progress(name, manga_id, cur["label"],
                                     cur["chapter_id"], page, cur["total"])

            history.upsert({
                "key": key, "type": "other", "source": name,
                "title": title, "subtitle": label, "label": label,
                "chapter_id": chapter_id, "page": start_page, "total": total,
                "manga_id": manga_id,
            })
            self._shelf_progress(name, manga_id, label, chapter_id, start_page, total)
            source = OnlineSource(src.client, urls, referer=referer or None)
            if chapters:
                labels = [c["label"] for c in chapters]
                start_idx = next(
                    (i for i, c in enumerate(chapters) if c["id"] == chapter_id), 0)

                def on_chapter(idx):
                    ch = chapters[idx]
                    res = src.pages(ch["id"])
                    if isinstance(res, tuple):
                        urls2, ref2 = res
                    else:
                        urls2, ref2 = res, None
                    state.update(label=ch["label"], chapter_id=ch["id"],
                                 total=len(urls2),
                                 key=f"other:{name}:{ch['id']}")
                    history.upsert({
                        "key": state["key"], "type": "other", "source": name,
                        "title": title, "subtitle": ch["label"],
                        "label": ch["label"], "chapter_id": ch["id"],
                        "page": 0, "total": len(urls2),
                        "manga_id": manga_id,
                    })
                    self._shelf_progress(name, manga_id, ch["label"],
                                         ch["id"], 0, len(urls2))
                    return OnlineSource(src.client, urls2,
                                        referer=ref2 or None)

                ReaderWindow(self, f"{title} · {label}", labels, source,
                             start_page, on_progress, on_chapter=on_chapter,
                             start_chapter=start_idx)
            else:
                ReaderWindow(self, f"{title} · {label}", [label], source,
                             start_page, on_progress)
            self.status.set(f"已打开 {name}")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def _add_favorite(self, tid, title):
        if not messagebox.askyesno(
                APP_TITLE, f"把《{title}》加入论坛收藏夹？"):
            return
        self.status.set(f"收藏到论坛：{title}")

        def work():
            return api.add_favorite(self.client, tid)

        def ok(res):
            if res == "already":
                messagebox.showinfo(APP_TITLE, "这个帖子已经在你的论坛收藏里了")
            else:
                messagebox.showinfo(APP_TITLE, "已加入论坛收藏")
                self.refresh_favorites()
            self.status.set("收藏完成")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def _add_to_library(self, tid, title):
        if not messagebox.askyesno(
                APP_TITLE,
                f"把《{title}》加入书库？\n\n图片帖会下载到本地书库；小说会保存为排版好的 TXT。"):
            return
        self.status.set(f"加入书库：{title}")

        def work():
            info = api.thread_info(self.client, tid)
            is_novel = (
                not info["images"]
                or info.get("fid") == "55"
                or (len(info["images"]) <= 1 and len(info.get("content") or "") > 500)
            )
            if is_novel:
                return info, self._novel_chapters(tid, info)
            return info, None

        def ok(result):
            info, chapters = result
            if chapters is None:
                self._download(tid, title, title)
                return
            if not chapters:
                messagebox.showwarning(APP_TITLE, "没有找到可保存的小说正文")
                return
            text = format_book_text(info, tid, chapters)
            root = Path(self.cfg.get("download_dir"))
            root.mkdir(parents=True, exist_ok=True)
            name = safe_name(info["subject"]) + ".txt"
            (root / name).write_text(text, "utf-8")
            self.status.set(f"小说已保存：{name}")
            messagebox.showinfo(
                APP_TITLE, f"已保存排版好的 TXT（{len(chapters)} 节）：\n{root / name}")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def _tree_menu(self, tree, event):
        iid = tree.identify_row(event.y)
        if not iid:
            return
        tree.selection_set(iid)
        row = tree.item(iid, "values")
        tid, title = row[1], row[0]
        is_yamibo = self.source_var.get() == "百合会"
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="在线观看", command=lambda: self._open_result(tid, title))
        if is_yamibo:
            menu.add_command(label="加入书库（下载）",
                             command=lambda: self._add_to_library(tid, title))
            more = tk.Menu(menu, tearoff=0)
            more.add_command(label="加入论坛收藏",
                             command=lambda: self._add_favorite(tid, title))
            menu.add_cascade(label="更多", menu=more)
        else:
            menu.add_command(label="加入书架",
                             command=lambda: self._add_shelf(tid, title))
        menu.add_separator()
        menu.add_command(label="复制帖子 ID",
                         command=lambda: (self.clipboard_clear(), self.clipboard_append(str(tid))))
        menu.tk_popup(event.x_root, event.y_root)

    def show_downloads(self):
        if (not getattr(self, "downloads", None)
                or not self.downloads.winfo_exists()):
            self.downloads = DownloadManager(self)
        self.downloads.deiconify()
        self.downloads.lift()

    def _open_result(self, tid, title):
        name = self.source_var.get()
        if name.startswith("MangaDex"):
            self.open_mdx(tid, title)
        elif name in ("拷贝漫画", "Komiic", "漫画柜"):
            self.open_other(name, tid, title)
        else:
            mode = self.recog_var.get() if hasattr(self, "recog_var") else "自动"
            self.open_thread_mode(tid, title, mode)

    def open_thread_mode(self, tid, title, mode="自动"):
        if mode == "漫画":
            self.open_online(tid, title, force="manga")
        elif mode == "小说":
            self.open_online(tid, title, force="novel")
        elif mode == "普通帖子":
            self.open_post(tid, title)
        else:
            self.open_online(tid, title)

    def open_post(self, tid, title):
        PostWindow(self, tid, title)

    def open_forums(self):
        self.status.set("加载论坛板块...")

        def work():
            return api.forum_index(self.client)

        def ok(forums):
            if not forums:
                self.status.set("没有取到论坛板块")
                return
            ForumPicker(self, forums, on_pick=self.load_forum)

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def load_forum(self, fid, name):
        self.source_var.set("百合会")
        self._set_results_mode("百合会")
        self.clear_results()
        self.loading.start(12)
        self.status.set(f"加载板块：{name}...")

        def work():
            return api.forum_threads(self.client, fid)

        def ok(items):
            self.loading.stop()
            if not items:
                self.status.set(f"{name}：没有帖子或板块不可访问")
                return
            for it in items:
                self._add_result(it["tid"], it["title"], name)
            self.status.set(f"{name}：{len(items)} 个帖子")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def _browse_menu(self, event):
        self._tree_menu(self.results, event)

    def _fav_menu(self, event):
        self._tree_menu(self.fav_results, event)

    # ---------- favorites tab ----------
    def _build_fav(self):
        root = self.tab_fav
        bar = tk.Frame(root, bg="#f3f4f6")
        bar.pack(fill="x", padx=6, pady=6)
        ttk.Button(bar, text="刷新收藏", command=self.refresh_favorites).pack(side="left")
        ttk.Button(bar, text="在线观看", command=self.fav_selected).pack(side="left", padx=6)
        ttk.Button(bar, text="下载选中", command=self.fav_download).pack(side="left")
        ttk.Label(bar, text="读取你在百合会论坛收藏的帖子（需要登录 Cookie）",
                  foreground="#6b7280").pack(side="left", padx=10)
        self.fav_results = ttk.Treeview(root, columns=("title", "tid"),
                                        show="headings", selectmode="extended")
        self.fav_results.heading("title", text="标题")
        self.fav_results.heading("tid", text="帖子 ID")
        self.fav_results.column("title", width=720)
        self.fav_results.column("tid", width=120, anchor="center")
        self.fav_results.pack(fill="both", expand=True, padx=6, pady=4)
        self.fav_results.bind("<Double-1>", lambda e: self.fav_selected())
        self.fav_results.bind("<Button-3>", self._fav_menu)
        if self.cfg.get("cookie"):
            self.after(400, lambda: self.refresh_favorites(silent=True))

    def refresh_favorites(self, silent=False):
        self.status.set("读取百合会收藏...")

        def work():
            return api.my_favorites(self.client)

        def ok(items):
            self.fav_results.delete(*self.fav_results.get_children())
            for it in items:
                self.fav_results.insert("", "end", values=(it["title"], it["tid"]))
            self.status.set(f"收藏 {len(items)} 个帖子")

        def err(e):
            if silent:
                self.status.set(f"收藏加载失败：{e}")
            else:
                self._on_net_err(e)

        self.submit(work, on_ok=ok, on_err=err)

    def _fav_rows(self):
        return [self.fav_results.item(i, "values") for i in self.fav_results.selection()]

    def fav_selected(self):
        rows = self._fav_rows()
        if rows:
            self.open_online(rows[0][1], rows[0][0])

    def fav_download(self):
        for row in self._fav_rows():
            self._download(row[1], row[0], row[0])

    def _cover_bytes(self, source, cover):
        if not cover:
            return None
        if source.startswith("MangaDex"):
            return self.mdx_client.get_bytes(cover)
        if source == "Komiic":
            return self.komiic_src.client.get_bytes(cover, referer="https://komiic.com/")
        if source == "漫画柜":
            return self.mhg_src.client.get_bytes(cover, referer="https://www.manhuagui.com/")
        if source == "拷贝漫画":
            return self.copy_src.client.get_bytes(cover)
        return None

    def _build_shelf(self):
        root = self.tab_shelf
        bar = tk.Frame(root, bg="#f3f4f6")
        bar.pack(fill="x", padx=6, pady=6)
        ttk.Button(bar, text="刷新", command=self.refresh_shelf).pack(side="left")
        ttk.Button(bar, text="检查更新", command=self.check_shelf_updates).pack(side="left", padx=6)
        self.shelf_status = tk.StringVar(value="")
        tk.Label(bar, textvariable=self.shelf_status, bg="#f3f4f6",
                 foreground="#6b7280").pack(side="left", padx=10)

        body = tk.Frame(root, bg="#f3f4f6")
        body.pack(fill="both", expand=True)
        self.shelf_canvas = tk.Canvas(body, bg="#f3f4f6", highlightthickness=0)
        sb = ttk.Scrollbar(body, orient="vertical", command=self.shelf_canvas.yview)
        self.shelf_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.shelf_canvas.pack(side="left", fill="both", expand=True)
        self.shelf_inner = tk.Frame(self.shelf_canvas, bg="#f3f4f6")
        self.shelf_window = self.shelf_canvas.create_window(
            (0, 0), window=self.shelf_inner, anchor="nw")
        self.shelf_inner.bind(
            "<Configure>",
            lambda e: self.shelf_canvas.configure(scrollregion=self.shelf_canvas.bbox("all")))
        self.shelf_canvas.bind("<Configure>", self._shelf_reflow)
        self.shelf_cards = []
        self.shelf_photos = []
        self._cover_cache = {}
        self.refresh_shelf()

    def _shelf_reflow(self, event=None):
        if not self.shelf_cards:
            return
        width = self.shelf_canvas.winfo_width() or 900
        cols = max(1, width // 170)
        for i, (_entry, frame) in enumerate(self.shelf_cards):
            frame.grid(row=i // cols, column=i % cols, padx=6, pady=8, sticky="n")

    def refresh_shelf(self):
        if not hasattr(self, "shelf_inner"):
            return
        entries = bookshelf.load()

        def work():
            out = []
            for e in entries:
                key = e.get("key")
                if key in self._cover_cache:
                    data = self._cover_cache[key]
                else:
                    try:
                        data = self._cover_bytes(e.get("source", ""), e.get("cover") or "")
                    except Exception:
                        data = None
                    self._cover_cache[key] = data
                out.append((e, data))
            return out

        def ok(rows):
            for w in self.shelf_inner.winfo_children():
                w.destroy()
            self.shelf_cards = []
            self.shelf_photos = []
            for e, data in rows:
                card = tk.Frame(self.shelf_inner, bg="#ffffff", bd=1, relief="solid",
                                width=150, height=272)
                card.pack_propagate(False)
                if data:
                    try:
                        im = Image.open(io.BytesIO(data)).convert("RGB")
                        im = ImageOps.fit(im, (130, 170), Image.LANCZOS)
                        photo = ImageTk.PhotoImage(im)
                        self.shelf_photos.append(photo)
                    except Exception:
                        photo = None
                else:
                    photo = None
                if photo:
                    cover = tk.Label(card, image=photo, bg="#ffffff",
                                     width=130, height=170)
                else:
                    cover = tk.Label(card, text="无封面", bg="#e5e7eb",
                                     width=130, height=170)
                cover.pack(pady=(6, 4))
                title = tk.Label(card, text=e.get("title", ""), bg="#ffffff",
                                 wraplength=140, justify="center",
                                 font=("Microsoft YaHei UI", 9))
                title.pack(fill="x", padx=2)
                meta = tk.Label(card, text=f"{e.get('source','')} · {e.get('chapters',0)} 章",
                                fg="#6b7280", bg="#ffffff",
                                font=("Microsoft YaHei UI", 8))
                meta.pack()
                last = e.get("last_label") or ""
                if last:
                    pos = f"上次：{last}"
                    if e.get("last_total"):
                        pos += f"  {int(e.get('last_page', 0)) + 1}/{e['last_total']}"
                else:
                    pos = "未读"
                pos_lbl = tk.Label(card, text=pos, fg="#0f766e", bg="#ffffff",
                                   wraplength=140, justify="center",
                                   font=("Microsoft YaHei UI", 8))
                pos_lbl.pack()
                if e.get("has_update"):
                    upd = tk.Label(card, text="有更新", fg="#dc2626", bg="#ffffff",
                                   font=("Microsoft YaHei UI", 9, "bold"))
                    upd.pack()
                for w in (card, cover, title, meta, pos_lbl):
                    w.bind("<Button-1>", lambda ev, en=e: self._open_shelf_entry(en))
                    w.bind("<Button-3>", lambda ev, en=e: self._shelf_menu(ev, en))
                self.shelf_cards.append((e, card))
            self._shelf_reflow()
            self.shelf_status.set(f"书架 {len(rows)} 本")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def _add_shelf(self, tid, title):
        source = self.source_var.get()
        if source == "百合会":
            return
        cover = self._result_covers.get(tid, "")
        if not messagebox.askyesno(APP_TITLE, f"把《{title}》加入书架？"):
            return
        self.status.set(f"加入书架：{title}")

        def work():
            if source.startswith("MangaDex"):
                return mangadex.chapters(self.mdx_client, tid)
            return self._other_src(source).chapters(tid)

        def ok(chapters):
            bookshelf.add({
                "source": source, "id": tid, "title": title, "cover": cover,
                "chapters": len(chapters),
                "last": chapters[-1]["label"] if chapters else "",
                "has_update": False,
            })
            messagebox.showinfo(APP_TITLE, "已加入书架")
            self.refresh_shelf()

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def _open_shelf_entry(self, entry, resume=True):
        source = entry.get("source") or "MangaDex（测试）"
        self.source_var.set(source)
        if resume and entry.get("last_chapter_id"):
            page = int(entry.get("last_page", 0))
            label = entry.get("last_label") or ""
            mid = entry.get("id")
            cid = entry["last_chapter_id"]

            if source.startswith("MangaDex"):
                def single():
                    self.open_mdx_chapter(
                        entry.get("title", ""), {"id": cid, "label": label},
                        page, manga_id=mid)

                def work():
                    return mangadex.chapters(self.mdx_client, mid)

                def ok(chapters):
                    self.open_mdx_chapter(
                        entry.get("title", ""), {"id": cid, "label": label},
                        page, manga_id=mid, chapters=chapters)

                self.submit(work, on_ok=ok, on_err=lambda e: single())
            else:
                def single():
                    self.open_other_chapter(
                        source, entry.get("title", ""), label, cid, page,
                        manga_id=mid)

                def work():
                    return self._other_src(source).chapters(mid)

                def ok(chapters):
                    self.open_other_chapter(
                        source, entry.get("title", ""), label, cid, page,
                        manga_id=mid, chapters=chapters)

                self.submit(work, on_ok=ok, on_err=lambda e: single())
            return
        self._open_result(entry.get("id"), entry.get("title", ""))

    def _shelf_menu(self, event, entry):
        menu = tk.Menu(self, tearoff=0)
        has_pos = bool(entry.get("last_chapter_id"))
        if has_pos:
            menu.add_command(label="继续阅读",
                             command=lambda: self._open_shelf_entry(entry, True))
        menu.add_command(label="选择章节",
                         command=lambda: self._open_shelf_entry(entry, False))
        menu.add_command(label="从书架移出",
                         command=lambda: self._remove_shelf_entry(entry))
        menu.tk_popup(event.x_root, event.y_root)

    def _shelf_progress(self, source, manga_id, label, chapter_id, page, total):
        if not manga_id:
            return
        key = bookshelf.key_of(source, str(manga_id))
        if bookshelf.get(key):
            bookshelf.update(
                key, last_label=label, last_chapter_id=chapter_id,
                last_page=page, last_total=total, last_time=int(time.time()))

    def _remove_shelf_entry(self, entry):
        if messagebox.askyesno(APP_TITLE, f"从书架移出《{entry.get('title','')}》？"):
            bookshelf.remove(entry.get("key"))
            self._cover_cache.pop(entry.get("key"), None)
            self.refresh_shelf()

    def check_shelf_updates(self):
        entries = bookshelf.load()
        if not entries:
            return
        self.shelf_status.set("检查更新中...")

        def work():
            results = []
            for e in entries:
                try:
                    if str(e.get("source", "")).startswith("MangaDex"):
                        chapters = mangadex.chapters(self.mdx_client, e["id"])
                    else:
                        chapters = self._other_src(e["source"]).chapters(e["id"])
                    results.append((e, len(chapters),
                                    chapters[-1]["label"] if chapters else ""))
                except Exception:
                    results.append((e, int(e.get("chapters") or 0), e.get("last", "")))
            return results

        def ok(rows):
            updated = 0
            for e, count, last in rows:
                has = (count > int(e.get("chapters") or 0)
                       or (last and last != e.get("last")))
                bookshelf.update(e["key"], chapters=max(count, int(e.get("chapters") or 0)),
                                 last=last, has_update=has)
                if has:
                    updated += 1
            self.refresh_shelf()
            messagebox.showinfo(APP_TITLE, f"检查完成：{updated} 本有更新")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    # ---------- history tab ----------
    def _build_history(self):
        root = self.tab_history
        bar = tk.Frame(root, bg="#f3f4f6")
        bar.pack(fill="x", padx=6, pady=6)
        ttk.Button(bar, text="刷新", command=self.refresh_history).pack(side="left")
        ttk.Button(bar, text="继续阅读", command=self.resume_history).pack(side="left", padx=6)
        ttk.Button(bar, text="清空历史", command=self.clear_history).pack(side="left")
        ttk.Label(bar, text="双击继续阅读", foreground="#6b7280").pack(side="left", padx=10)
        self.history_tree = ttk.Treeview(root, columns=("title", "sub", "time"),
                                         show="headings", selectmode="browse")
        self.history_tree.heading("title", text="标题")
        self.history_tree.heading("sub", text="进度")
        self.history_tree.heading("time", text="最近阅读")
        self.history_tree.column("title", width=560)
        self.history_tree.column("sub", width=280)
        self.history_tree.column("time", width=170, anchor="center")
        self.history_tree.pack(fill="both", expand=True, padx=6, pady=4)
        self.history_tree.bind("<Double-1>", lambda e: self.resume_history())
        self.history_items = []
        self.refresh_history()

    def refresh_history(self):
        if not hasattr(self, "history_tree"):
            return
        self.history_tree.delete(*self.history_tree.get_children())
        self.history_items = history.load()
        for it in self.history_items:
            total = it.get("total") or 0
            page = int(it.get("page", 0))
            if total:
                sub = f"{it.get('subtitle') or ''}（{page + 1}/{total} 页）"
            else:
                sub = it.get("subtitle") or ""
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(it.get("time", 0)))
            self.history_tree.insert("", "end", values=(it.get("title", ""), sub, ts))
        if not self.history_items:
            self.status.set("还没有阅读记录：打开书或在线观看后会自动记录")

    def clear_history(self):
        if messagebox.askyesno(APP_TITLE, "清空全部阅读历史？"):
            history.clear()
            self.refresh_history()

    def resume_history(self):
        sel = self.history_tree.selection()
        if not sel:
            return
        idx = self.history_tree.index(sel[0])
        if idx >= len(self.history_items):
            return
        it = self.history_items[idx]
        if it.get("type") == "other":
            name = it.get("source") or "Komiic"
            label = it.get("label") or it.get("subtitle", "")
            cid = it.get("chapter_id")
            page = int(it.get("page", 0))
            mid = it.get("manga_id") or (str(cid).split("|", 1)[0]
                                         if "|" in str(cid) else "")

            def single():
                self.open_other_chapter(name, it.get("title", ""), label,
                                        cid, page)

            if mid:
                def work():
                    return self._other_src(name).chapters(mid)

                def ok(chapters):
                    self.open_other_chapter(
                        name, it.get("title", ""), label, cid, page,
                        manga_id=mid, chapters=chapters)

                self.submit(work, on_ok=ok, on_err=lambda e: single())
            else:
                single()
            return
        if it.get("type") == "mdx":
            label = it.get("label") or it.get("subtitle", "")
            cid = it.get("chapter_id")
            page = int(it.get("page", 0))
            mid = it.get("manga_id")

            def single():
                self.open_mdx_chapter(
                    it.get("title", ""), {"id": cid, "label": label},
                    page, manga_id=mid)

            if mid:
                def work():
                    return mangadex.chapters(self.mdx_client, mid)

                def ok(chapters):
                    self.open_mdx_chapter(
                        it.get("title", ""), {"id": cid, "label": label},
                        page, manga_id=mid, chapters=chapters)

                self.submit(work, on_ok=ok, on_err=lambda e: single())
            else:
                single()
            return
        if it.get("type") in ("online", "novel"):
            self.open_online(it.get("tid"), it.get("title", ""), int(it.get("page", 0)))
            return
        path = Path(it.get("path", ""))
        books = scan_library(Path(self.cfg.get("download_dir")))
        book = next((b for b in books if str(b["path"]) == str(path)), None)
        if not book:
            messagebox.showwarning(APP_TITLE, "找不到这本书（可能已删除）")
            return
        ch = next((c for c in book["chapters"] if c["name"] == it.get("chapter")), None)
        if not ch:
            ch = book["chapters"][0]
        source = LocalSource(ch)
        cidx = book["chapters"].index(ch)
        self.open_local_reader(book, ch, source, cidx, start_page=int(it.get("page", 0)))

    def _on_tab_changed(self, event):
        try:
            idx = self.nb.index(self.nb.select())
        except Exception:
            return
        if idx == 1 and hasattr(self, "fav_results"):
            if not self.fav_results.get_children():
                if self.cfg.get("cookie"):
                    self.refresh_favorites()
                else:
                    self.status.set("先在“设置”里填入 Cookie")
        elif idx == 3:
            self.refresh_shelf()
        elif idx == 4:
            self.refresh_history()

    def _download(self, tid, title, chapter):
        root = Path(self.cfg.get("download_dir"))
        rate = (float(self.cfg.get("rate_min")), float(self.cfg.get("rate_max")))
        pack = bool(self.cfg.get("pack_cbz"))
        keep = bool(self.cfg.get("keep_images"))
        self.status.set(f"下载中：{title}")
        self.show_downloads()
        task = self.downloads.add(f"百合会 · {title}", 1)

        def progress(i, total, msg):
            self.post(lambda: self.status.set(f"{title}：{msg}"))
            self.downloads.update(task["id"], i, total, f"{title}：{msg}")

        def work():
            return download_single(self.client, tid, root, pack, keep, rate,
                                   progress, stop_flag=task["stop"].is_set)

        def ok(res):
            if res.get("cancelled"):
                self.downloads.finish(task["id"], "已取消")
                self.status.set("已取消")
                return
            self.downloads.finish(task["id"], "完成")
            self.log(f"完成：{res['subject']} -> {res['cbz'] or res['folder']}")
            self.status.set("下载完成")
            if res.get("failed"):
                failures = [
                    (res["subject"], str(res["folder"]), page, url,
                     api.BASE + "/", self.client)
                    for page, url, _name in res["failed"]
                ]
                cbz_path = root / (safe_name(res["subject"]) + ".cbz")
                self.downloads.set_failed(
                    task["id"], failures,
                    retry=lambda: self._retry_yamibo_failed(
                        task["id"], res["subject"], res["folder"],
                        cbz_path, failures))
                pages = "、".join(str(x[2]) for x in failures[:20])
                self.log(f"失败页：{pages}")
                messagebox.showwarning(
                    APP_TITLE,
                    f"失败页：{pages}\n\n可在「下载管理」选中任务后点「重试失败页」。")
            self.refresh_library()

        def err(e):
            self.downloads.finish(task["id"], "失败")
            messagebox.showerror(APP_TITLE, f"下载失败：{e}")

        self.submit(work, on_ok=ok, on_err=err)

    def _retry_yamibo_failed(self, tid, subject, folder, cbz_path, failures):
        pack = bool(self.cfg.get("pack_cbz"))
        keep = bool(self.cfg.get("keep_images"))

        def work():
            remaining = []
            for label, dest, page, url, referer, client in failures:
                try:
                    data = client.get_bytes(url, referer=referer)
                    if data and len(data) > 256:
                        Path(dest).mkdir(parents=True, exist_ok=True)
                        (Path(dest) / f"{page:04d}.jpg").write_bytes(data)
                    else:
                        remaining.append((label, dest, page, url, referer, client))
                except Exception:
                    remaining.append((label, dest, page, url, referer, client))
            return remaining

        def ok(remaining):
            if remaining:
                self.downloads.set_failed(
                    tid, remaining,
                    retry=lambda: self._retry_yamibo_failed(
                        tid, subject, folder, cbz_path, remaining))
                messagebox.showwarning(APP_TITLE, f"仍有 {len(remaining)} 页失败")
                return
            if pack:
                try:
                    pack_cbz(Path(folder), Path(cbz_path))
                except Exception as e:  # noqa: BLE001
                    messagebox.showerror(APP_TITLE, f"打包 CBZ 失败：{e}")
                    return
                if not keep:
                    shutil.rmtree(folder, ignore_errors=True)
            self.downloads.finish(tid, "重试完成")
            self.refresh_library()
            messagebox.showinfo(APP_TITLE, "失败页已全部重试成功")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def download_selected(self):
        rows = self._selected_rows()
        for row in rows:
            self._download(row[1], row[0], row[0])

    def download_all(self):
        for iid in self.results.get_children():
            row = self.results.item(iid, "values")
            self._download(row[1], row[0], row[0])

    # ---------- library tab ----------
    def _build_library(self):
        root = self.tab_library
        bar = tk.Frame(root, bg="#f3f4f6")
        bar.pack(fill="x", padx=6, pady=6)
        ttk.Button(bar, text="刷新", command=self.refresh_library).pack(side="left")
        ttk.Button(bar, text="阅读", command=self.read_selected).pack(side="left", padx=6)
        ttk.Button(bar, text="打开目录", command=self.open_library_dir).pack(side="left")
        ttk.Button(bar, text="删除选中",
                   command=self._delete_selected_library).pack(side="left", padx=6)
        ttk.Label(bar, text="双击书或章节开始阅读", foreground="#6b7280").pack(side="left", padx=10)

        self.lib_tree = ttk.Treeview(root, columns=("path",), show="tree headings")
        self.lib_tree.heading("#0", text="书名 / 章节")
        self.lib_tree.heading("path", text="路径")
        self.lib_tree.column("#0", width=520)
        self.lib_tree.column("path", width=420)
        self.lib_tree.pack(fill="both", expand=True, padx=6, pady=4)
        self.lib_tree.bind("<Double-1>", lambda e: self.read_selected())
        self.lib_tree.bind("<Button-3>", self._library_menu)
        self.lib_books = []
        self.refresh_library()

    def refresh_library(self):
        if not hasattr(self, "lib_tree"):
            return
        self.lib_tree.delete(*self.lib_tree.get_children())
        root = Path(self.cfg.get("download_dir"))
        self.lib_books = scan_library(root)
        for book in self.lib_books:
            parent = self.lib_tree.insert("", "end", text=book["name"],
                                          values=(str(book["path"]),), open=False)
            for ch in book["chapters"]:
                self.lib_tree.insert(parent, "end", text=ch["name"],
                                     values=(str(ch["path"]),))

    def delete_library_path(self, path):
        p = Path(path)
        try:
            if p.is_dir():
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()
            self.log(f"已删除：{p}")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"删除失败：{e}")
            return False
        self.refresh_library()
        return True

    def _delete_library_item(self, book, chapter_iid=None):
        if chapter_iid:
            name = self.lib_tree.item(chapter_iid, "text")
            ch = next((c for c in book["chapters"] if c["name"] == name), None)
            if not ch:
                return
            if messagebox.askyesno(APP_TITLE, f"删除章节《{name}》？"):
                self.delete_library_path(ch["path"])
        else:
            if messagebox.askyesno(APP_TITLE, f"删除整本书《{book['name']}》？"):
                self.delete_library_path(book["path"])

    def _delete_selected_library(self):
        sel = self.lib_tree.selection()
        if not sel:
            return
        items = []
        book_paths = set()
        for iid in sel:
            parent = self.lib_tree.parent(iid)
            book = self._book_by_iid(parent or iid)
            if not book:
                continue
            if parent:
                name = self.lib_tree.item(iid, "text")
                ch = next((c for c in book["chapters"] if c["name"] == name),
                          None)
                if ch:
                    items.append((book, ch, ch["path"],
                                  f"{book['name']} / {ch['name']}"))
            else:
                items.append((book, None, book["path"], book["name"]))
                book_paths.add(str(book["path"]))
        # If a whole book is selected, skip its chapters.
        items = [x for x in items
                 if not (x[1] is not None and str(x[0]["path"]) in book_paths)]
        if not items:
            return
        preview = "\n".join(x[3] for x in items[:10])
        if len(items) > 10:
            preview += f"\n… 共 {len(items)} 项"
        if not messagebox.askyesno(APP_TITLE, f"删除选中的 {len(items)} 项？\n\n{preview}"):
            return
        errors = []
        for _book, _ch, path, label in items:
            try:
                p = Path(path)
                if p.is_dir():
                    shutil.rmtree(p)
                elif p.exists():
                    p.unlink()
            except Exception as e:  # noqa: BLE001
                errors.append(f"{label}: {e}")
        self.refresh_library()
        if errors:
            messagebox.showerror(APP_TITLE, "部分删除失败：\n" + "\n".join(errors[:8]))
        else:
            self.status.set(f"已删除 {len(items)} 项")

    def _library_menu(self, event):
        iid = self.lib_tree.identify_row(event.y)
        if not iid:
            return
        self.lib_tree.selection_set(iid)
        parent = self.lib_tree.parent(iid)
        book = self._book_by_iid(parent or iid)
        if not book:
            return
        menu = tk.Menu(self, tearoff=0)
        if parent:
            menu.add_command(label="删除本章",
                             command=lambda: self._delete_library_item(book, iid))
        else:
            menu.add_command(label="删除本书",
                             command=lambda: self._delete_library_item(book, None))
        menu.tk_popup(event.x_root, event.y_root)

    def _selected_chapter(self):
        sel = self.lib_tree.selection()
        if not sel:
            return None, None
        iid = sel[0]
        parent = self.lib_tree.parent(iid)
        if parent:
            book_iid, ch_iid = parent, iid
        else:
            book_iid, ch_iid = iid, self.lib_tree.get_children(iid)[0] if self.lib_tree.get_children(iid) else None
        if not ch_iid:
            return None, None
        book = self._book_by_iid(book_iid)
        ch_name = self.lib_tree.item(ch_iid, "text")
        if not book:
            return None, None
        for ch in book["chapters"]:
            if ch["name"] == ch_name:
                return book, ch
        return book, None

    def _book_by_iid(self, iid):
        idx = self.lib_tree.index(iid)
        return self.lib_books[idx] if 0 <= idx < len(self.lib_books) else None

    def read_selected(self):
        book, ch = self._selected_chapter()
        if not book or not ch:
            return
        source = LocalSource(ch)
        chapters = [c["name"] for c in book["chapters"]]
        start = chapters.index(ch["name"]) if ch["name"] in chapters else 0
        self.open_local_reader(book, ch, source, start)

    def open_local_reader(self, book, ch, source, chapter_index, start_page=None):
        progress = load_progress()
        key = str(book["path"])
        if start_page is None:
            start_page = 0
            if progress.get(key, {}).get("chapter") == ch["name"]:
                start_page = int(progress.get(key, {}).get("page", 0))

        state = {"ch": ch, "total": len(source)}

        def on_progress(page):
            cur = state["ch"]
            data = load_progress()
            data[key] = {"chapter": cur["name"], "page": page}
            save_progress(data)
            history.upsert({
                "key": f"local:{key}:{cur['name']}", "type": "local",
                "path": key, "chapter": cur["name"],
                "title": book["name"], "subtitle": cur["name"],
                "page": page, "total": state["total"],
            })

        history.upsert({
            "key": f"local:{key}:{ch['name']}", "type": "local",
            "path": key, "chapter": ch["name"],
            "title": book["name"], "subtitle": ch["name"],
            "page": start_page, "total": len(source),
        })

        def on_chapter(idx):
            state["ch"] = book["chapters"][idx]
            src = self._switch_chapter(book, idx)
            state["total"] = len(src)
            history.upsert({
                "key": f"local:{key}:{state['ch']['name']}", "type": "local",
                "path": key, "chapter": state["ch"]["name"],
                "title": book["name"], "subtitle": state["ch"]["name"],
                "page": 0, "total": state["total"],
            })
            return src

        return ReaderWindow(self, f"{book['name']} · {ch['name']}",
                            [c["name"] for c in book["chapters"]],
                            source, start_page, on_progress,
                            on_chapter=on_chapter,
                            on_delete=lambda: self.delete_library_path(book["path"]))

    def _switch_chapter(self, book, idx):
        ch = book["chapters"][idx]
        return LocalSource(ch)

    def open_library_dir(self):
        import os
        d = Path(self.cfg.get("download_dir"))
        d.mkdir(parents=True, exist_ok=True)
        os.startfile(str(d))

    # ---------- settings tab ----------
    def _build_settings(self):
        outer = tk.Frame(self.tab_settings, bg="#f3f4f6")
        outer.pack(fill="both", expand=True)
        canvas = tk.Canvas(outer, bg="#f3f4f6", highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        root = tk.Frame(canvas, bg="#f3f4f6")
        win = canvas.create_window((0, 0), window=root, anchor="nw")
        root.bind("<Configure>",
                  lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfigure(win, width=e.width))

        def _wheel(event):
            canvas.yview_scroll(int(-event.delta / 120), "units")

        canvas.bind("<MouseWheel>", _wheel)
        root.bind("<MouseWheel>", _wheel)
        pad = {"padx": 10, "pady": 6}
        tk.Label(root, text="百合会 Cookie（必须，登录后从浏览器复制）", bg="#f3f4f6",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", **pad)
        self.cookie_text = tk.Text(root, height=5, font=("Consolas", 9))
        self.cookie_text.pack(fill="x", **pad)
        self.cookie_text.insert("1.0", self.cfg.get("cookie") or "")

        tk.Label(root, text="提示：浏览器登录 bbs.yamibo.com 后，按 F12 → Network → 任意请求 → "
                            "复制 Cookie 请求头整段粘贴到上面。", bg="#f3f4f6",
                 fg="#6b7280", wraplength=900, justify="left").pack(anchor="w", padx=10)

        tk.Label(root, text="或者直接用账号密码登录（推荐，不用复制 Cookie）", bg="#f3f4f6",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", padx=10, pady=(14, 4))
        login_row = tk.Frame(root, bg="#f3f4f6")
        login_row.pack(fill="x", padx=10, pady=4)
        tk.Label(login_row, text="账号：", bg="#f3f4f6").pack(side="left")
        self.login_user = ttk.Entry(login_row, width=22)
        self.login_user.insert(0, self.cfg.get("username") or "")
        self.login_user.pack(side="left")
        tk.Label(login_row, text="  密码：", bg="#f3f4f6").pack(side="left")
        self.login_pass = ttk.Entry(login_row, width=22, show="*")
        self.login_pass.pack(side="left")
        ttk.Button(login_row, text="登录并保存", command=self.do_login).pack(side="left", padx=8)
        ttk.Button(login_row, text="重新获取 Cookie", command=self.do_refresh_cookie).pack(side="left", padx=4)
        ttk.Button(login_row, text="重置拷贝漫画指纹", command=self.do_reset_copy_fingerprint).pack(side="left", padx=4)
        tk.Label(root, text="如果账号设置了安全提问，请改用上面的 Cookie 方式。",
                 bg="#f3f4f6", fg="#6b7280").pack(anchor="w", padx=10)

        row = tk.Frame(root, bg="#f3f4f6")
        row.pack(fill="x", padx=10, pady=6)
        tk.Label(row, text="代理（可选，如 http://127.0.0.1:10808）：", bg="#f3f4f6").pack(side="left")
        self.proxy_entry = ttk.Entry(row, width=36)
        self.proxy_entry.insert(0, self.cfg.get("proxy") or "")
        self.proxy_entry.pack(side="left", padx=6)

        row2 = tk.Frame(root, bg="#f3f4f6")
        row2.pack(fill="x", padx=10, pady=6)
        tk.Label(row2, text="下载目录：", bg="#f3f4f6").pack(side="left")
        self.dir_entry = ttk.Entry(row2, width=60)
        self.dir_entry.insert(0, self.cfg.get("download_dir") or "")
        self.dir_entry.pack(side="left", padx=6)
        ttk.Button(row2, text="选择", command=self._choose_dir).pack(side="left")

        row3 = tk.Frame(root, bg="#f3f4f6")
        row3.pack(fill="x", padx=10, pady=6)
        self.pack_cbz = tk.BooleanVar(value=bool(self.cfg.get("pack_cbz")))
        self.keep_images = tk.BooleanVar(value=bool(self.cfg.get("keep_images")))
        ttk.Checkbutton(row3, text="下载后打包 CBZ", variable=self.pack_cbz).pack(side="left")
        ttk.Checkbutton(row3, text="保留原图", variable=self.keep_images).pack(side="left", padx=12)

        row4 = tk.Frame(root, bg="#f3f4f6")
        row4.pack(fill="x", padx=10, pady=6)
        tk.Label(row4, text="图片间隔（秒）：", bg="#f3f4f6").pack(side="left")
        self.rate_min = ttk.Entry(row4, width=6)
        self.rate_min.insert(0, str(self.cfg.get("rate_min")))
        self.rate_min.pack(side="left")
        tk.Label(row4, text=" ~ ", bg="#f3f4f6").pack(side="left")
        self.rate_max = ttk.Entry(row4, width=6)
        self.rate_max.insert(0, str(self.cfg.get("rate_max")))
        self.rate_max.pack(side="left")

        row4b = tk.Frame(root, bg="#f3f4f6")
        row4b.pack(fill="x", padx=10, pady=6)
        tk.Label(row4b, text="漫画预加载页数（1-10）：", bg="#f3f4f6").pack(side="left")
        self.prefetch_var = tk.StringVar(
            value=str(self.cfg.get("prefetch_pages") or 10))
        ttk.Combobox(row4b, textvariable=self.prefetch_var, state="readonly",
                     width=5, values=[str(i) for i in range(1, 11)]).pack(
            side="left", padx=6)
        tk.Label(row4b, text="重开漫画窗口生效", bg="#f3f4f6",
                 fg="#6b7280").pack(side="left", padx=6)

        ttk.Button(root, text="保存设置", command=self.save_settings).pack(anchor="w", padx=10, pady=12)

        key_row = tk.Frame(root, bg="#f3f4f6")
        key_row.pack(fill="x", padx=10, pady=4)
        tk.Label(key_row, text="小说翻章快捷键：上一章", bg="#f3f4f6").pack(side="left")
        key_values = ["Left", "Right", "Up", "Down", "Prior", "Next",
                      "a", "d", "z", "x", "bracketleft", "bracketright"]
        self.novel_prev_var = tk.StringVar(value=self.cfg.get("novel_prev_key") or "Left")
        self.novel_prev_box = ttk.Combobox(key_row, textvariable=self.novel_prev_var,
                                           values=key_values, state="readonly", width=12)
        self.novel_prev_box.pack(side="left", padx=4)
        tk.Label(key_row, text="下一章", bg="#f3f4f6").pack(side="left", padx=(12, 0))
        self.novel_next_var = tk.StringVar(value=self.cfg.get("novel_next_key") or "Right")
        self.novel_next_box = ttk.Combobox(key_row, textvariable=self.novel_next_var,
                                           values=key_values, state="readonly", width=12)
        self.novel_next_box.pack(side="left", padx=4)
        ttk.Button(key_row, text="保存快捷键", command=self.save_novel_keys).pack(side="left", padx=8)
        tk.Label(root, text="修改后重开小说窗口生效；←/→ 默认是上一章/下一章。",
                 bg="#f3f4f6", fg="#6b7280").pack(anchor="w", padx=10)

        manga_key_row = tk.Frame(root, bg="#f3f4f6")
        manga_key_row.pack(fill="x", padx=10, pady=4)
        tk.Label(manga_key_row, text="漫画翻章快捷键：上一章", bg="#f3f4f6").pack(side="left")
        manga_values = ["Control-Left", "Control-Right", "Prior", "Next",
                        "bracketleft", "bracketright", "comma", "period", "z", "x"]
        self.manga_prev_var = tk.StringVar(
            value=self.cfg.get("manga_prev_key") or "Control-Left")
        self.manga_prev_box = ttk.Combobox(
            manga_key_row, textvariable=self.manga_prev_var,
            values=manga_values, state="readonly", width=14)
        self.manga_prev_box.pack(side="left", padx=4)
        tk.Label(manga_key_row, text="下一章", bg="#f3f4f6").pack(side="left", padx=(12, 0))
        self.manga_next_var = tk.StringVar(
            value=self.cfg.get("manga_next_key") or "Control-Right")
        self.manga_next_box = ttk.Combobox(
            manga_key_row, textvariable=self.manga_next_var,
            values=manga_values, state="readonly", width=14)
        self.manga_next_box.pack(side="left", padx=4)
        ttk.Button(manga_key_row, text="保存快捷键",
                   command=self.save_manga_keys).pack(side="left", padx=8)
        tk.Label(root, text="漫画阅读器默认 Ctrl+← / Ctrl+→ 切上一章/下一章。",
                 bg="#f3f4f6", fg="#6b7280").pack(anchor="w", padx=10)

        upd_row = tk.Frame(root, bg="#f3f4f6")
        upd_row.pack(fill="x", padx=10, pady=6)
        tk.Label(upd_row, text="更新地址（GitHub API 或 version.json）：", bg="#f3f4f6").pack(side="left")
        self.update_entry = ttk.Entry(upd_row)
        self.update_entry.insert(0, self.cfg.get("update_url") or "")
        self.update_entry.pack(side="left", padx=4, fill="x", expand=True)

        upd_btns = tk.Frame(root, bg="#f3f4f6")
        upd_btns.pack(fill="x", padx=10, pady=(0, 4))
        ttk.Button(upd_btns, text="检查更新",
                   command=self.check_update).pack(side="left")
        self.update_btn = ttk.Button(upd_btns, text="立即更新",
                                     command=self.do_update, state="disabled")
        self.update_btn.pack(side="left", padx=6)
        self.update_status = tk.StringVar(value="")
        tk.Label(upd_btns, textvariable=self.update_status, bg="#f3f4f6",
                 fg="#6b7280").pack(side="left", padx=10)

        self.update_progress = ttk.Progressbar(root, mode="determinate",
                                               maximum=100)
        self.update_percent = tk.StringVar(value="")
        tk.Label(root, text="GitHub：填 https://api.github.com/repos/用户名/仓库/releases/latest "
                            "（发 Release 即自动发现，不用改 version）；"
                            "其他托管：填 version.json 地址。",
                 bg="#f3f4f6", fg="#9ca3af", wraplength=1100,
                 justify="left").pack(anchor="w", padx=10)

    def _set_download_progress(self, done, total):
        if total:
            pct = max(0, min(100, done * 100.0 / total))
            self.update_progress.configure(value=pct)
            self.update_status.set(f"下载中 {pct:.0f}%（{done / 1048576:.1f}/{total / 1048576:.1f} MB）")
        else:
            self.update_status.set(f"下载中 {done / 1048576:.1f} MB")

    def check_update(self):
        url = self.update_entry.get().strip()
        if not url:
            messagebox.showwarning(APP_TITLE, "请先填写更新地址（version.json）")
            return
        self.cfg.set("update_url", url)
        self.cfg.save()
        self.update_status.set("检查更新中...")

        def work():
            return updater.fetch_manifest(url)

        def ok(manifest):
            self._pending_update = manifest
            if updater.is_newer(manifest.get("version", ""), APP_VERSION):
                self.update_btn.configure(state="normal")
                self.update_status.set(f"发现新版本 {manifest['version']}")
                notes = manifest.get("notes") or ""
                messagebox.showinfo(
                    APP_TITLE,
                    f"当前版本：{APP_VERSION}\n最新版本：{manifest['version']}\n\n{notes}")
            else:
                self.update_btn.configure(state="disabled")
                self.update_status.set(f"已是最新版本（{APP_VERSION}）")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def do_update(self):
        manifest = getattr(self, "_pending_update", None)
        if not manifest:
            return
        if not messagebox.askyesno(
                APP_TITLE,
                f"下载并安装 {manifest['version']}？\n软件会退出并自动替换、重启。"):
            return
        self.update_status.set("下载更新包...")
        self.update_progress.configure(value=0)
        self.update_progress.pack(fill="x", padx=10, pady=(0, 2))
        self.update_btn.configure(state="disabled")

        def on_progress(done, total):
            self.post(lambda: self._set_download_progress(done, total))

        def work():
            return updater.download(manifest["url"], progress=on_progress)

        def ok(path):
            self.update_progress.configure(value=100)
            self.update_status.set("下载完成，准备替换...")
            try:
                updater.check_zip(path)
                self.update_status.set("准备替换并重启...")
                updater.apply_update(path)
                self.cfg.save()
                os._exit(0)
            except Exception as e:  # noqa: BLE001
                updater._log(f"update failed: {type(e).__name__}: {e}")
                messagebox.showerror(
                    APP_TITLE,
                    f"更新失败：{e}\n\n更新包：{path}\n"
                    "可手动解压覆盖，或查看 %APPDATA%\\YamiboReader\\update-log.txt")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def save_manga_keys(self):
        prev_key = self.manga_prev_var.get()
        next_key = self.manga_next_var.get()
        if prev_key == next_key:
            messagebox.showwarning(APP_TITLE, "上一章和下一章不能绑定同一个键")
            return
        self.cfg.set("manga_prev_key", prev_key)
        self.cfg.set("manga_next_key", next_key)
        self.cfg.save()
        self.status.set(f"漫画快捷键已保存：{prev_key} / {next_key}")
        messagebox.showinfo(APP_TITLE, "快捷键已保存，重开漫画窗口生效")

    def save_novel_keys(self):
        prev_key = self.novel_prev_var.get()
        next_key = self.novel_next_var.get()
        if prev_key == next_key:
            messagebox.showwarning(APP_TITLE, "上一章和下一章不能绑定同一个键")
            return
        self.cfg.set("novel_prev_key", prev_key)
        self.cfg.set("novel_next_key", next_key)
        self.cfg.save()
        self.status.set(f"小说快捷键已保存：{prev_key} / {next_key}")
        messagebox.showinfo(APP_TITLE, "快捷键已保存，重开小说窗口生效")

    def do_login(self):
        username = self.login_user.get().strip()
        password = self.login_pass.get()
        if not username or not password:
            messagebox.showwarning(APP_TITLE, "请输入账号和密码")
            return
        self.status.set("登录中...")

        def work():
            client = Client(proxy=self.cfg.get("proxy"), timeout=30)
            return api.login(client, username, password)

        def ok(header):
            self.cfg.set("cookie", header)
            self.cfg.set("username", username)
            self.cfg.save()
            self.client = self._make_client()
            self.cookie_text.delete("1.0", "end")
            self.cookie_text.insert("1.0", header)
            self.login_pass.delete(0, "end")
            self.status.set("登录成功")
            messagebox.showinfo(APP_TITLE, "登录成功，已保存 Cookie")
            self.refresh_favorites()

        def err(e):
            self.status.set("登录失败")
            messagebox.showerror(APP_TITLE, str(e))

        self.submit(work, on_ok=ok, on_err=err)

    def do_reset_copy_fingerprint(self):
        if not messagebox.askyesno(
                APP_TITLE, "重新生成拷贝漫画设备指纹？\n（被风控提示 code 210 时可点这个）"):
            return
        info = self.copy_src.reset()
        self.status.set(f"已重置拷贝漫画指纹：{info}")
        messagebox.showinfo(
            APP_TITLE,
            f"已重新生成设备指纹：\n{info}\n\n再试一次搜索/打开章节。")

    def _find_cookie_script(self):
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        candidates = [
            Path(sys.executable).parent / "get-cookie.ps1",
            base / "get-cookie.ps1",
            Path(__file__).resolve().parent.parent / "get-cookie.ps1",
        ]
        for p in candidates:
            if p.exists():
                return p
        return None

    def do_refresh_cookie(self):
        if not messagebox.askyesno(
                APP_TITLE, "将短暂关闭 Edge 并重新读取 Cookie，继续吗？\n（标签页会自动恢复）"):
            return
        script = self._find_cookie_script()
        if not script:
            messagebox.showinfo(
                APP_TITLE,
                "没有找到 get-cookie.ps1。\n请在浏览器 F12 → Network 复制 Cookie 粘贴到上方。")
            return
        self.status.set("正在获取 Cookie（会短暂关闭 Edge）...")

        def work():
            import subprocess
            p = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(script), "-NoPause"],
                capture_output=True, text=True, timeout=240,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return p.returncode, (p.stdout or "")[-800:], (p.stderr or "")[-800:]

        def ok(res):
            code, out, err = res
            self.cfg.load()
            self.client = self._make_client()
            cookie = self.cfg.get("cookie") or ""
            self.cookie_text.delete("1.0", "end")
            self.cookie_text.insert("1.0", cookie)
            if code == 0 and cookie:
                self.status.set("Cookie 已更新")
                messagebox.showinfo(APP_TITLE, "Cookie 已更新")
                self.refresh_favorites()
            else:
                self.status.set("获取 Cookie 失败")
                messagebox.showerror(
                    APP_TITLE, f"获取 Cookie 失败（{code}）\n{(err or out)[-400:]}")

        self.submit(work, on_ok=ok, on_err=self._on_net_err)

    def _choose_dir(self):
        d = filedialog.askdirectory(initialdir=self.dir_entry.get() or str(Path.home()))
        if d:
            self.dir_entry.delete(0, "end")
            self.dir_entry.insert(0, d)

    def save_settings(self):
        self.cfg.set("cookie", self.cookie_text.get("1.0", "end").strip())
        self.cfg.set("proxy", self.proxy_entry.get().strip())
        self.cfg.set("download_dir", self.dir_entry.get().strip())
        self.cfg.set("pack_cbz", bool(self.pack_cbz.get()))
        self.cfg.set("keep_images", bool(self.keep_images.get()))
        try:
            self.cfg.set("rate_min", float(self.rate_min.get()))
            self.cfg.set("rate_max", float(self.rate_max.get()))
        except ValueError:
            pass
        try:
            self.cfg.set("prefetch_pages", max(1, min(10, int(self.prefetch_var.get()))))
        except (ValueError, AttributeError):
            pass
        self.cfg.save()
        self.client = self._make_client()
        self.refresh_library()
        self.status.set("设置已保存")
        messagebox.showinfo(APP_TITLE, "设置已保存")

    def _on_close(self):
        self.cfg.save()
        self.destroy()


def format_book_text(info, tid, chapters):
    lines = [
        info.get("subject", ""),
        f"作者：{info.get('author') or '未知'}",
        f"来源：{api.thread_url(tid)}",
        f"导出：{time.strftime('%Y-%m-%d %H:%M')}",
        "",
        "目录",
        "-" * 40,
    ]
    for i, ch in enumerate(chapters, 1):
        lines.append(f"{i:>3}. {ch['title']}")
    lines.append("")
    sep = "=" * 60
    for ch in chapters:
        lines += [sep, ch["title"], sep, "", ch.get("text") or "", ""]
    return "\n".join(lines)


class ChapterPicker(tk.Toplevel):
    def __init__(self, app, title, chapters, on_pick, multi=False,
                 on_multi=None):
        super().__init__(app)
        self.app = app
        self.chapters = chapters
        self.on_pick = on_pick
        self.on_multi = on_multi
        self.title(title)
        self.geometry("620x640")
        self.configure(bg="#f9fafb")
        tk.Label(self, text=title, bg="#0f766e", fg="white",
                 font=("Microsoft YaHei UI", 11, "bold"), anchor="w",
                 padx=10, pady=6).pack(fill="x")
        body = tk.Frame(self, bg="#f9fafb")
        body.pack(fill="both", expand=True, padx=8, pady=6)
        sb = ttk.Scrollbar(body)
        sb.pack(side="right", fill="y")
        self.listbox = tk.Listbox(
            body, font=("Microsoft YaHei UI", 10), exportselection=False,
            selectmode="extended" if multi else "browse", yscrollcommand=sb.set)
        sb.config(command=self.listbox.yview)
        self.listbox.pack(fill="both", expand=True)
        for ch in chapters:
            self.listbox.insert("end", ch["label"])
        self.listbox.bind("<Double-1>", lambda e: self._open())
        self.listbox.bind("<Return>", lambda e: self._open())
        row = tk.Frame(self, bg="#f9fafb")
        row.pack(fill="x", padx=8, pady=6)
        ttk.Button(row, text="打开", command=self._open).pack(side="left")
        if multi and on_multi is not None:
            ttk.Button(row, text="下载选中章节",
                       command=self._open_multi).pack(side="left", padx=6)
        ttk.Button(row, text="关闭", command=self.destroy).pack(side="left", padx=6)
        if chapters:
            self.listbox.selection_set(0)

    def _open(self):
        sel = self.listbox.curselection()
        if not sel:
            return
        ch = self.chapters[sel[0]]
        self.destroy()
        self.on_pick(ch)

    def _open_multi(self):
        sel = self.listbox.curselection()
        if not sel or self.on_multi is None:
            return
        picked = [self.chapters[i] for i in sel]
        self.destroy()
        self.on_multi(picked)


class TextWindow(tk.Toplevel):
    """Simple text reader for novel threads."""

    def __init__(self, app, title, text):
        super().__init__(app)
        self.app = app
        self.title(title)
        self.geometry("900x800")
        self.configure(bg="#f9fafb")
        self.font_size = 12

        bar = tk.Frame(self, bg="#1f2937")
        bar.pack(fill="x")
        ttk.Button(bar, text="A-", command=lambda: self.zoom(-1)).pack(side="left", padx=4, pady=4)
        ttk.Button(bar, text="A+", command=lambda: self.zoom(1)).pack(side="left", padx=4)
        ttk.Button(bar, text="复制全文", command=self.copy_all).pack(side="left", padx=8)
        ttk.Button(bar, text="关闭", command=self.destroy).pack(side="right", padx=6)

        body = tk.Frame(self, bg="#f9fafb")
        body.pack(fill="both", expand=True)
        sb = ttk.Scrollbar(body)
        sb.pack(side="right", fill="y")
        self.text_widget = tk.Text(
            body, wrap="word", font=("Microsoft YaHei UI", self.font_size),
            bg="#fffef8", fg="#1f2937", padx=18, pady=14,
            yscrollcommand=sb.set, spacing1=2, spacing3=4,
        )
        sb.config(command=self.text_widget.yview)
        self.text_widget.pack(fill="both", expand=True)
        self.text_widget.insert("1.0", text)
        self.text_widget.configure(state="disabled")
        self.bind("<Control-MouseWheel>", self._wheel)
        self.bind("<Escape>", lambda e: self.destroy())

    def zoom(self, delta):
        self.font_size = max(9, min(28, self.font_size + delta))
        self.text_widget.configure(font=("Microsoft YaHei UI", self.font_size))

    def _wheel(self, event):
        self.zoom(1 if event.delta > 0 else -1)

    def copy_all(self):
        self.clipboard_clear()
        self.clipboard_append(self.text_widget.get("1.0", "end-1c"))


class NovelWindow(tk.Toplevel):
    """Chapter list + text view for novel threads (lazy-loads chapter text)."""

    def __init__(self, app, title, chapters, start_index=0, on_chapter=None, tid=None):
        super().__init__(app)
        self.app = app
        self.chapters = chapters
        self.on_chapter = on_chapter
        self.tid = tid
        self.current = -1
        self.font_size = 12
        self.title(title)
        self.geometry("1050x820")
        self.configure(bg="#f9fafb")

        bar = tk.Frame(self, bg="#1f2937")
        bar.pack(fill="x")
        ttk.Button(bar, text="A-", command=lambda: self.zoom(-1)).pack(side="left", padx=4, pady=4)
        ttk.Button(bar, text="A+", command=lambda: self.zoom(1)).pack(side="left", padx=4)
        ttk.Button(bar, text="复制本章", command=self.copy_chapter).pack(side="left", padx=8)
        ttk.Button(bar, text="上一章", command=lambda: self.select(self.current - 1)).pack(side="left", padx=2)
        ttk.Button(bar, text="下一章", command=lambda: self.select(self.current + 1)).pack(side="left", padx=2)
        self.mode_var = tk.StringVar(value="小说")
        ttk.Combobox(bar, textvariable=self.mode_var, state="readonly", width=9,
                     values=["小说", "漫画", "普通帖子", "自动"]).pack(
            side="left", padx=4)
        ttk.Button(bar, text="切换识别",
                   command=self.switch_recognition).pack(side="left", padx=4)
        self.dir_btn = ttk.Button(bar, text="隐藏目录", command=self.toggle_chapters)
        self.dir_btn.pack(side="left", padx=4)
        ttk.Button(bar, text="关闭", command=self.destroy).pack(side="right", padx=6)
        self.where = tk.StringVar(value="")
        tk.Label(bar, textvariable=self.where, bg="#1f2937", fg="#d1d5db").pack(side="right", padx=10)

        self.paned = ttk.PanedWindow(self, orient="horizontal")
        self.paned.pack(fill="both", expand=True)
        self.left_pane = tk.Frame(self.paned, bg="#f3f4f6")
        self.paned.add(self.left_pane, weight=0)
        self.left_pane.pack_propagate(False)
        self.listbox = tk.Listbox(self.left_pane, activestyle="none", exportselection=False,
                                  bg="#f3f4f6", fg="#111827", bd=0,
                                  font=("Microsoft YaHei UI", 10))
        lsb = ttk.Scrollbar(self.left_pane, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=lsb.set)
        lsb.pack(side="right", fill="y")
        self.listbox.pack(side="left", fill="both", expand=True)
        for ch in chapters:
            self.listbox.insert("end", ch["title"])
        self.chapters_visible = True

        right = tk.Frame(self.paned, bg="#f9fafb")
        self.paned.add(right, weight=1)
        tsb = ttk.Scrollbar(right)
        tsb.pack(side="right", fill="y")
        self.text_widget = tk.Text(
            right, wrap="word", font=("Microsoft YaHei UI", self.font_size),
            bg="#fffef8", fg="#1f2937", padx=18, pady=14,
            yscrollcommand=tsb.set, spacing1=2, spacing3=4,
        )
        tsb.config(command=self.text_widget.yview)
        self.text_widget.pack(fill="both", expand=True)
        self.text_widget.configure(state="disabled")
        self.text_widget.bind("<Up>", lambda e: self._scroll_lines(-1))
        self.text_widget.bind("<Down>", lambda e: self._scroll_lines(1))
        self.text_widget.bind("<Prior>", lambda e: self._scroll_pages(-1))
        self.text_widget.bind("<Next>", lambda e: self._scroll_pages(1))
        self.text_widget.bind("<Home>", lambda e: self._scroll_home())
        self.text_widget.bind("<End>", lambda e: self._scroll_end())

        self.after(80, self._init_sash)
        self.listbox.bind("<<ListboxSelect>>", self._on_select)
        self.bind("<Control-MouseWheel>", self._wheel)
        self.bind("<Escape>", lambda e: self.destroy())
        cfg = getattr(self.app, "cfg", None)
        prev_key = (cfg.get("novel_prev_key") if cfg else None) or "Left"
        next_key = (cfg.get("novel_next_key") if cfg else None) or "Right"
        if prev_key:
            self.bind("<" + prev_key + ">", lambda e: self._chapter_key(-1))
        if next_key:
            self.bind("<" + next_key + ">", lambda e: self._chapter_key(1))
        self.select(start_index)

    def _chapter_key(self, delta):
        if self.focus_get() is self.listbox:
            return None
        self.select(self.current + delta)
        return "break"

    def switch_recognition(self):
        if not getattr(self, "tid", None):
            messagebox.showwarning(APP_TITLE, "这个窗口没有帖子 ID，无法切换")
            return
        mode = self.mode_var.get()
        title = self.title()
        tid = self.tid
        self.destroy()
        self.app.open_thread_mode(tid, title, mode)

    def _init_sash(self):
        try:
            self._saved_sash = 260
            self.paned.sashpos(0, 260)
        except Exception:
            pass

    def toggle_chapters(self):
        if self.chapters_visible:
            try:
                self._saved_sash = self.paned.sashpos(0)
            except Exception:
                self._saved_sash = 260
            try:
                self.paned.forget(self.left_pane)
            except Exception:
                pass
            self.chapters_visible = False
            self.dir_btn.configure(text="显示目录")
        else:
            try:
                self.paned.insert(0, self.left_pane, weight=0)
            except Exception:
                pass
            self.chapters_visible = True
            self.dir_btn.configure(text="隐藏目录")
            pos = getattr(self, "_saved_sash", 260) or 260
            self.after(50, lambda: self._restore_sash(pos))

    def _restore_sash(self, pos):
        try:
            self.paned.sashpos(0, pos)
        except Exception:
            pass

    def _scroll_lines(self, n):
        self.text_widget.yview_scroll(n, "units")
        return "break"

    def _scroll_pages(self, n):
        self.text_widget.yview_scroll(n, "pages")
        return "break"

    def _scroll_home(self):
        self.text_widget.yview_moveto(0)
        return "break"

    def _scroll_end(self):
        self.text_widget.yview_moveto(1)
        return "break"

    def select(self, idx):
        if not self.chapters:
            return
        idx = max(0, min(int(idx), len(self.chapters) - 1))
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(idx)
        self.listbox.activate(idx)
        self.listbox.see(idx)
        self._show(idx)

    def _on_select(self, event=None):
        sel = self.listbox.curselection()
        if sel:
            self._show(sel[0])

    def _show(self, idx):
        self.current = idx
        ch = self.chapters[idx]
        self.text_widget.configure(state="normal")
        self.text_widget.delete("1.0", "end")
        text = ch.get("text")
        if text is None and self.tid:
            self.text_widget.insert("1.0", f"{ch['title']}\n\n加载中...")
            self.text_widget.configure(state="disabled")
            self.where.set(f"{idx + 1}/{len(self.chapters)}")

            def work():
                return api.fetch_post_text(self.app.client, self.tid, ch["pid"])

            def ok(body):
                ch["text"] = body
                if self.current == idx:
                    self._show(idx)

            def err(e):
                ch["text"] = f"加载失败：{e}"
                if self.current == idx:
                    self._show(idx)

            self.app.submit(work, on_ok=ok, on_err=err)
        else:
            self.text_widget.insert("1.0", f"{ch['title']}\n\n{text or ''}")
            self.text_widget.configure(state="disabled")
            self.text_widget.yview_moveto(0)
            self.where.set(f"{idx + 1}/{len(self.chapters)}")
        if self.on_chapter:
            self.on_chapter(idx)
        try:
            self.text_widget.focus_set()
        except Exception:
            pass

    def zoom(self, delta):
        self.font_size = max(9, min(28, self.font_size + delta))
        self.text_widget.configure(font=("Microsoft YaHei UI", self.font_size))

    def _wheel(self, event):
        self.zoom(1 if event.delta > 0 else -1)

    def copy_chapter(self):
        self.clipboard_clear()
        self.clipboard_append(self.text_widget.get("1.0", "end-1c"))




class ForumPicker(tk.Toplevel):
    """Forum / sub-forum picker for Yamibo."""

    def __init__(self, app, forums, on_pick):
        super().__init__(app)
        self.app = app
        self.on_pick = on_pick
        self.title("百合会论坛板块")
        self.geometry("540x660")
        self.configure(bg="#f3f4f6")
        bar = tk.Frame(self, bg="#f3f4f6")
        bar.pack(fill="x", padx=8, pady=6)
        ttk.Button(bar, text="打开板块", command=self._open).pack(side="left")
        ttk.Button(bar, text="取消", command=self.destroy).pack(side="left", padx=6)
        tk.Label(bar, text="双击板块/子版块打开", bg="#f3f4f6",
                 fg="#6b7280").pack(side="left", padx=10)
        self.tree = ttk.Treeview(self, columns=("fid",), show="tree headings")
        self.tree.heading("#0", text="板块")
        self.tree.heading("fid", text="FID")
        self.tree.column("#0", width=380)
        self.tree.column("fid", width=80, anchor="center")
        self.tree.pack(fill="both", expand=True, padx=8, pady=4)
        for f in forums:
            node = self.tree.insert("", "end", text=f["name"],
                                    values=(f["fid"],), open=True)
            for s in f.get("subs") or []:
                self.tree.insert(node, "end", text="  " + s["name"],
                                 values=(s["fid"],))
        self.tree.bind("<Double-1>", lambda e: self._open())

    def _open(self):
        sel = self.tree.selection()
        if not sel:
            return
        fid = self.tree.item(sel[0], "values")[0]
        name = self.tree.item(sel[0], "text").strip()
        self.destroy()
        self.on_pick(fid, name)


class PostWindow(tk.Toplevel):
    """Ordinary forum post: first post + images + replies."""

    def __init__(self, app, tid, title):
        super().__init__(app)
        self.app = app
        self.tid = str(tid)
        self.title(title)
        self.geometry("1120x880")
        self.configure(bg="#f9fafb")
        bar = tk.Frame(self, bg="#1f2937")
        bar.pack(fill="x")
        tk.Label(bar, text="普通帖子", bg="#1f2937", fg="#d1d5db").pack(
            side="left", padx=8, pady=4)
        self.mode_var = tk.StringVar(value="普通帖子")
        ttk.Combobox(bar, textvariable=self.mode_var, state="readonly", width=9,
                     values=["普通帖子", "漫画", "小说", "自动"]).pack(
            side="left", padx=4)
        ttk.Button(bar, text="切换识别", command=self._switch).pack(
            side="left", padx=4)
        ttk.Button(bar, text="刷新", command=self.load).pack(side="left", padx=4)
        ttk.Button(bar, text="关闭", command=self.destroy).pack(
            side="right", padx=6)
        self.status = tk.StringVar(value="加载中...")
        tk.Label(bar, textvariable=self.status, bg="#1f2937",
                 fg="#9ca3af").pack(side="left", padx=10)

        body = tk.Frame(self, bg="#f9fafb")
        body.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(body, bg="#f9fafb", highlightthickness=0)
        sb = ttk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg="#f9fafb")
        self.canvas.create_window((0, 0), window=self.inner, anchor="nw", width=1040)
        self.inner.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.photos = []
        self.load()

    def load(self):
        self.status.set("加载帖子...")

        def work():
            info = api.thread_info(self.app.client, self.tid)
            posts = api.thread_posts(self.app.client, self.tid)
            return info, posts

        def ok(res):
            self._render(*res)

        def err(e):
            self.status.set(f"加载失败：{e}")

        self.app.submit(work, on_ok=ok, on_err=err)

    def _clear(self):
        for w in self.inner.winfo_children():
            w.destroy()
        self.photos = []

    def _render(self, info, posts):
        self._clear()
        subject = info.get("subject") or self.title()
        tk.Label(self.inner, text=subject,
                 font=("Microsoft YaHei UI", 13, "bold"), bg="#f9fafb",
                 wraplength=1000, justify="left").pack(
            anchor="w", padx=10, pady=(10, 4))
        first = posts[0] if posts else {}
        meta = " · ".join(x for x in (first.get("author") or "",
                                      first.get("dateline") or "") if x)
        if meta:
            tk.Label(self.inner, text=meta, fg="#6b7280", bg="#f9fafb").pack(
                anchor="w", padx=10)
        self._add_text(first.get("text") or info.get("content") or "")
        images = info.get("images") or []
        if images:
            gallery = tk.Frame(self.inner, bg="#f9fafb")
            gallery.pack(fill="x", padx=10, pady=6)
            for i, url in enumerate(images[:20]):
                lbl = tk.Label(gallery, text="图片", bg="#e5e7eb",
                               width=24, height=14)
                lbl.grid(row=i // 6, column=i % 6, padx=4, pady=4)
                self._load_thumb(lbl, url)
        for idx, p in enumerate(posts[1:], 2):
            tk.Label(self.inner,
                     text=f"—— 第{idx}楼 · {p.get('author', '')} · {p.get('dateline', '')} ——",
                     fg="#6b7280", bg="#f9fafb").pack(
                anchor="w", padx=10, pady=(10, 2))
            self._add_text(p.get("text") or "")
        self.status.set(f"{len(posts)} 楼")

    def _add_text(self, text):
        if not text:
            return
        tk.Label(self.inner, text=text, bg="#fffef8", fg="#1f2937",
                 wraplength=980, justify="left", anchor="w",
                 font=("Microsoft YaHei UI", 10), padx=10, pady=8).pack(
            fill="x", padx=10, pady=4)

    def _load_thumb(self, lbl, url):
        def work():
            return self.app.client.get_bytes(
                url, referer="https://bbs.yamibo.com/")

        def ok(data):
            if not data or not lbl.winfo_exists():
                return
            try:
                im = Image.open(io.BytesIO(data)).convert("RGB")
                im.thumbnail((200, 280))
                photo = ImageTk.PhotoImage(im)
                self.photos.append(photo)
                lbl.configure(image=photo, text="", width=200, height=280)
            except Exception:
                pass

        self.app.submit(work, on_ok=ok, on_err=lambda e: None)

    def _switch(self):
        mode = self.mode_var.get()
        title = self.title()
        tid = self.tid
        self.destroy()
        self.app.open_thread_mode(tid, title, mode)


class LazyOnlineSource:
    """Online source that loads its image list on first use."""

    def __init__(self, client, loader):
        self.client = client
        self.loader = loader
        self._src = None

    def _load(self):
        if self._src is None:
            res = self.loader() or []
            if isinstance(res, tuple):
                urls, referer = res
            else:
                urls, referer = res, None
            self._src = OnlineSource(self.client, urls, referer=referer)
        return self._src

    def __len__(self):
        return len(self._load())

    def get(self, index):
        return self._load().get(index)


class DownloadManager(tk.Toplevel):
    """Download tasks with progress and cancel."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.tasks = {}
        self.title("下载管理")
        self.geometry("760x420")
        bar = tk.Frame(self, bg="#f3f4f6")
        bar.pack(fill="x", padx=6, pady=6)
        ttk.Button(bar, text="取消选中", command=self.cancel_selected).pack(side="left")
        ttk.Button(bar, text="重试失败页",
                   command=self.retry_selected).pack(side="left", padx=6)
        ttk.Button(bar, text="关闭", command=self.withdraw).pack(side="left", padx=6)
        tk.Label(bar, text="取消后当前图片下载完就会停止", bg="#f3f4f6",
                 fg="#6b7280").pack(side="left", padx=10)
        self.tree = ttk.Treeview(self, columns=("progress", "status"),
                                 show="tree headings")
        self.tree.heading("#0", text="任务")
        self.tree.heading("progress", text="进度")
        self.tree.heading("status", text="状态")
        self.tree.column("#0", width=420)
        self.tree.column("progress", width=90, anchor="center")
        self.tree.column("status", width=180)
        self.tree.pack(fill="both", expand=True, padx=6, pady=4)
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        self.after(500, self._tick)

    def add(self, name, total=0):
        tid = str(time.time_ns())
        self.tasks[tid] = {
            "id": tid, "name": name, "done": 0, "total": total,
            "status": "等待", "stop": threading.Event(),
            "failed": [], "retry": None,
        }
        self.tree.insert("", "end", iid=tid, text=name, values=("0%", "等待"))
        return self.tasks[tid]

    def update(self, tid, done, total, status=None):
        def ui():
            task = self.tasks.get(tid)
            if not task:
                return
            task["done"] = done
            task["total"] = total or task["total"]
            if status:
                task["status"] = status
            if self.tree.exists(tid):
                pct = (done * 100 // task["total"]) if task["total"] else 0
                self.tree.item(tid, values=(f"{pct}%", task["status"]))
        self.app.post(ui)

    def finish(self, tid, status):
        def ui():
            task = self.tasks.get(tid)
            if not task:
                return
            task["status"] = status
            if self.tree.exists(tid):
                pct = 100 if status == "完成" else task["done"] * 100 // (task["total"] or 1)
                self.tree.item(tid, values=(f"{pct}%", status))
        self.app.post(ui)

    def set_failed(self, tid, failed, retry=None):
        def ui():
            task = self.tasks.get(tid)
            if not task:
                return
            task["failed"] = list(failed)
            task["retry"] = retry
            pages = "、".join(str(x[2]) for x in failed[:20])
            task["status"] = f"失败 {len(failed)} 页：{pages}"
            if self.tree.exists(tid):
                self.tree.item(tid, values=("...", task["status"]))
        self.app.post(ui)

    def retry_selected(self):
        sel = self.tree.selection()
        if not sel:
            return
        task = self.tasks.get(sel[0])
        if task and task.get("retry"):
            self.tree.item(sel[0], values=("...", "重试中..."))
            threading.Thread(target=task["retry"], daemon=True).start()

    def cancel_selected(self):
        for iid in self.tree.selection():
            task = self.tasks.get(iid)
            if task:
                task["stop"].set()
                self.tree.item(iid, values=("...", "取消中"))

    def _tick(self):
        for tid, task in self.tasks.items():
            if self.tree.exists(tid) and task["status"] in ("等待", "下载中"):
                pct = (task["done"] * 100 // task["total"]) if task["total"] else 0
                self.tree.item(tid, values=(f"{pct}%", task["status"]))
        self.after(500, self._tick)


class ReaderWindow(tk.Toplevel):
    FIT_MODES = ("适应宽度", "适应高度", "原始大小")

    def __init__(self, app, title, chapters, source, start_page=0,
                 on_progress=None, on_chapter=None, tid=None,
                 on_delete=None, start_chapter=0):
        super().__init__(app)
        self.app = app
        self.title(title)
        self.geometry("1000x820")
        self.configure(bg="#111111")
        self.chapters = list(chapters)
        self.chapter_index = 0
        self.source = source
        self.tid = tid
        self.on_progress = on_progress
        self.on_chapter = on_chapter
        self.on_delete = on_delete
        self.start_chapter = start_chapter
        self.index = 0
        self.image = None
        self.photo = None
        self.fit_mode = "适应宽度"
        cfg = getattr(self.app, "cfg", None)
        self.align_mode = (cfg.get("image_align") if cfg else None) or "居中"
        if self.align_mode not in ("顶部", "居中", "底部"):
            self.align_mode = "居中"
        self.zoom = 1.0
        self._loading = False
        self._cache = {}
        self._prefetch_q = queue.Queue()
        self._prefetch_seen = set()
        self._prefetch_gen = 0
        cfg = getattr(self.app, "cfg", None)
        try:
            self.prefetch_count = max(1, min(10, int(cfg.get("prefetch_pages") or 10)))
        except Exception:
            self.prefetch_count = 10
        threading.Thread(target=self._prefetch_worker, daemon=True).start()

        self._build()
        if self.start_chapter and hasattr(self, "chapter_box"):
            try:
                self.chapter_box.current(self.start_chapter)
                self.chapter_index = self.start_chapter
            except Exception:
                pass
        self.bind("<Left>", lambda e: self.prev_page())
        self.bind("<Right>", lambda e: self.next_page())
        self.bind("<a>", lambda e: self.prev_page())
        self.bind("<d>", lambda e: self.next_page())
        self.bind("<A>", lambda e: self.prev_page())
        self.bind("<D>", lambda e: self.next_page())
        self.bind("<Prior>", lambda e: self.prev_page())
        self.bind("<Next>", lambda e: self.next_page())
        self.bind("<Home>", lambda e: self.goto(0))
        self.bind("<End>", lambda e: self.goto(len(self.source) - 1))
        self.bind("<plus>", lambda e: self.zoom_by(1.15))
        self.bind("<minus>", lambda e: self.zoom_by(1 / 1.15))
        self.bind("<Key-f>", lambda e: self.set_fit("适应宽度"))
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Configure>", self._on_resize)
        cfg = getattr(self.app, "cfg", None)
        mprev = (cfg.get("manga_prev_key") if cfg else None) or "Control-Left"
        mnext = (cfg.get("manga_next_key") if cfg else None) or "Control-Right"
        if mprev:
            self.bind("<" + mprev + ">", lambda e: self.chapter_step(-1))
        if mnext:
            self.bind("<" + mnext + ">", lambda e: self.chapter_step(1))
        self.goto(start_page)
        try:
            self.canvas.focus_set()
        except Exception:
            pass

    def _build(self):
        bar = tk.Frame(self, bg="#1f2937")
        bar.pack(fill="x")
        ttk.Button(bar, text="上一页", command=self.prev_page).pack(side="left", padx=4, pady=4)
        ttk.Button(bar, text="下一页", command=self.next_page).pack(side="left")
        self.page_label = tk.Label(bar, text="", bg="#1f2937", fg="white", font=FONT)
        self.page_label.pack(side="left", padx=10)
        ttk.Button(bar, text="跳转", command=self._jump).pack(side="left", padx=4)
        self.page_entry = ttk.Entry(bar, width=6)
        self.page_entry.pack(side="left")

        self.fit_box = ttk.Combobox(bar, values=self.FIT_MODES, width=8, state="readonly")
        self.fit_box.set(self.fit_mode)
        self.fit_box.bind("<<ComboboxSelected>>", lambda e: self.set_fit(self.fit_box.get()))
        self.fit_box.pack(side="left", padx=(14, 0))
        ttk.Label(bar, text="对齐").pack(side="left", padx=(10, 2))
        self.align_box = ttk.Combobox(bar, values=["顶部", "居中", "底部"],
                                      width=5, state="readonly")
        self.align_box.set(self.align_mode)
        self.align_box.bind("<<ComboboxSelected>>",
                            lambda e: self.set_align(self.align_box.get()))
        self.align_box.pack(side="left")
        ttk.Button(bar, text="－", width=3, command=lambda: self.zoom_by(1 / 1.15)).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="＋", width=3, command=lambda: self.zoom_by(1.15)).pack(side="left")
        ttk.Button(bar, text="1:1", width=4, command=self.reset_zoom).pack(side="left")
        if self.on_delete is not None:
            ttk.Button(bar, text="删除本书",
                       command=self._delete_book).pack(side="right", padx=4)

        if self.tid:
            self.mode_var = tk.StringVar(value="漫画")
            ttk.Combobox(bar, textvariable=self.mode_var, state="readonly",
                         width=9, values=["漫画", "小说", "普通帖子", "自动"]).pack(
                side="right", padx=4)
            ttk.Button(bar, text="切换识别",
                       command=self.switch_recognition).pack(side="right", padx=4)

        if len(self.chapters) > 1 and self.on_chapter is not None:
            self.chapter_box = ttk.Combobox(bar, values=self.chapters, width=22, state="readonly")
            self.chapter_box.set(self.chapters[0])
            self.chapter_box.bind("<<ComboboxSelected>>", self._switch_chapter)
            self.chapter_box.pack(side="right", padx=8)
            ttk.Button(bar, text="目录",
                       command=self.show_directory).pack(side="right", padx=4)

        body = tk.Frame(self, bg="#111111")
        body.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(body, bg="#111111", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Button-1>", lambda e: self.next_page() if e.x > self.canvas.winfo_width() / 2 else self.prev_page())
        self.canvas.bind("<Button-3>", lambda e: self.prev_page())
        self.canvas.bind("<MouseWheel>", self._on_wheel)

    def _delete_book(self):
        if self.on_delete is None:
            return
        if not messagebox.askyesno(APP_TITLE, "从书库删除这本书？"):
            return
        try:
            self.on_delete()
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"删除失败：{e}")
            return
        self.destroy()

    def _on_wheel(self, event):
        if event.state & 0x0004:  # ctrl
            self.zoom_by(1.1 if event.delta > 0 else 1 / 1.1)
        elif self.canvas.yview() != (0.0, 1.0):
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        elif event.delta > 0:
            self.prev_page()
        else:
            self.next_page()

    def _on_resize(self, event):
        if event.widget is self and self.image is not None:
            self.render()

    def _jump(self):
        try:
            n = int(self.page_entry.get())
            self.goto(n - 1)
        except ValueError:
            pass

    def goto(self, index):
        if len(self.source) == 0:
            self.page_label.configure(text="没有页面")
            return
        self.index = max(0, min(index, len(self.source) - 1))
        self.update_label()
        self.load_page(self.index)
        if self.on_progress:
            self.on_progress(self.index)
        self.prefetch_range(self.index + 1, self.prefetch_count)

    def update_label(self):
        self.page_label.configure(text=f"{self.index + 1} / {len(self.source)}")
        self.page_entry.delete(0, "end")
        self.page_entry.insert(0, str(self.index + 1))

    def prev_page(self):
        self.goto(self.index - 1)

    def next_page(self):
        self.goto(self.index + 1)

    def _switch_chapter(self, event):
        idx = self.chapter_box.current()
        if idx < 0 or idx == self.chapter_index or not self.on_chapter:
            return
        try:
            self.source = self.on_chapter(idx)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"切换章节失败：{e}")
            return
        self.chapter_index = idx
        self._cache.clear()
        self._prefetch_gen += 1
        self._prefetch_seen.clear()
        try:
            while True:
                self._prefetch_q.get_nowait()
                self._prefetch_q.task_done()
        except queue.Empty:
            pass
        self.goto(0)

    def switch_recognition(self):
        if not self.tid:
            return
        mode = self.mode_var.get()
        title = self.title()
        tid = self.tid
        self.destroy()
        self.app.open_thread_mode(tid, title, mode)

    def show_directory(self):
        win = tk.Toplevel(self)
        win.title("漫画目录")
        win.geometry("380x560")
        tk.Label(win, text=f"共 {len(self.chapters)} 章",
                 bg="#f3f4f6").pack(fill="x", padx=6, pady=4)
        lb = tk.Listbox(win, font=("Microsoft YaHei UI", 10))
        lb.pack(fill="both", expand=True, padx=6, pady=4)
        for c in self.chapters:
            lb.insert("end", c)
        try:
            lb.selection_set(self.chapter_index)
            lb.see(self.chapter_index)
        except Exception:
            pass

        def choose(event=None):
            sel = lb.curselection()
            if not sel:
                return
            idx = sel[0]
            win.destroy()
            self.chapter_box.current(idx)
            self._switch_chapter(None)

        lb.bind("<Double-1>", choose)
        ttk.Button(win, text="打开", command=choose).pack(pady=6)

    def chapter_step(self, delta):
        box = getattr(self, "chapter_box", None)
        if box is None or not self.on_chapter:
            return "break"
        values = box["values"]
        if not values:
            return "break"
        idx = box.current()
        new = max(0, min(len(values) - 1, idx + delta))
        if new == idx:
            return "break"
        box.current(new)
        self._switch_chapter(None)
        return "break"

    def load_page(self, index):
        if index in self._cache:
            self._show(self._cache[index])
            return
        self._loading = True
        self.page_label.configure(text=f"{index + 1} / {len(self.source)}（加载中）")

        def work():
            return self.source.get(index)

        def ok(data):
            if self.winfo_exists():
                self._cache[index] = data
                self._show(data)

        def err(e):
            if self.winfo_exists():
                messagebox.showerror(APP_TITLE, f"加载第 {index + 1} 页失败：{e}")
                self.page_label.configure(text=f"{index + 1} / {len(self.source)}（失败）")

        self.app.submit(work, on_ok=ok, on_err=err)

    def _prefetch_worker(self):
        while True:
            gen, index = self._prefetch_q.get()
            try:
                if gen != self._prefetch_gen:
                    continue
                if index in self._cache or index < 0 or index >= len(self.source):
                    continue
                data = self.source.get(index)
                if self.winfo_exists():
                    self._cache[index] = data
            except Exception:
                pass
            finally:
                self._prefetch_q.task_done()

    def prefetch_range(self, start, count=10):
        gen = self._prefetch_gen
        for index in range(start, start + count):
            if index < 0 or index >= len(self.source):
                continue
            if index in self._cache or index in self._prefetch_seen:
                continue
            self._prefetch_seen.add(index)
            self._prefetch_q.put((gen, index))

    def _show(self, data):
        try:
            img = Image.open(io.BytesIO(data))
            img.load()
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"图片无法打开：{e}")
            return
        self.image = img
        self.render()
        self.page_label.configure(text=f"{self.index + 1} / {len(self.source)}")

    def render(self):
        if self.image is None:
            return
        cw = max(self.canvas.winfo_width(), 100)
        ch = max(self.canvas.winfo_height(), 100)
        iw, ih = self.image.size
        if self.fit_mode == "适应宽度":
            scale = cw / iw
        elif self.fit_mode == "适应高度":
            scale = ch / ih
        else:
            scale = 1.0
        scale *= self.zoom
        w, h = max(1, int(iw * scale)), max(1, int(ih * scale))
        img = self.image.resize((w, h), Image.LANCZOS)
        self.photo = ImageTk.PhotoImage(img)
        self.canvas.delete("all")
        x = max(0, (cw - w) // 2)
        if self.align_mode == "居中":
            y = max(0, (ch - h) // 2)
        elif self.align_mode == "底部":
            y = max(0, ch - h)
        else:
            y = 0
        self.canvas.create_image(x, y, anchor="nw", image=self.photo)
        self.canvas.configure(scrollregion=(0, 0, max(w, cw), max(ch, y + h)))
        self.canvas.yview_moveto(0)

    def set_align(self, mode):
        if mode:
            self.align_mode = mode
            if hasattr(self, "align_box"):
                self.align_box.set(mode)
            cfg = getattr(self.app, "cfg", None)
            if cfg:
                cfg.set("image_align", mode)
                cfg.save()
            self.render()

    def set_fit(self, mode):
        if mode:
            self.fit_mode = mode
            self.fit_box.set(mode)
            self.render()

    def zoom_by(self, factor):
        self.zoom = max(0.1, min(self.zoom * factor, 8.0))
        self.render()

    def reset_zoom(self):
        self.zoom = 1.0
        self.render()
