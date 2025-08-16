#!/usr/bin/env python3
"""
Texting Story Builder — ttkbootstrap UI
- Modern gradient header + subtitle
- Card-based layout with resizable split view (PanedWindow)
- Right side shows General Information panels (+ Estimated Video Length)
- Parses @meta: and #meta: styles, and #character: lines
- Strict/Comments toggles, "Add comment rows", theme toggle, Focus, Compact, Fullscreen
- Persistent Assets… picker in toolbar (remembered across runs)
- TextingStory-compatible .story output (config.json + assets)
- Export .txt (plain "Name: message")
- Headless-friendly CLI: --build, --test

Shortcuts: Ctrl+S (save), Ctrl+B (build), F5 (refresh), F11 (fullscreen)
"""

from __future__ import annotations

import os
import sys
import re
import json
import zipfile
import logging
from logging.handlers import RotatingFileHandler
from tempfile import TemporaryDirectory
from dataclasses import dataclass, field
from typing import Tuple, List, Dict, Any, Optional
from pathlib import Path
import argparse
import textwrap

# -------------------------- Optional GUI Imports --------------------------
GUI_AVAILABLE = True
GUI_IMPORT_ERROR: Optional[Exception] = None
try:
    import ttkbootstrap as tb
    from ttkbootstrap.constants import *
    try:
        from ttkbootstrap.tooltip import ToolTip
    except Exception:
        class ToolTip:  # type: ignore
            def __init__(self, *a, **k): ...
    import tkinter as tk
    from tkinter import filedialog, messagebox
    from tkinter.scrolledtext import ScrolledText
    from tkinter import ttk
except Exception as _e:
    from typing import Any
    GUI_AVAILABLE = False
    GUI_IMPORT_ERROR = _e
    tb: Any = None
    ToolTip: Any = object
    tk: Any = None
    ttk: Any = None

# -------------------------- Logging --------------------------
LOG_DIR = Path.home() / ".texting_story_builder"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "app.log"

logger = logging.getLogger("story_builder")
logger.setLevel(logging.DEBUG)
_handler = RotatingFileHandler(LOG_FILE, maxBytes=512_000, backupCount=2, encoding="utf-8")
_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
logger.addHandler(_handler)

# -------------------------- Settings persistence --------------------------
SETTINGS_PATH = LOG_DIR / "settings.json"

def load_settings() -> Dict[str, Any]:
    try:
        return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}

def save_settings(d: Dict[str, Any]) -> None:
    try:
        SETTINGS_PATH.write_text(json.dumps(d, indent=2), encoding="utf-8")
    except Exception:
        logger.exception("Failed to save settings")

# -------------------------- Core builder logic --------------------------
def hex_to_rgb_floats(h: str) -> Dict[str, float]:
    h = h.strip().lstrip("#")
    if len(h) == 3:
        h = "".join([c * 2 for c in h])
    if len(h) != 6:
        h = "555555"
    r = int(h[0:2], 16); g = int(h[2:4], 16); b = int(h[4:6], 16)
    return {"r": float(r), "g": float(g), "b": float(b)}

@dataclass
class Meta:
    title: str = "Untitled"
    aspect: str = "vertical"  # vertical|horizontal
    theme: str = "dark"       # dark|light
    background: Optional[str] = None

@dataclass
class Character:
    name: str
    side: str = "left"       # left|right
    bubble_hex: str = "#E9E9EB"
    font_hex: str = "#000000"
    avatar: str = ""

@dataclass
class Dialogue:
    who: str
    text: str

# Accept both @key: and #key: styles
META_KEY = re.compile(r"^\s*[@#](?P<key>title|aspect|theme|background)\s*:\s*(?P<val>.+?)\s*$", re.IGNORECASE)
CHAR_LINE = re.compile(
    r"^\s*#character:\s*(?P<name>[^|#]+?)\s*\|\s*(?P<side>left|right)\s*\|\s*"
    r"(?P<bubble>#[0-9A-Fa-f]{3,6})\s*\|\s*(?P<font>#[0-9A-Fa-f]{3,6})\s*\|\s*(?P<img>\S+)\s*$",
    re.IGNORECASE,
)
DIALOGUE_LINE = re.compile(r"^\s*(?P<name>[^:]+)\s*:\s*(?P<msg>.+?)\s*$")

def parse_spec(text: str, allow_comments: bool = False, strict: bool = False) -> Tuple[Meta, List[Character], List[Dialogue]]:
    """
    Supports:
      - @title: / #title:
      - @aspect: / #aspect:   (vertical|horizontal)
      - @theme: / #theme:     (dark|light)
      - @background: / #background:   (filename or bg_* builtin)
      - #character: Name | left|right | #BG | #TEXT | image.ext
      - Dialogue: Name: message
    """
    meta = Meta()
    chars: List[Character] = []
    dlg: List[Dialogue] = []

    for i, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip("\n")
        if not line.strip():
            continue

        # Character
        m = CHAR_LINE.match(line)
        if m:
            name = m.group("name").strip()
            side = m.group("side").strip().lower()
            bubble = m.group("bubble").strip()
            font = m.group("font").strip()
            img = m.group("img").strip()
            if side not in ("left", "right"):
                side = "left"
            if not img:
                img = f"{name.lower()}.jpg"
            chars.append(Character(name=name, side=side, bubble_hex=bubble, font_hex=font, avatar=img))
            continue

        # Meta
        m = META_KEY.match(line)
        if m:
            k = m.group("key").lower()
            v = m.group("val").strip()
            if k == "title":
                meta.title = v
            elif k == "aspect":
                meta.aspect = v if v in ("vertical", "horizontal") else meta.aspect
            elif k == "theme":
                meta.theme = v if v in ("dark", "light") else meta.theme
            elif k == "background":
                meta.background = v
            continue

        # Comments
        if allow_comments and line.strip().startswith("#"):
            continue

        # Dialogue
        m = DIALOGUE_LINE.match(line)
        if m:
            who = m.group("name").strip()
            msg = m.group("msg").strip()
            dlg.append(Dialogue(who, msg))
            continue

        if strict:
            raise ValueError(f"Unrecognized line {i}: {line}")

    return meta, chars, dlg

def build_config_app_schema(meta: Meta, characters: List[Character], messages: List[Dialogue], add_comment_rows: bool = False) -> Dict[str, Any]:
    char_entries: List[Dict[str, Any]] = []
    name_to_id: Dict[str, int] = {}
    left_id: Optional[int] = None
    right_id: Optional[int] = None

    # Seed characters with given attributes
    for idx, ch in enumerate(characters, start=1):
        cid = idx
        name_to_id[ch.name] = cid
        char_entries.append({
            "characterID": cid,
            "name": ch.name,
            "avatarImageFile": ch.avatar or f"{ch.name.lower()}.jpg",
            "color": hex_to_rgb_floats(ch.bubble_hex),
            "fontColor": hex_to_rgb_floats(ch.font_hex),
            "sound": 0
        })
        if ch.side == "left" and left_id is None:
            left_id = cid
        if ch.side == "right" and right_id is None:
            right_id = cid

    if left_id is None and char_entries:
        left_id = char_entries[0]["characterID"]
    if right_id is None and len(char_entries) > 1:
        right_id = char_entries[1]["characterID"]

    messages_out: List[Dict[str, Any]] = []
    for m in messages:
        speaker = m.who
        text = m.text
        cid = name_to_id.get(speaker)
        if not cid:
            cid = len(char_entries) + 1
            name_to_id[speaker] = cid
            char_entries.append({
                "characterID": cid,
                "name": speaker,
                "avatarImageFile": f"{speaker.lower()}.jpg",
                "color": hex_to_rgb_floats("#E9E9EB"),
                "fontColor": hex_to_rgb_floats("#000000"),
                "sound": 0
            })

        side = "left" if cid == left_id else ("right" if cid == right_id else "left")

        if add_comment_rows:
            if side == "left":
                messages_out.append({"comment": 1, "leftCharacter": cid, "leftMessage": speaker})
            else:
                messages_out.append({"comment": 1, "rightCharacter": cid, "rightMessage": speaker})

        if side == "left":
            messages_out.append({"comment": 0, "leftCharacter": cid, "leftMessage": text})
        else:
            messages_out.append({"comment": 0, "rightCharacter": cid, "rightMessage": text})

    return {
        "name": meta.title,
        "aspectRatio": meta.aspect,
        "quality": -1,
        "backgroundImageFile": meta.background or "background.jpg",
        "insertVideoTitle": 0,
        "videoTitle": meta.title,
        "hideCorrections": 0,
        "showTyping": "showTypingNone",
        "speed": -1,
        "typingSound": "typingSoundOff",
        "colorTheme": meta.theme,
        "leftCharacter": left_id,
        "rightCharacter": right_id,
        "characters": char_entries,
        "messages": messages_out
    }

def build_story_zip(config: Dict[str, Any], assets_dir: Optional[str], out_path: str, strict: bool = False, log_fn=lambda *_: None) -> str:
    out_path = str(out_path)
    if not out_path.lower().endswith(".story"):
        out_path += ".story"

    files_to_add: List[Tuple[str, str]] = []
    missing: List[str] = []
    assets_dir = assets_dir or "."

    # Background (bg_* built-ins tolerated without a file)
    bg_file = config.get("backgroundImageFile")
    if bg_file:
        bg_path = os.path.join(assets_dir, bg_file)
        is_builtin = str(bg_file).startswith("bg_")
        if os.path.isfile(bg_path):
            files_to_add.append((bg_path, bg_file))
        else:
            if strict and not is_builtin:
                missing.append(f"Missing background: {bg_path}")
            elif not is_builtin:
                log_fn(f"[warn] Missing background: {bg_path}")

    # Avatars
    seen = set()
    for ch in config.get("characters", []):
        av = ch.get("avatarImageFile")
        if not av or av in seen:
            continue
        seen.add(av)
        av_path = os.path.join(assets_dir, av)
        if os.path.isfile(av_path):
            files_to_add.append((av_path, av))
        else:
            if strict:
                missing.append(f"Missing avatar: {av_path}")
            else:
                log_fn(f"[warn] Missing avatar: {av_path}")

    if strict and missing:
        raise FileNotFoundError("\n".join(missing))

    # Write the zip
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("config.json", json.dumps(config, indent=2))
        for src, arc in files_to_add:
            zf.write(src, arcname=arc)
    logger.info("Built story to %s", out_path)
    return out_path

# -------------------------- GUI Application --------------------------
if GUI_AVAILABLE:
    class Debouncer:
        def __init__(self, widget: Any, delay_ms: int, func):
            self.widget = widget
            self.delay = delay_ms
            self.func = func
            self._job = None

        def trigger(self, *a, **k):
            if self._job is not None:
                self.widget.after_cancel(self._job)
            self._job = self.widget.after(self.delay, lambda: self.func(*a, **k))

    class GradientHeader(tb.Frame):
        """
        Header that auto-wraps the subtitle (which contains the long story title and stats),
        and auto-grows its height so content never pushes UI away.
        """
        def __init__(self, master, title: str, subtitle: str, *a, **k):
            super().__init__(master, *a, **k)
            self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, height=84)
            self.canvas.pack(fill=X, expand=False)
            self.title = title
            self.subtitle = subtitle
            # padding & spacing
            self._padx = 16
            self._pady_top = 16
            self._gap = 8
            self._min_h = 84
            self.canvas.bind("<Configure>", self._redraw)

        def _draw_gradient(self, w: int, h: int):
            self.canvas.delete("grad")
            steps = 64
            for i in range(steps):
                ratio = i / max(1, steps - 1)
                r1, g1, b1 = (98, 70, 234)
                r2, g2, b2 = (80, 140, 255)
                r = int(r1 + (r2 - r1) * ratio)
                g = int(g1 + (g2 - g1) * ratio)
                b = int(b1 + (b2 - b1) * ratio)
                self.canvas.create_rectangle(
                    int(i * w / steps), 0, int((i + 1) * w / steps), h,
                    outline="", fill=f"#{r:02x}{g:02x}{b:02x}", tags=("grad",)
                )

        def _redraw(self, _evt=None):
            w = max(100, self.canvas.winfo_width())
            # clear everything
            self.canvas.delete("all")

            # wrapping width for subtitle
            wrap_w = max(50, w - 2 * self._padx)

            # draw title
            title_id = self.canvas.create_text(
                self._padx, self._pady_top, anchor="nw",
                text=self.title, fill="white",
                font=("Segoe UI", 20, "bold"),
                tags=("txt",)
            )
            title_bbox = self.canvas.bbox(title_id) or (0, 0, 0, 0)
            title_bottom = title_bbox[3]

            # draw subtitle beneath, with wrap
            subtitle_id = self.canvas.create_text(
                self._padx, title_bottom + self._gap, anchor="nw",
                text=self.subtitle, fill="#f0f0f0",
                font=("Segoe UI", 11),
                width=wrap_w,
                justify="left",
                tags=("txt",)
            )
            sub_bbox = self.canvas.bbox(subtitle_id) or (0, 0, 0, 0)
            content_bottom = sub_bbox[3] if sub_bbox else title_bottom

            # compute & set height
            desired_h = max(self._min_h, content_bottom + self._pady_top)
            current_h = int(self.canvas.cget("height"))
            if desired_h != current_h:
                # resizing will trigger another <Configure> and redraw
                self.canvas.config(height=desired_h)

            # gradient to final size
            final_h = int(self.canvas.cget("height"))
            self._draw_gradient(w, final_h)
            # keep text above gradient
            self.canvas.tag_raise("txt")

    class StatCard(tb.Frame):
        def __init__(self, master, label: str, value: str = "-", bootstyle: str = "secondary", *a, **k):
            super().__init__(master, padding=12, bootstyle=bootstyle, *a, **k)
            self.value_var = tk.StringVar(value=value)
            self.label_var = tk.StringVar(value=label)
            tb.Label(self, textvariable=self.value_var, font=("Segoe UI", 20, "bold")).pack(anchor="w")
            tb.Label(self, textvariable=self.label_var, font=("Segoe UI", 10)).pack(anchor="w")

        def set(self, value: str):
            self.value_var.set(value)

    class StoryApp(tb.Window):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.title("Texting Story Builder")
            self.geometry("1200x800")
            self.minsize(960, 640)

            self.current_file: Optional[str] = None
            self.fullscreen = False
            self.compact = False
            self.focus_mode = False
            self._status_var = tk.StringVar(value="Ready.")
            self._strict_var = tk.BooleanVar(value=False)
            self._allow_comments_var = tk.BooleanVar(value=False)  # parsing
            self._comment_rows_var = tk.BooleanVar(value=False)     # output label rows
            self._wpm_var = tk.IntVar(value=540)

            # settings & assets
            self.settings = load_settings()
            self.assets_dir: Optional[str] = self.settings.get("assets_dir")

            # --- header
            self.header = GradientHeader(self, "Texting Story Builder",
                                         "Write fast. Inspect insights. Ship a sleek story file.")
            self.header.pack(fill=X)

            # --- toolbar
            self.toolbar = tb.Frame(self, padding=8)
            self.toolbar.pack(fill=X)

            self.btn_new = tb.Button(self.toolbar, text="New", command=self._new, bootstyle="secondary-outline")
            self.btn_open = tb.Button(self.toolbar, text="Open…", command=self._open, bootstyle="secondary-outline")
            self.btn_save = tb.Button(self.toolbar, text="Save", command=self._save, bootstyle="secondary")
            self.btn_build = tb.Button(self.toolbar, text="Build .story", command=self._build, bootstyle="success")
            self.btn_export_txt = tb.Button(self.toolbar, text="Export .txt", command=self._export_txt, bootstyle="secondary-outline")
            self.btn_refresh = tb.Button(self.toolbar, text="Refresh", command=self._refresh, bootstyle="info")
            self.btn_theme = tb.Button(self.toolbar, text="Dark/Light", command=self._toggle_theme, bootstyle="warning-outline")
            self.btn_focus = tb.Button(self.toolbar, text="Focus", command=self._toggle_focus, bootstyle="secondary-outline")
            self.btn_compact = tb.Button(self.toolbar, text="Compact", command=self._toggle_compact, bootstyle="secondary-outline")
            self.btn_assets = tb.Button(self.toolbar, text="Assets…", command=self._pick_assets, bootstyle="secondary-outline")

            toolbar_widgets = [
                self.btn_new, self.btn_open, self.btn_save, self.btn_build, self.btn_export_txt,
                self.btn_refresh, self.btn_theme, self.btn_focus, self.btn_compact, self.btn_assets
            ]
            for i, w in enumerate(toolbar_widgets):
                w.grid(row=0, column=i, padx=(0 if i == 0 else 6, 0))

            self.assets_label_var = tk.StringVar(value=os.path.basename(self.assets_dir) if self.assets_dir else "No assets")
            self.assets_label = tb.Label(self.toolbar, textvariable=self.assets_label_var, bootstyle="secondary", padding=(8, 2))
            self.assets_label.grid(row=0, column=len(toolbar_widgets), padx=(6, 0))
            ToolTip(self.btn_assets, text="Choose an assets directory to bundle with your story")
            ToolTip(self.assets_label, text=self.assets_dir or "No assets selected")

            tb.Separator(self.toolbar, orient="horizontal").grid(row=1, column=0, columnspan=16, sticky="ew", pady=(8, 0))

            # Toggle row + WPM
            toggles = tb.Frame(self.toolbar, padding=(0, 8, 0, 0))
            toggles.grid(row=2, column=0, columnspan=16, sticky="we")
            tb.Checkbutton(toggles, text="Strict mode (fail on missing assets)", variable=self._strict_var).pack(side="left", padx=(0, 12))
            tb.Checkbutton(toggles, text="Allow # comments while parsing", variable=self._allow_comments_var).pack(side="left", padx=(0, 12))
            tb.Checkbutton(toggles, text="Add comment rows (speaker labels)", variable=self._comment_rows_var).pack(side="left")

            wpm_box = tb.Frame(toggles)
            wpm_box.pack(side="right")
            tb.Label(wpm_box, text="WPM").pack(side="left", padx=(0, 6))
            self.spin_wpm = ttk.Spinbox(wpm_box, from_=60, to=1200, increment=10, width=6, textvariable=self._wpm_var, justify="right")
            self.spin_wpm.pack(side="left")
            self.spin_wpm.bind("<Return>", lambda e: (self._rebuild_info(), "break"))
            self._wpm_var.trace_add("write", lambda *_: self._rebuild_info())

            # --- Paned main area
            self.paned = tb.Panedwindow(self, orient="horizontal")
            self.paned.pack(fill=BOTH, expand=True, padx=12, pady=12)

            # left card: editor
            left_card = tb.Frame(self.paned, padding=12, bootstyle="secondary")
            left_card.pack(fill=BOTH, expand=True)
            tb.Label(left_card, text="Specification", font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(0, 8))
            self.editor = ScrolledText(left_card, wrap="word", font=("Cascadia Code", 11))
            self.editor.pack(fill=BOTH, expand=True)
            self.editor.insert("1.0", self._default_spec())
            self.paned.add(left_card, weight=3)

            # right card: information panels
            right_card = tb.Frame(self.paned, padding=12, bootstyle="secondary", name="rightcard")
            right_card.pack(fill=BOTH, expand=True)
            self.right_card = right_card

            tb.Label(right_card, text="General Information", font=("Segoe UI", 11, "bold")).pack(anchor="w")

            # stat cards row
            stats_row = tb.Frame(right_card)
            stats_row.pack(fill=X, pady=(8, 8))
            self.card_title = StatCard(stats_row, "Title", "-", bootstyle="secondary")
            self.card_theme = StatCard(stats_row, "Theme", "-", bootstyle="secondary")
            self.card_aspect = StatCard(stats_row, "Aspect", "-", bootstyle="secondary")
            self.card_chars = StatCard(stats_row, "Characters", "0", bootstyle="info")
            self.card_msgs = StatCard(stats_row, "Messages", "0", bootstyle="success")
            self.card_est = StatCard(stats_row, "Est. Length", "00:00", bootstyle="warning")

            self.card_title.pack(side="left", expand=True, fill=X, padx=(0, 8))
            self.card_theme.pack(side="left", expand=True, fill=X, padx=(0, 8))
            self.card_aspect.pack(side="left", expand=True, fill=X, padx=(0, 8))
            self.card_chars.pack(side="left", expand=True, fill=X, padx=(0, 8))
            self.card_msgs.pack(side="left", expand=True, fill=X, padx=(0, 8))
            self.card_est.pack(side="left", expand=True, fill=X)

            # per-character table
            table_frame = tb.Frame(right_card, padding=(0, 0, 0, 0))
            table_frame.pack(fill=BOTH, expand=True)
            tb.Label(table_frame, text="Characters & Message Counts", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 6))

            self.tree_style_name = "Card.Treeview"
            self._style_tree_to_match_card(table_frame)

            self.tree = ttk.Treeview(table_frame, columns=("name", "messages"), show="headings", height=10, style=self.tree_style_name)
            self.tree.heading("name", text="Character")
            self.tree.heading("messages", text="Messages")
            self.tree.column("name", width=260, anchor="w")
            self.tree.column("messages", width=100, anchor="center")
            self.tree.pack(fill=BOTH, expand=True)

            self.paned.add(right_card, weight=2)

            # --- status bar
            self.status = tb.Label(self, textvariable=self._status_var, anchor="w", bootstyle="secondary", padding=(8, 4))
            self.status.pack(fill=X, side="bottom")

            # --- bindings / debounce
            self.debounce = Debouncer(self, 250, self._rebuild_info)
            self.editor.bind("<<Modified>>", self._on_modified)
            self.bind_all("<Control-s>", lambda e: (self._save(), "break"))
            self.bind_all("<Control-S>", lambda e: (self._save(), "break"))
            self.bind_all("<Control-b>", lambda e: (self._build(), "break"))
            self.bind_all("<Control-B>", lambda e: (self._build(), "break"))
            self.bind_all("<F5>", lambda e: (self._refresh(), "break"))
            self.bind_all("<F11>", self._toggle_fullscreen)

            # initial info & status
            self._rebuild_info()
            if self.assets_dir:
                self._set_status(f"Ready. Assets: {self.assets_dir}")

        # ----- styling helpers -----
        def _style_tree_to_match_card(self, card_widget: Any):
            style = ttk.Style()
            bg = ""
            try:
                bg = card_widget.cget("background") or ""
            except Exception:
                pass
            if not bg:
                try:
                    bg = style.lookup("TFrame", "background") or ""
                except Exception:
                    bg = ""
            if not bg:
                try:
                    bg = self.style.colors.get("secondary")  # type: ignore
                except Exception:
                    bg = "#2b2b2b"
            try:
                fg = style.lookup("TLabel", "foreground") or "#ffffff"
            except Exception:
                fg = "#ffffff"

            style.configure(self.tree_style_name,
                            background=bg,
                            fieldbackground=bg,
                            foreground=fg,
                            borderwidth=0)
            style.map(self.tree_style_name, background=[], foreground=[])
            style.configure(self.tree_style_name + ".Heading", background=bg, foreground=fg, relief="flat")
            try:
                style.configure("Treeview", rowheight=26)
            except Exception:
                pass

        # ---------------- UI Actions ----------------
        def _default_spec(self) -> str:
            return textwrap.dedent("""\
                #title: My First Story
                #aspect: vertical
                #theme: dark
                #background: bg_2023-08-18-02-25-31

                #character: Alice | left  | #E9E9EB | #000000 | alice.jpg
                #character: Bob   | right | #1F8AF7 | #FFFFFF | bob.jpg

                Alice: Hey Bob, how’s it going?
                Bob: Pretty good! Just trying out this story builder.
                Alice: Nice, looks like it works!
            """)

        def _set_status(self, msg: str):
            self._status_var.set(msg)
            logger.info(msg)

        def _on_modified(self, _evt=None):
            if self.editor.edit_modified():
                self.editor.edit_modified(False)
                self.debounce.trigger()

        def _toggle_theme(self, _evt=None):
            try:
                cur = self.style.theme.name
                if "dark" in cur:
                    self.style.theme_use("flatly")
                else:
                    self.style.theme_use("darkly")
                self._style_tree_to_match_card(self.right_card)
                self._rebuild_info()
                self._set_status("Theme toggled.")
            except Exception as e:
                self._set_status(f"Theme toggle failed: {e}")

        def _toggle_fullscreen(self, _evt=None):
            self.fullscreen = not self.fullscreen
            self.attributes("-fullscreen", self.fullscreen)
            self._set_status(f"Fullscreen: {'on' if self.fullscreen else 'off'}")

        def _toggle_focus(self, _evt=None):
            self.focus_mode = not self.focus_mode
            if self.focus_mode:
                self.toolbar.forget()
                self.status.forget()
            else:
                self.toolbar.pack(fill=X, before=self.paned)
                self.status.pack(fill=X, side="bottom")
            self._set_status(f"Focus mode: {'on' if self.focus_mode else 'off'}")

        def _toggle_compact(self, _evt=None):
            self.compact = not self.compact
            if self.compact:
                self.configure(padding=0)
                self.editor.configure(font=("Cascadia Code", 10))
            else:
                self.configure(padding=6)
                self.editor.configure(font=("Cascadia Code", 11))
            self._set_status(f"Compact mode: {'on' if self.compact else 'off'}")

        def _new(self):
            if not self._confirm_discard():
                return
            self.current_file = None
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", self._default_spec())
            self._set_status("New spec.")
            self._rebuild_info()

        def _open(self):
            path = filedialog.askopenfilename(title="Open spec",
                                              filetypes=[("Text", "*.txt *.spec *.md *.storyspec"), ("All", "*.*")])
            if not path:
                return
            try:
                with open(path, "r", encoding="utf-8") as f:
                    self.editor.delete("1.0", "end")
                    self.editor.insert("1.0", f.read())
                self.current_file = path
                self._set_status(f"Opened {path}")
                self._rebuild_info()
            except Exception as e:
                messagebox.showerror("Open failed", str(e))

        def _save(self):
            if self.current_file is None:
                path = filedialog.asksaveasfilename(defaultextension=".txt",
                                                    filetypes=[("Text", "*.txt *.spec *.md *.storyspec"), ("All", "*.*")])
                if not path:
                    return
                self.current_file = path
            try:
                with open(self.current_file, "w", encoding="utf-8") as f:
                    f.write(self.editor.get("1.0", "end").rstrip() + "\n")
                self._set_status(f"Saved {self.current_file}")
            except Exception as e:
                messagebox.showerror("Save failed", str(e))

        def _refresh(self):
            self._rebuild_info()
            self._set_status("Information refreshed.")

        def _export_txt(self):
            path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Text file", "*.txt")])
            if not path:
                return
            try:
                _, _, dlg = parse_spec(self.editor.get("1.0", "end"),
                                       allow_comments=self._allow_comments_var.get(),
                                       strict=self._strict_var.get())
                lines = [f"{d.who}: {d.text}" for d in dlg]
                Path(path).write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
                self._set_status(f"Exported script: {path}")
                messagebox.showinfo("Export complete", f"Exported plain script:\n{path}")
            except Exception as e:
                logger.exception("Export .txt failed")
                messagebox.showerror("Export failed", str(e))

        def _build(self):
            spec_text = self.editor.get("1.0", "end")
            out = filedialog.asksaveasfilename(defaultextension=".story", filetypes=[("Texting Story package", "*.story")])
            if not out:
                return

            assets = self.assets_dir
            if assets is None or not os.path.isdir(assets):
                pick = messagebox.askyesno("Assets", "No assets folder selected.\nPick one now?")
                if pick:
                    assets = filedialog.askdirectory(title="Pick assets folder (optional)") or None

            try:
                meta, chars, dlg = parse_spec(spec_text,
                                              allow_comments=self._allow_comments_var.get(),
                                              strict=self._strict_var.get())
                cfg = build_config_app_schema(meta, chars, dlg, add_comment_rows=self._comment_rows_var.get())
                built = build_story_zip(cfg, assets, out, strict=self._strict_var.get(),
                                        log_fn=lambda m: self._set_status(m))
                messagebox.showinfo("Build complete", f"Story bundle created:\n{built}")
                self._set_status(f"Built to {built}")
            except FileNotFoundError as e:
                logger.exception("Build failed (strict missing)")
                messagebox.showerror("Missing files", str(e))
                self._set_status(f"Build failed: {e}")
            except Exception as e:
                logger.exception("Build failed")
                messagebox.showerror("Build failed", str(e))
                self._set_status(f"Build failed: {e}")

        def _pick_assets(self):
            path = filedialog.askdirectory(title="Pick assets folder")
            if not path:
                return
            self.assets_dir = path
            self.assets_label_var.set(os.path.basename(path))
            self.assets_label.configure(bootstyle="success")
            ToolTip(self.assets_label, text=path)
            self.settings["assets_dir"] = path
            save_settings(self.settings)
            self._set_status(f"Assets folder set: {path}")

        def _confirm_discard(self) -> bool:
            return messagebox.askyesno("Discard changes?", "Start a new spec? Unsaved changes will be lost.")

        # ----------- Info rebuild -----------
        def _estimate_duration(self, dialogues: List[Dialogue], wpm: int) -> int:
            total_chars = sum(len(d.text) for d in dialogues)
            words = total_chars / 5.0
            wpm = max(1, int(wpm))
            seconds = words / wpm * 60.0
            return int(round(seconds))

        @staticmethod
        def _fmt_mmss(total_seconds: int) -> str:
            m, s = divmod(max(0, int(total_seconds)), 60)
            h, m = divmod(m, 60)
            if h:
                return f"{h:d}:{m:02d}:{s:02d}"
            return f"{m:d}:{s:02d}"

        def _rebuild_info(self):
            spec = self.editor.get("1.0", "end")
            try:
                meta, chars, dlg = parse_spec(spec, allow_comments=self._allow_comments_var.get(), strict=self._strict_var.get())

                unique_chars = sorted({d.who for d in dlg})
                # subtitle holds the potentially long story title + stats
                self.header.subtitle = f"{meta.title} — {len(unique_chars)} characters • {len(dlg)} messages"
                self.header._redraw()

                self.card_title.set(meta.title or "Untitled")
                self.card_theme.set(meta.theme)
                self.card_aspect.set(meta.aspect)
                self.card_chars.set(str(len({c.name for c in chars} | set(unique_chars))))
                self.card_msgs.set(str(len(dlg)))

                est_sec = self._estimate_duration(dlg, self._wpm_var.get())
                self.card_est.set(self._fmt_mmss(est_sec))

                counts: Dict[str, int] = {}
                for d in dlg:
                    counts[d.who] = counts.get(d.who, 0) + 1

                for i in self.tree.get_children():
                    self.tree.delete(i)
                for name in sorted(counts.keys()):
                    self.tree.insert("", "end", values=(name, counts[name]))

                total_chars = sum(len(d.text) for d in dlg)
                words = int(round(total_chars / 5.0))
                self._set_status(f"Parsed {len(dlg)} messages, {len(unique_chars)} speakers • {words} words • Est. {self._fmt_mmss(est_sec)} @ {self._wpm_var.get()} WPM.")
            except Exception as e:
                self.header.subtitle = f"⚠️ Parse error: {e}"
                self.header._redraw()
                self.card_title.set("-")
                self.card_theme.set("-")
                self.card_aspect.set("-")
                self.card_chars.set("0")
                self.card_msgs.set("0")
                self.card_est.set("00:00")
                for i in self.tree.get_children():
                    self.tree.delete(i)
                self._set_status(f"Parse error: {e}")

# -------------------------- CLI & Tests --------------------------
def run_tests() -> int:
    failures = 0
    try:
        m, c, d = parse_spec("""
            #title: T
            #aspect: horizontal
            #theme: light
            #background: bg_builtin
            #character: A | left  | #123456 | #000000 | a.jpg
            #character: B | right | #abcdef | #ffffff | b.png
            A: hello
            B: there
            C: also here
        """, allow_comments=True, strict=False)
        assert m.title == "T" and m.aspect == "horizontal" and m.theme == "light"
        cfg = build_config_app_schema(m, c, d, add_comment_rows=True)
        assert "config.json" not in cfg  # just to ensure it's a dict
        s = json.dumps(cfg)
        assert '"name": "T"' in s and '"messages"' in s and '"characters"' in s
    except Exception as e:
        logger.exception("Test failed: %s", e)
        failures += 1

    print("Tests:", "OK" if failures == 0 else f"{failures} failure(s)")
    return failures

def main():
    ap = argparse.ArgumentParser(description="Texting Story Builder (GUI + CLI)")
    ap.add_argument("--test", action="store_true", help="run unit tests and exit")
    ap.add_argument("--build", action="store_true", help="build a .story bundle (headless/CLI)")
    ap.add_argument("--spec", type=str, help="path to spec file (for --build)")
    ap.add_argument("--assets", type=str, help="assets directory (optional)")
    ap.add_argument("--out", type=str, help="output .story path (for --build)")
    ap.add_argument("--strict", action="store_true", help="strict parse & build (CLI)")
    ap.add_argument("--comments", action="store_true", help="allow comments (parse) (CLI)")
    ap.add_argument("--commentrows", action="store_true", help="add comment rows (output) (CLI)")
    ap.add_argument("--theme", choices=["dark", "light"], default="dark", help="initial theme for GUI")
    args = ap.parse_args()

    if args.test:
        sys.exit(run_tests())

    if args.build:
        if not args.spec or not args.out:
            print("--build requires --spec and --out", file=sys.stderr)
            return 2
        txt = Path(args.spec).read_text(encoding="utf-8")
        meta, chars, dlg = parse_spec(txt, allow_comments=args.comments, strict=args.strict)
        cfg = build_config_app_schema(meta, chars, dlg, add_comment_rows=args.commentrows)
        out = build_story_zip(cfg, args.assets, args.out, strict=args.strict)
        print(out)
        return 0

    if not GUI_AVAILABLE:
        print("GUI not available:", GUI_IMPORT_ERROR, file=sys.stderr)
        print("You can still use --build or --test.", file=sys.stderr)
        return 0

    # GUI path
    theme = "darkly" if args.theme == "dark" else "flatly"
    app = StoryApp(themename=theme)
    try:
        app.place_window_center()
    except Exception:
        pass
    app.mainloop()
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        logger.exception("Fatal error: %s", e)
        print("Fatal error:", e, file=sys.stderr)
        sys.exit(1)
