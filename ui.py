"""Bilingual local interface for Android ROM Porter."""

import json
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from integrity import IntegrityError, verify_startup

try:
    import porter
    import fetch_tools
except IntegrityError as exc:
    if __name__ == "__main__":
        sys.exit(str(exc))
    raise

NAVY, INK, MUTED, TEAL = "#132b39", "#182f40", "#465f71", "#006f62"
BG, WHITE, LINE, RED = "#edf2f5", "#ffffff", "#d9e3e9", "#ad3323"
HOME = porter.APP.parent
VERSION = "0.4.0-dev"
TOOL_STATES = {
    "ok": ("Verified", "校验通过", TEAL, "#e0f5ee"),
    "missing": ("Missing", "缺失", "#8a5104", "#fff3d7"),
    "mismatch": ("Mismatch", "校验失败", RED, "#ffede8"),
    "error": ("Error", "读取失败", RED, "#ffede8"),
}
STATES = {
    "info": ("Info", "信息", "#24456f", "#e6eefa"),
    "pass": ("Pass", "通过", TEAL, "#e0f5ee"),
    "block": ("Blocked", "阻断", RED, "#ffede8"),
    "risk": ("Boot risk", "启动风险", RED, "#ffede8"),
    "warn": ("Review", "需复核", "#8a5104", "#fff3d7"),
    "unknown": ("Unknown", "未知", MUTED, BG),
}
KEYS = {
    "Images": "镜像",
    "Release": "主版本",
    "Target HW": "目标硬件",
    "Donor HW": "供体硬件",
    "Services": "服务标签",
    "Board": "平台",
    "Kernel": "内核",
    "Identity": "设备名",
    "Layer SDK": "分层 API",
    "CPU ABI": "架构",
    "Custom": "自定义",
    "Missing": "缺失文件",
    "Capacity": "容量",
    "Target": "目标机",
    "Donor": "供体机",
    "Boot set": "引导链",
    "Layout": "动态分区",
    "Tools": "外部工具",
    "Storage": "可用空间",
    "Device": "实机状态",
}
PROMPTS = [
    (
        "I have permission to use and modify both inputs locally.",
        "我有权在本地使用和修改两份固件。",
    ),
    (
        "I backed up the full device storage and personal data offline.",
        "我已将整机字库与个人数据备份到手机之外。",
    ),
    (
        "I backed up baseband, NV and calibration data separately.",
        "我已单独备份基带、NV 及校准数据。",
    ),
    (
        "I verified a recovery plan. Switching slots cannot restore shared super.",
        "我已核实恢复方案，知道切槽不能恢复共享 super。",
    ),
    (
        "I understand that boot, root and mobile service are unverified.",
        "我理解开机、root 和通信功能均未获实机验证。",
    ),
]


def box(parent, bg=WHITE, **kw):
    return tk.Frame(parent, bg=bg, **kw)


def label(parent, text, size=10, color=INK, bold=False, **kw):
    return tk.Label(
        parent,
        text=text,
        bg=parent["bg"],
        fg=color,
        anchor="w",
        font=("Microsoft YaHei UI", size, "bold" if bold else "normal"),
        **kw,
    )


def button(parent, text, action, primary=False):
    bg = TEAL if primary else "#e3edf1"
    return tk.Button(
        parent,
        text=text,
        command=action,
        bg=bg,
        fg=WHITE if primary else INK,
        activebackground="#145d57" if primary else "#cadce4",
        activeforeground=WHITE if primary else INK,
        disabledforeground="#91a7ac",
        font=("Microsoft YaHei UI", 10, "bold"),
        cursor="hand2",
        relief="flat",
        bd=0,
        padx=12,
        pady=6,
        highlightthickness=1,
        highlightcolor=TEAL,
        highlightbackground=bg,
    )


class Consent(tk.Toplevel):
    def __init__(self, parent, tr, slots):
        super().__init__(parent)
        self.withdraw()
        self.title(tr("Before building", "生成前请确认"))
        self.result = {}
        self.configure(bg=WHITE)
        self.transient(parent)
        body = box(self)
        body.pack(padx=24, pady=22)
        label(
            body,
            tr("Research images only   /   ", "仅供离线研究   /   ") + slots.upper(),
            15,
            RED,
            True,
        ).pack(fill="x")
        text = tr(
            "Unofficial software. A generated ZIP can fail to boot, erase data or disrupt calls. "
            "No guarantee of compatibility or recovery. No phone is accessed. Never flash this experimental output. "
            "Your confirmations are not saved and do not grant redistribution rights.",
            "非官方实验工具。生成的镜像若写入手机，可能导致无法开机、数据丢失或通信中断。"
            "不保证兼容或可恢复。本工具不连接手机，请勿刷入实验产物。以下确认不留存，也不授予再分发权。",
        )
        label(body, text, 10, MUTED, wraplength=555, justify="left").pack(fill="x", pady=(10, 16))
        self.flags = {}
        for key, pair in zip(porter.CONSENT, PROMPTS):
            v = tk.BooleanVar(self)
            self.flags[key] = v
            tk.Checkbutton(
                body,
                text=tr(*pair),
                variable=v,
                command=self.changed,
                bg=WHITE,
                activebackground=WHITE,
                fg=INK,
                font=("Microsoft YaHei UI", 10),
                anchor="w",
                justify="left",
                wraplength=540,
                pady=6,
            ).pack(fill="x")
        row = box(body)
        row.pack(fill="x", pady=(16, 0))
        self.go = button(row, tr("Build offline", "开始离线构建"), self.accept, True)
        self.go.pack(side="right")
        button(row, tr("Cancel", "取消"), self.destroy).pack(side="right", padx=10)
        self.changed()
        self.bind("<Escape>", lambda _: self.destroy())
        self.update_idletasks()
        x = max(0, parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2)
        y = max(0, parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 2)
        self.geometry(f"+{x}+{y}")
        self.deiconify()
        self.grab_set()

    def changed(self):
        self.go.config(state="normal" if all(v.get() for v in self.flags.values()) else "disabled")

    def accept(self):
        if all(v.get() for v in self.flags.values()):
            self.result = {k: v.get() for k, v in self.flags.items()}
            self.destroy()


class Window:
    def __init__(self, root, zh=False, defaults=None):
        self.root, self.zh = root, zh
        root.title("Android ROM Porter   /   " + VERSION)
        root.geometry(
            f"{min(1160, root.winfo_screenwidth() - 36)}x{min(850, root.winfo_screenheight() - 72)}"
        )
        root.minsize(990, 670)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.messages = queue.Queue()
        self.busy = False
        self.tool_states = None
        self.tool_errors = {}
        self.tool_generation = 0
        self.pending_check = None
        self.report = None
        self.values = [
            tk.StringVar(root, value=p)
            for p in (
                defaults
                or [
                    "",
                    "",
                    str(HOME / "tools"),
                    str(HOME / "runs" if (HOME / "runs").is_dir() else Path.home()),
                ]
            )
        ]
        self.slots = tk.StringVar(root, value="a")
        self.mode = tk.StringVar(root, value="lite")
        self.custom = tk.StringVar(root, value="system,system_ext,product")
        self.session = None
        self.options = []
        self.layout_file = ""
        self.variants = {}

        self.compressed = tk.BooleanVar(root)
        for v in self.values + [self.slots, self.mode, self.custom, self.compressed]:
            v.trace_add("write", self.invalidate)
        self.draw()
        self.check_later()
        self.poll_id = self.root.after(100, self.poll)
        self.root.bind("<Destroy>", self.cancel_callbacks, add="+")

    def tr(self, en, zh):
        return zh if self.zh else en

    def cancel_callbacks(self, event):
        if event.widget is self.root:
            self.root.after_cancel(self.poll_id)
            if self.pending_check is not None:
                self.root.after_cancel(self.pending_check)

    def close(self):
        if self.busy:
            messagebox.showinfo(
                "Android ROM Porter",
                self.tr("Wait for the task to finish.", "请等待当前任务完成。"),
            )
        else:
            self.discard()
            self.root.destroy()

    def toggle(self):
        self.zh = not self.zh
        self.draw()

    def draw(self):
        for w in self.root.winfo_children():
            w.destroy()
        self.controls = []
        tr = self.tr
        top = box(self.root, NAVY)
        top.pack(fill="x")
        label(top, "Android ROM Porter", 18, WHITE, True).pack(side="left", padx=(24, 14), pady=15)
        label(top, VERSION + "   /   " + tr("OFFLINE LAB", "离线实验室"), 9, "#8bdace", True).pack(
            side="left"
        )
        lang = button(top, "English" if self.zh else "简体中文", self.toggle)
        lang.pack(side="right", padx=22)
        self.controls.append(lang)
        label(top, tr("No phone connection", "不连接手机"), 10, "#cedee6").pack(side="right")
        foot = box(self.root)
        foot.pack(side="bottom", fill="x")
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "Porter.Horizontal.TProgressbar",
            background=TEAL,
            troughcolor=LINE,
            borderwidth=0,
            thickness=3,
            lightcolor=TEAL,
            darkcolor=TEAL,
        )
        self.bar = ttk.Progressbar(foot, mode="determinate", style="Porter.Horizontal.TProgressbar")
        self.bar.pack(fill="x")
        self.start = button(foot, tr("Build test ZIPs", "生成实验包"), self.confirm, True)
        self.start.pack(side="right", padx=(0, 22), pady=14)
        self.save = button(foot, tr("Save report", "导出报告"), self.export)
        self.save.pack(side="right", padx=10)
        info = box(foot)
        info.pack(side="left", fill="x", expand=True, padx=20, pady=4)
        self.status = label(info, "", 10, MUTED, wraplength=600, justify="left")
        self.status.pack(fill="x")
        self.watermark = label(info, porter.STARTUP_NOTICE, 9, TEAL, justify="left")
        info.bind("<Configure>", lambda e: self.watermark.config(wraplength=max(100, e.width - 8)))
        main = box(self.root, BG)
        main.pack(fill="both", expand=True, padx=18, pady=10)
        left = box(main, width=384)
        left.pack(side="left", fill="y", padx=(0, 16))
        left.pack_propagate(False)
        self.scan = button(left, tr("Analyze compatibility", "检查兼容性"), lambda: self.run(None), True)
        self.scan.pack(side="bottom", fill="x", padx=16, pady=8)
        pane = tk.Canvas(left, highlightthickness=0, bg=WHITE)
        form_scroll = ttk.Scrollbar(left, orient="vertical", command=pane.yview)
        pane.configure(yscrollcommand=form_scroll.set)
        form_scroll.pack(side="right", fill="y")
        pane.pack(fill="both", expand=True, padx=(12, 4), pady=(8, 0))
        form = box(pane)
        form_view = pane.create_window(0, 0, anchor="nw", window=form)
        form.bind("<Configure>", lambda _: pane.configure(scrollregion=pane.bbox("all")))
        pane.bind("<Configure>", lambda e: pane.itemconfigure(form_view, width=e.width))
        label(form, tr("01    Firmware inputs", "01    固件来源"), 14, INK, True).pack(fill="x")
        names = [
            tr("Target A   ·   factory ROM", "目标机 A   ·   原厂固件"),
            tr("Donor B   ·   system source", "供体机 B   ·   系统来源"),
            tr("Verified tools folder", "本地工具目录"),
            tr("Output folder", "输出目录"),
        ]
        for i, title in enumerate(names):
            label(form, title, 10, MUTED, True).pack(fill="x", pady=(4, 2))
            row = box(form, BG)
            row.pack(fill="x")
            browse = button(row, tr("Browse", "浏览"), lambda idx=i: self.browse(idx))
            browse.pack(side="right")
            entry = tk.Entry(
                row,
                textvariable=self.values[i],
                relief="flat",
                bd=0,
                font=("Segoe UI", 10),
                bg=BG,
                fg=INK,
                insertbackground=TEAL,
            )
            entry.pack(fill="both", expand=True, padx=8, pady=5)
            entry.xview_moveto(1)
            self.controls.extend([browse, entry])
            if i == 0:
                actions = box(form)
                actions.pack(fill="x", pady=(4, 0))
                self.inspect = button(actions, tr("Inspect A", "单独检查 A"),
                                      lambda: self.run(None, target_only=True))
                self.inspect.pack(side="right", padx=(4, 0))
                self.ota_button = button(actions, self.ota_caption(), self.ota_dialog)
                self.ota_button.configure(font=("Microsoft YaHei UI", 9, "bold"), padx=5)
                self.ota_button.pack(side="left", fill="x", expand=True)
                self.controls.extend([self.ota_button, self.inspect])
        label(
            form,
            tr("Output layout   ·   independent ZIPs", "输出槽位   ·   两槽分别打包"),
            10,
            MUTED,
            True,
        ).pack(fill="x", pady=(5, 2))
        row = box(form)
        row.pack(fill="x")
        for value, title in [("a", "A"), ("b", "B"), ("ab", "A + B")]:
            radio = tk.Radiobutton(
                row,
                text=title,
                variable=self.slots,
                value=value,
                indicatoron=False,
                font=("Segoe UI", 10, "bold"),
                bg=BG,
                fg=INK,
                selectcolor="#91e0cd",
                activebackground="#d2eee9",
                relief="flat",
                bd=0,
                pady=6,
            )
            radio.pack(side="left", expand=True, fill="x", padx=2)
            self.controls.append(radio)
        label(form, tr("Package type", "输出类型"), 10, MUTED, True).pack(fill="x", pady=(5, 2))
        row = box(form)
        row.pack(fill="x")
        for value, en, zh in [
            ("full", "Full Fastboot", "完整线刷"),
            ("lite", "System only", "精简系统"),
            ("custom", "Custom", "自定义"),
        ]:
            btn = tk.Radiobutton(
                row,
                text=tr(en, zh),
                variable=self.mode,
                value=value,
                indicatoron=False,
                bg=BG,
                fg=INK,
                selectcolor="#91e0cd",
                activebackground="#d2eee9",
                relief="flat",
                bd=0,
                font=("Microsoft YaHei UI", 9, "bold"),
                pady=5,
            )
            btn.pack(side="left", expand=True, fill="x", padx=2)
            self.controls.append(btn)
        row = box(form)
        row.pack(fill="x", pady=(5, 2))
        compress = tk.Checkbutton(
            row,
            text=tr("Deflate ZIP", "压缩 ZIP"),
            bg=WHITE,
            variable=self.compressed,
            font=("Microsoft YaHei UI", 10),
            fg=MUTED,
            activebackground=WHITE,
        )
        compress.pack(side="left")
        choose = button(row, tr("Select partitions…", "选择分区…"), self.choose)
        choose.pack(side="right")
        self.controls.extend([self.scan, compress, choose])
        right = box(main)
        right.pack(fill="both", expand=True)
        heading = box(right)
        heading.pack(fill="x", padx=20, pady=(12, 8))
        self.recheck = button(heading, tr("Recheck", "重新检测"), self.check_later)
        self.recheck.pack(side="right")
        self.tool_summary = label(heading, "", 10, TEAL, True)
        self.tool_summary.pack(side="right", padx=10)
        self.section = label(heading, "", 14, INK, True)
        self.section.pack(side="left")
        self.tool_actions = box(right)
        self.download = button(
            self.tool_actions, tr("Download missing", "下载缺失工具"),
            lambda: self.tool_task("download"), True,
        )
        self.repair = button(
            self.tool_actions, tr("Repair mismatches", "修复校验失败项"),
            lambda: self.tool_task("repair"),
        )
        self.download.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.repair.pack(side="right", expand=True, fill="x", padx=(4, 0))
        self.banner = box(right, BG)
        self.banner.pack(fill="x", padx=20, pady=(0, 8))
        self.banner_text = label(self.banner, "", 10, INK, True, wraplength=550, justify="left")
        self.banner_text.pack(fill="x", padx=12, pady=10)
        holder = box(right)
        holder.pack(fill="both", expand=True, padx=16, pady=(0, 10))
        canvas = tk.Canvas(holder, highlightthickness=0, bg=WHITE)
        scroll = ttk.Scrollbar(holder, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self.listing = box(canvas)
        view = canvas.create_window(0, 0, anchor="nw", window=self.listing)
        self.listing.bind(
            "<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all"))
        )

        def resize(e):
            canvas.itemconfigure(view, width=e.width)
            self.banner_text.config(wraplength=max(200, e.width - 20))
            for row in self.listing.winfo_children():
                if hasattr(row, "detail"):
                    margin = 32 if self.tool_actions.winfo_manager() else 204
                    row.detail.config(wraplength=max(180, e.width - margin))

        canvas.bind("<Configure>", resize)

        def wheel(e):
            widget = self.root.winfo_containing(e.x_root, e.y_root)
            area = pane if str(widget).startswith(str(left) + ".") else canvas
            area.yview_scroll(-int(e.delta / 120), "units")

        self.root.bind("<MouseWheel>", wheel)
        self.render()

    def browse(self, i):
        path = filedialog.askdirectory(mustexist=True, parent=self.root)
        if path:
            self.values[i].set(str(Path(path)))

    def ota_caption(self):
        count = len(self.variants) + bool(self.layout_file)
        return self.tr("OTA options…", "A · OTA 布局与附包") + (f" ({count})" if count else "")

    def ota_dialog(self):
        from worker.ota_options import TYPES, candidates

        tr = self.tr
        target = Path(self.values[0].get())
        if not self.values[0].get() or not (target / "payload.bin").is_file():
            messagebox.showinfo("OTA", tr("Select A's folder containing payload.bin first.",
                                          "请先在目标机 A 中选择含 payload.bin 的目录。"), parent=self.root)
            return
        try:
            names = candidates(target)
        except OSError as exc:
            messagebox.showerror("OTA", str(exc), parent=self.root)
            return
        popup = tk.Toplevel(self.root)
        popup.title(tr("Target A · Full OTA", "目标机 A · 全量 OTA"))
        popup.configure(bg=WHITE)
        popup.transient(self.root)
        popup.grab_set()
        body = box(popup)
        body.pack(padx=20, pady=16, fill="both", expand=True)
        label(body, tr("Factory partition layout", "原厂分区布局"), 12, INK, True).pack(fill="x")
        label(body, tr(
            "Use super.img or super_layout.img from the same model and build. Leave blank to "
            "look for super_layout.img next to payload.bin.",
            "请选择同机型、同版本的原厂 super.img 或 super_layout.img。留空时，程序会在 "
            "payload.bin 同级查找 super_layout.img。",
        ), 10, MUTED, wraplength=475, justify="left").pack(fill="x", pady=(4, 8))
        row = box(body, BG)
        row.pack(fill="x")
        layout = tk.StringVar(popup, value=self.layout_file)

        def browse_layout():
            path = filedialog.askopenfilename(
                parent=popup, initialdir=str(target), title=tr("Select layout", "选择原厂布局"),
                filetypes=[("Android super", "super.img super_layout.img")],
            )
            if path:
                layout.set(str(Path(path)))
                entry.xview_moveto(1)

        button(row, tr("Browse", "浏览"), browse_layout).pack(side="right")
        button(row, tr("Clear", "清除"), lambda: layout.set("")).pack(side="right")
        entry = ttk.Entry(row, textvariable=layout, state="readonly", width=36)
        entry.pack(fill="both", expand=True, padx=5, pady=4)
        entry.xview_moveto(1)
        label(body, tr("OEM / VGC companions", "OEM / VGC 附包"), 12, INK, True).pack(
            fill="x", pady=(16, 4))
        label(body, tr(
            "Select only known variants from this OTA's oem_zip. If unsure, leave them unselected "
            "and run analysis. The app cannot detect your device variant.",
            "仅选择与设备版本一致的 oem_zip 附包。不确定时可留空并先检查兼容性。程序无法判断实机变体。",
        ), 10, MUTED, wraplength=475, justify="left").pack(fill="x", pady=(0, 6))
        menus = {}
        for kind in TYPES:
            row = box(body)
            row.pack(fill="x", pady=4)
            label(row, kind.upper(), 10, INK, True, width=7).pack(side="left")
            options = [n for n in names if n.startswith(kind + "_")]
            items = [tr("Unselected", "未选择") if options else tr("No matching ZIP", "未找到对应 ZIP")]
            items.extend(options)
            menu = ttk.Combobox(row, values=items, width=42, state="readonly" if options else "disabled")
            menu.current(items.index(self.variants[kind]) if self.variants.get(kind) in options else 0)
            menu.pack(fill="x", expand=True, ipady=4)
            menus[kind] = menu

        def apply():
            variants = {k: m.get() for k, m in menus.items() if m.current() > 0}
            if (layout.get(), variants) != (self.layout_file, self.variants):
                self.layout_file, self.variants = layout.get(), variants
                self.invalidate("ota")
            popup.destroy()

        actions = box(body)
        actions.pack(fill="x", pady=(16, 0))
        button(actions, tr("Apply", "应用"), apply, True).pack(side="right")
        button(actions, tr("Cancel", "取消"), popup.destroy).pack(side="right", padx=8)
        popup.bind("<Escape>", lambda _: popup.destroy())

    def choose(self):
        popup = tk.Toplevel(self.root)
        popup.title(self.tr("Custom partitions", "自定义分区"))
        popup.configure(bg=WHITE)
        popup.transient(self.root)
        popup.grab_set()
        body = box(popup)
        body.pack(padx=18, pady=16)
        label(
            body,
            self.tr("Image export only · no installer", "仅导出选中镜像，不含安装器"),
            12,
            INK,
            True,
        ).pack(fill="x")
        label(
            body,
            self.tr(
                "Select whole super or individual images. Availability is checked on scan.",
                "可选整个 super 或单独分区，分析时将核对可用性。",
            ),
            9,
            MUTED,
        ).pack(fill="x", pady=8)
        listing = box(body)
        listing.pack(fill="x")
        current = set(self.custom.get().split(","))
        choices = self.options or [
            "super",
            "vbmeta",
            "vbmeta_system",
            "system",
            "system_ext",
            "product",
            "vendor",
            "odm",
            "vendor_dlkm",
            "system_dlkm",
            "mi_ext",
            "boot",
            "init_boot",
            "vendor_boot",
            "dtbo",
            "recovery",
            "pvmfw",
            "vbmeta_vendor",
            "vendor_kernel_boot",
            "countrycode",
            "vendor_bootconfig",
        ]
        flags = {}
        for i, n in enumerate(choices):
            v = tk.BooleanVar(body, value=n in current)
            flags[n] = v
            tk.Checkbutton(
                listing,
                text=n,
                variable=v,
                bg=WHITE,
                activebackground=WHITE,
                anchor="w",
                font=("Segoe UI", 10),
            ).grid(row=i // 3, column=i % 3, sticky="w", padx=8, pady=1)

        def accept():
            names = [n for n, v in flags.items() if v.get()]
            if not names:
                return
            self.custom.set(",".join(names))
            self.mode.set("custom")
            popup.destroy()

        button(body, self.tr("Use selection", "使用所选分区"), accept, True).pack(
            fill="x", pady=(10, 0)
        )

    def discard(self):
        if self.session:
            self.session.close()
            self.session = None

    def invalidate(self, name, *_):
        if name == str(self.values[0]):
            self.layout_file, self.variants = "", {}
        if name == "ota" or name == str(self.values[0]):
            self.ota_button.configure(text=self.ota_caption())
        if name == "ota" or any(str(v) == name for v in self.values):
            self.options = []
        self.discard()
        self.report = None
        if name == str(self.values[2]):
            self.check_later(300)
            return
        self.render()

    def check_later(self, delay=0):
        if self.pending_check is not None:
            self.root.after_cancel(self.pending_check)
        self.tool_generation += 1
        self.tool_states = None
        self.tool_errors = {}
        self.pending_check = self.root.after(delay, self.tool_task, "check")
        self.render()

    def tool_task(self, action):
        self.pending_check = None
        if self.busy:
            return
        # A slow read-only check can outlive the window. Keep Tk objects on the main thread.
        folder, generation, messages = self.values[2].get(), self.tool_generation, self.messages
        if action != "check":
            self.discard()
            self.report = None
            self.tool_errors = {}
            self.set_busy(True)
            self.render()
            self.status.config(text=self.tr("Checking tools…", "正在检查工具…"))

        def progress(*event):
            messages.put(("tool_progress", event))

        def completed(*event):
            messages.put(("tool_result", event))

        def worker():
            try:
                if action == "check":
                    states, errors = fetch_tools.check_tools(folder), {}
                else:
                    states, errors = fetch_tools.install(folder, action, progress, completed)
            except Exception as exc:
                states, errors = {}, {"folder": fetch_tools.error_text(exc)}
            messages.put(("tools", (generation, action, states, errors)))

        threading.Thread(target=worker, daemon=action == "check").start()

    def tools_ready(self):
        return bool(self.tool_states) and not self.tool_errors and all(
            t.state == "ok" for t in self.tool_states.values()
        )

    def render_tools(self):
        tr = self.tr
        ready = self.tools_ready()
        waiting = self.tool_states is None
        items = self.tool_states or {}
        states = [item.state for item in items.values()]
        count = f"{states.count('ok')}/{len(fetch_tools.PIN)}"
        self.tool_summary.config(
            text=tr("Checking…", "检测中…") if waiting else tr("Tools ", "工具 ") + count,
            fg=MUTED if waiting else TEAL if ready else RED,
        )
        self.scan.config(state="normal" if ready and not self.busy else "disabled")
        self.inspect.config(state="normal" if ready and not self.busy else "disabled")
        self.recheck.config(state="disabled" if self.busy or waiting else "normal")
        self.download.config(state="normal" if "missing" in states and not self.busy else "disabled")
        self.repair.config(state="normal" if "mismatch" in states and not self.busy else "disabled")
        if ready or self.report is not None:
            self.section.config(text=tr("02    Compatibility report", "02    兼容性报告"))
            if self.report and self.report.get("target_only"):
                self.section.config(text=tr("02    Target A inspection", "02    目标机 A 检查报告"))
            self.tool_actions.pack_forget()
            return False
        self.section.config(text=tr("02    Dependencies", "02    工具依赖"))
        self.tool_actions.pack(before=self.banner, fill="x", padx=20, pady=(0, 8))
        text = tr(
            "Download missing files or replace files that failed SHA-256. Only these actions use the network.",
            "下载只补齐缺失文件，修复只替换 SHA-256 不符的文件。点击后才会联网。",
        )
        if waiting:
            text = tr("Checking local SHA-256 hashes…", "正在本地核对 SHA-256…")
        elif self.busy:
            text = tr(
                "Downloading and verifying each file before installation…",
                "正在逐个下载并核对 SHA-256，校验通过后才会安装。",
            )
        elif self.tool_errors:
            text = self.tool_errors.get("folder") or tr(
                "Some tools failed. See the errors below and retry.",
                "部分工具处理失败，请查看下方原因后重试。",
            )
        bg = "#ffede8" if self.tool_errors else BG
        self.banner.config(bg=bg)
        self.banner_text.config(text=text, fg=RED if self.tool_errors else INK, bg=bg)
        if not self.busy:
            self.status.config(text=tr("Local check only. No files uploaded.", "本地检查，不上传文件。"))
        for name in sorted(items, key=lambda n: (n not in self.tool_errors, items[n].state == "ok")):
            item = items[name]
            en, zh, fg, bg = TOOL_STATES[item.state]
            row = box(self.listing)
            row.pack(fill="x", padx=6, pady=5)
            head = box(row)
            head.pack(fill="x")
            pill = label(head, tr(en, zh), 9, fg, True, width=11)
            pill.config(bg=bg, anchor="center", pady=4)
            pill.pack(side="left", padx=(0, 10))
            label(head, name, 10, INK, True).pack(side="left")
            detail = self.tool_errors.get(name) or item.detail
            row.detail = label(
                row, detail, 9, RED, justify="left",
                wraplength=max(180, self.listing.winfo_width() - 32),
            )
            if detail:
                row.detail.pack(fill="x", pady=(4, 0))
        return True

    def render(self):
        tr = self.tr
        if self.busy or self.report is not None:
            self.watermark.pack_forget()
        else:
            self.watermark.pack(anchor="w")
        for w in self.listing.winfo_children():
            w.destroy()
        ok = self.report and self.report["can_build"] and self.session is not None
        self.save.config(state="normal" if self.report and not self.busy else "disabled")
        self.start.config(state="normal" if ok and not self.busy else "disabled")
        if self.render_tools():
            return
        if not self.report:
            self.banner_text.config(
                text=tr(
                    "Choose the two firmware folders to begin.", "选择目标机与供体机的固件目录。"
                ),
                fg=INK,
                bg=BG,
            )
            self.banner.configure(bg=BG)
            if self.mode.get() == "custom":
                self.banner_text.config(
                    text=self.tr("Selected: ", "已选分区：") + self.custom.get()
                )
            elif self.mode.get() == "full":
                self.banner_text.config(
                    text=tr(
                        "Includes stock boot images. Root may be lost.",
                        "含目标原厂启动链，可能失去 root。",
                    )
                )
            self.status.config(
                text=tr("Analysis is read-only. Nothing is uploaded.", "分析只读，文件不会上传。")
            )
            hints = [
                (
                    "A",
                    tr("Target hardware", "目标硬件"),
                    "super.img  /  payload.bin",
                    tr(
                        "For a full OTA, choose a matching factory layout and any required companions in OTA options.",
                        "选择全量 OTA 后，可在「A · OTA 布局与附包」指定匹配的原厂布局和所需变体。",
                    ),
                ),
                (
                    "B",
                    tr("Donor framework", "供体系统"),
                    "payload.bin  /  super.img  /  system.img",
                    tr(
                        "Select extracted firmware. A system build.prop alone supports inspection.",
                        "支持解压后的全量 OTA、线刷包与独立镜像。只提供系统 build.prop 可检查版本。",
                    ),
                ),
                (
                    "! ",
                    tr("Before you build", "生成前须知"),
                    tr("Experimental images only", "仅限实验镜像"),
                    tr(
                        "Back up the entire device, baseband and NV data. Shared super cannot be restored by switching slots. Do not flash.",
                        "请自行离机备份整机字库、基带和 NV 数据。两槽共享 super，切槽无法恢复。暂勿刷入。",
                    ),
                ),
            ]
            for code, name, version, info in hints:
                row = box(self.listing)
                row.pack(fill="x", padx=6, pady=12)
                label(row, code, 17, RED if code.startswith("!") else TEAL, True, width=3).pack(
                    side="left", anchor="n"
                )
                detail = box(row)
                detail.pack(side="left", fill="x", expand=True)
                label(detail, name, 12, INK, True).pack(fill="x")
                label(detail, version, 10, TEAL, True).pack(fill="x", pady=(2, 4))
                label(detail, info, 10, MUTED, wraplength=400, justify="left").pack(fill="x")
            return
        text = (
            tr(
                "Offline build available. Boot is unverified. Do not flash.",
                "可生成离线实验包。存在开机风险，暂勿刷入。",
            )
            if ok
            else tr(
                "Build blocked. Check unsupported files and missing tools.",
                "构建已阻断，请核对不匹配的固件或缺少的工具。",
            )
        )
        if self.report.get("target_only"):
            text = tr("A only. Add a donor and analyze compatibility before building.",
                      "仅检查了目标机 A。需要构建时，请选择供体 B 并重新检查兼容性。")
            self.banner.config(bg=BG)
            self.banner_text.config(text=text, bg=BG, fg=INK)
        else:
            self.banner.config(bg="#ffefe7")
            self.banner_text.config(text=text, bg="#ffefe7", fg=RED)
        self.status.config(
            text=tr(
                "Checks complete. See the report before continuing.", "检查完成。请先阅读右侧报告。"
            )
        )
        for level, name, en, zh in self.report["checks"]:
            state, cn, fg, bg = STATES[level]
            row = box(self.listing)
            row.pack(fill="x", pady=6)
            pill = label(row, tr(state, cn), 9, fg, True, width=9)
            pill.config(bg=bg, anchor="center", pady=4)
            pill.pack(side="left", padx=(4, 10))
            label(row, tr(name, KEYS.get(name, name)), 10, INK, True, width=10).pack(side="left")
            row.detail = label(
                row,
                tr(en, zh),
                10,
                MUTED,
                justify="left",
                wraplength=max(180, self.listing.winfo_width() - 204),
            )
            row.detail.pack(side="left", fill="x", expand=True)

    def export(self):
        filename = filedialog.asksaveasfilename(
            parent=self.root,
            defaultextension=".json",
            initialfile="target-inspection.json" if self.report.get("target_only") else "compatibility.json",
            filetypes=[("JSON", "*.json")],
        )
        if filename:
            try:
                with Path(filename).open("x", encoding="utf8") as f:
                    json.dump(self.report, f, indent=2, ensure_ascii=False)
            except OSError as ex:
                messagebox.showerror("JSON", str(ex))

    def confirm(self):
        if not self.report or not self.report["can_build"] or self.busy:
            return
        dialog = Consent(self.root, self.tr, self.slots.get() + " / " + self.mode.get())
        self.root.wait_window(dialog)
        if dialog.result:
            self.run(dialog.result)

    def set_busy(self, busy):
        self.busy = busy
        for widget in self.controls:
            widget.config(state="disabled" if busy else "normal")
        if not busy:
            self.bar.stop()
            self.bar.config(mode="determinate", value=0)

    def run(self, answers, target_only=False):
        if self.busy or not self.tools_ready():
            return
        self.set_busy(True)
        self.render()
        self.bar.config(mode="indeterminate")
        self.bar.start(14)
        args = [v.get() for v in self.values] + [self.slots.get()]
        layout, variants = self.layout_file, self.variants.copy()
        mode, custom, compressed = self.mode.get(), self.custom.get(), self.compressed.get()
        self.status.config(text=self.tr("Checking inputs…", "正在检查输入文件…"))

        def worker():
            def send(msg):
                self.messages.put(("progress", msg))

            try:
                if answers is None:
                    self.discard()
                    cfg = porter.settings(*args, [mode], custom, compressed, layout=layout,
                                          variants=variants, target_only=target_only)
                    self.session = porter.Session(cfg)
                    result = self.session.analyze(send)
                    self.messages.put(("report", result))
                else:
                    result = self.session.build(answers, send)
                    self.messages.put(("done", result))
            except porter.FirmwareError as ex:
                self.messages.put(("firmware_error", str(ex)))
            except Exception as ex:  # noqa: BLE001 - marshal all worker failures to the Tk thread
                self.messages.put(("error", f"{type(ex).__name__}: {ex}"))

        threading.Thread(target=worker, daemon=False).start()

    def poll(self):
        tr = self.tr
        while not self.messages.empty():
            kind, result = self.messages.get_nowait()
            if kind == "progress":
                self.status.config(text=result.removeprefix(">> "))
                continue
            if kind == "tool_progress":
                _, index, count, received, total = result
                self.status.config(text=tr("Downloading ", "正在下载 ") + fetch_tools.progress_text(*result))
                if total:
                    self.bar.stop()
                    percent = 100 * (index - 1 + received / total) / count
                    self.bar.config(mode="determinate", value=percent)
                elif str(self.bar["mode"]) != "indeterminate":
                    self.bar.config(mode="indeterminate")
                    self.bar.start(14)
                continue
            if kind == "tool_result":
                name, item, error = result
                self.tool_states[name] = item
                if error:
                    self.tool_errors[name] = error
                if not self.tools_ready():
                    self.render()
                continue
            if kind == "tools":
                generation, action, states, errors = result
                if generation != self.tool_generation:
                    continue
                if action != "check":
                    self.set_busy(False)
                self.tool_states, self.tool_errors = states, errors
                if not self.tools_ready() and self.report is not None:
                    self.discard()
                    self.report = None
                self.render()
                if action != "check" and self.tools_ready():
                    self.status.config(text=tr("All tools verified.", "全部工具校验通过。"))
                continue
            self.set_busy(False)
            if kind == "report":
                self.report = result
                self.options = result["options"]
            elif kind in ("error", "firmware_error", "done"):
                self.discard()
                self.report = None
            self.render()
            if kind in ("error", "firmware_error"):
                if kind == "error":
                    self.check_later()
                self.status.config(text=tr("Stopped. Check your inputs.", "已停止，请检查输入。"))
                messagebox.showerror(tr("Task stopped", "任务已停止"), result[-1600:])
            elif kind == "done":
                self.status.config(text=str(result))
                if messagebox.askyesno(
                    tr("ZIPs verified", "实验包校验完成"),
                    tr("Do not flash. Open the output folder?", "暂勿刷入。打开输出文件夹？")
                    + "\n"
                    + str(result),
                ):
                    os.startfile(result)
        self.poll_id = self.root.after(100, self.poll)


if __name__ == "__main__":
    root = tk.Tk()
    defaults = sys.argv[2:6] if len(sys.argv) == 6 else None
    app = Window(root, "--zh" in sys.argv, defaults)
    # Check the actual label before the event loop accepts any input.
    try:
        expected = verify_startup(Path(__file__).resolve().parent)
        if not app.watermark.winfo_manager() or app.watermark["text"] != expected:
            raise IntegrityError("完整性校验失败，请从官方仓库重新获取完整源码。")
    except IntegrityError as exc:
        root.destroy()
        sys.exit(str(exc))
    root.mainloop()
