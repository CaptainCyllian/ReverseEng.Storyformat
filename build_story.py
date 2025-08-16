#!/usr/bin/env python3
# build_story.py — Convert a simple text spec into a Texting Story .story (ZIP) using the app's schema.
# No Pillow required. It only packages image files you already have.
#
# Usage:
#   python build_story.py input.txt output.story
#   python build_story.py input.txt output.story --strict
#   python build_story.py input.txt output.story --assets ./my_images
#   python build_story.py input.txt output.story --comments
#
# Spec format (input.txt):
#   #title: My Story
#   #aspect: vertical|horizontal
#   #theme: dark|light
#   #background: bg_example.jpg   # or an app built-in like bg_2023-08-18-02-25-31
#   #character: Alice | left  | #E9E9EB | #000000 | alice.jpg
#   #character: Bob   | right | #1F8AF7 | #FFFFFF | bob.jpg
#   Alice: Hello Bob!
#   Bob: Hi Alice!
#
# Notes:
# - characterIDs are integers (1..N)
# - messages use the app format:
#       {"comment": 0, "leftCharacter": 1, "leftMessage": "Hello"}
#       {"comment": 0, "rightCharacter": 2, "rightMessage": "Hi"}
# - --comments inserts a small label row (comment=1) before each message showing the speaker name
# - --strict will fail if any referenced image file is missing in the assets directory
#   EXCEPT: backgrounds starting with 'bg_' are treated as built-ins and skipped in strict checks
# - --assets sets where to load images from (defaults to the spec file's folder)

import os
import sys
import json
import re
import zipfile
from typing import List, Dict, Tuple

# ---------- Parsing ----------

def parse_spec(text: str) -> Tuple[Dict, List[Dict], List[Dict]]:
    """
    Parse the plain-text spec.

    Lines beginning with '#' define metadata/characters:
      #title: My Story
      #aspect: vertical|horizontal
      #theme: dark|light
      #background: bg.jpg
      #character: Name | left|right | #RRGGBB | #RRGGBB | avatar.jpg

    Dialogue lines:
      Name: message text

    Returns:
      meta:       dict with title/aspect/theme/background
      characters: list[{name, side, bubble_hex, font_hex, avatar}]
      messages:   list[{name, text}]
    """
    meta = {"title": "Untitled", "aspect": "vertical", "theme": "dark", "background": None}
    characters: List[Dict] = []
    messages: List[Dict] = []

    for line in text.splitlines():
        line = line.strip()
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
            name   = parts[0]
            side   = (parts[1].lower() if len(parts) > 1 else "left")
            bubble = parts[2] if len(parts) > 2 else "#E9E9EB"
            fontc  = parts[3] if len(parts) > 3 else "#000000"
            avatar = parts[4] if len(parts) > 4 else f"{name.lower()}.jpg"
            characters.append({
                "name": name,
                "side": side if side in ("left", "right") else "left",
                "bubble_hex": bubble,
                "font_hex": fontc,
                "avatar": avatar
            })
        else:
            # Dialogue "Name: message"
            if ":" in line:
                speaker, msg = line.split(":", 1)
                messages.append({"name": speaker.strip(), "text": msg.strip()})

    return meta, characters, messages

# ---------- Helpers ----------

def hex_to_rgb_floats(h: str) -> Dict[str, float]:
    h = h.strip().lstrip("#")
    if len(h) == 3:
        h = "".join([c * 2 for c in h])
    if len(h) != 6:
        # fallback neutral gray
        h = "555555"
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return {"r": float(r), "g": float(g), "b": float(b)}

def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]+", "_", s).strip("_")

# ---------- Config builder (App Schema) ----------

def build_config_app_schema(meta: Dict, characters: List[Dict], messages: List[Dict], add_comment_rows: bool=False) -> Dict:
    """
    Build a config.json that matches the Texting Story app schema:
      - integer characterID
      - control fields as ints/strings (-1, 0/1, enums)
      - messages with left/right keys + comment flag
    """
    char_entries: List[Dict] = []
    name_to_id: Dict[str, int] = {}
    id_to_name: Dict[int, str] = {}

    left_id = None
    right_id = None

    # Assign integer IDs 1..N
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
            "sound": 0  # default; set 1 if you want per-character sound
        })
        if ch["side"] == "left" and left_id is None:
            left_id = cid
        if ch["side"] == "right" and right_id is None:
            right_id = cid

    # Fallback left/right if not explicitly provided
    if left_id is None and char_entries:
        left_id = char_entries[0]["characterID"]
    if right_id is None and len(char_entries) > 1:
        right_id = char_entries[1]["characterID"]

    messages_out: List[Dict] = []

    # Build messages as the app expects
    for m in messages:
        speaker = m["name"]
        text = m["text"]
        cid = name_to_id.get(speaker)
        if not cid:
            # Auto-register unknown speaker
            cid = len(char_entries) + 1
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

        # Default side: if speaker is left_id -> left, if right_id -> right, else left
        side = "left" if cid == left_id else ("right" if cid == right_id else "left")

        # Optional "comment row" (label line) before each message
        if add_comment_rows:
            if side == "left":
                messages_out.append({
                    "comment": 1,
                    "leftCharacter": cid,
                    "leftMessage": speaker
                })
            else:
                messages_out.append({
                    "comment": 1,
                    "rightCharacter": cid,
                    "rightMessage": speaker
                })

        # Actual message row
        if side == "left":
            messages_out.append({
                "comment": 0,
                "leftCharacter": cid,
                "leftMessage": text
            })
        else:
            messages_out.append({
                "comment": 0,
                "rightCharacter": cid,
                "rightMessage": text
            })

    config = {
        "name": meta["title"],
        "aspectRatio": meta["aspect"],         # "vertical" | "horizontal"
        "quality": -1,                         # app sentinel
        "backgroundImageFile": meta["background"] or "background.jpg",
        "insertVideoTitle": 0,                 # int 0/1 (not boolean)
        "videoTitle": meta["title"],
        "hideCorrections": 0,                  # int 0/1
        "showTyping": "showTypingNone",        # enum string
        "speed": -1,                           # app sentinel
        "typingSound": "typingSoundOff",       # enum string
        "colorTheme": meta["theme"],           # "dark" | "light"
        "leftCharacter": left_id,              # integer characterID
        "rightCharacter": right_id,            # integer characterID
        "characters": char_entries,
        "messages": messages_out
    }
    return config

# ---------- Packaging ----------

def build_story_zip(config: Dict, assets_dir: str, out_path: str, strict: bool=False) -> None:
    """
    Create the .story (zip) with config.json + any existing assets.
    In strict mode, fail if any referenced asset is missing.
    Built-in backgrounds (names starting with 'bg_') are treated as app assets
    and are NOT required to exist in the local assets folder even in strict mode.
    """
    files_to_add = []
    missing = []

    # Background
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
                print("[warn] Missing background:", bg_path)
            # If built-in, we skip packing; the app resolves it internally.

    # Avatars (unique)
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
                print("[warn] Missing avatar:", av_path)

    if strict and missing:
        raise FileNotFoundError("\n".join(missing))

    # Write the zip
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("config.json", json.dumps(config, indent=2))
        for src, arc in files_to_add:
            zf.write(src, arcname=arc)

# ---------- CLI ----------

def main():
    if len(sys.argv) < 3:
        print("Usage: python build_story.py input.txt output.story [--strict] [--assets DIR] [--comments]")
        sys.exit(1)

    inp = sys.argv[1]
    outp = sys.argv[2]
    strict = ("--strict" in sys.argv)
    add_comments = ("--comments" in sys.argv)

    # Optional assets directory
    assets_dir = None
    if "--assets" in sys.argv:
        i = sys.argv.index("--assets")
        if i + 1 >= len(sys.argv):
            print("Error: --assets requires a directory path")
            sys.exit(2)
        assets_dir = sys.argv[i + 1]
    if assets_dir is None:
        assets_dir = os.path.dirname(os.path.abspath(inp)) or "."

    # Read spec
    with open(inp, "r", encoding="utf-8") as f:
        text = f.read()

    meta, characters, messages = parse_spec(text)
    config = build_config_app_schema(meta, characters, messages, add_comment_rows=add_comments)

    # Ensure output folder exists
    os.makedirs(os.path.dirname(os.path.abspath(outp)) or ".", exist_ok=True)

    # Build zip
    build_story_zip(config, assets_dir, outp, strict=strict)
    print(f"OK: wrote {outp}")
    print(f"Assets dir: {assets_dir}")
    if not strict:
        print("Note: missing images (if any) were skipped with warnings. Use --strict to enforce.")

if __name__ == "__main__":
    main()
# ---------- End of build_story.py ----------