#!/usr/bin/env python3
# story_builder_gui.py — A minimal desktop GUI for building Texting Story .story files
# No external dependencies; uses Tkinter (bundled with Python on Windows/macOS).
#
# Features:
# - New from template
# - Open existing story.txt
# - Edit the spec in-app
# - Choose assets folder
# - Choose output .story path
# - Options: strict mode, comment rows
# - Build and see status/logs

import os, sys, json, re, zipfile
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

# ---------- Core logic (from your build_story.py) ----------

def hex_to_rgb_floats(h: str):
    h = h.strip().lstrip("#")
    if len(h) == 3:
        h = "".join([c*2 for c in h])
    if len(h) != 6:
        h = "555555"
    r = int(h[0:2], 16); g = int(h[2:4], 16); b = int(h[4:6], 16)
    return {"r": float(r), "g": float(g), "b": float(b)}

def parse_spec(text: str):
    meta = {"title":"Untitled","aspect":"vertical","theme":"dark","background":None}
    characters, messages = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line: continue
        low = line.lower()
        if low.startswith("#title:"):
            meta["title"] = line.split(":",1)[1].strip()
        elif low.startswith("#aspect:"):
            v = line.split(":",1)[1].strip().lower()
            meta["aspect"] = v if v in ("vertical","horizontal") else "vertical"
        elif low.startswith("#theme:"):
            v = line.split(":",1)[1].strip().lower()
            meta["theme"] = v if v in ("dark","light") else "dark"
        elif low.startswith("#background:"):
            meta["background"] = line.split(":",1)[1].strip()
        elif low.startswith("#character:"):
            payload = line.split(":",1)[1].strip()
            parts = [p.strip() for p in payload.split("|")]
            if not parts: continue
            name   = parts[0]
            side   = (parts[1].lower() if len(parts)>1 else "left")
            bubble = parts[2] if len(parts)>2 else "#E9E9EB"
            fontc  = parts[3] if len(parts)>3 else "#000000"
            avatar = parts[4] if len(parts)>4 else f"{name.lower()}.jpg"
            characters.append({
                "name": name,
                "side": side if side in ("left","right") else "left",
                "bubble_hex": bubble,
                "font_hex": fontc,
                "avatar": avatar
            })
        else:
            if ":" in line:
                speaker, msg = line.split(":",1)
                messages.append({"name":speaker.strip(),"text":msg.strip()})
    return meta, characters, messages

def build_config_app_schema(meta, characters, messages, add_comment_rows=False):
    char_entries = []
    name_to_id = {}
    id_to_name = {}
    left_id = None
    right_id = None

    for idx, ch in enumerate(characters, start=1):
        cid = idx
        name_to_id[ch["name"]] = cid
        id_to_name[cid] = ch["name"]
        char_entries.append({
            "characterID": cid,
            "name": ch["name"],
            "avatarImageFile": ch["avatar"],
            "color": hex_to_rgb_floats(ch["bubble_hex"]),
            "fontColor": hex_to_rgb_floats(ch["font_hex"]),
            "sound": 0
        })
        if ch["side"] == "left" and left_id is None:
            left_id = cid
        if ch["side"] == "right" and right_id is None:
            right_id = cid

    if left_id is None and char_entries:
        left_id = char_entries[0]["characterID"]
    if right_id is None and len(char_entries) > 1:
        right_id = char_entries[1]["characterID"]

    messages_out = []
    for m in messages:
        speaker = m["name"]
        text = m["text"]
        cid = name_to_id.get(speaker)
        if not cid:
            cid = len(char_entries)+1
            name_to_id[speaker] = cid
            id_to_name[cid] = speaker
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
                messages_out.append({"comment":1,"leftCharacter":cid,"leftMessage":speaker})
            else:
                messages_out.append({"comment":1,"rightCharacter":cid,"rightMessage":speaker})

        if side == "left":
            messages_out.append({"comment":0,"leftCharacter":cid,"leftMessage":text})
        else:
            messages_out.append({"comment":0,"rightCharacter":cid,"rightMessage":text})

    return {
        "name": meta["title"],
        "aspectRatio": meta["aspect"],
        "quality": -1,
        "backgroundImageFile": meta["background"] or "background.jpg",
        "insertVideoTitle": 0,
        "videoTitle": meta["title"],
        "hideCorrections": 0,
        "showTyping": "showTypingNone",
        "speed": -1,
        "typingSound": "typingSoundOff",
        "colorTheme": meta["theme"],
        "leftCharacter": left_id,
        "rightCharacter": right_id,
        "characters": char_entries,
        "messages": messages_out
    }

def build_story_zip(config, assets_dir, out_path, strict=False, log_fn=print):
    files_to_add = []
    missing = []

    # Background — treat bg_* as built-ins (no file required even in strict)
    bg_file = config.get("backgroundImageFile")
    if bg_file:
        bg_path = os.path.join(assets_dir, bg_file)
        is_builtin_bg = bg_file.startswith("bg_")
        if os.path.isfile(bg_path):
            files_to_add.append((bg_path, bg_file))
        else:
            if strict and not is_builtin_bg:
                missing.append(f"Missing background: {bg_path}")
            elif not is_builtin_bg:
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

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("config.json", json.dumps(config, indent=2))
        for src, arc in files_to_add:
            zf.write(src, arcname=arc)

# ---------- GUI ----------

TEMPLATE_TEXT = """#title: My First Story
#aspect: vertical      # vertical or horizontal
#theme: dark           # dark or light
#background: bg_2023-08-18-02-25-31   # app built-in, or use my_bg.jpg for custom (pack in assets)

#character: Alice | left  | #E9E9EB | #000000 | alice.jpg
#character: Bob   | right | #1F8AF7 | #FFFFFF | bob.jpg

Alice: Hey Bob, how’s it going?
Bob: Pretty good! Just trying out this story builder.
Alice: Nice, looks like it works!
"""

class StoryBuilderGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Texting Story Builder")
        self.geometry("900x700")

        self.input_path = tk.StringVar()
        self.assets_dir = tk.StringVar()
        self.output_path = tk.StringVar()
        self.strict_var = tk.BooleanVar(value=False)
        self.comments_var = tk.BooleanVar(value=False)

        self._build_widgets()

    def _build_widgets(self):
        pad = {"padx": 8, "pady": 6}

        top = ttk.Frame(self)
        top.pack(fill="x", **pad)

        ttk.Label(top, text="Input spec:").grid(row=0, column=0, sticky="w")
        ttk.Entry(top, textvariable=self.input_path, width=70).grid(row=0, column=1, sticky="we")
        ttk.Button(top, text="Open...", command=self.open_spec).grid(row=0, column=2, padx=4)
        ttk.Button(top, text="Save As...", command=self.save_spec_as).grid(row=0, column=3, padx=4)
        ttk.Button(top, text="New from Template", command=self.load_template).grid(row=0, column=4, padx=4)

        ttk.Label(top, text="Assets folder:").grid(row=1, column=0, sticky="w")
        ttk.Entry(top, textvariable=self.assets_dir, width=70).grid(row=1, column=1, sticky="we")
        ttk.Button(top, text="Browse...", command=self.choose_assets).grid(row=1, column=2, padx=4)

        ttk.Label(top, text="Output .story:").grid(row=2, column=0, sticky="w")
        ttk.Entry(top, textvariable=self.output_path, width=70).grid(row=2, column=1, sticky="we")
        ttk.Button(top, text="Browse...", command=self.choose_output).grid(row=2, column=2, padx=4)

        ttk.Checkbutton(top, text="Strict mode", variable=self.strict_var).grid(row=3, column=1, sticky="w")
        ttk.Checkbutton(top, text="Add comment rows", variable=self.comments_var).grid(row=3, column=2, sticky="w")
        ttk.Button(top, text="Build .story", command=self.build_story).grid(row=3, column=4, sticky="e")

        for i in range(5):
            top.grid_columnconfigure(i, weight=1 if i==1 else 0)

        # Editor
        editor_frame = ttk.LabelFrame(self, text="Story spec (edit here)")
        editor_frame.pack(fill="both", expand=True, **pad)
        self.text = tk.Text(editor_frame, wrap="word", height=24)
        self.text.pack(fill="both", expand=True, padx=6, pady=6)

        # Log
        log_frame = ttk.LabelFrame(self, text="Log")
        log_frame.pack(fill="both", expand=False, **pad)
        self.log_box = tk.Text(log_frame, height=8, wrap="word", state="disabled")
        self.log_box.pack(fill="both", expand=True, padx=6, pady=6)

        # Preload template
        self.text.insert("1.0", TEMPLATE_TEXT)

    # ----- UI helpers -----

    def log(self, msg: str):
        self.log_box.config(state="normal")
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")
        self.log_box.config(state="disabled")

    def open_spec(self):
        path = filedialog.askopenfilename(title="Open story spec",
                                          filetypes=[("Text files","*.txt"),("All files","*.*")])
        if not path: return
        self.input_path.set(path)
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
            self.text.delete("1.0", "end")
            self.text.insert("1.0", content)
            if not self.assets_dir.get():
                self.assets_dir.set(os.path.dirname(path))
            self.log(f"Loaded spec: {path}")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to open file:\n{e}")

    def save_spec_as(self):
        path = filedialog.asksaveasfilename(defaultextension=".txt",
                                            filetypes=[("Text files","*.txt"),("All files","*.*")],
                                            title="Save spec as")
        if not path: return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.text.get("1.0","end-1c"))
            self.input_path.set(path)
            if not self.assets_dir.get():
                self.assets_dir.set(os.path.dirname(path))
            self.log(f"Saved spec to: {path}")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to save file:\n{e}")

    def load_template(self):
        self.text.delete("1.0", "end")
        self.text.insert("1.0", TEMPLATE_TEXT)
        self.log("Template loaded into editor.")

    def choose_assets(self):
        d = filedialog.askdirectory(title="Choose assets folder")
        if d:
            self.assets_dir.set(d)
            self.log(f"Assets folder: {d}")

    def choose_output(self):
        path = filedialog.asksaveasfilename(defaultextension=".story",
                                            filetypes=[("Texting Story package","*.story"),("All files","*.*")],
                                            title="Save .story as")
        if path:
            self.output_path.set(path)

    def build_story(self):
        text = self.text.get("1.0", "end-1c")
        if not text.strip():
            messagebox.showwarning("Empty spec", "Please enter or open a story spec first.")
            return

        assets = self.assets_dir.get().strip() or "."
        outp = self.output_path.get().strip()
        if not outp:
            messagebox.showwarning("No output", "Please choose an output .story file.")
            return

        strict = self.strict_var.get()
        add_comments = self.comments_var.get()

        try:
            meta, chars, msgs = parse_spec(text)
            cfg = build_config_app_schema(meta, chars, msgs, add_comment_rows=add_comments)
            os.makedirs(os.path.dirname(os.path.abspath(outp)) or ".", exist_ok=True)
            self.log(f"Building: {outp}")
            self.log(f"Assets dir: {assets}")
            build_story_zip(cfg, assets, outp, strict=strict, log_fn=self.log)
            self.log("Done.")
            messagebox.showinfo("Success", f"Built {os.path.basename(outp)}")
        except FileNotFoundError as e:
            self.log(str(e))
            messagebox.showerror("Missing files (strict)", str(e))
        except Exception as e:
            self.log(f"Error: {e}")
            messagebox.showerror("Error", f"Build failed:\n{e}")

if __name__ == "__main__":
    app = StoryBuilderGUI()
    app.mainloop()
# ---------- End of story_builder_gui.py ----------