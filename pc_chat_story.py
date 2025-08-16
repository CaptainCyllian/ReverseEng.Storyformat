#!/usr/bin/env python3
# pc_chat_story.py — desktop TextingStory-like player/exporter (MP4 with optional M4A)
# - Per-message timing by text length
# - Prompts for ffmpeg path if not on PATH
# - Safe-area rendering + letterboxed background
# - FIX: avatar placement (no overlap; always visible on left)

import io, os, sys, json, zipfile, shutil, subprocess
from dataclasses import dataclass
from typing import List, Optional, Dict, Any, Tuple

import tkinter as tk
from tkinter import filedialog, messagebox
import ttkbootstrap as tb
from ttkbootstrap.constants import *
from PIL import Image, ImageTk, ImageDraw, ImageFont

APP_TITLE = "PC Chat Story (MVP)"
CANVAS_SIZE = (720, 1280)  # portrait
SAFE_INSET = 24
SAFE = (SAFE_INSET, SAFE_INSET, CANVAS_SIZE[0]-SAFE_INSET, CANVAS_SIZE[1]-SAFE_INSET)

# ---------------------------- Data Models ----------------------------

@dataclass
class Character:
    id: int
    name: str
    avatar: Optional[Image.Image]
    bubble_rgb: Tuple[int,int,int]
    font_rgb: Tuple[int,int,int]
    side: str  # "left" or "right"

@dataclass
class Message:
    side: str           # "left" or "right"
    text: str
    cid: Optional[int]
    is_comment: bool = False

@dataclass
class Story:
    title: str
    theme: str
    background: Optional[Image.Image]
    characters: Dict[int, Character]
    messages: List[Message]

# ---------------------------- Story Loader ----------------------------

def _rgb_from_floats(d: Dict[str, float]) -> Tuple[int,int,int]:
    r = int(d.get("r", 0)); g = int(d.get("g", 0)); b = int(d.get("b", 0))
    return (max(0,min(255,r)), max(0,min(255,g)), max(0,min(255,b)))

def load_story(path: str) -> Story:
    import io as _io
    with zipfile.ZipFile(path, "r") as zf:
        with zf.open("config.json") as f:
            cfg = json.loads(f.read().decode("utf-8"))

        bg_img = None
        bg_name = cfg.get("backgroundImageFile")
        if bg_name and (bg_name in zf.namelist()):
            with zf.open(bg_name) as bf:
                bg_img = Image.open(_io.BytesIO(bf.read())).convert("RGB")

        chars: Dict[int, Character] = {}
        left_id = cfg.get("leftCharacter")
        right_id = cfg.get("rightCharacter")
        avatars_cache: Dict[str, Image.Image] = {}

        for ch in cfg.get("characters", []):
            cid = int(ch["characterID"])
            name = ch.get("name", f"C{cid}")
            bubble = _rgb_from_floats(ch.get("color", {"r":233,"g":233,"b":235}))
            fontc = _rgb_from_floats(ch.get("fontColor", {"r":0,"g":0,"b":0}))
            avatar = None
            avatar_name = ch.get("avatarImageFile")
            if avatar_name and avatar_name in zf.namelist():
                if avatar_name not in avatars_cache:
                    with zf.open(avatar_name) as af:
                        avatars_cache[avatar_name] = Image.open(_io.BytesIO(af.read())).convert("RGBA")
                avatar = avatars_cache[avatar_name]
            side = "left" if cid == left_id else ("right" if cid == right_id else "left")
            chars[cid] = Character(id=cid, name=name, avatar=avatar, bubble_rgb=bubble, font_rgb=fontc, side=side)

        msgs: List[Message] = []
        for row in cfg.get("messages", []):
            is_comment = bool(row.get("comment", 0))
            if "leftMessage" in row:
                cid = int(row.get("leftCharacter", 0)) or None
                txt = row["leftMessage"]
                msgs.append(Message("left", txt if not is_comment else row.get("leftMessage"), cid, is_comment))
            elif "rightMessage" in row:
                cid = int(row.get("rightCharacter", 0)) or None
                txt = row["rightMessage"]
                msgs.append(Message("right", txt if not is_comment else row.get("rightMessage"), cid, is_comment))

        return Story(
            title=cfg.get("name","Untitled"),
            theme=cfg.get("colorTheme","dark"),
            background=bg_img,
            characters=chars,
            messages=msgs
        )

# ---------------------------- Renderer ----------------------------

class ChatRenderer:
    def __init__(self, story: Story, size: Tuple[int,int]=(720,1280), font_name: Optional[str]=None):
        self.story = story
        self.w, self.h = size
        try:
            self.font_msg = ImageFont.truetype(font_name or "SegoeUI.ttf", 28)
            self.font_label = ImageFont.truetype(font_name or "SegoeUI.ttf", 22)
        except Exception:
            self.font_msg = ImageFont.load_default()
            self.font_label = ImageFont.load_default()

        # theme base
        self.bg_color = (18,18,18) if story.theme == "dark" else (245,245,245)
        self.left_bubble_default = (233,233,235)
        self.right_bubble_default = (31,138,247)
        self.left_font_default = (0,0,0)
        self.right_font_default = (255,255,255)

        # layout
        self.pad = 16
        self.line_spacing = 8
        self.msg_margin = 14
        self.avatar_size = 64
        self.avatar_gap = self.avatar_size + 12  # fixed left gutter width
        self.corner = 22

        self.safe_l, self.safe_t, self.safe_r, self.safe_b = SAFE
        self.safe_w = self.safe_r - self.safe_l

    def _composite_background(self, base: Image.Image) -> None:
        draw_bg = Image.new("RGB", (self.w, self.h), self.bg_color)
        if self.story.background:
            src = self.story.background
            sw, sh = src.size
            scale = min(self.w/sw, self.h/sh)  # contain / letterbox
            nw, nh = int(sw*scale), int(sh*scale)
            bg_resized = src.resize((nw, nh), Image.LANCZOS)
            x = (self.w - nw)//2
            y = (self.h - nh)//2
            draw_bg.paste(bg_resized, (x, y))
        base.paste(draw_bg, (0,0))

    def _wrap_lines(self, draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> List[str]:
        words = text.split(" ")
        lines, cur = [], ""
        for w in words:
            test = (cur + " " + w).strip()
            if draw.textlength(test, font=font) <= max_w or not cur:
                cur = test
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        return lines if lines else [""]

    def render_frame(self, upto_index: int) -> Image.Image:
        img = Image.new("RGB", (self.w, self.h), self.bg_color)
        self._composite_background(img)
        draw = ImageDraw.Draw(img)

        xL = self.safe_l
        xR = self.safe_r
        y = self.safe_t

        for i in range(max(0, upto_index+1)):
            if i >= len(self.story.messages): break
            m = self.story.messages[i]
            is_right = (m.side == "right")
            ch = self.story.characters.get(m.cid or -1)
            bubble_col = (ch.bubble_rgb if ch else (self.right_bubble_default if is_right else self.left_bubble_default))
            font_col = (ch.font_rgb if ch else (self.right_font_default if is_right else self.left_font_default))

            if m.is_comment:
                txt = m.text
                w = int(draw.textlength(txt, font=self.font_label))
                chip_w = w + 16
                chip_h = 30
                draw.rounded_rectangle([xL, y, xL + chip_w, y + chip_h], 12, fill=(0,0,0))
                draw.text((xL+8, y+6), txt, fill=(240,240,240), font=self.font_label)
                y += chip_h + self.msg_margin
                continue

            # ----- bubble sizing -----
            # For left messages, reserve a permanent gutter for the avatar.
            max_bubble_w = self.safe_w - (self.avatar_gap if not is_right else 0) - self.pad
            text_max_w = max_bubble_w - 2*self.pad

            lines = self._wrap_lines(draw, m.text, self.font_msg, text_max_w)
            ascent, descent = self.font_msg.getmetrics()
            line_h = ascent + descent
            total_h = len(lines)*line_h + (len(lines)-1)*self.line_spacing
            text_w = max(int(draw.textlength(line, font=self.font_msg)) for line in lines) if lines else 0

            bubble_w = min(max_bubble_w, text_w + 2*self.pad)
            bubble_h = total_h + 2*self.pad

            if is_right:
                x1 = xR - bubble_w
                x2 = xR
            else:
                x1 = xL + self.avatar_gap
                x2 = x1 + bubble_w

            # clamp in safe area
            x1 = max(x1, xL)
            x2 = min(x2, xR)

            # bubble
            draw.rounded_rectangle([x1, y, x2, y + bubble_h], radius=self.corner, fill=bubble_col)

            # text
            tx = x1 + self.pad
            ty = y + self.pad
            for line in lines:
                draw.text((tx, ty), line, fill=font_col, font=self.font_msg)
                ty += line_h + self.line_spacing

            # ----- avatar (left only) -----
            if not is_right and ch and ch.avatar:
                av = ch.avatar.copy().resize((self.avatar_size, self.avatar_size), Image.LANCZOS)
                # circular mask
                mask = Image.new("L", av.size, 0)
                ImageDraw.Draw(mask).ellipse([0,0,*av.size], fill=255)
                # place in left gutter; center vertically within the bubble (but don't go above bubble top)
                avatar_top = y + max(0, (bubble_h - self.avatar_size) // 2)
                img.paste(av, (xL, avatar_top), mask)

                # advance y by max(bubble, avatar) to prevent vertical overlap
                y += max(bubble_h, self.avatar_size) + self.msg_margin
            else:
                # right side (no avatar): advance by bubble height
                y += bubble_h + self.msg_margin

            if y > self.safe_b - 40:
                break

        return img

# ---------------------------- App UI ----------------------------

class App(tb.Window):
    def __init__(self):
        super().__init__(themename="darkly")
        self.title(APP_TITLE)
        self.geometry("1120x840")
        self.minsize(960, 640)

        self.story: Optional[Story] = None
        self.renderer: Optional[ChatRenderer] = None
        self.play_idx = 0
        self.playing = False

        # timing
        self.fps = 30
        self.per_char_ms = tk.DoubleVar(value=0.03)  # seconds per character
        self.min_hold = tk.DoubleVar(value=0.40)     # minimum seconds per message
        self.tail_hold = tk.DoubleVar(value=1.20)    # seconds after last message
        self.speed = tk.DoubleVar(value=1.0)         # multiplier

        # remembered ffmpeg path for session
        self.ffmpeg_path: Optional[str] = None

        # header
        top = tb.Frame(self, padding=8)
        top.pack(fill=X)
        tb.Button(top, text="Open .story…", command=self.open_story, bootstyle="secondary-outline").pack(side="left")
        tb.Button(top, text="Export MP4…", command=self.export_mp4, bootstyle="success").pack(side="left", padx=6)

        tb.Label(top, text="per-char (s)").pack(side="left", padx=(16,6))
        tb.Entry(top, textvariable=self.per_char_ms, width=6, justify="right").pack(side="left")
        tb.Label(top, text="min (s)").pack(side="left", padx=(12,6))
        tb.Entry(top, textvariable=self.min_hold, width=6, justify="right").pack(side="left")
        tb.Label(top, text="tail (s)").pack(side="left", padx=(12,6))
        tb.Entry(top, textvariable=self.tail_hold, width=6, justify="right").pack(side="left")
        tb.Label(top, text="Speed").pack(side="left", padx=(12,6))
        tb.Scale(top, orient="horizontal", variable=self.speed, from_=0.25, to=3.0, length=180, value=1.0).pack(side="left")

        tb.Button(top, text="Play/Pause", command=self.toggle_play, bootstyle="warning-outline").pack(side="right")
        tb.Button(top, text="Prev", command=self.prev_msg).pack(side="right", padx=6)
        tb.Button(top, text="Next", command=self.next_msg).pack(side="right")

        # canvas + seek
        self.canvas = tk.Canvas(self, width=CANVAS_SIZE[0], height=CANVAS_SIZE[1], bd=0, highlightthickness=0, bg="black")
        self.canvas.pack(expand=True, padx=12, pady=(8,0))

        self.seek = tk.Scale(self, from_=0, to=0, orient="horizontal", command=self._on_seek, showvalue=True, length=900)
        self.seek.pack(fill=X, padx=24, pady=8)

        self._tk_img: Optional[ImageTk.PhotoImage] = None
        self.after(1000//30, self._tick)

    # ---------- Actions ----------
    def open_story(self):
        p = filedialog.askopenfilename(title="Open .story", filetypes=[("Story package","*.story"),("All files","*.*")])
        if not p: return
        try:
            self.story = load_story(p)
            self.renderer = ChatRenderer(self.story, CANVAS_SIZE)
            self.play_idx = len(self.story.messages) - 1
            self.seek.config(to=max(0, self.play_idx))
            self.seek.set(self.play_idx)
            self._render_to_canvas()
            self.title(f"{APP_TITLE} — {self.story.title}")
        except Exception as e:
            messagebox.showerror("Open failed", str(e))

    def _resolve_ffmpeg(self) -> Optional[str]:
        if self.ffmpeg_path and os.path.isfile(self.ffmpeg_path):
            return self.ffmpeg_path
        ff = shutil.which("ffmpeg")
        if ff:
            self.ffmpeg_path = ff
            return ff
        messagebox.showwarning("ffmpeg not found", "ffmpeg wasn’t found on PATH.\nPlease select your ffmpeg executable.")
        title = "Select ffmpeg executable"
        patterns = [("ffmpeg executable","ffmpeg.exe")] if os.name == "nt" else [("ffmpeg","ffmpeg")]
        p = filedialog.askopenfilename(title=title, filetypes=patterns)
        if p and os.path.isfile(p):
            self.ffmpeg_path = p
            return p
        return None

    def export_mp4(self):
        if not self.story or not self.renderer:
            messagebox.showwarning("No story", "Open a .story first.")
            return

        ffmpeg = self._resolve_ffmpeg()
        if not ffmpeg:
            messagebox.showerror("ffmpeg missing", "Could not continue without ffmpeg.")
            return

        outp = filedialog.asksaveasfilename(
            title="Save MP4",
            defaultextension=".mp4",
            filetypes=[("MP4 video","*.mp4")]
        )
        if not outp: return

        # Optional audio
        add_audio = messagebox.askyesno("Optional audio", "Add an external .m4a audio track?")
        audio_path = None
        if add_audio:
            ap = filedialog.askopenfilename(title="Pick .m4a audio", filetypes=[("M4A audio","*.m4a"),("All files","*.*")])
            if ap:
                audio_path = ap

        # Timing
        spd = max(0.1, float(self.speed.get()))
        per_char = max(0.001, float(self.per_char_ms.get()))
        min_hold = max(0.0, float(self.min_hold.get()))
        tail = max(0.0, float(self.tail_hold.get()))

        durations: List[float] = []
        for m in self.story.messages:
            if m.is_comment:
                dur = max(0.30, min_hold) / spd
            else:
                dur = max(min_hold, per_char * len(m.text)) / spd
            durations.append(dur)
        tail_seconds = tail / spd

        fps = 30
        self.fps = fps
        frames_per_msg = [max(1, int(round(d * fps))) for d in durations]
        tail_frames = max(1, int(round(tail_seconds * fps)))

        try:
            cmd = [
                ffmpeg, "-y",
                "-f", "rawvideo",
                "-pix_fmt", "rgb24",
                "-s", f"{CANVAS_SIZE[0]}x{CANVAS_SIZE[1]}",
                "-r", str(fps),
                "-i", "pipe:0",
            ]
            if audio_path:
                cmd += ["-i", audio_path, "-c:a", "aac", "-shortest"]
            cmd += ["-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "20", "-preset", "medium", outp]

            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

            # Stream frames
            for mi, fcount in enumerate(frames_per_msg):
                frame_img = self.renderer.render_frame(mi)
                rgb = frame_img.tobytes()
                for _ in range(fcount):
                    proc.stdin.write(rgb)

            # Tail hold on the last frame
            if self.story.messages:
                frame_img = self.renderer.render_frame(len(self.story.messages)-1)
                rgb = frame_img.tobytes()
                for _ in range(tail_frames):
                    proc.stdin.write(rgb)

            proc.stdin.flush()
            proc.stdin.close()
            stderr = proc.stderr.read().decode("utf-8", errors="ignore")
            code = proc.wait()
            if code != 0:
                raise RuntimeError(f"ffmpeg failed (code {code}).\n{stderr}")

            messagebox.showinfo("Export complete", f"Saved video:\n{outp}")
        except Exception as e:
            messagebox.showerror("Export failed", str(e))

    def toggle_play(self):
        self.playing = not self.playing

    def next_msg(self):
        if not self.story: return
        self.play_idx = min(self.play_idx + 1, len(self.story.messages)-1)
        self.seek.set(self.play_idx)
        self._render_to_canvas()

    def prev_msg(self):
        if not self.story: return
        self.play_idx = max(self.play_idx - 1, 0)
        self.seek.set(self.play_idx)
        self._render_to_canvas()

    def _on_seek(self, _val):
        if not self.story: return
        self.play_idx = int(float(self.seek.get()))
        self._render_to_canvas()

    def _tick(self):
        # simple preview player: one message per step
        if self.playing and self.story and self.renderer:
            if self.play_idx < len(self.story.messages)-1:
                self.play_idx += 1
                self.seek.set(self.play_idx)
                self._render_to_canvas()
            else:
                self.playing = False
        self.after(1000//30, self._tick)

    def _render_to_canvas(self):
        if not self.renderer: return
        im = self.renderer.render_frame(self.play_idx if self.play_idx >= 0 else 0)
        self._tk_img = ImageTk.PhotoImage(im)
        self.canvas.config(width=im.width, height=im.height)
        self.canvas.create_image(0, 0, anchor="nw", image=self._tk_img)

# ---------------------------- Main ----------------------------

if __name__ == "__main__":
    try:
        app = App()
        app.place_window_center()
        app.mainloop()
    except Exception as e:
        print("Fatal error:", e, file=sys.stderr)
        sys.exit(1)
