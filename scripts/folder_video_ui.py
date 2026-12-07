#!/usr/bin/env python3
"""
🎬 folder_video_ui.py — Interaktive Web-Oberfläche für Ordner-zu-Video & Langfilm-Verknüpfung
==============================================================================================
Startet einen lokalen Webserver (Standard: http://127.0.0.1:8765) auf Basis von aiohttp.
Bietet:
1. Visuelle Ordner-Auswahl mit Foto-Thumbnails & automatischer RetinaFace-Personenzählung
2. Wahl zwischen Bewegungs-Modi:
   - "Nur Bewegung, kaum Ansehen" (minimal_gaze)
   - "Gegenseitiges Ansehen & Interaktion" (mutual_gaze, Ist-Stand)
3. Alle Workflow-Einstellungen global und pro Bild:
   Wan 2.2 / Wan 2.2 Langvideo / MiniMax I2V / MiniMax Ref2V, Format, MP, Dauer,
   Steps/Turbo, FaceDetailer (CodeFormer + GFPGAN), 1080p Real-ESRGAN, Musik-Unterlegung,
   11 kuratierte Referenzprompts & freier Prompt-Editor.
4. Tab "Videos verknüpfen": Reihenfolge festlegen, Übergang (Harter Schnitt / Überblendung),
   Auflösungs-Angleichung und gemeinsame Tonspur per FFmpeg zu einem Langfilm verbinden.
"""

import argparse
import asyncio
import json
import mimetypes
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path
from PIL import Image
from aiohttp import web

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import folder_images_to_videos as fiv

STATE = {
    "running": False,
    "progress_current": 0,
    "progress_total": 0,
    "current_file": "",
    "logs": [],
    "completed_videos": [],
    "last_concat_video": "",
}
STATE_LOCK = threading.Lock()


def add_log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with STATE_LOCK:
        STATE["logs"].append(line)
        if len(STATE["logs"]) > 200:
            STATE["logs"] = STATE["logs"][-200:]


def scan_images_in_folder(folder_str: str, engine: str, aspect: str, mp: float, motion_style: str) -> dict:
    folder_path = Path(folder_str).expanduser()
    if not folder_path.is_absolute():
        folder_path = (PROJECT_ROOT / folder_path).resolve()
    if not folder_path.is_dir():
        return {"error": f"Ordner nicht gefunden: {folder_path}", "images": []}

    imgs = sorted([
        p for p in folder_path.iterdir()
        if p.is_file() and p.suffix.lower() in fiv.SUPPORTED_EXTS
        and not p.name.startswith(("handoff_", "sonne_teil_", "sonne_keyframe_", "durchlauf2_", "schritt1_", "option2_beide", "comfyui_", "batch_in_", "batch_raw_"))
    ])

    items = []
    for p in imgs:
        try:
            with Image.open(p) as im:
                iw, ih = im.size
        except Exception:
            iw, ih = 1024, 1024
        w, h, label = fiv.calc_dimensions(iw, ih, aspect, mp)
        prompt, source, faces = fiv.suggest_prompt_for_image(p, fiv.DEFAULT_STATIC_PROMPT, engine, motion_style=motion_style)
        items.append({
            "path": str(p),
            "name": p.name,
            "orig_w": iw,
            "orig_h": ih,
            "target_w": w,
            "target_h": h,
            "aspect_label": label,
            "faces": faces,
            "prompt": prompt,
            "prompt_source": source,
            "motion_style": motion_style,
            "engine": engine,
            "aspect": aspect,
            "mp": mp,
            "enabled": True,
        })
    return {"folder": str(folder_path), "images": items}


def scan_videos_in_folder(folder_str: str) -> dict:
    folder_path = Path(folder_str).expanduser()
    if not folder_path.is_absolute():
        folder_path = (PROJECT_ROOT / folder_path).resolve()
    if not folder_path.is_dir():
        return {"error": f"Ordner nicht gefunden: {folder_path}", "videos": []}

    vids = sorted([
        p for p in folder_path.iterdir()
        if p.is_file() and p.suffix.lower() in (".mp4", ".mov", ".webm")
    ])
    items = []
    for p in vids:
        size_mb = round(p.stat().st_size / (1024 * 1024), 2)
        items.append({"path": str(p), "name": p.name, "size_mb": size_mb})
    return {"folder": str(folder_path), "videos": items}


def run_batch_worker(cfg: dict) -> None:
    try:
        with STATE_LOCK:
            STATE["running"] = True
            STATE["completed_videos"] = []
            STATE["logs"] = []

        jobs = [j for j in cfg.get("jobs", []) if j.get("enabled", True)]
        if not jobs:
            add_log("⚠️ Keine Bilder aktiviert.")
            return

        output_dir = Path(cfg.get("output_dir", "output/ordner_videos")).expanduser()
        if not output_dir.is_absolute():
            output_dir = (PROJECT_ROOT / output_dir).resolve()
        output_dir.mkdir(parents=True, exist_ok=True)

        do_face_restore = bool(cfg.get("face_restore", True))
        turbo = bool(cfg.get("turbo", True))
        bgm_raw = (cfg.get("bgm_path") or "").strip()
        bgm_path = Path(bgm_raw).expanduser() if bgm_raw else None
        if bgm_path and not bgm_path.is_absolute():
            bgm_path = (PROJECT_ROOT / bgm_path).resolve()
        bgm_start = float(cfg.get("bgm_start", 0.0) or 0.0)

        with STATE_LOCK:
            STATE["progress_total"] = len(jobs)
            STATE["progress_current"] = 0

        add_log(f"🧹 Bereinige VRAM vor Start ({len(jobs)} Bilder)...")
        fiv.release_face_detector()
        fiv.free_comfy_vram()

        prev_family = None
        for idx, job in enumerate(jobs, 1):
            img_p = Path(job["path"])
            job_engine = job.get("engine", "wan22")
            job_aspect = job.get("aspect", "auto")
            job_mp = float(job.get("mp", 0.4))
            job_dur = float(job.get("duration", 5.0))
            job_upscale = bool(job.get("upscale_1080p", False))
            prompt_txt = job["prompt"]
            steps = int(job.get("steps", 8 if job_engine == "minimax_i2v" else 4))
            if not turbo:
                steps = 20

            with Image.open(img_p) as im:
                iw, ih = im.size
            w, h, _ = fiv.calc_dimensions(iw, ih, job_aspect, job_mp)

            family = "wan22" if job_engine.startswith("wan22") else job_engine
            if prev_family and family != prev_family:
                add_log(f"🧹 Modellwechsel ({prev_family} -> {family}): Leere VRAM...")
                fiv.free_comfy_vram()
            prev_family = family

            with STATE_LOCK:
                STATE["progress_current"] = idx
                STATE["current_file"] = img_p.name

            add_log(f"▶️ [{idx}/{len(jobs)}] Starte {img_p.name} ({w}x{h}, {job_dur:.1f}s, {job_engine})")
            safe_stem = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in img_p.stem)
            comfy_in_name = f"batch_in_{safe_stem}.png"
            comfy_in_path = fiv.COMFY_INPUT / comfy_in_name

            if do_face_restore and "_facedetailed" not in img_p.stem:
                add_log(f"✨ Schärfe Gesichter auf {img_p.name} (CodeFormer + GFPGAN)...")
                ok_face = fiv.enhance_face_if_requested(img_p, comfy_in_path)
                add_log("   -> FaceDetailer abgeschlossen." if ok_face else "   -> Fallback auf Originalbild.")
            else:
                Image.open(img_p).convert("RGB").save(comfy_in_path)

            if job_engine == "minimax_i2v":
                graph = fiv.build_minimax_i2v_payload(comfy_in_name, prompt_txt, w, h, job_dur, steps=steps, turbo=turbo, upscale_1080p=job_upscale)
            elif job_engine == "minimax_ref2v":
                graph = fiv.build_minimax_ref2v_payload(comfy_in_name, prompt_txt, w, h, job_dur, steps=steps, turbo=turbo, upscale_1080p=job_upscale)
            elif job_engine == "wan22_long":
                graph = fiv.build_wan22_i2v_payload(comfy_in_name, prompt_txt, w, h, job_dur, long_handoff=True, upscale_1080p=job_upscale)
            else:
                graph = fiv.build_wan22_i2v_payload(comfy_in_name, prompt_txt, w, h, job_dur, long_handoff=False, upscale_1080p=job_upscale)

            suffix = f"{safe_stem}_{job_engine}_{w}x{h}{'_1080p' if job_upscale else ''}"
            out_video = fiv.submit_and_wait_comfy(graph, output_dir, suffix)
            if out_video:
                if bgm_path and bgm_path.is_file():
                    add_log(f"🎵 Unterlege Musik '{bgm_path.name}'...")
                    out_video = fiv.mux_external_audio(out_video, bgm_path, bgm_start)
                add_log(f"✅ Fertig: {out_video.name}")
                with STATE_LOCK:
                    STATE["completed_videos"].append({"path": str(out_video), "name": out_video.name})
            else:
                add_log(f"❌ Fehler bei {img_p.name}")

        add_log("🎉 Alle Aufträge abgeschlossen!")
    except Exception as e:
        add_log(f"❌ Unerwarteter Fehler: {e}")
    finally:
        with STATE_LOCK:
            STATE["running"] = False


def concat_videos_ffmpeg(video_paths: list[str], out_path: Path, mode: str, target_w: int, target_h: int, fps: int, bgm_path: str = "", bgm_start: float = 0.0) -> tuple[bool, str]:
    """Verbindet beliebig viele Videos per FFmpeg (inkl. Format-Normalisierung, Hard-Cut oder XFade & Musik)."""
    if not video_paths:
        return False, "Keine Videos ausgewählt."

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = out_path.parent / "_tmp_concat"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    norm_files = []

    try:
        for i, vp in enumerate(video_paths):
            norm_p = tmp_dir / f"norm_{i:03d}.mp4"
            vf = (
                f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black,"
                f"fps={fps},format=yuv420p"
            )
            # Prüfe ob Audio-Stream existiert
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "csv=p=0", vp],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            has_audio = bool(probe.stdout.strip())
            if has_audio:
                cmd = [
                    "ffmpeg", "-y", "-i", vp,
                    "-vf", vf,
                    "-c:v", "libx264", "-crf", "17", "-preset", "medium",
                    "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
                    str(norm_p),
                ]
            else:
                cmd = [
                    "ffmpeg", "-y", "-i", vp,
                    "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                    "-vf", vf,
                    "-c:v", "libx264", "-crf", "17", "-preset", "medium",
                    "-c:a", "aac", "-b:a", "192k", "-shortest",
                    str(norm_p),
                ]
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if r.returncode != 0:
                return False, f"Fehler bei Normalisierung von {Path(vp).name}: {r.stderr[-400:]}"
            norm_files.append(norm_p)

        merged_no_bgm = tmp_dir / "merged_raw.mp4"
        if mode == "xfade" and len(norm_files) > 1:
            durations = []
            for np in norm_files:
                pr = subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(np)],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                durations.append(float(pr.stdout.strip() or 5.0))

            fade_d = 0.4
            cmd = ["ffmpeg", "-y"]
            for np in norm_files:
                cmd.extend(["-i", str(np)])
            fc_parts = []
            cur_v = "[0:v]"
            cur_a = "[0:a]"
            offset = durations[0] - fade_d
            for i in range(1, len(norm_files)):
                v_out = f"[v{i}]" if i < len(norm_files) - 1 else "[vout]"
                a_out = f"[a{i}]" if i < len(norm_files) - 1 else "[aout]"
                fc_parts.append(f"{cur_v}[{i}:v]xfade=transition=fade:duration={fade_d}:offset={max(0.1, offset):.3f}{v_out}")
                fc_parts.append(f"{cur_a}[{i}:a]acrossfade=d={fade_d}{a_out}")
                cur_v = v_out
                cur_a = a_out
                offset += durations[i] - fade_d
            cmd.extend([
                "-filter_complex", ";".join(fc_parts),
                "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-crf", "17", "-preset", "medium",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                str(merged_no_bgm),
            ])
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if r.returncode != 0:
                return False, f"FFmpeg XFade Fehler: {r.stderr[-400:]}"
        else:
            list_txt = tmp_dir / "concat_list.txt"
            list_txt.write_text("\n".join(f"file '{p}'" for p in norm_files), encoding="utf-8")
            cmd = [
                "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_txt),
                "-c:v", "copy", "-c:a", "copy", "-movflags", "+faststart",
                str(merged_no_bgm),
            ]
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if r.returncode != 0:
                return False, f"FFmpeg Concat Fehler: {r.stderr[-400:]}"

        bgm_p = Path(bgm_path).expanduser() if bgm_path.strip() else None
        if bgm_p and not bgm_p.is_absolute():
            bgm_p = (PROJECT_ROOT / bgm_p).resolve()

        if bgm_p and bgm_p.is_file():
            cmd = [
                "ffmpeg", "-y", "-i", str(merged_no_bgm),
                "-ss", str(max(0.0, bgm_start)), "-i", str(bgm_p),
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-shortest", "-movflags", "+faststart",
                str(out_path),
            ]
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if r.returncode != 0:
                return False, f"FFmpeg Audio-Mux Fehler: {r.stderr[-400:]}"
        else:
            merged_no_bgm.replace(out_path)

        return True, str(out_path)
    finally:
        for f in tmp_dir.glob("*"):
            try:
                f.unlink()
            except Exception:
                pass
        try:
            tmp_dir.rmdir()
        except Exception:
            pass


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<title>🎬 Foto-zu-Video & Langfilm Studio</title>
<style>
  :root {
    --bg: #0f172a; --card: #1e293b; --card2: #273449; --text: #f1f5f9;
    --muted: #94a3b8; --accent: #38bdf8; --ok: #22c55e; --warn: #f59e0b; --border: #334155;
  }
  * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
  body { margin: 0; background: var(--bg); color: var(--text); padding: 20px; }
  .wrap { max-width: 1280px; margin: 0 auto; }
  h1 { margin: 0 0 6px; font-size: 1.6rem; }
  .sub { color: var(--muted); margin-bottom: 18px; font-size: 0.92rem; }
  .tabs { display: flex; gap: 10px; margin-bottom: 18px; }
  .tab-btn {
    background: var(--card); color: var(--text); border: 1px solid var(--border);
    padding: 10px 18px; border-radius: 10px; cursor: pointer; font-weight: 600;
  }
  .tab-btn.active { background: var(--accent); color: #082f49; border-color: var(--accent); }
  .panel { background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 18px; margin-bottom: 18px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
  label { display: block; font-size: 0.82rem; color: var(--muted); margin-bottom: 4px; font-weight: 600; }
  input[type=text], input[type=number], select, textarea {
    width: 100%; background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 8px 10px; font-size: 0.9rem;
  }
  textarea { min-height: 76px; resize: vertical; line-height: 1.35; }
  .row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
  .btn {
    background: var(--accent); color: #082f49; border: none; border-radius: 8px;
    padding: 9px 16px; font-weight: 700; cursor: pointer; font-size: 0.9rem;
  }
  .btn.sec { background: var(--card2); color: var(--text); border: 1px solid var(--border); }
  .btn.ok { background: var(--ok); color: #052e16; }
  .btn:disabled { opacity: 0.5; cursor: not-allowed; }
  .img-card {
    display: grid; grid-template-columns: 160px 1fr; gap: 16px;
    background: var(--card2); border: 1px solid var(--border); border-radius: 12px;
    padding: 14px; margin-bottom: 12px;
  }
  .thumb { width: 160px; height: 160px; object-fit: cover; border-radius: 8px; background: #000; }
  .badge {
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.78rem;
    background: #0f172a; border: 1px solid var(--border); color: var(--accent); margin-right: 6px;
  }
  .logbox {
    background: #020617; border: 1px solid var(--border); border-radius: 10px;
    padding: 12px; font-family: monospace; font-size: 0.82rem; max-height: 220px; overflow-y: auto;
    white-space: pre-wrap; color: #cbd5e1;
  }
  .vid-item {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    background: var(--card2); border: 1px solid var(--border); border-radius: 10px;
    padding: 10px 14px; margin-bottom: 8px;
  }
  video { max-width: 100%; border-radius: 10px; margin-top: 10px; background: #000; }
  .hidden { display: none; }
</style>
</head>
<body>
<div class="wrap">
  <h1>🎬 Ordner-zu-Video &amp; Langfilm Studio</h1>
  <div class="sub">Lokale ComfyUI-Oberfläche · Wan 2.2 Dual-DiT &amp; MiniMax H3 · CodeFormer/GFPGAN · Real-ESRGAN 1080p</div>

  <div class="tabs" style="flex-wrap:wrap;">
    <button class="tab-btn active" onclick="switchTab('batch')">🖼️ Tool 1: Ordner-Bilder → Videos</button>
    <button class="tab-btn" onclick="switchTab('concat')">🔗 Videos verknüpfen</button>
    <button class="tab-btn" onclick="switchTab('hqstory')">✨ Tool 2: Foto → HQ-Langclip (5–30s)</button>
    <button class="tab-btn" onclick="switchTab('moviestudio')">🎬 Tool 3: Langfilm-Suite (run_movie)</button>
    <button class="tab-btn" onclick="switchTab('combine')">🧩 Tool 4: Personen kombinieren</button>
  </div>

  <!-- TAB 1: BATCH -->
  <div id="tab-batch">
    <div class="panel">
      <div class="row" style="margin-bottom:12px;">
        <div style="flex:1; min-width:260px;">
          <label>📂 Bild-Ordner</label>
          <input type="text" id="folderPath" value="ComfyUI/input">
        </div>
        <div style="padding-top:20px;" class="row">
          <button class="btn" onclick="scanFolder()">🔍 Ordner scannen</button>
          <button class="btn sec" onclick="document.getElementById('folderPath').value='ComfyUI/input';scanFolder()">ComfyUI/input</button>
        </div>
      </div>

      <div class="grid">
        <div>
          <label>👀 Bewegungs- &amp; Blick-Modus</label>
          <select id="globalMotionStyle">
            <option value="minimal_gaze" selected>🚶 Nur Bewegung, kaum Ansehen (NEU / Empfohlen)</option>
            <option value="mutual_gaze">🤝 Gegenseitiges Ansehen &amp; Interaktion (Ist-Stand)</option>
          </select>
        </div>
        <div>
          <label>🎥 Videomodell</label>
          <select id="globalEngine">
            <option value="wan22">🌟 Wan 2.2 Dual-DiT (5s Stumm, beste Gesichtstreue)</option>
            <option value="wan22_long">🎞️ Wan 2.2 Nahtlos-Langvideo (2x Dauer Handoff)</option>
            <option value="minimax_i2v">🔊 MiniMax H3 I2V (Startbild + Stereo-Ton)</option>
            <option value="minimax_ref2v">🎭 MiniMax H3 Ref2V (Charakter-Ref + Ton)</option>
          </select>
        </div>
        <div>
          <label>📐 Seitenverhältnis</label>
          <select id="globalAspect">
            <option value="auto" selected>Auto (passend zum Foto)</option>
            <option value="2:3">2:3 Hochformat</option>
            <option value="3:4">3:4 Hochformat</option>
            <option value="9:16">9:16 Reels/Hochformat</option>
            <option value="1:1">1:1 Quadratisch</option>
            <option value="3:2">3:2 Querformat</option>
            <option value="4:3">4:3 Querformat</option>
            <option value="16:9">16:9 Kino/Widescreen</option>
          </select>
        </div>
        <div>
          <label>🔍 Auflösung (Megapixel)</label>
          <select id="globalMp">
            <option value="0.4" selected>0.4 MP (Schnell &amp; stabil)</option>
            <option value="0.5">0.5 MP (Mehr Details)</option>
            <option value="0.6">0.6 MP (High-Detail)</option>
            <option value="0.7">0.7 MP (Maximum Native)</option>
          </select>
        </div>
        <div>
          <label>⏱️ Dauer pro Segment (Sek.)</label>
          <input type="number" id="globalDuration" value="5" min="3" max="10" step="1">
        </div>
        <div>
          <label>💾 Zielordner für Videos</label>
          <input type="text" id="outputDir" value="output/ordner_videos">
        </div>
      </div>

      <div class="row" style="margin-top:12px;">
        <label style="display:flex;align-items:center;gap:6px;margin:0;color:var(--text);">
          <input type="checkbox" id="faceRestore" checked> ✨ FaceDetailer (CodeFormer + GFPGAN)
        </label>
        <label style="display:flex;align-items:center;gap:6px;margin:0;color:var(--text);">
          <input type="checkbox" id="globalUpscale"> 🔍 1080p Real-ESRGAN Upscaling
        </label>
        <label style="display:flex;align-items:center;gap:6px;margin:0;color:var(--text);">
          <input type="checkbox" id="globalTurbo" checked> ⚡ Turbo-Modus (4–8 Steps statt 20)
        </label>
        <div style="flex:1;min-width:220px;">
          <input type="text" id="bgmPath" placeholder="🎵 Optional: MP3/WAV Pfad (z.B. ComfyUI/input/13 - Guten Morgen Sonnenschein.mp3)">
        </div>
        <div style="width:90px;">
          <input type="number" id="bgmStart" value="0" min="0" step="0.5" title="Startsekunde im Lied">
        </div>
        <button class="btn sec" onclick="applyGlobalsToAll()">↻ Auf alle Bilder anwenden</button>
      </div>
    </div>

    <div id="imageList"></div>

    <div class="panel">
      <div class="row" style="justify-content:space-between;">
        <button class="btn ok" id="startBtn" onclick="startBatch()">🚀 Video-Generierung für aktivierte Bilder starten</button>
        <span id="statusText" style="color:var(--accent);font-weight:600;">Bereit.</span>
      </div>
      <div class="logbox" id="logBox" style="margin-top:12px;">Noch keine Aktivität.</div>
      <div id="completedVideos" class="grid" style="margin-top:12px;"></div>
    </div>
  </div>

  <!-- TAB 2: CONCAT -->
  <div id="tab-concat" class="hidden">
    <div class="panel">
      <div class="row" style="margin-bottom:12px;">
        <div style="flex:1;">
          <label>📂 Video-Ordner scannen</label>
          <input type="text" id="videoFolder" value="output/ordner_videos">
        </div>
        <div style="padding-top:20px;" class="row">
          <button class="btn" onclick="scanVideos()">🔍 Videos laden</button>
          <button class="btn sec" onclick="document.getElementById('videoFolder').value='ComfyUI/output/video';scanVideos()">ComfyUI/output/video</button>
        </div>
      </div>

      <div class="grid">
        <div>
          <label>✂️ Übergangs-Modus</label>
          <select id="concatMode">
            <option value="hard">Harter Schnitt (Frame-genau, ideal für Handoff-Clips)</option>
            <option value="xfade">Sanfte Überblendung (0.4s Crossfade)</option>
          </select>
        </div>
        <div>
          <label>📐 Ziel-Format (Angleichung)</label>
          <select id="concatRes">
            <option value="1280x720">1280x720 (16:9 HD Querformat)</option>
            <option value="1920x1080">1920x1080 (16:9 Full-HD)</option>
            <option value="720x1080">720x1080 (2:3 Hochformat)</option>
            <option value="1080x1920">1080x1920 (9:16 Hochformat)</option>
          </select>
        </div>
        <div>
          <label>🎵 Gemeinsame Tonspur (MP3/WAV, optional)</label>
          <input type="text" id="concatBgm" placeholder="z.B. ComfyUI/input/13 - Guten Morgen Sonnenschein.mp3">
        </div>
        <div>
          <label>💾 Zieldatei</label>
          <input type="text" id="concatOut" value="output/ordner_videos/gesamtfilm_verknuepft.mp4">
        </div>
      </div>
    </div>

    <div class="panel">
      <label>Reihenfolge der Clips (mit ▲ / ▼ sortieren):</label>
      <div id="videoList"></div>
      <button class="btn ok" onclick="runConcat()" style="margin-top:10px;">🎬 Ausgewählte Videos zu Langfilm verbinden</button>
      <div id="concatResult" style="margin-top:12px;"></div>
    </div>
  </div>

  <!-- TAB 3: HQ-LANGCLIP (verallgemeinertes Skript 3: make_photo_hq_story.py) -->
  <div id="tab-hqstory" class="hidden">
    <div class="panel">
      <h3 style="margin:0 0 10px;">✨ Ein Foto in einen nahtlosen 5–30s High-Quality Clip verwandeln (<code>make_photo_hq_story.py</code>)</h3>
      <div class="grid">
        <div style="grid-column:span 2;">
          <label>🖼️ Startfoto-Pfad</label>
          <input type="text" id="hqInput" value="ComfyUI/input/merko_test/option2_2_sonne_dezent_blond.png">
        </div>
        <div>
          <label>📁 Ausgabeordner</label>
          <input type="text" id="hqOutDir" value="output/photo_hq_story">
        </div>
        <div>
          <label>🎞️ Segmente à 5s (z.B. 4 = 20s)</label>
          <input type="number" id="hqSegments" value="4" min="1" max="6">
        </div>
        <div>
          <label>📐 Seitenverhältnis</label>
          <select id="hqAspect">
            <option value="auto" selected>Auto (passend zum Foto)</option>
            <option value="9:16">9:16 Hochformat</option>
            <option value="2:3">2:3 Hochformat</option>
            <option value="3:4">3:4 Hochformat</option>
            <option value="1:1">1:1 Quadratisch</option>
            <option value="16:9">16:9 Querformat</option>
          </select>
        </div>
        <div>
          <label>🔍 Native Auflösung (MP)</label>
          <select id="hqMp">
            <option value="0.4">0.4 MP (Schnell)</option>
            <option value="0.6" selected>0.6 MP (Empfohlen)</option>
            <option value="0.7">0.7 MP (High-Detail)</option>
          </select>
        </div>
        <div>
          <label>👀 Blick- &amp; Bewegungs-Modus</label>
          <select id="hqMotionStyle">
            <option value="minimal_gaze" selected>🚶 Nur Bewegung, kaum Ansehen</option>
            <option value="mutual_gaze">🤝 Gegenseitiges Ansehen &amp; Interaktion</option>
          </select>
        </div>
        <div>
          <label>🎵 Optionale MP3/WAV-Tonspur</label>
          <input type="text" id="hqAudio" placeholder="z.B. ComfyUI/input/merko_test/13 - Guten Morgen Sonnenschein.mp3">
        </div>
        <div>
          <label>⏱️ Lied-Startsekunde</label>
          <input type="number" id="hqAudioStart" value="0" min="0" step="0.5">
        </div>
      </div>
      <div style="margin-top:10px;">
        <label>📝 Optionale Bildbeschreibung (für präzisere Mimik/Handlung)</label>
        <input type="text" id="hqSubject" placeholder="z.B. The glowing golden sun with the blonde toddler's face shines over green hills">
      </div>
      <div class="row" style="margin-top:12px;">
        <label style="display:flex;align-items:center;gap:6px;margin:0;color:var(--text);">
          <input type="checkbox" id="hqFluxEdit" checked> ✨ Flux.2 Startbild-Veredelung (glättet Kanten &amp; weiches Lächeln)
        </label>
        <label style="display:flex;align-items:center;gap:6px;margin:0;color:var(--text);">
          <input type="checkbox" id="hqFaceRestore" checked> 👤 CodeFormer + GFPGAN Gesichtsschärfung
        </label>
        <label style="display:flex;align-items:center;gap:6px;margin:0;color:var(--text);">
          <input type="checkbox" id="hqUpscale"> 🔍 Separates 1080p Real-ESRGAN Upscaling am Ende
        </label>
      </div>
      <div class="row" style="margin-top:14px;">
        <button class="btn ok" onclick="startHqStory()">🚀 HQ-Langclip erstellen</button>
      </div>
    </div>
    <div class="panel">
      <label>Live-Log &amp; Ergebnis:</label>
      <div class="logbox" id="hqLogBox">Bereit.</div>
      <div id="hqVideos" class="grid" style="margin-top:12px;"></div>
    </div>
  </div>

  <!-- TAB 4: LANGFILM-SUITE (direkt im selben Browser-Fenster eingebettet) -->
  <div id="tab-moviestudio" class="hidden">
    <div id="movieStudioStatus" class="panel" style="display:none;">⏳ Starte Langfilm-Suite (Port 8766)...</div>
    <iframe id="movieStudioFrame" style="width:100%;height:84vh;border:1px solid var(--border);border-radius:14px;background:#0b1120;"></iframe>
  </div>

  <!-- TAB 5: TOOL 4 - PERSONEN KOMBINIEREN (combine_person_images.py) -->
  <div id="tab-combine" class="hidden">
    <div class="panel">
      <h3 style="margin:0 0 10px;">🧩 Personen in Bildern ersetzen oder freigestellt an Position (X, Y) einfügen (<code>combine_person_images.py</code>)</h3>
      <div class="grid">
        <div>
          <label>⚙️ Modus</label>
          <select id="combMode" onchange="toggleCombinePos()">
            <option value="replace">🔄 replace: Person in Bild 1 durch Bild 2 ersetzen</option>
            <option value="position">📍 position: Person aus Bild 2 freistellen &amp; an (X, Y) setzen</option>
          </select>
        </div>
        <div>
          <label>🖼️ Bild 1 (Szene / Zielbild)</label>
          <input type="text" id="combImg1" value="ComfyUI/input/1973_sulski_zastup_facedetailed_hd.png" onchange="updateCombinePreviews()">
        </div>
        <div>
          <label>👤 Bild 2 (Person-Referenz)</label>
          <input type="text" id="combImg2" value="ComfyUI/input/1975_merko_facedetailed_hd.png" onchange="updateCombinePreviews()">
        </div>
        <div>
          <label>💾 Zieldatei / Name</label>
          <input type="text" id="combOut" value="output/combined_persons/ergebnis.png">
        </div>
      </div>

      <div id="combPosBox" class="hidden" style="margin-top:12px;padding:12px;background:var(--card2);border-radius:10px;">
        <div class="grid">
          <div>
            <label>X-Position (Klick auf Bild 1 unten setzt Wert!)</label>
            <input type="number" id="combX" value="0.50" step="0.01">
          </div>
          <div>
            <label>Y-Position</label>
            <input type="number" id="combY" value="0.55" step="0.01">
          </div>
          <div>
            <label>Skalierung Person (--scale)</label>
            <input type="number" id="combScale" value="0.75" step="0.05" min="0.1" max="3.0">
          </div>
          <div>
            <label>Anker (--anchor)</label>
            <select id="combAnchor">
              <option value="center" selected>center (Mitte)</option>
              <option value="topleft">topleft (Oben Links)</option>
            </select>
          </div>
          <div>
            <label>Freistellungs-Modell</label>
            <select id="combBgModel">
              <option value="RMBG-2.0.safetensors" selected>RMBG-2.0.safetensors</option>
              <option value="birefnet.safetensors">birefnet.safetensors</option>
            </select>
          </div>
        </div>
        <div class="row" style="margin-top:10px;">
          <label style="display:flex;align-items:center;gap:6px;margin:0;color:var(--text);">
            <input type="checkbox" id="combRel" checked> Relative Koordinaten (0.0 bis 1.0)
          </label>
          <label style="display:flex;align-items:center;gap:6px;margin:0;color:var(--text);">
            <input type="checkbox" id="combNoHarm"> ⚡ --no-harmonize (reines Pixel-Compositing ohne Flux 2)
          </label>
        </div>
      </div>

      <div class="grid" style="margin-top:12px;">
        <div style="grid-column:span 2;">
          <label>📝 Optionaler Flux-2 Regie-Prompt</label>
          <input type="text" id="combPrompt" placeholder="Leer lassen für automatischen Standard-Prompt">
        </div>
        <div>
          <label>⚡ Flux-2 Steps</label>
          <input type="number" id="combSteps" value="20" min="4" max="35">
        </div>
        <div>
          <label>🎛️ Guidance</label>
          <input type="number" id="combGuidance" value="3.5" step="0.5" min="1" max="10">
        </div>
      </div>

      <div class="row" style="margin-top:14px;">
        <div style="text-align:center;">
          <label>Vorschau Bild 1 (im Modus 'position' anklicken für X/Y):</label>
          <img id="combPrev1" onclick="pickCombineXY(event)" style="max-height:240px;border-radius:8px;cursor:crosshair;border:1px solid var(--border);">
        </div>
        <div style="text-align:center;">
          <label>Vorschau Bild 2:</label>
          <img id="combPrev2" style="max-height:240px;border-radius:8px;border:1px solid var(--border);">
        </div>
      </div>

      <div class="row" style="margin-top:14px;">
        <button class="btn ok" onclick="startCombine()">🚀 Bilder kombinieren</button>
      </div>
    </div>

    <div class="panel">
      <label>Live-Log &amp; Ergebnisbild:</label>
      <div class="logbox" id="combLogBox">Bereit.</div>
      <div id="combResultBox" style="margin-top:12px;"></div>
    </div>
  </div>
</div>

<script>
const REF_PROMPTS = __REF_PROMPTS__;
let IMAGES = [];
let VIDEOS = [];
let pollTimer = null;

function switchTab(t) {
  document.getElementById('tab-batch').classList.toggle('hidden', t !== 'batch');
  document.getElementById('tab-concat').classList.toggle('hidden', t !== 'concat');
  document.getElementById('tab-hqstory').classList.toggle('hidden', t !== 'hqstory');
  document.getElementById('tab-moviestudio').classList.toggle('hidden', t !== 'moviestudio');
  document.getElementById('tab-combine').classList.toggle('hidden', t !== 'combine');
  document.querySelectorAll('.tab-btn').forEach((b, i) => b.classList.toggle('active',
    (i===0 && t==='batch') || (i===1 && t==='concat') || (i===2 && t==='hqstory') || (i===3 && t==='moviestudio') || (i===4 && t==='combine')
  ));
  if (t === 'concat' && VIDEOS.length === 0) scanVideos();
  if (t === 'moviestudio') ensureMovieStudioLoaded();
  if (t === 'combine') updateCombinePreviews();
}

function toggleCombinePos() {
  document.getElementById('combPosBox').classList.toggle('hidden', document.getElementById('combMode').value !== 'position');
}

function updateCombinePreviews() {
  const p1 = document.getElementById('combImg1').value.trim();
  const p2 = document.getElementById('combImg2').value.trim();
  document.getElementById('combPrev1').src = p1 ? '/api/file?path=' + encodeURIComponent(p1) : '';
  document.getElementById('combPrev2').src = p2 ? '/api/file?path=' + encodeURIComponent(p2) : '';
}

function pickCombineXY(ev) {
  if (document.getElementById('combMode').value !== 'position') return;
  const img = ev.target;
  const rect = img.getBoundingClientRect();
  const rx = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
  const ry = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
  if (document.getElementById('combRel').checked) {
    document.getElementById('combX').value = rx.toFixed(2);
    document.getElementById('combY').value = ry.toFixed(2);
  } else {
    document.getElementById('combX').value = Math.round(rx * (img.naturalWidth || 1000));
    document.getElementById('combY').value = Math.round(ry * (img.naturalHeight || 1000));
  }
}

async function startCombine() {
  const payload = {
    mode: document.getElementById('combMode').value,
    image1: document.getElementById('combImg1').value,
    image2: document.getElementById('combImg2').value,
    output: document.getElementById('combOut').value,
    x: parseFloat(document.getElementById('combX').value) || 0.5,
    y: parseFloat(document.getElementById('combY').value) || 0.5,
    scale: parseFloat(document.getElementById('combScale').value) || 1.0,
    anchor: document.getElementById('combAnchor').value,
    bg_model: document.getElementById('combBgModel').value,
    relative: document.getElementById('combRel').checked,
    no_harmonize: document.getElementById('combNoHarm').checked,
    prompt: document.getElementById('combPrompt').value,
    steps: parseInt(document.getElementById('combSteps').value) || 20,
    guidance: parseFloat(document.getElementById('combGuidance').value) || 3.5,
  };
  const res = await fetch('/api/combine/start', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  });
  const d = await res.json();
  if (d.error) { alert(d.error); return; }
  if (!pollTimer) pollTimer = setInterval(pollStatus, 2000);
  pollStatus();
}

async function ensureMovieStudioLoaded() {
  const frame = document.getElementById('movieStudioFrame');
  if (frame.src && frame.src.includes('8766')) return;
  const st = document.getElementById('movieStudioStatus');
  st.style.display = 'block';
  const res = await fetch('/api/launch_moviestudio', {method: 'POST'});
  const d = await res.json();
  st.style.display = 'none';
  if (d.ok) frame.src = d.url;
  else alert('❌ Konnte Langfilm-Suite nicht starten: ' + d.error);
}

async function startHqStory() {
  const payload = {
    input: document.getElementById('hqInput').value,
    output_dir: document.getElementById('hqOutDir').value,
    segments: parseInt(document.getElementById('hqSegments').value) || 4,
    aspect: document.getElementById('hqAspect').value,
    mp: parseFloat(document.getElementById('hqMp').value) || 0.6,
    motion_style: document.getElementById('hqMotionStyle').value,
    subject_prompt: document.getElementById('hqSubject').value,
    audio: document.getElementById('hqAudio').value,
    audio_start: parseFloat(document.getElementById('hqAudioStart').value) || 0,
    flux_edit: document.getElementById('hqFluxEdit').checked,
    face_restore: document.getElementById('hqFaceRestore').checked,
    upscale: document.getElementById('hqUpscale').checked,
  };
  const res = await fetch('/api/hqstory/start', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  });
  const d = await res.json();
  if (d.error) { alert(d.error); return; }
  if (!pollTimer) pollTimer = setInterval(pollStatus, 2000);
  pollStatus();
}

async function scanFolder() {
  const folder = document.getElementById('folderPath').value;
  const engine = document.getElementById('globalEngine').value;
  const aspect = document.getElementById('globalAspect').value;
  const mp = document.getElementById('globalMp').value;
  const motion_style = document.getElementById('globalMotionStyle').value;
  const res = await fetch('/api/scan', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({folder, engine, aspect, mp, motion_style})
  });
  const data = await res.json();
  if (data.error) { alert(data.error); return; }
  IMAGES = data.images;
  renderImages();
}

function applyGlobalsToAll() {
  scanFolder();
}

function onStyleChange(idx, val) {
  IMAGES[idx].motion_style = val;
  fetch('/api/suggest_prompt', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path: IMAGES[idx].path, engine: IMAGES[idx].engine, motion_style: val})
  }).then(r => r.json()).then(d => {
    IMAGES[idx].prompt = d.prompt;
    IMAGES[idx].prompt_source = d.source;
    renderImages();
  });
}

function onRefPromptPick(idx, key) {
  if (REF_PROMPTS[key]) {
    IMAGES[idx].prompt = REF_PROMPTS[key].prompt;
    IMAGES[idx].prompt_source = 'Referenzprompt #' + key;
    document.getElementById('prompt_' + idx).value = IMAGES[idx].prompt;
  }
}

function renderImages() {
  const box = document.getElementById('imageList');
  if (!IMAGES.length) { box.innerHTML = '<div class="panel">Keine Bilder gefunden.</div>'; return; }
  let refOpts = '<option value="">-- 11 Referenzprompts wählen --</option>';
  for (const [k, v] of Object.entries(REF_PROMPTS)) {
    refOpts += `<option value="${k}">#${k}: ${v.title}</option>`;
  }
  box.innerHTML = IMAGES.map((im, i) => `
    <div class="img-card">
      <div>
        <img class="thumb" src="/api/file?path=${encodeURIComponent(im.path)}" loading="lazy">
        <label style="margin-top:8px;display:flex;align-items:center;gap:6px;color:var(--text);">
          <input type="checkbox" ${im.enabled ? 'checked' : ''} onchange="IMAGES[${i}].enabled=this.checked"> Aktivieren
        </label>
      </div>
      <div>
        <div class="row" style="margin-bottom:8px;">
          <strong>${im.name}</strong>
          <span class="badge">${im.orig_w}×${im.orig_h} → ${im.target_w}×${im.target_h} (${im.aspect_label})</span>
          <span class="badge">${im.faces !== null ? im.faces + ' Person(en) erkannt' : 'Universal'}</span>
        </div>
        <div class="grid" style="margin-bottom:8px;">
          <div>
            <label>Bewegungs- &amp; Blick-Modus</label>
            <select onchange="onStyleChange(${i}, this.value)">
              <option value="minimal_gaze" ${im.motion_style==='minimal_gaze'?'selected':''}>🚶 Nur Bewegung, kaum Ansehen</option>
              <option value="mutual_gaze" ${im.motion_style==='mutual_gaze'?'selected':''}>🤝 Gegenseitiges Ansehen</option>
            </select>
          </div>
          <div>
            <label>Modell</label>
            <select onchange="IMAGES[${i}].engine=this.value">
              <option value="wan22" ${im.engine==='wan22'?'selected':''}>Wan 2.2 (5s Stumm)</option>
              <option value="wan22_long" ${im.engine==='wan22_long'?'selected':''}>Wan 2.2 Langvideo (2x)</option>
              <option value="minimax_i2v" ${im.engine==='minimax_i2v'?'selected':''}>MiniMax I2V (Ton)</option>
              <option value="minimax_ref2v" ${im.engine==='minimax_ref2v'?'selected':''}>MiniMax Ref2V (Ton)</option>
            </select>
          </div>
          <div>
            <label>Referenzprompt-Vorlage</label>
            <select onchange="onRefPromptPick(${i}, this.value)">${refOpts}</select>
          </div>
        </div>
        <label>Prompt (${im.prompt_source}):</label>
        <textarea id="prompt_${i}" oninput="IMAGES[${i}].prompt=this.value">${im.prompt}</textarea>
      </div>
    </div>
  `).join('');
}

async function startBatch() {
  const dur = parseFloat(document.getElementById('globalDuration').value) || 5;
  const upsc = document.getElementById('globalUpscale').checked;
  const jobs = IMAGES.map(im => ({...im, duration: dur, upscale_1080p: upsc}));
  const payload = {
    jobs,
    output_dir: document.getElementById('outputDir').value,
    face_restore: document.getElementById('faceRestore').checked,
    turbo: document.getElementById('globalTurbo').checked,
    bgm_path: document.getElementById('bgmPath').value,
    bgm_start: parseFloat(document.getElementById('bgmStart').value) || 0,
  };
  const res = await fetch('/api/start', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  });
  const d = await res.json();
  if (d.error) { alert(d.error); return; }
  if (!pollTimer) pollTimer = setInterval(pollStatus, 2000);
  pollStatus();
}

async function pollStatus() {
  const res = await fetch('/api/status');
  const st = await res.json();
  document.getElementById('startBtn').disabled = st.running;
  document.getElementById('statusText').textContent = st.running
    ? `⏳ Läuft: [${st.progress_current}/${st.progress_total}] ${st.current_file}`
    : `Bereit (${st.completed_videos.length} Videos fertig).`;
  const lb = document.getElementById('logBox');
  lb.textContent = st.logs.join('\n') || 'Bereit.';
  lb.scrollTop = lb.scrollHeight;
  const hqLb = document.getElementById('hqLogBox');
  if (hqLb) { hqLb.textContent = lb.textContent; hqLb.scrollTop = hqLb.scrollHeight; }
  const combLb = document.getElementById('combLogBox');
  if (combLb) { combLb.textContent = lb.textContent; combLb.scrollTop = combLb.scrollHeight; }
  if (st.last_combined_image) {
    const cr = document.getElementById('combResultBox');
    if (cr) {
      cr.innerHTML = `<div style="color:var(--ok);font-weight:700;">✅ Fertig: ${st.last_combined_image}</div>
        <img src="/api/file?path=${encodeURIComponent(st.last_combined_image)}&t=${Date.now()}" style="max-height:360px;border-radius:10px;margin-top:8px;display:block;">
        <button class="btn" style="margin-top:8px;" onclick="document.getElementById('hqInput').value='${st.last_combined_image.replace(/'/g, "\\'")}';switchTab('hqstory');">➡️ Direkt in Tool 2 (HQ-Langclip) übernehmen</button>`;
    }
  }
  const vidsHtml = st.completed_videos.map(v => `
    <div class="panel" style="margin:0;padding:10px;">
      <div style="font-size:0.85rem;font-weight:600;">${v.name}</div>
      <video controls src="/api/file?path=${encodeURIComponent(v.path)}"></video>
    </div>
  `).join('');
  document.getElementById('completedVideos').innerHTML = vidsHtml;
  const hqVids = document.getElementById('hqVideos');
  if (hqVids) hqVids.innerHTML = vidsHtml;
  if (!st.running && pollTimer) { clearInterval(pollTimer); pollTimer = null; }
}

async function scanVideos() {
  const folder = document.getElementById('videoFolder').value;
  const res = await fetch('/api/scan_videos', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({folder})
  });
  const d = await res.json();
  if (d.error) { alert(d.error); return; }
  VIDEOS = d.videos.map(v => ({...v, selected: true}));
  renderVideos();
}

function moveVideo(i, dir) {
  const j = i + dir;
  if (j < 0 || j >= VIDEOS.length) return;
  [VIDEOS[i], VIDEOS[j]] = [VIDEOS[j], VIDEOS[i]];
  renderVideos();
}

function renderVideos() {
  const box = document.getElementById('videoList');
  if (!VIDEOS.length) { box.innerHTML = 'Keine MP4-Videos im Ordner.'; return; }
  box.innerHTML = VIDEOS.map((v, i) => `
    <div class="vid-item">
      <label style="display:flex;align-items:center;gap:8px;margin:0;color:var(--text);">
        <input type="checkbox" ${v.selected?'checked':''} onchange="VIDEOS[${i}].selected=this.checked">
        <span>${i+1}. ${v.name} (${v.size_mb} MB)</span>
      </label>
      <div class="row">
        <button class="btn sec" onclick="moveVideo(${i}, -1)">▲</button>
        <button class="btn sec" onclick="moveVideo(${i}, 1)">▼</button>
      </div>
    </div>
  `).join('');
}

async function runConcat() {
  const selected = VIDEOS.filter(v => v.selected).map(v => v.path);
  const res = await fetch('/api/concat', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      videos: selected,
      mode: document.getElementById('concatMode').value,
      resolution: document.getElementById('concatRes').value,
      bgm_path: document.getElementById('concatBgm').value,
      out_path: document.getElementById('concatOut').value,
    })
  });
  const d = await res.json();
  const box = document.getElementById('concatResult');
  if (d.ok) {
    box.innerHTML = `<div style="color:var(--ok);font-weight:700;">✅ Verbunden: ${d.out_path}</div><video controls src="/api/file?path=${encodeURIComponent(d.out_path)}&t=${Date.now()}"></video>`;
  } else {
    box.innerHTML = `<div style="color:#f87171;">❌ ${d.error}</div>`;
  }
}

scanFolder();
</script>
</body>
</html>
"""


async def handle_index(request: web.Request) -> web.Response:
    html = HTML_PAGE.replace("__REF_PROMPTS__", json.dumps(fiv.REFERENCE_PROMPTS_11, ensure_ascii=False))
    return web.Response(text=html, content_type="text/html")


async def handle_scan(request: web.Request) -> web.Response:
    data = await request.json()
    res = scan_images_in_folder(
        data.get("folder", "ComfyUI/input"),
        data.get("engine", "wan22"),
        data.get("aspect", "auto"),
        float(data.get("mp", 0.4)),
        data.get("motion_style", "minimal_gaze"),
    )
    return web.json_response(res)


async def handle_suggest_prompt(request: web.Request) -> web.Response:
    data = await request.json()
    p, src, _ = fiv.suggest_prompt_for_image(
        Path(data["path"]),
        fiv.DEFAULT_STATIC_PROMPT,
        data.get("engine", "wan22"),
        motion_style=data.get("motion_style", "minimal_gaze"),
    )
    return web.json_response({"prompt": p, "source": src})


async def handle_start(request: web.Request) -> web.Response:
    with STATE_LOCK:
        if STATE["running"]:
            return web.json_response({"error": "Es läuft bereits ein Auftrag!"}, status=400)
    cfg = await request.json()
    t = threading.Thread(target=run_batch_worker, args=(cfg,), daemon=True)
    t.start()
    return web.json_response({"ok": True})


async def handle_status(request: web.Request) -> web.Response:
    with STATE_LOCK:
        return web.json_response(dict(STATE))


async def handle_scan_videos(request: web.Request) -> web.Response:
    data = await request.json()
    return web.json_response(scan_videos_in_folder(data.get("folder", "output/ordner_videos")))


async def handle_concat(request: web.Request) -> web.Response:
    data = await request.json()
    w_str, h_str = data.get("resolution", "1280x720").split("x")
    out_p = Path(data.get("out_path", "output/ordner_videos/gesamtfilm_verknuepft.mp4")).expanduser()
    if not out_p.is_absolute():
        out_p = (PROJECT_ROOT / out_p).resolve()
    ok, msg = concat_videos_ffmpeg(
        data.get("videos", []),
        out_p,
        data.get("mode", "hard"),
        int(w_str),
        int(h_str),
        24,
        data.get("bgm_path", ""),
    )
    return web.json_response({"ok": ok, "out_path": msg if ok else "", "error": "" if ok else msg})


async def handle_file(request: web.Request) -> web.StreamResponse:
    fpath = Path(urllib.parse.unquote(request.query.get("path", "")))
    if not fpath.is_file():
        return web.Response(status=404, text="Not found")
    ctype, _ = mimetypes.guess_type(str(fpath))
    return web.FileResponse(fpath, headers={"Content-Type": ctype or "application/octet-stream"})


def run_hqstory_worker(cfg: dict) -> None:
    try:
        with STATE_LOCK:
            STATE["running"] = True
            STATE["completed_videos"] = []
            STATE["logs"] = []

        cmd = [
            sys.executable,
            str(SCRIPT_DIR / "make_photo_hq_story.py"),
            "--input", cfg["input"],
            "--output-dir", cfg.get("output_dir", "output/photo_hq_story"),
            "--segments", str(cfg.get("segments", 4)),
            "--aspect", cfg.get("aspect", "auto"),
            "--mp", str(cfg.get("mp", 0.6)),
            "--motion-style", cfg.get("motion_style", "minimal_gaze"),
        ]
        if cfg.get("subject_prompt", "").strip():
            cmd.extend(["--subject-prompt", cfg["subject_prompt"].strip()])
        if cfg.get("flux_edit"):
            cmd.append("--flux-edit")
        if cfg.get("face_restore"):
            cmd.append("--face-restore")
        if cfg.get("audio", "").strip():
            cmd.extend(["--audio", cfg["audio"].strip(), "--audio-start", str(cfg.get("audio_start", 0.0))])
        if cfg.get("upscale"):
            cmd.append("--upscale")

        add_log("🚀 Starte HQ-Langclip Pipeline: " + " ".join(cmd))
        proc = subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in proc.stdout:
            add_log(line.rstrip())
        rc = proc.wait()
        if rc == 0:
            out_dir = Path(cfg.get("output_dir", "output/photo_hq_story"))
            if not out_dir.is_absolute():
                out_dir = (PROJECT_ROOT / out_dir).resolve()
            mp4s = sorted(out_dir.glob("*_hq_*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
            if mp4s:
                with STATE_LOCK:
                    STATE["completed_videos"].append({"path": str(mp4s[0]), "name": mp4s[0].name})
            add_log("✅ HQ-Langclip abgeschlossen!")
        else:
            add_log(f"❌ Pipeline beendet mit Exit-Code {rc}.")
    except Exception as e:
        add_log(f"❌ Fehler: {e}")
    finally:
        with STATE_LOCK:
            STATE["running"] = False


def run_combine_worker(cfg: dict) -> None:
    try:
        with STATE_LOCK:
            STATE["running"] = True
            STATE["logs"] = []
            STATE["last_combined_image"] = ""

        out_p = Path(cfg.get("output", "output/combined_persons/ergebnis.png")).expanduser()
        if not out_p.is_absolute():
            out_p = (PROJECT_ROOT / out_p).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)

        cmd = [
            sys.executable,
            str(SCRIPT_DIR / "combine_person_images.py"),
            "--mode", cfg.get("mode", "replace"),
            "--image1", cfg["image1"],
            "--image2", cfg["image2"],
            "--output", str(out_p),
            "--steps", str(cfg.get("steps", 20)),
            "--guidance", str(cfg.get("guidance", 3.5)),
        ]
        if cfg.get("mode") == "position":
            cmd.extend([
                "--x", str(cfg.get("x", 0.5)),
                "--y", str(cfg.get("y", 0.5)),
                "--scale", str(cfg.get("scale", 1.0)),
                "--anchor", cfg.get("anchor", "center"),
                "--bg-model", cfg.get("bg_model", "RMBG-2.0.safetensors"),
            ])
            if cfg.get("relative"):
                cmd.append("--relative")
            if cfg.get("no_harmonize"):
                cmd.append("--no-harmonize")
        if cfg.get("prompt", "").strip():
            cmd.extend(["--prompt", cfg["prompt"].strip()])

        add_log("🧩 Starte combine_person_images.py: " + " ".join(cmd))
        proc = subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in proc.stdout:
            add_log(line.rstrip())
        rc = proc.wait()
        if rc == 0 and out_p.is_file():
            with STATE_LOCK:
                STATE["last_combined_image"] = str(out_p)
            add_log(f"✅ Kombiniertes Bild gespeichert: {out_p}")
        else:
            add_log(f"❌ Fehler (Exit-Code {rc})")
    except Exception as e:
        add_log(f"❌ Fehler: {e}")
    finally:
        with STATE_LOCK:
            STATE["running"] = False


async def handle_combine_start(request: web.Request) -> web.Response:
    with STATE_LOCK:
        if STATE["running"]:
            return web.json_response({"error": "Es läuft bereits ein Auftrag!"}, status=400)
    cfg = await request.json()
    threading.Thread(target=run_combine_worker, args=(cfg,), daemon=True).start()
    return web.json_response({"ok": True})


async def handle_hqstory_start(request: web.Request) -> web.Response:
    with STATE_LOCK:
        if STATE["running"]:
            return web.json_response({"error": "Es läuft bereits ein Auftrag!"}, status=400)
    cfg = await request.json()
    threading.Thread(target=run_hqstory_worker, args=(cfg,), daemon=True).start()
    return web.json_response({"ok": True})


async def handle_launch_moviestudio(request: web.Request) -> web.Response:
    import socket
    def port_open(port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            return s.connect_ex(("127.0.0.1", port)) == 0

    if not port_open(8766):
        subprocess.Popen(
            [sys.executable, str(SCRIPT_DIR / "movie_studio_ui.py"), "--no-browser", "--port", "8766"],
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        for _ in range(20):
            if port_open(8766):
                break
            time.sleep(0.25)
    return web.json_response({"ok": True, "url": "http://127.0.0.1:8766"})


def main():
    parser = argparse.ArgumentParser(description="Lokale Web-Oberfläche für Ordner-zu-Video & Langfilm-Verknüpfung")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    app = web.Application()
    app.router.add_get("/", handle_index)
    app.router.add_post("/api/scan", handle_scan)
    app.router.add_post("/api/suggest_prompt", handle_suggest_prompt)
    app.router.add_post("/api/start", handle_start)
    app.router.add_get("/api/status", handle_status)
    app.router.add_post("/api/scan_videos", handle_scan_videos)
    app.router.add_post("/api/concat", handle_concat)
    app.router.add_post("/api/hqstory/start", handle_hqstory_start)
    app.router.add_post("/api/combine/start", handle_combine_start)
    app.router.add_post("/api/launch_moviestudio", handle_launch_moviestudio)
    app.router.add_get("/api/file", handle_file)

    url = f"http://127.0.0.1:{args.port}"
    print(f"🎬 Ordner-zu-Video Studio läuft auf: {url}")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    web.run_app(app, host="127.0.0.1", port=args.port, print=None)


if __name__ == "__main__":
    main()
