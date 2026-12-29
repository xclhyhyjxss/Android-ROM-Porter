"""Bilingual local interface for Android ROM Porter."""

import json
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import porter

NAVY, INK, MUTED, TEAL = "#132b39", "#182f40", "#465f71", "#006f62"
BG, WHITE, LINE, RED = "#edf2f5", "#ffffff", "#d9e3e9", "#ad3323"
HOME = porter.APP.parent
STATES = {
    "pass": ("Pass", "通过", TEAL, "#e0f5ee"),
    "block": ("Blocked", "阻断", RED, "#ffede8"),
    "risk": ("Boot risk", "启动风险", RED, "#ffede8"),
    "warn": ("Review", "需复核", "#8a5104", "#fff3d7"),
    "unknown": ("Unknown", "未知", MUTED, BG),
}
KEYS = {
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
        root.title("Android ROM Porter   /   0.1.0")
        root.geometry(
            f"{min(1160, root.winfo_screenwidth() - 36)}x{min(790, root.winfo_screenheight() - 88)}"
        )
        root.minsize(990, 670)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.messages = queue.Queue()
        self.busy = False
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
        self.slots = tk.StringVar(root, value="ab")
        self.compressed = tk.BooleanVar(root)
        for v in self.values + [self.slots]:
            v.trace_add("write", self.invalidate)
        self.draw()
        self.root.after(100, self.poll)

    def tr(self, en, zh):
        return zh if self.zh else en

    def close(self):
        if self.busy:
            messagebox.showinfo(
                "Android ROM Porter",
                self.tr("Wait for the local task to finish.", "请等待本地任务完成。"),
            )
        else:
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
        label(top, "0.1.0   /   " + tr("OFFLINE LAB", "离线实验室"), 9, "#8bdace", True).pack(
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
        self.status = label(foot, "", 10, MUTED, wraplength=600, justify="left")
        self.status.pack(side="left", fill="x", expand=True, padx=20)
        main = box(self.root, BG)
        main.pack(fill="both", expand=True, padx=20, pady=18)
        left = box(main, width=375)
        left.pack(side="left", fill="y", padx=(0, 16))
        left.pack_propagate(False)
        form = box(left)
        form.pack(fill="both", expand=True, padx=18, pady=16)
        label(form, tr("01    Firmware inputs", "01    固件来源"), 14, INK, True).pack(fill="x")
        names = [
            tr("Target A   ·   factory images", "目标机 A   ·   原厂 images 目录"),
            tr("Donor B   ·   payload.bin folder", "供体机 B   ·   payload.bin 所在目录"),
            tr("Verified tools folder", "本地工具目录"),
            tr("Output folder", "输出目录"),
        ]
        for i, title in enumerate(names):
            label(form, title, 10, MUTED, True).pack(fill="x", pady=(7, 3))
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
        label(
            form,
            tr("Output layout   ·   independent ZIPs", "输出槽位   ·   两槽分别打包"),
            10,
            MUTED,
            True,
        ).pack(fill="x", pady=(14, 4))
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
        compress = tk.Checkbutton(
            form,
            text=tr("Compress ZIPs (slower)", "启用 ZIP 压缩（耗时更长）"),
            bg=WHITE,
            variable=self.compressed,
            font=("Microsoft YaHei UI", 10),
            fg=MUTED,
            activebackground=WHITE,
        )
        compress.pack(anchor="w", pady=8)
        scan = button(form, tr("Analyze compatibility", "检查兼容性"), lambda: self.run(None), True)
        scan.pack(side="bottom", fill="x")
        self.controls.extend([scan, compress])
        right = box(main)
        right.pack(fill="both", expand=True)
        label(right, tr("02    Compatibility report", "02    兼容性报告"), 14, INK, True).pack(
            fill="x", padx=20, pady=(16, 10)
        )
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
                    row.detail.config(wraplength=max(180, e.width - 204))

        canvas.bind("<Configure>", resize)
        self.root.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-int(e.delta / 120), "units"))
        self.render()

    def browse(self, i):
        path = filedialog.askdirectory(mustexist=True, parent=self.root)
        if path:
            self.values[i].set(str(Path(path)))

    def invalidate(self, *_):
        self.report = None
        self.render()

    def render(self):
        tr = self.tr
        for w in self.listing.winfo_children():
            w.destroy()
        ok = self.report and self.report["can_build"]
        self.save.config(state="normal" if self.report and not self.busy else "disabled")
        self.start.config(state="normal" if ok and not self.busy else "disabled")
        if not self.report:
            self.banner_text.config(
                text=tr(
                    "Choose the two firmware folders to begin.", "选择目标机与供体机的固件目录。"
                ),
                fg=INK,
                bg=BG,
            )
            self.banner.configure(bg=BG)
            self.status.config(
                text=tr("Analysis is read-only. Nothing is uploaded.", "分析只读，文件不会上传。")
            )
            hints = [
                (
                    "A",
                    "Xiaomi 17  /  pudding",
                    "OS3.0.318.0.WPCCNXM",
                    tr(
                        "Select images containing super.img and the original boot chain.",
                        "请选择包含 super.img 和原厂启动链文件的 images 文件夹。",
                    ),
                ),
                (
                    "B",
                    "Meizu 22  /  Flyme",
                    "12.7.0.0A",
                    tr(
                        "Select the folder containing the extracted full payload.bin.",
                        "请选择解压后包含完整 payload.bin 的文件夹。",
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
            initialfile="compatibility.json",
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
        dialog = Consent(self.root, self.tr, self.slots.get())
        self.root.wait_window(dialog)
        if dialog.result:
            self.run(dialog.result)

    def run(self, answers):
        if self.busy:
            return
        self.busy = True
        self.render()
        self.bar.config(mode="indeterminate")
        self.bar.start(14)
        for widget in self.controls:
            widget.config(state="disabled")
        args = [v.get() for v in self.values] + [self.slots.get()]
        compressed = self.compressed.get()
        self.status.config(text=self.tr("Checking inputs…", "正在检查输入文件…"))

        def worker():
            def send(msg):
                self.messages.put(("progress", msg))

            try:
                if answers is None:
                    result = porter.analyze(*args, send)
                    self.messages.put(("report", result))
                else:
                    result = porter.build(*args, compressed, answers, send)
                    self.messages.put(("done", result))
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
            self.bar.stop()
            self.bar.config(mode="determinate", value=0)
            self.busy = False
            for widget in self.controls:
                widget.config(state="normal")
            if kind == "report":
                self.report = result
            elif kind == "error":
                self.report = None
            self.render()
            if kind == "error":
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
        self.root.after(100, self.poll)


if __name__ == "__main__":
    root = tk.Tk()
    defaults = sys.argv[2:6] if len(sys.argv) == 6 else None
    Window(root, "--zh" in sys.argv, defaults)
    root.mainloop()
