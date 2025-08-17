#!/usr/bin/env python3
# Writer Assistant — characters with colors + colored export
# - Character list with quick cycling
# - Ctrl/⌘ + Scroll or hold '1' + Scroll to change active speaker
# - 1..X selects character directly
# - Enter inserts "Speaker: " automatically
# - Import characters from #character: lines (keeps side/bubble/font/avatar)
# - Edit character metadata (side, bubble color, font color, avatar)
# - Export .txt with optional #character header (colors included), and option to export both sides
# - Save/Load .json persists metadata
# - Direction randomizer button (prevents all-left/all-right)
# - ttkbootstrap styling

from __future__ import annotations

import re
import sys
import json
import random
from dataclasses import dataclass, field, asdict
from typing import List, Optional, Tuple, Dict

import tkinter as tk
from tkinter import filedialog, messagebox, colorchooser
import ttkbootstrap as tb
from ttkbootstrap.constants import *

# ---------- Models ----------

@dataclass
class Character:
    name: str
    side: str = "left"           # "left" or "right"
    bubble_hex: str = "#E9E9EB"
    font_hex: str = "#000000"
    avatar: str = ""

@dataclass
class Project:
    characters: List[Character] = field(default_factory=lambda: [Character("Alice"), Character("Bob")])
    active_index: int = 0
    text: str = ""  # editor holds content

# Regex to match the character lines exactly as requested by client 
CHAR_RE = re.compile(
    r"^\s*#character:\s*(?P<name>[^|#]+?)\s*\|\s*(?P<side>left|right)\s*\|\s*"
    r"(?P<bg>#[0-9A-Fa-f]{3,6})\s*\|\s*(?P<fg>#[0-9A-Fa-f]{3,6})\s*\|\s*(?P<img>\S+)\s*$",
    re.IGNORECASE,
)
DIALOGUE_RE = re.compile(r"^\s*([^:\n]+):\s*(.*)$")
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{3}([0-9A-Fa-f]{3})?$")

# ---------- App ----------

class WriterAssistant(tb.Window):
    def __init__(self):
        super().__init__(themename="darkly")
        self.title("Writer Assistant — Chat Script")
        self.geometry("1180x780")
        self.minsize(960, 640)

        self.project = Project()
        self._hold_one = False
        self._platform = self._detect_platform()

        self._build_ui()
        self._bind_keys()
        self._refresh_chars()
        self._apply_active_speaker_prefix(new_buffer=True)

    # ---------- UI ----------

    def _build_ui(self):
        # Header
        header = tb.Frame(self, padding=10)
        header.pack(fill=X)
        tb.Label(header, text="Writer Assistant", font=("Segoe UI", 18, "bold")).pack(side="left")
        self.lbl_active = tb.Label(header, text="", bootstyle="info", padding=(10, 4), font=("Segoe UI", 11, "bold"))
        self.lbl_active.pack(side="right")

        # Toolbar
        bar = tb.Frame(self, padding=(10, 6, 10, 0))
        bar.pack(fill=X)

        tb.Button(bar, text="New", command=self.new_project, bootstyle="secondary-outline").pack(side="left")
        tb.Button(bar, text="Open .txt", command=self.open_txt, bootstyle="secondary-outline").pack(side="left", padx=6)
        tb.Button(bar, text="Save .txt", command=self.save_txt, bootstyle="secondary").pack(side="left")
        tb.Button(bar, text="Save .json", command=self.save_json, bootstyle="secondary-outline").pack(side="left", padx=6)
        tb.Button(bar, text="Load .json", command=self.load_json, bootstyle="secondary-outline").pack(side="left", padx=0)

        tb.Separator(bar, orient="vertical").pack(side="left", fill=Y, padx=10)
        tb.Button(bar, text="Import Characters…", command=self.import_characters_from_txt, bootstyle="info").pack(side="left")
        tb.Button(bar, text="Insert Speaker", command=self.insert_speaker_prefix, bootstyle="secondary-outline").pack(side="left", padx=6)

        # NEW: Randomize sides
        tb.Button(bar, text="Randomize Sides", command=self.randomize_sides, bootstyle="warning").pack(side="left", padx=(10,0))

        # Export options
        tb.Separator(bar, orient="vertical").pack(side="left", fill=Y, padx=10)
        self._export_hdr_var = tk.BooleanVar(value=True)
        self._export_both_sides_var = tk.BooleanVar(value=True)
        tb.Checkbutton(bar, text="Include #character header", variable=self._export_hdr_var).pack(side="left")
        tb.Checkbutton(bar, text="Duplicate both sides", variable=self._export_both_sides_var).pack(side="left", padx=(10,0))

        # Split
        body = tb.Panedwindow(self, orient="horizontal")
        body.pack(fill=BOTH, expand=True, padx=12, pady=12)

        # Left: characters + editor panel
        left = tb.Frame(body, padding=10, bootstyle="secondary")
        body.add(left, weight=2)

        tb.Label(left, text="Characters", font=("Segoe UI", 11, "bold")).pack(anchor="w")

        self.listbox = tk.Listbox(left, activestyle="dotbox", exportselection=False, font=("Segoe UI", 11))
        self.listbox.pack(fill=BOTH, expand=True, pady=(6, 6))
        self.listbox.bind("<<ListboxSelect>>", lambda e: self._on_select_listbox())

        # Add/rename row
        row_top = tb.Frame(left)
        row_top.pack(fill=X)
        self.entry_name = tb.Entry(row_top)
        self.entry_name.pack(side="left", fill=X, expand=True, padx=(0, 6))
        tb.Button(row_top, text="Add", command=self.add_character, bootstyle="success").pack(side="left")
        tb.Button(row_top, text="Rename", command=self.rename_character, bootstyle="warning-outline").pack(side="left", padx=6)

        # Move/remove row
        row_mid = tb.Frame(left)
        row_mid.pack(fill=X, pady=(6, 6))
        tb.Button(row_mid, text="Remove", command=self.remove_character, bootstyle="danger-outline").pack(side="left")
        tb.Button(row_mid, text="↑", width=3, command=lambda: self.move_character(-1)).pack(side="left", padx=(6, 0))
        tb.Button(row_mid, text="↓", width=3, command=lambda: self.move_character(1)).pack(side="left", padx=6)

        # Metadata editor (side / colors / avatar)
        meta = tb.Labelframe(left, text="Character Settings", padding=10)
        meta.pack(fill=X)

        frm_a = tb.Frame(meta); frm_a.pack(fill=X, pady=(0,6))
        tb.Label(frm_a, text="Side", width=10).pack(side="left")
        self.combo_side = tb.Combobox(frm_a, values=["left","right"], width=8, state="readonly")
        self.combo_side.set("left")
        self.combo_side.pack(side="left", padx=(0,12))

        tb.Label(frm_a, text="Bubble", width=8).pack(side="left")
        self.entry_bubble = tb.Entry(frm_a, width=12)
        self.entry_bubble.insert(0, "#E9E9EB")
        self.entry_bubble.pack(side="left")
        tb.Button(frm_a, text="Pick", command=lambda: self._pick_color(self.entry_bubble)).pack(side="left", padx=(6,12))

        tb.Label(frm_a, text="Text", width=6).pack(side="left")
        self.entry_font = tb.Entry(frm_a, width=12)
        self.entry_font.insert(0, "#000000")
        self.entry_font.pack(side="left")
        tb.Button(frm_a, text="Pick", command=lambda: self._pick_color(self.entry_font)).pack(side="left", padx=(6,0))

        frm_b = tb.Frame(meta); frm_b.pack(fill=X)
        tb.Label(frm_b, text="Avatar", width=10).pack(side="left")
        self.entry_avatar = tb.Entry(frm_b)
        self.entry_avatar.pack(side="left", fill=X, expand=True, padx=(0,6))
        tb.Button(frm_b, text="Apply to Selected", command=self.apply_metadata_to_selected, bootstyle="primary").pack(side="left")

        tb.Label(left,
                 text="Tips: Ctrl/⌘ + Scroll or hold '1' + Scroll to cycle • 1–9 selects character",
                 bootstyle="secondary").pack(anchor="w", pady=(8,0))

        # Right: script editor
        right = tb.Frame(body, padding=10, bootstyle="secondary")
        body.add(right, weight=3)

        tb.Label(right, text="Script", font=("Segoe UI", 11, "bold")).pack(anchor="w")

        self.text = tk.Text(right, wrap="word", font=("Cascadia Code", 12), undo=True)
        self.text.pack(fill=BOTH, expand=True, pady=(6, 6))
        self.text.bind("<Return>", self._on_enter_new_message)

        # Status bar
        self.status = tk.StringVar(value="Ready")
        tb.Label(self, textvariable=self.status, anchor="w", bootstyle="secondary", padding=(8,4)).pack(fill=X, side="bottom")

    # ---------- Helpers ----------

    def _detect_platform(self) -> str:
        if sys.platform == "darwin":
            return "mac"
        if sys.platform.startswith("win"):
            return "win"
        return "linux"

    def _active_name(self) -> str:
        if not self.project.characters:
            return "Speaker"
        i = max(0, min(self.project.active_index, len(self.project.characters)-1))
        return self.project.characters[i].name

    def _set_status(self, msg: str):
        self.status.set(msg)

    def _refresh_chars(self):
        self.listbox.delete(0, "end")
        for ch in self.project.characters:
            self.listbox.insert("end", ch.name)
        if self.project.characters:
            i = max(0, min(self.project.active_index, len(self.project.characters)-1))
            self.project.active_index = i
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(i)
            self.listbox.see(i)
            self._load_metadata_into_form(self.project.characters[i])
        self._update_active_badge()

    def _update_active_badge(self):
        self.lbl_active.configure(text=f"Active: {self._active_name()}")

    def _load_metadata_into_form(self, ch: Character):
        self.entry_name.delete(0, "end")
        self.entry_name.insert(0, ch.name)
        self.combo_side.set(ch.side if ch.side in ("left","right") else "left")
        self.entry_bubble.delete(0, "end"); self.entry_bubble.insert(0, ch.bubble_hex or "#E9E9EB")
        self.entry_font.delete(0, "end"); self.entry_font.insert(0, ch.font_hex or "#000000")
        self.entry_avatar.delete(0, "end"); self.entry_avatar.insert(0, ch.avatar or "")

    def _pick_color(self, entry: tk.Entry):
        try:
            initial = entry.get().strip() or "#ffffff"
        except Exception:
            initial = "#ffffff"
        rgb, hx = colorchooser.askcolor(color=initial, title="Pick Color")
        if hx:
            entry.delete(0, "end")
            entry.insert(0, hx.upper())

    # ---------- Character ops ----------

    def add_character(self):
        name = self.entry_name.get().strip()
        if not name:
            messagebox.showwarning("No name", "Enter a character name first.")
            return
        ch = Character(
            name=name,
            side=self.combo_side.get() or "left",
            bubble_hex=(self.entry_bubble.get().strip() or "#E9E9EB"),
            font_hex=(self.entry_font.get().strip() or "#000000"),
            avatar=self.entry_avatar.get().strip()
        )
        if not HEX_RE.match(ch.bubble_hex): ch.bubble_hex = "#E9E9EB"
        if not HEX_RE.match(ch.font_hex): ch.font_hex = "#000000"
        self.project.characters.append(ch)
        self.project.active_index = len(self.project.characters) - 1
        self._refresh_chars()
        self._set_status(f"Added character: {name}")

    def rename_character(self):
        sel = self.listbox.curselection()
        if not sel:
            messagebox.showwarning("No selection", "Select a character to rename.")
            return
        idx = sel[0]
        newname = self.entry_name.get().strip()
        if not newname:
            messagebox.showwarning("No name", "Enter a new name first.")
            return
        self.project.characters[idx].name = newname
        self.project.active_index = idx
        self._refresh_chars()
        self._set_status(f"Renamed to: {newname}")

    def remove_character(self):
        sel = self.listbox.curselection()
        if not sel:
            messagebox.showwarning("No selection", "Select a character to remove.")
            return
        idx = sel[0]
        name = self.project.characters[idx].name
        del self.project.characters[idx]
        self.project.active_index = max(0, min(idx, len(self.project.characters)-1))
        self._refresh_chars()
        self._set_status(f"Removed: {name}")

    def move_character(self, delta: int):
        sel = self.listbox.curselection()
        if not sel:
            return
        i = sel[0]
        j = i + delta
        if j < 0 or j >= len(self.project.characters):
            return
        self.project.characters[i], self.project.characters[j] = self.project.characters[j], self.project.characters[i]
        self.project.active_index = j
        self._refresh_chars()

    def apply_metadata_to_selected(self):
        sel = self.listbox.curselection()
        if not sel:
            messagebox.showwarning("No selection", "Select a character first.")
            return
        idx = sel[0]
        ch = self.project.characters[idx]
        ch.side = self.combo_side.get() or "left"
        bub = self.entry_bubble.get().strip() or "#E9E9EB"
        fnt = self.entry_font.get().strip() or "#000000"
        ch.bubble_hex = bub if HEX_RE.match(bub) else "#E9E9EB"
        ch.font_hex = fnt if HEX_RE.match(fnt) else "#000000"
        ch.avatar = self.entry_avatar.get().strip()
        self._set_status(f"Updated settings for: {ch.name}")

    def _on_select_listbox(self):
        sel = self.listbox.curselection()
        if sel:
            self.project.active_index = sel[0]
            self._update_active_badge()
            self._load_metadata_into_form(self.project.characters[self.project.active_index])

    # ---------- Direction randomizer ----------

    def randomize_sides(self):
        """Assign left/right randomly, but ensure not all on the same side.
           If randomness picks all-left or all-right, fall back to alternating."""
        n = len(self.project.characters)
        if n == 0:
            return
        if n == 1:
            self.project.characters[0].side = "left"
            self._refresh_chars()
            self._set_status("Single character set to left.")
            return

        # Try random assignment
        sides = [random.choice(("left", "right")) for _ in range(n)]
        if len(set(sides)) == 1:
            # All the same -> alternate
            start = random.choice(("left", "right"))
            alt = []
            cur = start
            for _ in range(n):
                alt.append(cur)
                cur = "right" if cur == "left" else "left"
            sides = alt

        for ch, side in zip(self.project.characters, sides):
            ch.side = side

        self._refresh_chars()
        self._set_status("Sides randomized.")

    # ---------- Input model ----------

    def _bind_keys(self):
        # Number keys 1..9 -> select character
        for n in range(1, 10):
            self.bind_all(str(n), lambda e, n=n: self._select_n(n))

        # Hold '1' + scroll
        self.bind_all("<KeyPress-1>", lambda e: self._set_hold_one(True))
        self.bind_all("<KeyRelease-1>", lambda e: self._set_hold_one(False))

        # Ctrl/Command + Scroll
        if self._platform == "mac":
            self.text.bind("<MouseWheel>", self._on_mousewheel_mac)
        else:
            self.text.bind("<MouseWheel>", self._on_mousewheel_winlinux)
            self.text.bind("<Button-4>", self._on_button4)  # linux up
            self.text.bind("<Button-5>", self._on_button5)  # linux down

        # Insert speaker manually
        self.bind_all("<Control-Return>", lambda e: (self.insert_speaker_prefix(), "break"))
        if self._platform == "mac":
            self.bind_all("<Command-Return>", lambda e: (self.insert_speaker_prefix(), "break"))

    def _select_n(self, n: int):
        if 1 <= n <= len(self.project.characters):
            self.project.active_index = n - 1
            self._refresh_chars()
            self._set_status(f"Active speaker: {self._active_name()}")

    def _set_hold_one(self, flag: bool):
        self._hold_one = flag

    # Wheel handlers
    def _cycle_speaker(self, direction: int):
        if not self.project.characters:
            return
        self.project.active_index = (self.project.active_index + direction) % len(self.project.characters)
        self._refresh_chars()
        self._apply_active_speaker_prefix()
        self._set_status(f"Active speaker: {self._active_name()}")

    def _on_mousewheel_winlinux(self, event):
        ctrl = (event.state & 0x0004) != 0  # Control pressed
        if ctrl or self._hold_one:
            direction = -1 if event.delta > 0 else 1
            self._cycle_speaker(direction)
            return "break"

    def _on_button4(self, event):
        if self._hold_one:
            self._cycle_speaker(-1); return "break"

    def _on_button5(self, event):
        if self._hold_one:
            self._cycle_speaker(1); return "break"

    def _on_mousewheel_mac(self, event):
        command = (event.state & 0x0004) != 0
        if command or self._hold_one:
            direction = -1 if event.delta > 0 else 1
            self._cycle_speaker(direction)
            return "break"

    # ----- Message entry model -----

    def _current_line_text(self) -> str:
        idx = self.text.index("insert linestart")
        return self.text.get(idx, idx + " lineend")

    def _line_has_prefix(self) -> bool:
        line = self._current_line_text()
        return bool(re.match(r"^[^:\n]+:\s", line))

    def _replace_line_prefix(self, name: str):
        idx_start = self.text.index("insert linestart")
        line = self._current_line_text()
        if m := re.match(r"^([^:\n]+:\s)(.*)$", line):
            rest = m.group(2)
            self.text.delete(idx_start, idx_start + " lineend")
            self.text.insert(idx_start, f"{name}: {rest}")
        else:
            self.text.insert(idx_start, f"{name}: ")

    def _apply_active_speaker_prefix(self, new_buffer: bool=False):
        try:
            content = self.text.get("1.0", "end-1c")
        except tk.TclError:
            return
        if new_buffer and content.strip():
            return
        if not content.strip():
            self.text.insert("1.0", f"{self._active_name()}: ")
            self.text.mark_set("insert", "1.0 lineend")
            return
        if not self._line_has_prefix():
            self._replace_line_prefix(self._active_name())

    def insert_speaker_prefix(self):
        self._replace_line_prefix(self._active_name())
        self.text.see("insert")

    def _on_enter_new_message(self, event):
        self.text.insert("insert", "\n" + f"{self._active_name()}: ")
        return "break"

    # ---------- Importers ----------

    def _parse_char_lines(self, content: str) -> List[Character]:
        """Parse #character lines into Character objects. Deduplicate by name (first wins)."""
        found: Dict[str, Character] = {}
        for raw in content.splitlines():
            m = CHAR_RE.match(raw)
            if not m:
                continue
            name = m.group("name").strip()
            if name in found:
                # ignore duplicates (left/right variants); keep the first one seen
                continue
            side = m.group("side").strip().lower()
            bg = m.group("bg").strip()
            fg = m.group("fg").strip()
            img = m.group("img").strip()
            if not HEX_RE.match(bg): bg = "#E9E9EB"
            if not HEX_RE.match(fg): fg = "#000000"
            found[name] = Character(name=name, side=side, bubble_hex=bg, font_hex=fg, avatar=img)
        return list(found.values())

    def _parse_dialogue_names(self, content: str) -> List[str]:
        names: List[str] = []
        seen = set()
        for raw in content.splitlines():
            m = DIALOGUE_RE.match(raw)
            if m:
                nm = m.group(1).strip()
                if nm not in seen:
                    seen.add(nm)
                    names.append(nm)
        return names

    def import_characters_from_txt(self):
        path = filedialog.askopenfilename(
            title="Import Characters from .txt",
            filetypes=[("Text file","*.txt"),("All files","*.*")]
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()

            chars = self._parse_char_lines(content)
            if not chars:
                messagebox.showwarning("No #character lines", "No valid #character: lines were found in this file.")
                return

            self.project.characters = chars
            self.project.active_index = 0
            self._refresh_chars()
            self._set_status(f"Imported {len(chars)} characters.")
        except Exception as e:
            messagebox.showerror("Import failed", str(e))

    # ---------- File I/O ----------

    def _emit_character_header(self, both_sides: bool) -> str:
        """Create #character header lines (with colors) for export."""
        lines: List[str] = []
        for ch in self.project.characters:
            left_line  = f"#character: {ch.name} | left  | {ch.bubble_hex.upper()} | {ch.font_hex.upper()} | {ch.avatar or (ch.name.lower()+'.jpg')}"
            right_line = f"#character: {ch.name} | right | {ch.bubble_hex.upper()} | {ch.font_hex.upper()} | {ch.avatar or (ch.name.lower()+'.jpg')}"
            if both_sides:
                lines.append(left_line)
                lines.append(right_line)
            else:
                # honor chosen side; still export a single line
                side_line = left_line if (ch.side or 'left') == 'left' else right_line
                lines.append(side_line)
        return "\n".join(lines)

    def save_txt(self):
        path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Text file","*.txt")], title="Save script as .txt")
        if not path:
            return

        script = self._normalize_to_script()
        out_parts: List[str] = []
        if self._export_hdr_var.get():
            hdr = self._emit_character_header(self._export_both_sides_var.get())
            if hdr.strip():
                out_parts.append(hdr)
                out_parts.append("")  # blank line between header and script
        out_parts.append(script.strip())
        content = "\n".join(out_parts).rstrip() + "\n"

        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            self._set_status(f"Saved script: {path}")
        except Exception as e:
            messagebox.showerror("Save failed", str(e))

    def open_txt(self):
        path = filedialog.askopenfilename(filetypes=[("Text file","*.txt"),("All files","*.*")], title="Open .txt script")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()

            # Update editor
            self.text.delete("1.0", "end")
            self.text.insert("1.0", content)

            # Import characters (if present)
            imported_chars = self._parse_char_lines(content)

            if imported_chars:
                self.project.characters = imported_chars
            else:
                # Seed from dialogue names
                names = self._parse_dialogue_names(content)
                if names:
                    self.project.characters = [Character(n) for n in names]
                else:
                    self.project.characters = [Character("Alice"), Character("Bob")]

            # Ensure every dialogue speaker is present
            for nm in self._parse_dialogue_names(content):
                if not any(c.name == nm for c in self.project.characters):
                    self.project.characters.append(Character(nm))

            self.project.active_index = 0
            self._refresh_chars()
            self._set_status(f"Loaded: {path}")
        except Exception as e:
            messagebox.showerror("Open failed", str(e))

    def save_json(self):
        path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("JSON","*.json")], title="Save project (.json)")
        if not path:
            return
        data = {
            "characters": [asdict(c) for c in self.project.characters],
            "active": self.project.active_index,
            "text": self._normalize_to_script()
        }
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            self._set_status(f"Saved project: {path}")
        except Exception as e:
            messagebox.showerror("Save failed", str(e))

    def load_json(self):
        path = filedialog.askopenfilename(filetypes=[("JSON","*.json"),("All files","*.*")], title="Load project (.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            chars_in = data.get("characters", [])
            if chars_in and isinstance(chars_in[0], dict):
                self.project.characters = [Character(**c) for c in chars_in]
            else:
                self.project.characters = [Character(n) for n in data.get("characters", [])] or [Character("Alice"), Character("Bob")]
            self.project.active_index = int(data.get("active", 0)) if self.project.characters else 0
            self.text.delete("1.0", "end")
            self.text.insert("1.0", data.get("text", ""))
            self._refresh_chars()
            self._set_status(f"Loaded project: {path}")
        except Exception as e:
            messagebox.showerror("Load failed", str(e))

    def new_project(self):
        if not messagebox.askyesno("New project", "Discard current content and start a new project?"):
            return
        self.project = Project()
        self.text.delete("1.0", "end")
        self._refresh_chars()
        self._apply_active_speaker_prefix(new_buffer=True)
        self._set_status("New project created")

    # Normalize to "Name: message"
    def _normalize_to_script(self) -> str:
        lines_out: List[str] = []
        for raw in self.text.get("1.0", "end-1c").splitlines():
            if not raw.strip():
                continue
            m = DIALOGUE_RE.match(raw)
            if m:
                name = m.group(1).strip()
                msg = m.group(2)
                lines_out.append(f"{name}: {msg}")
            else:
                if lines_out:
                    lines_out[-1] = lines_out[-1] + " " + raw.strip()
                else:
                    lines_out.append(f"{self._active_name()}: {raw.strip()}")
        return "\n".join(lines_out) + ("\n" if lines_out else "")

# ---------- Main ----------

if __name__ == "__main__":
    try:
        app = WriterAssistant()
        app.place_window_center()
        app.mainloop()
    except Exception as e:
        print("Fatal error:", e, file=sys.stderr)
        sys.exit(1)
