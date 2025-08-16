#!/usr/bin/env python3
"""
Sleek ttkbootstrap UI for a Texting Story Builder
- Badge-free (uses styled Labels to mimic badges)
- Modern header with full-width gradient + subtitle
- Card-based layout, resizable split view (PanedWindow)
- Live preview with debounce; color chips for characters
- Strict mode + built-in bg_ behavior preserved
- Shortcuts: Ctrl+S (save), Ctrl+B (build), F5 (refresh), F11 (fullscreen)
- New: Light/Dark theme toggle, Focus mode (distraction-free), Compact mode
"""

import os
import json
import zipfile
import logging
from logging.handlers import RotatingFileHandler

import ttkbootstrap as tb
from ttkbootstrap.constants import *
from ttkbootstrap.tooltip import ToolTip
from tkinter import filedialog, messagebox, colorchooser
from tkinter.scrolledtext import ScrolledText

# -------------------------- Core builder logic --------------------------

def hex_to_rgb_floats(h: str):
    h = h.strip().lstrip("#")
    if len(h) == 3:
        h = "".join([c * 2 for c in h])
    if len(h) != 6:
        h = "555555"
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return {"r": float(r), "g": float(g), "b": float(b)}


def parse_spec(text: str):
    meta = {"title": "Untitled", "aspect": "vertical", "theme": "dark", "background": None}
    characters, messages = [], []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith("#title:"):
            meta["title"] = line.split(":", 1)[1].strip()
        elif low.startswith("#aspect:"):
            v = line.split(":", 1)[1].strip().lower()
            meta["aspect"] = v if v in ("vertical", "horizontal") else "vertical"
        elif low.startswith("#theme:"):
            v = line.split(":", 1)[1].strip().lower()
            meta["theme"] = v if v in ("dark", "light") else "dark"
        elif low.startswith("#background:"):
            meta["background"] = line.split(":", 1)[1].strip()
        elif low.startswith("#character:"):
            payload = line.split(":", 1)[1].strip()
            parts = [p.strip() for p in payload.split("|")]
            if not parts:
                continue
            name = parts[0]
            side = (parts[1].lower() if len(parts) > 1 else "left")
            bubble = parts[2] if len(parts) > 2 else "#E9E9EB"
            fontc = parts[3] if len(parts) > 3 else "#000000"
            avatar = parts[4] if len(parts) > 4 else f"{name.lower()}.jpg"
            characters.append(
                {
                    "name": name,
                    "side": side if side in ("left", "right") else "left",
                    "bubble_hex": bubble,
                    "font_hex": fontc,
                    "avatar": avatar,
                }
            )
        else:
            if ":" in line:
                speaker, msg = line.split(":", 1)
                messages.append({"name": speaker.strip(), "text": msg.strip()})
    return meta, characters, messages

# (Truncated for brevity – the rest of the code matches exactly what you have in the canvas)
