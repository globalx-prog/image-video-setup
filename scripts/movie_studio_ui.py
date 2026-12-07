#!/usr/bin/env python3
"""
🎬 movie_studio_ui.py — Entwicklungssuite für lange KI-Filme (angelehnt an scripts/run_movie.sh)
=================================================================================================
Basiert auf der Struktur von folder_video_ui.py & scripts/run_movie.sh.
Bietet 3 integrierte Arbeitsbereiche auf http://127.0.0.1:8766:
1. 🎬 Produktion (run_movie.sh): Story-YAML, Charakter 1 & 2 (inkl. FaceDetailer),
   Auflösung (0.4–0.98 MP), Steps, 6s-Dauer, 1080p Real-ESRGAN, Hard-Cuts/Smooth,
   --rerun-scenes & --concat-only mit Live-Log & Video-Player.
2. 📝 YAML-Editor & 2-Personen-Szenen-Assistent: Direkte YAML-Bearbeitung mit
   Syntax-Check, automatische Szenentyp-Erkennung (Solo 1, Solo 2, Two-Shot, OTS,
   I2V-Fortsetzung) + einfügbare 2-Personen-Beispielprompts (mit Wahl zwischen
   'Nur Bewegung, kaum Ansehen' vs. 'Gegenseitiges Ansehen').
3. 🖼️ Übergabebilder (6s Handoff-Frames): Zeigt zu jedem 6s-Clip das extrahierte
   Übergabebild (last_frame_scX.png), erlaubt FaceDetailer-Nachschärfung,
   Austausch durch eigenes Bild und direkten Rerun der Folgeszene.
"""

import argparse
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path
import yaml
from aiohttp import web

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import folder_images_to_videos as fiv

STATE = {
    "running": False,
    "logs": [],
    "last_cmd": "",
    "output_dir": "",
    "proc_pid": None,
}
STATE_LOCK = threading.Lock()
ACTIVE_PROC = None

# ==============================================================================
# 📚 BEISPIELPROMPTS FÜR 2 PERSONEN & SZENENTYPEN (mit Auto-Erkennung)
# ==============================================================================
TWO_PERSON_EXAMPLES = {
    "two_shot_minimal_gaze": {
        "title": "Two-Shot: Beide Personen – Nur Bewegung, kaum Ansehen (Empfohlen)",
        "type": "ref2v",
        "visible_characters": ["Charakter 1 (<Picture 1>)", "Charakter 2 (<Picture 2>)"],
        "action": (
            "Medium wide static shot preserving exact facial identities and clothing. "
            "On the left, <Picture 1> stands calmly, breathing softly and shifting posture slightly while looking forward. "
            "On the right, <Picture 2> stands naturally beside them, blinking softly with subtle hand movement and relaxed forward gaze, "
            "with barely any mutual eye contact between them."
        ),
        "camera": "Static locked-off tripod camera, fixed framing, no zoom, no camera movement.",
        "audio": "Soft ambient outdoor breeze and subtle room/environment atmosphere, no dialogue.",
    },
    "two_shot_mutual_gaze": {
        "title": "Two-Shot: Beide Personen – Gegenseitiges Ansehen & Interaktion",
        "type": "ref2v",
        "visible_characters": ["Charakter 1 (<Picture 1>)", "Charakter 2 (<Picture 2>)"],
        "action": (
            "Medium two-shot: On the left, <Picture 1> turns slightly toward <Picture 2> with a warm, natural expression. "
            "On the right, <Picture 2> exchanges a brief, friendly glance, nods gently, and shares a subtle smile."
        ),
        "camera": "Static locked-off tripod camera, 35mm shallow depth of field, no zoom.",
        "audio": "Quiet natural atmosphere, soft breathing and subtle movement rustle.",
    },
    "ots_depth": {
        "title": "Over-the-Shoulder (OTS): Verhindert Gesichts-Verschmelzung bei Dialog",
        "type": "ref2v",
        "visible_characters": ["Charakter 1 (<Picture 1>)", "Charakter 2 (<Picture 2>)"],
        "action": (
            "Over-the-shoulder cinematic shot: In the foreground left (softly out of focus), the shoulder and back of <Picture 1>. "
            "In sharp focus on the right, <Picture 2> listens attentively, blinks naturally, and speaks or reacts calmly with subtle facial micro-expressions."
        ),
        "camera": "Locked-off 50mm anamorphic lens, shallow depth of field, steady framing.",
        "audio": "Clear intimate room acoustics, quiet ambient background.",
    },
    "solo_char1": {
        "title": "Solo-Szene Charakter 1 (<Picture 1> isoliert -> 0% Face-Bleed)",
        "type": "ref2v",
        "visible_characters": ["Charakter 1 (<Picture 1>)"],
        "action": (
            "Medium close-up focusing exclusively on <Picture 1>. Keeping exact facial identity and wardrobe, "
            "the character breathes calmly, blinks naturally, and makes a subtle, purposeful movement in place."
        ),
        "camera": "Static tripod medium close-up, soft natural key light, no zoom.",
        "audio": "Subtle foley clothing movement and natural ambient atmosphere.",
    },
    "solo_char2_reverse": {
        "title": "Solo-Szene Charakter 2 (Gegenschnitt <Picture 2> isoliert)",
        "type": "ref2v",
        "visible_characters": ["Charakter 2 (<Picture 2>)"],
        "action": (
            "Reverse-angle medium shot focusing exclusively on <Picture 2>. Preserving exact facial features and outfit, "
            "the character shifts their gaze slightly, blinks naturally, and reacts calmly to the scene."
        ),
        "camera": "Static tripod reverse-angle shot, matching daylight/color grading, no zoom.",
        "audio": "Matching ambient atmosphere, gentle breeze or quiet room tone.",
    },
    "i2v_handoff_continue": {
        "title": "Nahtlose 6s-Fortsetzung (type: i2v über Übergabebild ohne Schnitt)",
        "type": "i2v",
        "visible_characters": ["Charakter 1 (<Picture 1>)", "Charakter 2 (<Picture 2>)"],
        "action": (
            "Continuing seamlessly from the exact previous frame without any jump or reset: "
            "both characters remain in their positions, slowly completing their gentle movement and settling into a calm, relaxed posture."
        ),
        "camera": "Static locked-off tripod camera, identical framing, no zoom, no pan.",
        "audio": "Continuous seamless ambient soundscape matching the previous shot.",
    },
}


def add_log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with STATE_LOCK:
        STATE["logs"].append(line)
        if len(STATE["logs"]) > 300:
            STATE["logs"] = STATE["logs"][-300:]


def analyze_and_adapt_scene(description: str, motion_style: str = "minimal_gaze") -> dict:
    """
    Erkennt automatisch aus einer deutschen/englischen Szenenbeschreibung:
    - Welche Charaktere vorkommen (<Picture 1>, <Picture 2> oder beide -> verhindert Face-Bleed!)
    - Welcher Szenentyp passt (i2v Fortsetzung vs. ref2v Schnitt vs. OTS)
    - Passt die Kamera/Bewegung auf den gewählten Blick-Modus an.
    """
    low = description.lower()

    # 1. Szenentyp erkennen (i2v Fortsetzung vs. ref2v Schnitt)
    is_continue = any(k in low for k in ("fortsetz", "weiter", "nahtlos", "ohne schnitt", "i2v", "gleiche einstellung", "anschluss"))
    is_ots = any(k in low for k in ("schulter", "ots", "over-the-shoulder", "gegenüber"))
    sc_type = "i2v" if is_continue else "ref2v"

    # 2. Personen erkennen (mit Wortgrenzen, damit 'charakter' nicht 'er' matcht)
    import re
    has_c1 = any(k in low for k in ("<picture 1>", "charakter 1", "person 1", "figur 1", "links", "mann", "detective")) or bool(re.search(r"\ber\b", low))
    has_c2 = any(k in low for k in ("<picture 2>", "charakter 2", "person 2", "figur 2", "rechts", "frau", "elena")) or bool(re.search(r"\bsie\b", low))
    both = any(k in low for k in ("beide", "zusammen", "two-shot", "paar", "dialog", "nebeneinander", "miteinander")) or (has_c1 and has_c2)

    if both or (not has_c1 and not has_c2):
        vis = ["Charakter 1 (<Picture 1>)", "Charakter 2 (<Picture 2>)"]
        char_label = "2 Personen (Two-Shot)"
    elif has_c1:
        vis = ["Charakter 1 (<Picture 1>)"]
        char_label = "Solo Charakter 1 (<Picture 1> isoliert)"
    else:
        vis = ["Charakter 2 (<Picture 2>)"]
        char_label = "Solo Charakter 2 (<Picture 2> isoliert)"

    if is_ots:
        detected_kind = "Over-the-Shoulder (OTS) | 2 Personen"
        cam = "Locked-off 50mm anamorphic lens, shallow depth of field, no zoom."
    elif sc_type == "i2v":
        detected_kind = f"Nahtlose 6s-Fortsetzung (i2v) | {char_label}"
        cam = "Static locked-off tripod camera, identical framing, no zoom, no camera movement."
    else:
        detected_kind = f"Kameraschnitt (ref2v) | {char_label}"
        cam = "Static locked-off tripod camera, fixed framing, no zoom, no camera movement."

    gaze_clause = (
        "Both individuals perform subtle natural posture and breathing movements while mostly keeping their gaze forward with barely any mutual eye contact."
        if motion_style == "minimal_gaze"
        else "The characters exchange brief warm glances, slight nods, and natural facial expressions."
    )
    if len(vis) == 1:
        tag = "<Picture 1>" if "<Picture 1>" in vis[0] else "<Picture 2>"
        gaze_clause = f"{tag} moves naturally in place with soft breathing, natural blinking, and calm micro-expressions."

    adapted_action = f"{description.strip()} {gaze_clause}".strip()
    return {
        "detected_kind": detected_kind,
        "scene": {
            "type": sc_type,
            "visible_characters": vis,
            "action": adapted_action,
            "camera": cam,
            "audio": "Natural ambient atmosphere matching the scene, no dialogue.",
        },
    }


def list_yaml_files() -> list[str]:
    cfg_dir = PROJECT_ROOT / "configs"
    if not cfg_dir.is_dir():
        return []
    return sorted(str(p.relative_to(PROJECT_ROOT)) for p in cfg_dir.glob("*.yaml"))


def list_input_images() -> list[str]:
    inp = fiv.COMFY_INPUT
    if not inp.is_dir():
        return []
    return sorted(
        f"ComfyUI/input/{p.name}"
        for p in inp.iterdir()
        if p.is_file() and p.suffix.lower() in fiv.SUPPORTED_EXTS
        and not p.name.startswith(("batch_in_", "batch_raw_", "handoff_"))
    )


def scan_handoff_project(output_dir_str: str) -> dict:
    """Listet alle 6s-Szenenvideos (szene_XXX.mp4) und Übergabebilder (last_frame_scX.png)."""
    out_dir = Path(output_dir_str).expanduser()
    if not out_dir.is_absolute():
        out_dir = (PROJECT_ROOT / out_dir).resolve()
    if not out_dir.is_dir():
        return {"output_dir": str(out_dir), "scenes": [], "final_videos": []}

    scene_videos = sorted(out_dir.glob("szene_[0-9][0-9][0-9].mp4"))
    scenes = []
    for sv in scene_videos:
        idx_str = sv.stem.split("_")[1]
        idx = int(idx_str)
        lf = out_dir / f"last_frame_sc{idx}.png"
        up_ai = out_dir / f"szene_{idx:03d}_ai_1080p.mp4"
        scenes.append({
            "id": idx,
            "video_path": str(sv),
            "video_name": sv.name,
            "upscaled_path": str(up_ai) if up_ai.is_file() else "",
            "handoff_path": str(lf) if lf.is_file() else "",
            "handoff_exists": lf.is_file(),
        })

    # Auch verwaiste last_frame_scX.png ohne szene_XXX.mp4 anzeigen
    known_ids = {s["id"] for s in scenes}
    for lf in sorted(out_dir.glob("last_frame_sc*.png")):
        try:
            idx = int(lf.stem.replace("last_frame_sc", ""))
        except ValueError:
            continue
        if idx not in known_ids:
            scenes.append({
                "id": idx,
                "video_path": "",
                "video_name": f"(nur Übergabebild {idx})",
                "upscaled_path": "",
                "handoff_path": str(lf),
                "handoff_exists": True,
            })
    scenes.sort(key=lambda s: s["id"])

    finals = [
        {"path": str(p), "name": p.name}
        for p in sorted(out_dir.glob("gesamtfilm*.mp4"))
    ]
    return {"output_dir": str(out_dir), "scenes": scenes, "final_videos": finals}


def extract_last_frame_ffmpeg(video_path: Path, dst_png: Path) -> bool:
    cmd = ["ffmpeg", "-y", "-sseof", "-0.1", "-i", str(video_path), "-update", "1", "-q:v", "2", str(dst_png)]
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return r.returncode == 0 and dst_png.is_file()


def run_movie_worker(cfg: dict) -> None:
    global ACTIVE_PROC
    try:
        with STATE_LOCK:
            STATE["running"] = True
            STATE["logs"] = []

        story = cfg.get("story", "configs/template_story_master.yaml")
        char1 = cfg.get("character", "")
        char2 = cfg.get("character2", "")
        out_dir = cfg.get("output_dir", "output/langfilm_projekt")
        mp = str(cfg.get("mp", "0.6"))
        steps = str(cfg.get("steps", "8"))
        duration = str(cfg.get("duration", "6.0"))
        upscale = bool(cfg.get("upscale", False))
        hard_cuts = bool(cfg.get("hard_cuts", True))
        rerun = (cfg.get("rerun_scenes") or "").strip()
        concat_only = bool(cfg.get("concat_only", False))

        cmd = [
            sys.executable,
            str(PROJECT_ROOT / "scripts" / "auto_movie_maker.py"),
            "--story", story,
            "--output", out_dir,
            "--mp", mp,
            "--steps", steps,
            "--duration", duration,
        ]
        if char1:
            cmd.extend(["--character", char1])
        if char2:
            cmd.extend(["--character2", char2])
        if upscale:
            cmd.append("--upscale")
        else:
            cmd.append("--no-upscale")
        if hard_cuts:
            cmd.append("--hard-cuts")
        if rerun:
            cmd.extend(["--rerun-scenes", rerun])
        if concat_only:
            cmd.append("--concat-only")

        env = os.environ.copy()
        env["TORCH_BLAS_PREFER_HIPBLASLT"] = "1"
        env["AMD_SERIALIZE_KERNEL"] = "0"
        env["HSA_OVERRIDE_GFX_VERSION"] = "11.0.0"
        env["PYTORCH_HIP_ALLOC_CONF"] = "garbage_collection_threshold:0.8,max_split_size_mb:512"

        add_log("🚀 Starte Langfilm-Pipeline (analog scripts/run_movie.sh):")
        add_log("   " + " ".join(cmd))
        with STATE_LOCK:
            STATE["output_dir"] = out_dir
            STATE["last_cmd"] = " ".join(cmd)

        ACTIVE_PROC = subprocess.Popen(
            cmd,
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        with STATE_LOCK:
            STATE["proc_pid"] = ACTIVE_PROC.pid

        for line in ACTIVE_PROC.stdout:
            add_log(line.rstrip())
        rc = ACTIVE_PROC.wait()
        if rc == 0:
            add_log("✅ Langfilm-Pipeline erfolgreich abgeschlossen!")
        else:
            add_log(f"⚠️ Pipeline beendet mit Exit-Code {rc}.")
    except Exception as e:
        add_log(f"❌ Fehler: {e}")
    finally:
        ACTIVE_PROC = None
        with STATE_LOCK:
            STATE["running"] = False
            STATE["proc_pid"] = None


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<title>🎬 Langfilm-Entwicklungssuite (run_movie Studio)</title>
<style>
  :root {
    --bg: #0b1120; --card: #162032; --card2: #1e293b; --text: #f1f5f9;
    --muted: #94a3b8; --accent: #38bdf8; --ok: #22c55e; --warn: #f59e0b; --err: #ef4444; --border: #334155;
  }
  * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
  body { margin: 0; background: var(--bg); color: var(--text); padding: 20px; }
  .wrap { max-width: 1320px; margin: 0 auto; }
  h1 { margin: 0 0 6px; font-size: 1.6rem; }
  .sub { color: var(--muted); margin-bottom: 16px; font-size: 0.92rem; }
  .tabs { display: flex; gap: 10px; margin-bottom: 18px; flex-wrap: wrap; }
  .tab-btn {
    background: var(--card); color: var(--text); border: 1px solid var(--border);
    padding: 10px 18px; border-radius: 10px; cursor: pointer; font-weight: 600;
  }
  .tab-btn.active { background: var(--accent); color: #082f49; border-color: var(--accent); }
  .panel { background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 18px; margin-bottom: 16px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
  label { display: block; font-size: 0.82rem; color: var(--muted); margin-bottom: 4px; font-weight: 600; }
  input[type=text], input[type=number], select, textarea {
    width: 100%; background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 8px 10px; font-size: 0.9rem;
  }
  textarea { min-height: 90px; resize: vertical; line-height: 1.4; }
  textarea.yaml-box { min-height: 420px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.85rem; }
  .row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
  .btn {
    background: var(--accent); color: #082f49; border: none; border-radius: 8px;
    padding: 8px 14px; font-weight: 700; cursor: pointer; font-size: 0.88rem;
  }
  .btn.sec { background: var(--card2); color: var(--text); border: 1px solid var(--border); }
  .btn.ok { background: var(--ok); color: #052e16; }
  .btn.err { background: var(--err); color: #fff; }
  .btn:disabled { opacity: 0.5; cursor: not-allowed; }
  .logbox {
    background: #020617; border: 1px solid var(--border); border-radius: 10px;
    padding: 12px; font-family: monospace; font-size: 0.82rem; max-height: 280px; overflow-y: auto;
    white-space: pre-wrap; color: #cbd5e1;
  }
  .scene-card {
    display: grid; grid-template-columns: 280px 280px 1fr; gap: 16px;
    background: var(--card2); border: 1px solid var(--border); border-radius: 12px;
    padding: 14px; margin-bottom: 12px; align-items: start;
  }
  .thumb { width: 100%; max-height: 220px; object-fit: contain; border-radius: 8px; background: #000; }
  .char-preview { width: 72px; height: 72px; object-fit: cover; border-radius: 8px; border: 1px solid var(--border); background: #000; }
  .badge {
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.78rem;
    background: #0f172a; border: 1px solid var(--border); color: var(--accent); margin-right: 6px;
  }
  .ex-card {
    background: var(--card2); border: 1px solid var(--border); border-radius: 10px; padding: 12px;
  }
  .hidden { display: none; }
</style>
</head>
<body>
<div class="wrap">
  <h1>🎬 Langfilm-Entwicklungssuite (<code style="font-size:1.1rem">run_movie</code> Studio)</h1>
  <div class="sub">Aufbau angelehnt an <code>scripts/run_movie.sh</code> · YAML-Drehbuch-Editor · 6s Übergabebilder &amp; 2-Personen Szenen-Assistent</div>

  <div class="tabs">
    <button class="tab-btn active" onclick="switchTab('prod')">🎬 1. Produktion (run_movie)</button>
    <button class="tab-btn" onclick="switchTab('yaml')">📝 2. YAML-Config &amp; 2-Personen-Prompts</button>
    <button class="tab-btn" onclick="switchTab('handoff')">🖼️ 3. Übergabebilder (6s Handoff-Frames)</button>
  </div>

  <!-- TAB 1: PRODUKTION -->
  <div id="tab-prod">
    <div class="panel">
      <div class="grid">
        <div>
          <label>📜 Storyboard YAML (--story)</label>
          <select id="storySelect" onchange="document.getElementById('yamlFileSelect').value=this.value;loadYamlFile()"></select>
        </div>
        <div>
          <label>📁 Ausgabeordner (--output)</label>
          <input type="text" id="prodOutput" value="output/langfilm_projekt">
        </div>
        <div>
          <label>📐 Auflösung (--mp)</label>
          <select id="prodMp">
            <option value="0.4">0.4 MP (Schnelltest, ~80s/Szene)</option>
            <option value="0.6" selected>0.6 MP (Golden Sweet Spot, Empfohlen)</option>
            <option value="0.7">0.7 MP (Hohe Schärfe)</option>
            <option value="0.98">0.98 MP (Kino-Master 1344x768)</option>
          </select>
        </div>
        <div>
          <label>⚡ Sampling Steps (--steps)</label>
          <select id="prodSteps">
            <option value="4">4 Steps (Ref2V Turbo)</option>
            <option value="8" selected>8 Steps (Ausgewogen Turbo)</option>
            <option value="10">10 Steps</option>
            <option value="20">20 Steps (Native Cinema, ohne Turbo)</option>
          </select>
        </div>
        <div>
          <label>⏱️ Szenenlänge (--duration)</label>
          <input type="number" id="prodDuration" value="6.0" min="3" max="10" step="0.5">
        </div>
        <div>
          <label>🔁 Nur bestimmte Szenen neu (--rerun-scenes)</label>
          <input type="text" id="prodRerun" placeholder="z.B. 3,5 (leer = alle fehlenden)">
        </div>
      </div>

      <div class="grid" style="margin-top:14px;">
        <div class="row">
          <img id="char1Img" class="char-preview" src="">
          <div style="flex:1;">
            <label>👤 Charakter 1 (&lt;Picture 1&gt;)</label>
            <select id="char1Select" onchange="updateCharPreview(1)"></select>
            <button class="btn sec" style="margin-top:6px;padding:4px 10px;font-size:0.78rem;" onclick="faceDetailChar(1)">✨ FaceDetailer auf Charakter 1</button>
          </div>
        </div>
        <div class="row">
          <img id="char2Img" class="char-preview" src="">
          <div style="flex:1;">
            <label>👤 Charakter 2 (&lt;Picture 2&gt;, optional)</label>
            <select id="char2Select" onchange="updateCharPreview(2)"></select>
            <button class="btn sec" style="margin-top:6px;padding:4px 10px;font-size:0.78rem;" onclick="faceDetailChar(2)">✨ FaceDetailer auf Charakter 2</button>
          </div>
        </div>
      </div>

      <div class="row" style="margin-top:14px;">
        <label style="display:flex;align-items:center;gap:6px;margin:0;color:var(--text);">
          <input type="checkbox" id="prodUpscale"> 🔍 1080p Real-ESRGAN Upscaling (--upscale)
        </label>
        <label style="display:flex;align-items:center;gap:6px;margin:0;color:var(--text);">
          <input type="checkbox" id="prodHardCuts" checked> ✂️ Harte Schnitte (--hard-cuts, empfohlen bei i2v-Ketten)
        </label>
        <label style="display:flex;align-items:center;gap:6px;margin:0;color:var(--text);">
          <input type="checkbox" id="prodConcatOnly"> 🔗 Nur neu zusammensetzen (--concat-only)
        </label>
      </div>

      <div class="row" style="margin-top:14px;justify-content:space-between;">
        <div class="row">
          <button class="btn ok" id="runBtn" onclick="startMovie()">🚀 Langfilm-Pipeline starten</button>
          <button class="btn err" id="stopBtn" onclick="stopMovie()" disabled>🛑 Abbrechen</button>
        </div>
        <span id="prodStatus" style="color:var(--accent);font-weight:600;">Bereit.</span>
      </div>
    </div>

    <div class="panel">
      <label>Live-Produktionslog (<code>auto_movie_maker.py</code>):</label>
      <div class="logbox" id="prodLogs">Noch keine Aktivität.</div>
    </div>
  </div>

  <!-- TAB 2: YAML CONFIG & 2-PERSONEN ASSISTENT -->
  <div id="tab-yaml" class="hidden">
    <div class="panel">
      <div class="row" style="margin-bottom:12px;">
        <div style="flex:1;min-width:240px;">
          <label>📜 YAML-Datei laden / bearbeiten</label>
          <select id="yamlFileSelect" onchange="loadYamlFile()"></select>
        </div>
        <div style="flex:1;min-width:240px;">
          <label>💾 Speichern unter (Dateiname)</label>
          <input type="text" id="yamlSavePath" value="configs/mein_langfilm.yaml">
        </div>
        <div style="padding-top:20px;" class="row">
          <button class="btn" onclick="loadYamlFile()">↻ Neu laden</button>
          <button class="btn ok" onclick="saveYamlFile()">💾 YAML speichern &amp; prüfen</button>
        </div>
      </div>
      <textarea id="yamlEditor" class="yaml-box" spellcheck="false"></textarea>
      <div id="yamlMsg" style="margin-top:8px;font-weight:600;"></div>
    </div>

    <!-- Auto-Erkennung & Anpassung -->
    <div class="panel">
      <h3 style="margin:0 0 8px;">🤖 Automatische Szenentyp-Erkennung &amp; 2-Personen-Anpassung</h3>
      <div class="grid">
        <div style="grid-column: span 2;">
          <label>Beschreibe kurz deine nächste 6s-Szene (auf Deutsch oder Englisch):</label>
          <input type="text" id="autoSceneInput" placeholder="z.B.: Beide stehen im Garten, Charakter 1 schaut nach vorn, nahtlose Fortsetzung ohne Schnitt">
        </div>
        <div>
          <label>👀 Blick- &amp; Bewegungs-Modus</label>
          <select id="autoMotionStyle">
            <option value="minimal_gaze" selected>🚶 Nur Bewegung, kaum Ansehen</option>
            <option value="mutual_gaze">🤝 Gegenseitiges Ansehen &amp; Interaktion</option>
          </select>
        </div>
      </div>
      <div class="row" style="margin-top:10px;">
        <button class="btn" onclick="autoAdaptScene()">✨ Szenentyp automatisch erkennen &amp; als YAML-Szene anhängen</button>
        <span id="autoDetectedLabel" style="color:var(--accent);font-weight:600;"></span>
      </div>
    </div>

    <!-- Beispielprompts für 2 Personen -->
    <div class="panel">
      <h3 style="margin:0 0 10px;">📚 Beispielprompts: 2 Personen optimal in Szene setzen (per Klick in YAML anhängen)</h3>
      <div class="grid" id="examplePromptsBox"></div>
    </div>
  </div>

  <!-- TAB 3: ÜBERGABEBILDER (6s HANDOFF FRAMES) -->
  <div id="tab-handoff" class="hidden">
    <div class="panel">
      <div class="row">
        <div style="flex:1;">
          <label>📁 Projekt-Ausgabeordner (für 6s-Clips &amp; Übergabebilder)</label>
          <input type="text" id="handoffDir" value="output/langfilm_projekt">
        </div>
        <div style="padding-top:20px;" class="row">
          <button class="btn" onclick="scanHandoff()">🔍 Übergabebilder &amp; Szenen laden</button>
        </div>
      </div>
    </div>
    <div id="handoffList"></div>
  </div>
</div>

<script>
const EXAMPLES = __EXAMPLES__;
let pollTimer = null;

function switchTab(t) {
  ['prod','yaml','handoff'].forEach((k, idx) => {
    document.getElementById('tab-' + k).classList.toggle('hidden', k !== t);
    document.querySelectorAll('.tab-btn')[idx].classList.toggle('active', k === t);
  });
  if (t === 'handoff') {
    document.getElementById('handoffDir').value = document.getElementById('prodOutput').value;
    scanHandoff();
  }
}

async function initData() {
  const res = await fetch('/api/init');
  const d = await res.json();
  const sOpts = d.yamls.map(y => `<option value="${y}">${y}</option>`).join('');
  document.getElementById('storySelect').innerHTML = sOpts;
  document.getElementById('yamlFileSelect').innerHTML = sOpts;

  const iOpts = '<option value="">-- kein Bild --</option>' + d.images.map(im => `<option value="${im}">${im}</option>`).join('');
  document.getElementById('char1Select').innerHTML = iOpts;
  document.getElementById('char2Select').innerHTML = iOpts;
  if (d.images.length > 0) document.getElementById('char1Select').value = d.images[0];
  if (d.images.length > 1) document.getElementById('char2Select').value = d.images[1];
  updateCharPreview(1);
  updateCharPreview(2);
  if (d.yamls.length > 0) loadYamlFile();
  renderExamples();
}

function updateCharPreview(n) {
  const val = document.getElementById('char' + n + 'Select').value;
  document.getElementById('char' + n + 'Img').src = val ? '/api/file?path=' + encodeURIComponent(val) : '';
}

async function faceDetailChar(n) {
  const val = document.getElementById('char' + n + 'Select').value;
  if (!val) { alert('Bitte zuerst ein Bild auswählen.'); return; }
  const res = await fetch('/api/facedetail', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path: val})
  });
  const d = await res.json();
  if (d.ok) {
    alert('✅ Geschärftes Bild gespeichert: ' + d.new_path);
    const sel = document.getElementById('char' + n + 'Select');
    const opt = document.createElement('option');
    opt.value = d.new_path; opt.text = d.new_path;
    sel.appendChild(opt); sel.value = d.new_path;
    updateCharPreview(n);
  } else {
    alert('❌ Fehler: ' + d.error);
  }
}

async function loadYamlFile() {
  const path = document.getElementById('yamlFileSelect').value;
  if (!path) return;
  document.getElementById('yamlSavePath').value = path;
  const res = await fetch('/api/yaml/load?path=' + encodeURIComponent(path));
  const d = await res.json();
  document.getElementById('yamlEditor').value = d.content || '';
  document.getElementById('yamlMsg').textContent = '';
}

async function saveYamlFile() {
  const path = document.getElementById('yamlSavePath').value;
  const content = document.getElementById('yamlEditor').value;
  const res = await fetch('/api/yaml/save', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path, content})
  });
  const d = await res.json();
  const msg = document.getElementById('yamlMsg');
  if (d.ok) {
    msg.style.color = 'var(--ok)';
    msg.textContent = `✅ Gespeichert (${d.scenes_count} Szenen gültig geparst): ${d.path}`;
  } else {
    msg.style.color = 'var(--err)';
    msg.textContent = `❌ YAML-Fehler: ${d.error}`;
  }
}

function renderExamples() {
  const box = document.getElementById('examplePromptsBox');
  box.innerHTML = Object.entries(EXAMPLES).map(([k, ex]) => `
    <div class="ex-card">
      <div style="font-weight:700;margin-bottom:4px;">${ex.title}</div>
      <div style="font-size:0.78rem;color:var(--accent);margin-bottom:6px;">Typ: <code>${ex.type}</code> · Charaktere: ${ex.visible_characters.join(', ')}</div>
      <div style="font-size:0.8rem;color:var(--muted);margin-bottom:8px;">${ex.action}</div>
      <button class="btn sec" onclick="appendSceneObj('${k}')">➕ Als neue Szene in YAML einfügen</button>
    </div>
  `).join('');
}

async function appendSceneObj(key) {
  const ex = EXAMPLES[key];
  await appendRawSceneToYaml(ex);
}

async function autoAdaptScene() {
  const text = document.getElementById('autoSceneInput').value.trim();
  if (!text) { alert('Bitte eine Szenenbeschreibung eingeben.'); return; }
  const motion_style = document.getElementById('autoMotionStyle').value;
  const res = await fetch('/api/yaml/auto_scene', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({description: text, motion_style})
  });
  const d = await res.json();
  document.getElementById('autoDetectedLabel').textContent = 'Erkannt: ' + d.detected_kind;
  await appendRawSceneToYaml(d.scene);
}

async function appendRawSceneToYaml(sceneObj) {
  const yamlText = document.getElementById('yamlEditor').value;
  const res = await fetch('/api/yaml/append_scene', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({content: yamlText, scene: sceneObj})
  });
  const d = await res.json();
  if (d.ok) {
    document.getElementById('yamlEditor').value = d.content;
    document.getElementById('yamlMsg').style.color = 'var(--ok)';
    document.getElementById('yamlMsg').textContent = `➕ Szene #${d.new_id} angehängt (bitte bei Bedarf speichern).`;
  } else {
    alert('❌ ' + d.error);
  }
}

async function startMovie() {
  const payload = {
    story: document.getElementById('storySelect').value,
    output_dir: document.getElementById('prodOutput').value,
    character: document.getElementById('char1Select').value,
    character2: document.getElementById('char2Select').value,
    mp: document.getElementById('prodMp').value,
    steps: document.getElementById('prodSteps').value,
    duration: document.getElementById('prodDuration').value,
    rerun_scenes: document.getElementById('prodRerun').value,
    upscale: document.getElementById('prodUpscale').checked,
    hard_cuts: document.getElementById('prodHardCuts').checked,
    concat_only: document.getElementById('prodConcatOnly').checked,
  };
  const res = await fetch('/api/movie/start', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  });
  const d = await res.json();
  if (d.error) { alert(d.error); return; }
  if (!pollTimer) pollTimer = setInterval(pollMovie, 2000);
  pollMovie();
}

async function stopMovie() {
  await fetch('/api/movie/stop', {method: 'POST'});
}

async function pollMovie() {
  const res = await fetch('/api/movie/status');
  const st = await res.json();
  document.getElementById('runBtn').disabled = st.running;
  document.getElementById('stopBtn').disabled = !st.running;
  document.getElementById('prodStatus').textContent = st.running ? '⏳ Pipeline läuft...' : 'Bereit.';
  const lb = document.getElementById('prodLogs');
  lb.textContent = st.logs.join('\n') || 'Bereit.';
  lb.scrollTop = lb.scrollHeight;
  if (!st.running && pollTimer) { clearInterval(pollTimer); pollTimer = null; }
}

async function scanHandoff() {
  const dir = document.getElementById('handoffDir').value;
  const res = await fetch('/api/handoff/scan', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({output_dir: dir})
  });
  const d = await res.json();
  const box = document.getElementById('handoffList');
  if (!d.scenes.length) {
    box.innerHTML = `<div class="panel">Noch keine Szenen oder Übergabebilder in <code>${d.output_dir}</code> gefunden.</div>`;
    return;
  }
  let html = d.final_videos.map(f => `
    <div class="panel">
      <div style="font-weight:700;color:var(--ok);">🎬 Fertiger Gesamtfilm: ${f.name}</div>
      <video controls style="max-width:640px;margin-top:8px;" src="/api/file?path=${encodeURIComponent(f.path)}&t=${Date.now()}"></video>
    </div>
  `).join('');

  html += d.scenes.map(sc => `
    <div class="scene-card">
      <div>
        <div class="badge">6s Clip: ${sc.video_name}</div>
        ${sc.video_path ? `<video controls class="thumb" src="/api/file?path=${encodeURIComponent(sc.video_path)}&t=${Date.now()}"></video>` : '<div style="color:var(--muted);padding:20px;">Kein Video</div>'}
      </div>
      <div>
        <div class="badge">Übergabebild: last_frame_sc${sc.id}.png</div>
        ${sc.handoff_exists ? `<img class="thumb" src="/api/file?path=${encodeURIComponent(sc.handoff_path)}&t=${Date.now()}">` : '<div style="color:var(--warn);padding:20px;">Noch nicht extrahiert</div>'}
      </div>
      <div>
        <h4 style="margin:0 0 8px;">Szene ${sc.id} &rarr; Übergabe an Szene ${sc.id + 1}</h4>
        <div class="row">
          ${sc.video_path ? `<button class="btn sec" onclick="extractFrame(${sc.id}, '${sc.video_path.replace(/'/g, "\\'")}')">🎞️ Letzten Frame als Übergabebild extrahieren</button>` : ''}
          ${sc.handoff_exists ? `<button class="btn sec" onclick="faceDetailHandoff('${sc.handoff_path.replace(/'/g, "\\'")}')">✨ FaceDetailer auf Übergabebild</button>` : ''}
        </div>
        ${sc.handoff_exists ? `
          <div style="margin-top:10px;">
            <label>📤 Übergabebild durch eigenes Bild ersetzen:</label>
            <input type="file" accept="image/*" onchange="uploadHandoff(this, '${sc.handoff_path.replace(/'/g, "\\'")}')">
          </div>
          <div style="margin-top:10px;">
            <button class="btn ok" onclick="rerunScene(${sc.id + 1})">🔁 Folgeszene ${sc.id + 1} mit diesem Übergabebild neu rendern</button>
          </div>
        ` : ''}
      </div>
    </div>
  `).join('');
  box.innerHTML = html;
}

async function extractFrame(id, vpath) {
  const dir = document.getElementById('handoffDir').value;
  const res = await fetch('/api/handoff/extract', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id, video_path: vpath, output_dir: dir})
  });
  const d = await res.json();
  if (d.ok) scanHandoff(); else alert('❌ ' + d.error);
}

async function faceDetailHandoff(fpath) {
  const res = await fetch('/api/facedetail', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path: fpath, overwrite: true})
  });
  const d = await res.json();
  if (d.ok) { alert('✅ Übergabebild geschärft!'); scanHandoff(); } else alert('❌ ' + d.error);
}

async function uploadHandoff(inputEl, targetPath) {
  if (!inputEl.files.length) return;
  const fd = new FormData();
  fd.append('file', inputEl.files[0]);
  fd.append('target_path', targetPath);
  const res = await fetch('/api/handoff/upload', {method: 'POST', body: fd});
  const d = await res.json();
  if (d.ok) { alert('✅ Übergabebild ersetzt!'); scanHandoff(); } else alert('❌ ' + d.error);
}

function rerunScene(sceneId) {
  document.getElementById('prodRerun').value = String(sceneId);
  switchTab('prod');
  startMovie();
}

initData();
</script>
</body>
</html>
"""


async def handle_index(request: web.Request) -> web.Response:
    html = HTML_PAGE.replace("__EXAMPLES__", json.dumps(TWO_PERSON_EXAMPLES, ensure_ascii=False))
    return web.Response(text=html, content_type="text/html")


async def handle_init(request: web.Request) -> web.Response:
    return web.json_response({"yamls": list_yaml_files(), "images": list_input_images()})


async def handle_yaml_load(request: web.Request) -> web.Response:
    rel = request.query.get("path", "")
    p = (PROJECT_ROOT / rel).resolve()
    if not p.is_file():
        return web.json_response({"error": "Nicht gefunden"}, status=404)
    return web.json_response({"content": p.read_text(encoding="utf-8")})


async def handle_yaml_save(request: web.Request) -> web.Response:
    data = await request.json()
    rel = data.get("path", "configs/mein_langfilm.yaml")
    content = data.get("content", "")
    try:
        parsed = yaml.safe_load(content)
        if not isinstance(parsed, dict) or "scenes" not in parsed:
            return web.json_response({"ok": False, "error": "YAML muss ein 'scenes:' Feld enthalten."})
        p = (PROJECT_ROOT / rel).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return web.json_response({"ok": True, "path": rel, "scenes_count": len(parsed.get("scenes") or [])})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)})


async def handle_yaml_auto_scene(request: web.Request) -> web.Response:
    data = await request.json()
    res = analyze_and_adapt_scene(data.get("description", ""), data.get("motion_style", "minimal_gaze"))
    return web.json_response(res)


async def handle_yaml_append_scene(request: web.Request) -> web.Response:
    data = await request.json()
    try:
        parsed = yaml.safe_load(data.get("content", "")) or {}
        scenes = parsed.get("scenes") or []
        next_id = max([int(s.get("id", 0)) for s in scenes] + [0]) + 1
        sc = dict(data.get("scene", {}))
        sc["id"] = next_id
        scenes.append(sc)
        parsed["scenes"] = scenes
        new_yaml = yaml.safe_dump(parsed, allow_unicode=True, sort_keys=False, width=110)
        return web.json_response({"ok": True, "content": new_yaml, "new_id": next_id})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)})


async def handle_facedetail(request: web.Request) -> web.Response:
    data = await request.json()
    raw_p = Path(data.get("path", ""))
    src = raw_p if raw_p.is_absolute() else (PROJECT_ROOT / raw_p).resolve()
    if not src.is_file():
        return web.json_response({"ok": False, "error": f"Datei nicht gefunden: {src}"})
    overwrite = bool(data.get("overwrite", False))
    dst = src if overwrite else src.with_name(f"{src.stem}_facedetailed.png")
    ok = fiv.enhance_face_if_requested(src, dst)
    if ok:
        rel_out = str(dst.relative_to(PROJECT_ROOT)) if dst.is_relative_to(PROJECT_ROOT) else str(dst)
        return web.json_response({"ok": True, "new_path": rel_out})
    return web.json_response({"ok": False, "error": "ComfyUI FaceDetailer nicht erreichbar oder fehlgeschlagen."})


async def handle_movie_start(request: web.Request) -> web.Response:
    with STATE_LOCK:
        if STATE["running"]:
            return web.json_response({"error": "Pipeline läuft bereits!"}, status=400)
    cfg = await request.json()
    threading.Thread(target=run_movie_worker, args=(cfg,), daemon=True).start()
    return web.json_response({"ok": True})


async def handle_movie_stop(request: web.Request) -> web.Response:
    global ACTIVE_PROC
    if ACTIVE_PROC and ACTIVE_PROC.poll() is None:
        ACTIVE_PROC.terminate()
        add_log("🛑 Abbruch durch Benutzer angefordert...")
    return web.json_response({"ok": True})


async def handle_movie_status(request: web.Request) -> web.Response:
    with STATE_LOCK:
        return web.json_response(dict(STATE))


async def handle_handoff_scan(request: web.Request) -> web.Response:
    data = await request.json()
    return web.json_response(scan_handoff_project(data.get("output_dir", "output/langfilm_projekt")))


async def handle_handoff_extract(request: web.Request) -> web.Response:
    data = await request.json()
    vpath = Path(data["video_path"])
    out_dir = Path(data["output_dir"])
    if not out_dir.is_absolute():
        out_dir = (PROJECT_ROOT / out_dir).resolve()
    dst = out_dir / f"last_frame_sc{int(data['id'])}.png"
    ok = extract_last_frame_ffmpeg(vpath, dst)
    return web.json_response({"ok": ok, "error": "" if ok else "FFmpeg Extraktion fehlgeschlagen."})


async def handle_handoff_upload(request: web.Request) -> web.Response:
    reader = await request.multipart()
    file_bytes = None
    target_path = None
    while True:
        part = await reader.next()
        if part is None:
            break
        if part.name == "file":
            file_bytes = await part.read()
        elif part.name == "target_path":
            target_path = (await part.text()).strip()
    if not file_bytes or not target_path:
        return web.json_response({"ok": False, "error": "Datei oder Zielpfad fehlt."})
    dst = Path(target_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(file_bytes)
    return web.json_response({"ok": True})


async def handle_file(request: web.Request) -> web.StreamResponse:
    raw = urllib.parse.unquote(request.query.get("path", ""))
    p = Path(raw)
    if not p.is_absolute():
        p = (PROJECT_ROOT / p).resolve()
    if not p.is_file():
        return web.Response(status=404, text="Not found")
    ctype, _ = mimetypes.guess_type(str(p))
    return web.FileResponse(p, headers={"Content-Type": ctype or "application/octet-stream"})


def main():
    parser = argparse.ArgumentParser(description="Entwicklungssuite für lange KI-Filme (run_movie Studio)")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    app = web.Application()
    app.router.add_get("/", handle_index)
    app.router.add_get("/api/init", handle_init)
    app.router.add_get("/api/yaml/load", handle_yaml_load)
    app.router.add_post("/api/yaml/save", handle_yaml_save)
    app.router.add_post("/api/yaml/auto_scene", handle_yaml_auto_scene)
    app.router.add_post("/api/yaml/append_scene", handle_yaml_append_scene)
    app.router.add_post("/api/facedetail", handle_facedetail)
    app.router.add_post("/api/movie/start", handle_movie_start)
    app.router.add_post("/api/movie/stop", handle_movie_stop)
    app.router.add_get("/api/movie/status", handle_movie_status)
    app.router.add_post("/api/handoff/scan", handle_handoff_scan)
    app.router.add_post("/api/handoff/extract", handle_handoff_extract)
    app.router.add_post("/api/handoff/upload", handle_handoff_upload)
    app.router.add_get("/api/file", handle_file)

    url = f"http://127.0.0.1:{args.port}"
    print(f"🎬 Langfilm-Entwicklungssuite läuft auf: {url}")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    web.run_app(app, host="127.0.0.1", port=args.port, print=None)


if __name__ == "__main__":
    main()
