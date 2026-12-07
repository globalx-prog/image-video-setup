#!/usr/bin/env python3
"""
🎬 folder_images_to_videos.py — Interaktiver Ordner-zu-Bewegtbild-Generator
============================================================================
Verarbeitet alle Bilder (.jpg, .jpeg, .png, .webp, .bmp) eines Ordners zu kurzen
KI-Bewegtbildern (Videos) über ComfyUI (MiniMax H3 mit Ton oder Wan 2.2 Dual-DiT).

Alle Einstellungen sind interaktiv UND per CLI-Parameter steuerbar:
- Videomodell / Workflow-Modus:
  * Wan 2.2 Dual-DiT 5s I2V (Stumm, maximale Gesichtstreue)
  * Wan 2.2 Dual-DiT 10s-20s Nahtlos-Langvideo (2-Phasen Last-Frame Handoff)
  * MiniMax H3 I2V (Startbild = Frame 1, mit synchronem Stereo-Ton)
  * MiniMax H3 Ref2V (Charakter-Referenz <Picture 1> in neuer Einstellung + Ton)
- Format / Seitenverhältnis: Auto (pro Bild passend), 2:3, 3:4, 9:16, 1:1, 3:2, 4:3, 16:9
- Auflösung (Megapixel): 0.4 MP (schnell), 0.5 MP (ausgewogen), 0.6 MP (High-Detail), 0.7 MP
- Qualitäts-Modus & Steps: Turbo-LoRA (4 / 6 / 8 Steps) oder Native Cinema (20 Steps ohne LoRA)
- Videodauer (3–10s bzw. bis 20s im Langvideo-Handoff) & Seed-Steuerung
- Vorab-FaceDetailer (CodeFormer + GFPGAN v1.4) mit einstellbarer Stärke
- Post-Processing: Optionales 1080p Full-HD Real-ESRGAN Upscaling & eigenes MP3-Lied/Audio-Hinterlegung
- Integrierte Bibliothek aller 11 Referenzprompts (passend zu den 11 ComfyUI-Workflows)
  + Bildspezifische automatische Erkennung (1973 Einschulung, 1975 Kommunion, Zug-Porträt)
  + Interaktive Bild-für-Bild Vorschau & Anpassung vor dem Start!
"""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from PIL import Image

COMFY_ROOT = Path("/home/clemi/Projekte/LLM/image-video-setup/ComfyUI")
COMFY_INPUT = COMFY_ROOT / "input"
COMFY_OUTPUT = COMFY_ROOT / "output"
COMFY_URL = "http://localhost:8188"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
urllib.request.install_opener(_OPENER)

SUPPORTED_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

ASPECT_PRESETS = {
    "1": ("auto", "Automatisch passend zum jeweiligen Foto (Empfohlen, kein Beschnitt)", None),
    "2": ("2:3", "2:3 Hochformat (Klassisches Porträt-Foto)", (2, 3)),
    "3": ("3:4", "3:4 Hochformat (Standard Porträt)", (3, 4)),
    "4": ("9:16", "9:16 Hochformat (Smartphone / Reels)", (9, 16)),
    "5": ("1:1", "1:1 Quadratisch", (1, 1)),
    "6": ("3:2", "3:2 Querformat (Klassisches 35mm Foto)", (3, 2)),
    "7": ("4:3", "4:3 Querformat (Standard)", (4, 3)),
    "8": ("16:9", "16:9 Querformat (Kino / Widescreen)", (16, 9)),
}

# ==============================================================================
# 📚 DIE 11 KURATIERTEN REFERENZPROMPTS (Synchron zu den 11 ComfyUI-Workflows)
# ==============================================================================
REFERENCE_PROMPTS_11 = {
    "1": {
        "workflow": "01_bild_und_gesicht/01_gesicht_schaerfen_codeformer_gfpgan.json",
        "title": "Gesichts-Restaurierung & Schärfung (CodeFormer 0.88 + GFPGAN 0.55)",
        "prompt": (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, "
            "in a single unbroken shot. Crisp restored facial details, clear eyes and natural skin texture. "
            "The person in the portrait breathes softly, blinks naturally, and shows a gentle, warm micro-expression."
        ),
    },
    "2": {
        "workflow": "01_bild_und_gesicht/02_flux2_text_zu_bild.json",
        "title": "Kulissen- & Natur-Atmosphäre (Golden Sunrise Garden)",
        "prompt": (
            "Photorealistic 35mm vintage daylight photograph of a sunny European garden with blooming green bushes, "
            "warm golden morning sunlight filtering through leaves, natural film grain, soft depth of field."
        ),
    },
    "3": {
        "workflow": "01_bild_und_gesicht/03_flux2_referenz_bild_fusion.json",
        "title": "Dual-Referenz-Fusion (<Picture 1> Person + <Picture 2> Hintergrund)",
        "prompt": (
            "Photorealistic 35mm portrait photograph combining <Picture 1> and <Picture 2>: "
            "Place the blonde boy in his dark suit and tie from <Picture 1> naturally into the warm golden sunrise "
            "landscape of <Picture 2>, preserving his exact facial features, expression, and proportions."
        ),
    },
    "4": {
        "workflow": "01_bild_und_gesicht/04_flux2_bild_edit_und_upscale.json",
        "title": "Porträt-Veredelung & Beleuchtungs-Korrektur (Zug-/Innenraum-Porträt)",
        "prompt": (
            "Keep the exact facial identity, expression, and framing of the person in the reference image. "
            "Enhance portrait clarity, natural skin texture, sharp eyes, and balanced warm daylight illumination."
        ),
    },
    "5": {
        "workflow": "02_video_minimax_mit_ton/01_minimax_foto_animieren_i2v.json",
        "title": "MiniMax I2V: Foto beleben (Beliebige Personenanzahl + sanfte Interaktion + Ton)",
        "prompt": (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "The photograph gently comes to life in natural daylight, preserving the exact facial identities, clothing, "
            "and background. Every person visible in the scene moves naturally within their position, breathing softly, "
            "blinking naturally, shifting their gaze slightly, and showing a gentle, warm expression. If multiple people "
            "are present, they share subtle, harmonious interpersonal interactions, exchanging brief warm glances, slight "
            "nods, and a natural shared smile. Soft ambient background atmosphere, no dialogue."
        ),
    },
    "6": {
        "workflow": "02_video_minimax_mit_ton/02_minimax_text_zu_video_t2v.json",
        "title": "MiniMax T2V: Ruhige Natur-/Establishing-Szene mit Morgen-Atmosphäre",
        "prompt": (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "Realistic 35mm cinema photograph of a golden morning sunrise over misty green hills and a quiet garden, "
            "warm sunlight rays filtering through leaves, gentle morning breeze rustling the foliage. "
            "Soft ambient birds chirping in the distance, peaceful morning atmosphere."
        ),
    },
    "7": {
        "workflow": "02_video_minimax_mit_ton/03_minimax_charakter_neue_szene_ref2v.json",
        "title": "MiniMax Ref2V: Charakter(e) (<Picture 1> / <Picture 2>) in neuer Szene mit Interaktion",
        "prompt": (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "Natural 35mm daylight film look. Use <Picture 1> and <Picture 2> as character references, preserving their "
            "exact facial features and wardrobe. All characters present stand together naturally, breathing softly, "
            "blinking naturally, and interacting warmly with one another through subtle glances, gentle nods, and a "
            "friendly shared smile. Soft outdoor morning breeze and distant birds chirping, no dialogue."
        ),
    },
    "8": {
        "workflow": "02_video_minimax_mit_ton/04_minimax_foto_plus_refvideo_ref2vid.json",
        "title": "MiniMax Ref2Vid: Foto-Charakter (<Picture 1>) + Video-Bewegung (<Video 1>)",
        "prompt": (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "Combine the exact character identity and clothing from <Picture 1> with the subtle natural motion rhythm "
            "from <Video 1>. Every person visible stands calmly in natural daylight, blinks naturally, breathes softly, "
            "and smiles warmly. Gentle ambient sound from <Audio 1>."
        ),
    },
    "9": {
        "workflow": "02_video_minimax_mit_ton/05_minimax_master_1080p_upscale.json",
        "title": "MiniMax Master 1080p: Hochauflösendes Einzel-/Gruppenporträt mit Mikro-Mimik & Interaktion",
        "prompt": (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "Master 1080p high-detail 35mm portrait shot using <Picture 1> and <Picture 2> as character references. "
            "Every person in the frame stands calmly in warm daylight, blinking naturally and smiling gently with "
            "subtle, lifelike micro-expressions, natural breathing, and warm mutual glances if multiple people are "
            "present. Soft outdoor morning atmosphere and distant bird song, no dialogue."
        ),
    },
    "10": {
        "workflow": "03_video_wan22_stumm/01_wan22_foto_animieren_5s_i2v.json",
        "title": "Wan 2.2 I2V (5s Stumm): Universeller Statik-Kamera-Prompt (1 bis N Personen + Interaktion)",
        "prompt": (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "The photograph gently comes to life in natural lighting, preserving exact facial identities, clothing, "
            "and surroundings. Every person in the image moves naturally in place, breathing softly, blinking naturally, "
            "shifting their posture slightly, and showing a gentle, warm expression. If multiple people are present, "
            "they interact subtly and naturally with each other through brief warm glances, gentle nods, and a shared "
            "friendly smile, without any morphing or camera drift."
        ),
    },
    "11": {
        "workflow": "03_video_wan22_stumm/02_wan22_langvideo_20s_i2v.json",
        "title": "Wan 2.2 Nahtlos-Fortsetzung (Szene 2 Handoff ohne Schnitt für 1 bis N Personen)",
        "prompt": (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement. "
            "Continuing seamlessly from the previous moment, every person in the scene remains in their natural position, "
            "blinking softly, breathing gently, and continuing their subtle, warm expressions and harmonious mutual "
            "glances with a relaxed smile."
        ),
    },
}

# Universeller Basis-Prompt (funktioniert für 1 Person ebenso wie für Paare oder Gruppen)
DEFAULT_STATIC_PROMPT = REFERENCE_PROMPTS_11["5"]["prompt"]

# Spezifische Prompt-Varianten je nach erkannter Personenanzahl UND Blick-/Bewegungs-Modus:
# - "minimal_gaze": Nur leichte, natürliche Bewegungen, kaum gegenseitiges Ansehen (NEU)
# - "mutual_gaze" : Gegenseitiges Ansehen & Interaktion (Ist-Stand)
PROMPT_BY_STYLE_AND_COUNT = {
    "minimal_gaze": {
        0: (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "The scene gently comes to life in natural lighting with subtle atmospheric movement, soft light interplay, "
            "and gentle breeze rustling through the environment. Peaceful ambient atmosphere."
        ),
        1: (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "The portrait photograph gently comes to life in natural daylight, preserving exact facial identity and clothing. "
            "The person stands or sits calmly, breathes softly, blinks naturally, shifts their posture slightly, and makes "
            "subtle, natural micro-movements while looking calmly forward. Soft ambient background atmosphere, no dialogue."
        ),
        2: (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "The photograph of the two people gently comes to life in natural daylight, preserving their exact facial "
            "identities and clothing. Both individuals stay in their positions, breathe softly, blink naturally, and "
            "perform subtle, natural posture and hand movements while mostly keeping their gaze forward with barely any "
            "eye contact between them. Soft ambient background atmosphere, no dialogue."
        ),
        3: (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "The group photograph gently comes to life in natural daylight, preserving the exact facial identities and "
            "clothing of all {count} people. Every person moves subtly and naturally within their own position—breathing "
            "softly, blinking naturally, shifting their weight or hands gently—while keeping their gaze mostly forward or "
            "naturally relaxed, with barely any mutual gazing at each other. Soft ambient background atmosphere, no dialogue."
        ),
    },
    "mutual_gaze": {
        0: (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "The scene gently comes to life in natural lighting with subtle atmospheric movement, soft light interplay, "
            "and gentle breeze rustling through the environment. Peaceful ambient atmosphere."
        ),
        1: (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "The portrait photograph gently comes to life in natural daylight, preserving exact facial identity and clothing. "
            "The person stands or sits calmly, breathes softly, blinks naturally, shifts their gaze slightly with a lifelike "
            "micro-expression, and shows a gentle, warm smile. Soft ambient background atmosphere, no dialogue."
        ),
        2: (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "The photograph of the two people gently comes to life in natural daylight, preserving their exact facial "
            "identities and clothing. Both individuals breathe softly, blink naturally, and subtly interact with each "
            "other—exchanging a brief, affectionate warm glance, a slight nod, and a natural shared smile before looking "
            "calmly toward the camera. Soft ambient background atmosphere, no dialogue."
        ),
        3: (
            "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
            "The group photograph gently comes to life in natural daylight, preserving the exact facial identities and "
            "clothing of all {count} people. Every person in the group moves naturally within their position, breathing "
            "softly, blinking at natural intervals, and showing subtle, lively micro-expressions. The people interact "
            "harmoniously with one another through brief warm glances, gentle head nods, and a natural, friendly shared "
            "smile. Soft ambient background atmosphere, no dialogue."
        ),
    },
}

# Abwärtskompatibler Alias
PROMPT_BY_PERSON_COUNT = PROMPT_BY_STYLE_AND_COUNT["minimal_gaze"]

_FACE_DETECTOR = None


def detect_person_count(img_path: Path) -> int | None:
    """
    Zählt automatisch die sichtbaren Gesichter/Personen im Foto mit RetinaFace (ResNet50),
    um den Prompt passgenau auf Einzelporträt (1), Paar-Interaktion (2) oder Gruppe (3+) abzustimmen.
    """
    global _FACE_DETECTOR
    try:
        os.environ.setdefault("MIOPEN_USER_DB_PATH", "/tmp/miopen_db")
        os.environ.setdefault("MIOPEN_CUSTOM_CACHE_DIR", "/tmp/miopen_cache")
        sys.path.insert(0, str(COMFY_ROOT / "custom_nodes" / "comfyui-reactor-node"))
        sys.path.insert(0, str(COMFY_ROOT))
        import cv2
        import torch
        from r_facelib.detection import init_detection_model

        with torch.no_grad():
            if _FACE_DETECTOR is None:
                dev = "cuda" if torch.cuda.is_available() else "cpu"
                _FACE_DETECTOR = init_detection_model("retinaface_resnet50", half=False, device=dev)
            img = cv2.imread(str(img_path))
            if img is None:
                return None
            h, w = img.shape[:2]
            scale = min(1.0, 640.0 / max(h, w))
            small = cv2.resize(img, (int(w * scale), int(h * scale))) if scale < 1.0 else img
            bboxes = _FACE_DETECTOR.detect_faces(small, 0.70)
            return len(bboxes)
    except Exception:
        return None


def suggest_prompt_for_image(
    img_path: Path, default_prompt: str, engine: str, motion_style: str = "minimal_gaze"
) -> tuple[str, str, int | None]:
    """
    Erkennt automatisch die Personenanzahl im Bild (via RetinaFace) und wählt den
    optimalen Prompt passend zum gewählten Bewegungs-Modus:
    - motion_style='minimal_gaze': Nur Bewegungen, kaum gegenseitiges Ansehen
    - motion_style='mutual_gaze' : Gegenseitiges Ansehen & Interaktion (Ist-Stand)
    """
    face_count = detect_person_count(img_path)

    if engine == "minimax_ref2v":
        return REFERENCE_PROMPTS_11["7"]["prompt"], "Referenzprompt #7 (MiniMax Ref2V Charakter-Szene)", face_count

    style_map = PROMPT_BY_STYLE_AND_COUNT.get(motion_style, PROMPT_BY_STYLE_AND_COUNT["minimal_gaze"])
    style_label = "Nur Bewegung, kaum Ansehen" if motion_style == "minimal_gaze" else "Gegenseitiges Ansehen (Ist-Stand)"

    if face_count is not None:
        if face_count == 0:
            return style_map[0], "Automatisch erkannt: 0 Personen (Landschaft / Kulisse)", 0
        elif face_count == 1:
            return style_map[1], f"1 Person | Modus: {style_label}", 1
        elif face_count == 2:
            return style_map[2], f"2 Personen | Modus: {style_label}", 2
        else:
            p = style_map[3].format(count=face_count)
            return p, f"{face_count} Personen | Modus: {style_label}", face_count

    return default_prompt, f"Universal (1..N Personen) | Modus: {style_label}", None


def calc_dimensions(img_w: int, img_h: int, aspect_code: str, megapixels: float, multiple: int = 32) -> tuple[int, int, str]:
    """Berechnet durch 32 teilbare Breite und Höhe basierend auf Formatwahl und Megapixeln."""
    if aspect_code == "auto":
        ratio = img_w / max(1, img_h)
        candidates = [
            ("9:16", 9 / 16, (9, 16)),
            ("2:3", 2 / 3, (2, 3)),
            ("3:4", 3 / 4, (3, 4)),
            ("1:1", 1.0, (1, 1)),
            ("4:3", 4 / 3, (4, 3)),
            ("3:2", 3 / 2, (3, 2)),
            ("16:9", 16 / 9, (16, 9)),
        ]
        best_name, _, (wr, hr) = min(candidates, key=lambda c: abs(ratio - c[1]))
        resolved_label = f"Auto -> {best_name}"
    else:
        found = next((v for v in ASPECT_PRESETS.values() if v[0] == aspect_code), None)
        if found and found[2]:
            wr, hr = found[2]
            resolved_label = aspect_code
        else:
            wr, hr = (2, 3) if img_h >= img_w else (3, 2)
            resolved_label = "Auto"

    total_pixels = megapixels * 1024 * 1024
    scale = math.sqrt(total_pixels / (wr * hr))
    w = max(multiple, round(wr * scale / multiple) * multiple)
    h = max(multiple, round(hr * scale / multiple) * multiple)
    return w, h, resolved_label


def free_comfy_vram() -> None:
    """Entlädt laufende Ollama-Modelle und weist ComfyUI an, alle Modelle aus dem VRAM zu entladen."""
    try:
        ps = subprocess.run(["ollama", "ps"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=3)
        if ps.returncode == 0:
            for line in ps.stdout.splitlines()[1:]:
                parts = line.split()
                if parts:
                    subprocess.run(["ollama", "stop", parts[0]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except Exception:
        pass
    try:
        payload = json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8")
        req = urllib.request.Request(f"{COMFY_URL}/free", data=payload, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=10).read()
        time.sleep(2.0)
    except Exception as e:
        print(f"  [!] VRAM-Freigabe über ComfyUI nicht möglich ({e}).")


def release_face_detector() -> None:
    """Gibt den lokalen RetinaFace-Detektor (Personenzählung) samt GPU-Kontext-Speicher wieder frei."""
    global _FACE_DETECTOR
    _FACE_DETECTOR = None
    try:
        import gc
        import torch

        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def enhance_face_if_requested(img_path: Path, dst_path: Path, visibility: float = 0.88, weight: float = 0.55) -> bool:
    """
    Schärft Gesichter vorab mit CodeFormer + GFPGAN v1.4 (Workflow #1).
    Läuft über den ComfyUI-Server (Node 'ReActorRestoreFace'), damit im Skript-Prozess
    KEIN zweiter GPU-Kontext mit eigenen Modellen im VRAM entsteht.
    """
    try:
        raw_name = f"batch_raw_{dst_path.stem}.png"
        orig = Image.open(img_path).convert("RGB")
        orig.save(COMFY_INPUT / raw_name)
        scale = 1.5 if max(orig.size) < 1400 else 1.0
        prefix = f"batch_face_{dst_path.stem}"

        graph = {
            "1": {"class_type": "LoadImage", "inputs": {"image": raw_name}},
            "2": {"class_type": "ImageScaleBy", "inputs": {"image": ["1", 0], "upscale_method": "lanczos", "scale_by": scale}},
            "3": {
                "class_type": "ReActorRestoreFace",
                "inputs": {
                    "image": ["2", 0],
                    "facedetection": "retinaface_resnet50",
                    "model": "codeformer-v0.1.0.pth",
                    "visibility": visibility,
                    "codeformer_weight": weight,
                },
            },
            "4": {
                "class_type": "ReActorRestoreFace",
                "inputs": {
                    "image": ["3", 0],
                    "facedetection": "retinaface_resnet50",
                    "model": "GFPGANv1.4.pth",
                    "visibility": min(0.65, visibility),
                    "codeformer_weight": weight,
                },
            },
            "5": {"class_type": "SaveImage", "inputs": {"images": ["4", 0], "filename_prefix": prefix}},
        }
        payload = json.dumps({"prompt": graph}).encode("utf-8")
        req = urllib.request.Request(f"{COMFY_URL}/prompt", data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            prompt_id = json.loads(resp.read().decode("utf-8"))["prompt_id"]

        t0 = time.time()
        while time.time() - t0 < 300:
            time.sleep(1.0)
            try:
                with urllib.request.urlopen(f"{COMFY_URL}/history/{prompt_id}", timeout=5) as hresp:
                    hist = json.loads(hresp.read().decode("utf-8"))
            except Exception:
                continue
            if prompt_id not in hist:
                continue
            for node_out in hist[prompt_id].get("outputs", {}).values():
                for item in node_out.get("images", []):
                    sub = item.get("subfolder", "")
                    src = COMFY_OUTPUT / sub / item["filename"] if sub else COMFY_OUTPUT / item["filename"]
                    if src.exists():
                        shutil.copy2(src, dst_path)
                        return True
            raise RuntimeError("ComfyUI lieferte kein Ergebnisbild")
        raise TimeoutError("Timeout bei der Gesichtsschärfung")
    except Exception as e:
        print(f"  [!] Hinweis: FaceDetailer übersprungen ({e}), nutze Originalbild.")
        Image.open(img_path).convert("RGB").save(dst_path)
        return False


def build_minimax_i2v_payload(
    comfy_img_name: str,
    prompt_text: str,
    width: int,
    height: int,
    duration: float,
    steps: int = 8,
    turbo: bool = True,
    upscale_1080p: bool = False,
    seed: int | None = None,
) -> dict:
    """Erzeugt den ComfyUI API-Graphen für MiniMax H3 Image-to-Video (Workflow #5)."""
    if seed is None:
        seed = int(time.time() * 1000) % (2**31)
    length = max(5, round(duration * 24)) + (5 - (max(5, round(duration * 24)) % 17)) % 17

    g = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors", "type": "minimax", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_int8_convrot.safetensors"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"}},
        "5": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", "strength_model": 1.0 if turbo else 0.0, "model": ["1", 0]}},
        "7": {"class_type": "EasyCache", "inputs": {"reuse_threshold": 0.2, "start_percent": 0.15, "end_percent": 0.95, "verbose": False, "model": ["5", 0]}},
        "8": {"class_type": "LoadImage", "inputs": {"image": comfy_img_name}},
        "9": {
            "class_type": "MiniMaxH3ImageToVideo",
            "inputs": {
                "clip": ["2", 0],
                "vae": ["3", 0],
                "prompt": prompt_text,
                "width": width,
                "height": height,
                "length": length,
                "first_frame": ["8", 0],
            },
        },
        "10": {"class_type": "BasicGuider", "inputs": {"model": ["7", 0], "conditioning": ["9", 0]}},
        "11": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
        "12": {"class_type": "BasicScheduler", "inputs": {"model": ["7", 0], "scheduler": "simple", "steps": steps, "denoise": 1.0}},
        "13": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "14": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["13", 0], "guider": ["10", 0], "sampler": ["11", 0], "sigmas": ["12", 0], "latent_image": ["9", 1]}},
        "15": {"class_type": "VAEDecode", "inputs": {"samples": ["14", 0], "vae": ["3", 0]}},
        "16": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["14", 0], "vae": ["4", 0]}},
    }
    img_source = ["15", 0]
    if upscale_1080p:
        g["159"] = {"class_type": "VRAMCleanup", "inputs": {"offload_model": True, "offload_cache": True, "anything": ["15", 0]}}
        g["160"] = {"class_type": "UpscaleModelLoader", "inputs": {"model_name": "R-ESRGAN 4x+.pth"}}
        g["161"] = {
            "class_type": "ImageUpscaleWithModelBatched",
            "inputs": {
                "upscale_model": ["160", 0],
                "images": ["159", 0],
                "per_batch": 1,
                "downscale_ratio": 0.5,
                "downscale_method": "lanczos",
                "precision": "float16",
            },
        }
        img_source = ["161", 0]

    g["17"] = {"class_type": "CreateVideo", "inputs": {"images": img_source, "audio": ["16", 0], "fps": 24, "bit_depth": 8, "color_space": "sRGB", "codec": "none"}}
    g["18"] = {"class_type": "VRAMCleanup", "inputs": {"offload_model": True, "offload_cache": True, "anything": ["17", 0]}}
    g["19"] = {"class_type": "SaveVideo", "inputs": {"filename_prefix": f"video/batch_minimax_i2v_{Path(comfy_img_name).stem}", "format": "auto", "format.codec": "auto", "codec": "auto", "video": ["18", 0]}}
    return g


def build_minimax_ref2v_payload(
    comfy_img_name: str,
    prompt_text: str,
    width: int,
    height: int,
    duration: float,
    steps: int = 4,
    turbo: bool = True,
    upscale_1080p: bool = False,
    seed: int | None = None,
) -> dict:
    """Erzeugt den ComfyUI API-Graphen für MiniMax H3 Reference-to-Video (Workflow #7 & #9)."""
    if seed is None:
        seed = int(time.time() * 1000) % (2**31)
    length = max(5, round(duration * 24)) + (5 - (max(5, round(duration * 24)) % 17)) % 17
    if "<Picture 1>" not in prompt_text:
        prompt_text = f"<Picture 1> {prompt_text}"

    g = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "minimax_h3_ref2va_int8_convrot.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors", "type": "minimax", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_int8_convrot.safetensors"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"}},
        "5": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors", "strength_model": 1.0 if turbo else 0.0, "model": ["1", 0]}},
        "7": {"class_type": "EasyCache", "inputs": {"reuse_threshold": 0.2, "start_percent": 0.15, "end_percent": 0.95, "verbose": False, "model": ["5", 0]}},
        "8": {"class_type": "LoadImage", "inputs": {"image": comfy_img_name}},
        "9": {
            "class_type": "MiniMaxH3ReferenceToVideo",
            "inputs": {
                "clip": ["2", 0],
                "vae": ["3", 0],
                "audio_vae": ["4", 0],
                "ref_images.ref_image_0": ["8", 0],
                "prompt": prompt_text,
                "width": width,
                "height": height,
                "length": length,
                "ref_image_size": "match",
            },
        },
        "10": {"class_type": "BasicGuider", "inputs": {"model": ["7", 0], "conditioning": ["9", 0]}},
        "11": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
        "12": {"class_type": "BasicScheduler", "inputs": {"model": ["7", 0], "scheduler": "simple", "steps": steps, "denoise": 1.0}},
        "13": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "14": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["13", 0], "guider": ["10", 0], "sampler": ["11", 0], "sigmas": ["12", 0], "latent_image": ["9", 1]}},
        "15": {"class_type": "VAEDecode", "inputs": {"samples": ["14", 0], "vae": ["3", 0]}},
        "16": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["14", 0], "vae": ["4", 0]}},
    }
    img_source = ["15", 0]
    if upscale_1080p:
        g["159"] = {"class_type": "VRAMCleanup", "inputs": {"offload_model": True, "offload_cache": True, "anything": ["15", 0]}}
        g["160"] = {"class_type": "UpscaleModelLoader", "inputs": {"model_name": "R-ESRGAN 4x+.pth"}}
        g["161"] = {
            "class_type": "ImageUpscaleWithModelBatched",
            "inputs": {
                "upscale_model": ["160", 0],
                "images": ["159", 0],
                "per_batch": 1,
                "downscale_ratio": 0.5,
                "downscale_method": "lanczos",
                "precision": "float16",
            },
        }
        img_source = ["161", 0]

    g["17"] = {"class_type": "CreateVideo", "inputs": {"images": img_source, "audio": ["16", 0], "fps": 24, "bit_depth": 8, "color_space": "sRGB", "codec": "none"}}
    g["18"] = {"class_type": "VRAMCleanup", "inputs": {"offload_model": True, "offload_cache": True, "anything": ["17", 0]}}
    g["19"] = {"class_type": "SaveVideo", "inputs": {"filename_prefix": f"video/batch_minimax_ref2v_{Path(comfy_img_name).stem}", "format": "auto", "format.codec": "auto", "codec": "auto", "video": ["18", 0]}}
    return g


def build_wan22_i2v_payload(
    comfy_img_name: str,
    prompt_text: str,
    width: int,
    height: int,
    duration: float,
    long_handoff: bool = False,
    prompt_scene2: str | None = None,
    upscale_1080p: bool = False,
    seed: int | None = None,
) -> dict:
    """Erzeugt den ComfyUI API-Graphen für Alibaba Wan 2.2 Dual-DiT (Workflow #10 & #11)."""
    if seed is None:
        seed = int(time.time() * 1000) % (2**31)
    raw_frames = max(17, round(duration * 16))
    length = ((raw_frames - 1) // 4) * 4 + 1

    neg_prompt = (
        "oversaturated, overexposed, blurry, lowres, low quality, JPEG artifacts, "
        "jerky motion, excessive camera shake, zoom, camera pan, morphing, warping, flickering, "
        "identity drift, face melting, anatomical distortion, deformed limbs, extra fingers"
    )

    g = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors", "weight_dtype": "default"}},
        "3": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0], "lora_name": "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors", "strength_model": 1.0}},
        "4": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["2", 0], "lora_name": "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors", "strength_model": 1.0}},
        "5": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["3", 0], "shift": 5.0}},
        "6": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["4", 0], "shift": 5.0}},
        "7": {"class_type": "CLIPLoader", "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "type": "wan", "device": "default"}},
        "8": {"class_type": "VAELoader", "inputs": {"vae_name": "wan_2.1_vae.safetensors"}},
        "9": {"class_type": "LoadImage", "inputs": {"image": comfy_img_name}},
        "10": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["7", 0], "text": prompt_text}},
        "11": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["7", 0], "text": neg_prompt}},
        "12": {
            "class_type": "WanImageToVideo",
            "inputs": {
                "positive": ["10", 0],
                "negative": ["11", 0],
                "vae": ["8", 0],
                "start_image": ["9", 0],
                "width": width,
                "height": height,
                "length": length,
                "batch_size": 1,
            },
        },
        "13": {
            "class_type": "KSamplerAdvanced",
            "inputs": {
                "model": ["5", 0],
                "positive": ["12", 0],
                "negative": ["12", 1],
                "latent_image": ["12", 2],
                "add_noise": "enable",
                "noise_seed": seed,
                "steps": 4,
                "cfg": 1.0,
                "sampler_name": "euler",
                "scheduler": "simple",
                "start_at_step": 0,
                "end_at_step": 2,
                "return_with_leftover_noise": "enable",
            },
        },
        "14": {
            "class_type": "KSamplerAdvanced",
            "inputs": {
                "model": ["6", 0],
                "positive": ["12", 0],
                "negative": ["12", 1],
                "latent_image": ["13", 0],
                "add_noise": "disable",
                "noise_seed": seed,
                "steps": 4,
                "cfg": 1.0,
                "sampler_name": "euler",
                "scheduler": "simple",
                "start_at_step": 2,
                "end_at_step": 4,
                "return_with_leftover_noise": "disable",
            },
        },
        "15": {"class_type": "VAEDecode", "inputs": {"samples": ["14", 0], "vae": ["8", 0]}},
    }

    final_images = ["15", 0]
    if long_handoff:
        p2_text = prompt_scene2 if prompt_scene2 else REFERENCE_PROMPTS_11["11"]["prompt"]
        g["16_last"] = {"class_type": "ImageFromBatch", "inputs": {"image": ["15", 0], "batch_index": -1, "length": 1}}
        g["17_p2"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["7", 0], "text": p2_text}}
        g["18_enc2"] = {
            "class_type": "WanImageToVideo",
            "inputs": {
                "positive": ["17_p2", 0],
                "negative": ["11", 0],
                "vae": ["8", 0],
                "start_image": ["16_last", 0],
                "width": width,
                "height": height,
                "length": length,
                "batch_size": 1,
            },
        }
        g["19_s1"] = {
            "class_type": "KSamplerAdvanced",
            "inputs": {
                "model": ["5", 0],
                "positive": ["18_enc2", 0],
                "negative": ["18_enc2", 1],
                "latent_image": ["18_enc2", 2],
                "add_noise": "enable",
                "noise_seed": seed + 1,
                "steps": 4,
                "cfg": 1.0,
                "sampler_name": "euler",
                "scheduler": "simple",
                "start_at_step": 0,
                "end_at_step": 2,
                "return_with_leftover_noise": "enable",
            },
        }
        g["20_s2"] = {
            "class_type": "KSamplerAdvanced",
            "inputs": {
                "model": ["6", 0],
                "positive": ["18_enc2", 0],
                "negative": ["18_enc2", 1],
                "latent_image": ["19_s1", 0],
                "add_noise": "disable",
                "noise_seed": seed + 1,
                "steps": 4,
                "cfg": 1.0,
                "sampler_name": "euler",
                "scheduler": "simple",
                "start_at_step": 2,
                "end_at_step": 4,
                "return_with_leftover_noise": "disable",
            },
        }
        g["21_dec2"] = {"class_type": "VAEDecode", "inputs": {"samples": ["20_s2", 0], "vae": ["8", 0]}}
        g["22_batch"] = {"class_type": "ImageBatch", "inputs": {"image1": ["15", 0], "image2": ["21_dec2", 0]}}
        final_images = ["22_batch", 0]

    if upscale_1080p:
        g["159"] = {"class_type": "VRAMCleanup", "inputs": {"offload_model": True, "offload_cache": True, "anything": final_images}}
        g["160"] = {"class_type": "UpscaleModelLoader", "inputs": {"model_name": "R-ESRGAN 4x+.pth"}}
        g["161"] = {
            "class_type": "ImageUpscaleWithModelBatched",
            "inputs": {
                "upscale_model": ["160", 0],
                "images": ["159", 0],
                "per_batch": 1,
                "downscale_ratio": 0.5,
                "downscale_method": "lanczos",
                "precision": "float16",
            },
        }
        final_images = ["161", 0]

    g["16"] = {"class_type": "CreateVideo", "inputs": {"images": final_images, "fps": 16, "bit_depth": 8, "color_space": "sRGB", "codec": "none"}}
    g["17"] = {"class_type": "VRAMCleanup", "inputs": {"offload_model": True, "offload_cache": True, "anything": ["16", 0]}}
    g["18"] = {"class_type": "SaveVideo", "inputs": {"filename_prefix": f"video/batch_wan22_{Path(comfy_img_name).stem}", "format": "auto", "format.codec": "auto", "codec": "auto", "video": ["17", 0]}}
    return g


def mux_external_audio(video_path: Path, audio_path: Path, start_sec: float = 0.0) -> Path:
    """Hinterlegt ein fertiges Video per FFmpeg mit einer MP3/WAV-Audiodatei."""
    out_with_audio = video_path.with_name(f"{video_path.stem}_mit_musik.mp4")
    cmd = [
        "ffmpeg", "-y",
        "-i", str(video_path),
        "-ss", str(max(0.0, start_sec)),
        "-i", str(audio_path),
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "aac",
        "-b:a", "192k",
        "-shortest",
        str(out_with_audio),
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode == 0 and out_with_audio.exists():
        return out_with_audio
    return video_path


def submit_and_wait_comfy(prompt_graph: dict, output_dir: Path, target_stem: str, timeout: int = 3600) -> Path | None:
    """Sendet den Workflow an ComfyUI (Port 8188), wartet auf Fertigstellung und kopiert das Video in output_dir."""
    payload = json.dumps({"prompt": prompt_graph}).encode("utf-8")
    req = urllib.request.Request(f"{COMFY_URL}/prompt", data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            res_data = json.loads(resp.read().decode("utf-8"))
            prompt_id = res_data["prompt_id"]
    except urllib.error.URLError as e:
        print(f"\n  [❌] ComfyUI (Port 8188) nicht erreichbar: {e}. Bitte ComfyUI neu starten!")
        return None

    print(f"  [⏳] Auftrag in ComfyUI gestartet (ID: {prompt_id[:8]}...). Bitte warten...")
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(2.0)
        elapsed = int(time.time() - t0)
        print(f"\r       Laufzeit: {elapsed}s ...", end="", flush=True)
        try:
            with urllib.request.urlopen(f"{COMFY_URL}/history/{prompt_id}", timeout=5) as hresp:
                hist = json.loads(hresp.read().decode("utf-8"))
                if prompt_id in hist:
                    print()
                    outputs = hist[prompt_id].get("outputs", {})
                    for node_id, node_out in outputs.items():
                        for key in ("videos", "gifs", "images"):
                            if key in node_out:
                                for item in node_out[key]:
                                    fname = item.get("filename")
                                    subf = item.get("subfolder", "")
                                    if fname and fname.endswith((".mp4", ".webm", ".mov")):
                                        src_video = COMFY_OUTPUT / subf / fname if subf else COMFY_OUTPUT / fname
                                        if src_video.exists():
                                            output_dir.mkdir(parents=True, exist_ok=True)
                                            dst_video = output_dir / f"{target_stem}.mp4"
                                            shutil.copy2(src_video, dst_video)
                                            return dst_video
                    return None
        except Exception:
            continue
    print("\n  [!] Timeout beim Warten auf ComfyUI.")
    return None


def print_reference_prompts_library():
    """Gibt die Bibliothek aller 11 kuratierten Referenzprompts übersichtlich aus."""
    print("\n======================================================================")
    print(" 📚 BIBLIOTHEK DER 11 KURATIERTEN REFERENZPROMPTS")
    print("======================================================================")
    for key, info in REFERENCE_PROMPTS_11.items():
        print(f" [{key:>2s}] {info['title']}")
        print(f"      Workflow : {info['workflow']}")
        print(f"      Prompt   : \"{info['prompt']}\"")
        print("----------------------------------------------------------------------")


def main():
    parser = argparse.ArgumentParser(
        description="Wandelt alle Bilder eines Ordners interaktiv (oder im Batch) in kurze KI-Bewegtbilder um."
    )
    parser.add_argument("folder", nargs="?", default=None, help="Pfad zum Bild-Ordner (Standard: interaktive Abfrage)")
    parser.add_argument("--output", "-o", default="output/ordner_videos", help="Zielordner für die fertigen Videos")
    parser.add_argument(
        "--engine",
        choices=["wan22", "wan22_long", "minimax_i2v", "minimax_ref2v", "minimax"],
        default=None,
        help="Videomodell: 'wan22' (5s stumm), 'wan22_long' (10s-20s Nahtlos-Handoff), 'minimax_i2v' (Startbild+Ton), 'minimax_ref2v' (Charakter-Ref+Ton)",
    )
    parser.add_argument("--aspect", default=None, help="Format: auto, 2:3, 3:4, 9:16, 1:1, 3:2, 4:3, 16:9")
    parser.add_argument("--mp", type=float, default=None, help="Auflösung in Megapixeln (0.4, 0.5, 0.6, 0.7)")
    parser.add_argument("--duration", type=float, default=5.0, help="Videodauer pro Abschnitt in Sekunden (Standard: 5.0)")
    parser.add_argument("--steps", type=int, default=None, help="Sampling-Steps (z.B. 4, 6, 8 für Turbo oder 20 für Native)")
    parser.add_argument("--no-turbo", action="store_true", help="Deaktiviert Turbo-LoRA für 20-Step Native Cinema Rendering (MiniMax)")
    parser.add_argument("--face-restore", action="store_true", help="Gesichter vorab mit CodeFormer + GFPGAN schärfen")
    parser.add_argument("--upscale-1080p", action="store_true", help="Skaliert alle Video-Frames direkt mit Real-ESRGAN 4x+ auf 1080p Full-HD hoch")
    parser.add_argument("--bgm", default=None, help="Optionaler Pfad zu einer MP3/WAV-Audiodatei (z.B. Lied) zur Ton-Hinterlegung")
    parser.add_argument("--bgm-start", type=float, default=0.0, help="Startsekunde in der Audiodatei (Standard: 0.0)")
    parser.add_argument("--seed", type=int, default=None, help="Fester Zufalls-Seed (Standard: zufällig pro Bild)")
    parser.add_argument(
        "--motion-style",
        choices=["minimal_gaze", "mutual_gaze"],
        default=None,
        help="Bewegungs-Modus: 'minimal_gaze' (Nur Bewegung, kaum Ansehen) oder 'mutual_gaze' (Gegenseitiges Ansehen, Ist-Stand)",
    )
    parser.add_argument("--ref-prompt", choices=[str(i) for i in range(1, 12)], default=None, help="Wählt direkt einen der 11 Referenzprompts (1-11) als Standard")
    parser.add_argument("--list-prompts", action="store_true", help="Zeigt alle 11 integrierten Referenzprompts an und beendet")
    parser.add_argument("--prompt", default=None, help="Eigener Standard-Prompt für alle Bilder")
    parser.add_argument("--non-interactive", "--yes", "-y", action="store_true", help="Ohne Rückfragen alle Bilder mit den gewählten Einstellungen durcharbeiten")
    args = parser.parse_args()

    if args.list_prompts:
        print_reference_prompts_library()
        sys.exit(0)

    interactive = sys.stdin.isatty() and not args.non_interactive

    print("======================================================================")
    print(" 🎬  ORDNER-BILDER ZU BEWEGTBILDERN (Vollständiger Interaktiv-Generator)")
    print("======================================================================")

    # 1. Ordner abfragen
    folder_str = args.folder
    if not folder_str and interactive:
        default_in = "ComfyUI/input"
        inp = input(f"\n📂 [1/6] Pfad zum Bild-Ordner [Enter für '{default_in}']: ").strip()
        folder_str = inp if inp else default_in
    elif not folder_str:
        folder_str = "ComfyUI/input"

    folder_path = Path(folder_str).expanduser().resolve()
    if not folder_path.is_dir():
        print(f"❌ Fehler: Ordner '{folder_path}' existiert nicht!")
        sys.exit(1)

    images = sorted([
        p for p in folder_path.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS
        and not p.name.startswith(("handoff_", "sonne_teil_", "sonne_keyframe_", "durchlauf2_", "schritt1_", "option2_beide", "comfyui_", "batch_in_"))
    ])

    if not images:
        print(f"❌ Keine Bilder ({', '.join(SUPPORTED_EXTS)}) in '{folder_path}' gefunden.")
        sys.exit(1)

    print(f"\n✅ {len(images)} Bilder in '{folder_path}' gefunden:")
    for idx, img_p in enumerate(images, 1):
        try:
            with Image.open(img_p) as im:
                w, h = im.size
            orient = "Hochformat" if h > w else ("Querformat" if w > h else "Quadratisch")
            print(f"   [{idx:2d}] {img_p.name:42s} ({w}x{h}, {orient})")
        except Exception:
            print(f"   [{idx:2d}] {img_p.name}")

    # 2. Videomodell / Workflow-Modus wählen
    engine = args.engine
    if engine == "minimax":
        engine = "minimax_i2v"
    if not engine and interactive:
        print("\n🎥 [2/6] VIDEOMODELL & WORKFLOW-MODUS WÄHLEN:")
        print("   [1] 🌟 Alibaba Wan 2.2 Dual-DiT I2V (5s Stumm, höchste Bild- & Gesichtstreue, ~75s) [Workflow #10 - Empfohlen]")
        print("   [2] 🎞️ Alibaba Wan 2.2 Nahtlos-Langvideo (10s Dual-Segment Last-Frame Handoff, Stumm) [Workflow #11]")
        print("   [3] 🔊 MiniMax H3 Foto-Animation I2V (Startbild = Frame 1 + synchroner Stereo-Ton)  [Workflow #5]")
        print("   [4] 🎭 MiniMax H3 Charakter-Referenz Ref2V (<Picture 1> in neuer Einstellung + Ton) [Workflow #7]")
        c = input("   Deine Auswahl [1-4, Standard: 1]: ").strip()
        engine = {
            "2": "wan22_long",
            "3": "minimax_i2v",
            "4": "minimax_ref2v",
        }.get(c, "wan22")
    elif not engine:
        engine = "wan22"

    # 3. Seitenverhältnis / Format wählen
    aspect_code = args.aspect
    if not aspect_code and interactive:
        print("\n📐 [3/6] VIDEO-FORMAT (SEITENVERHÄLTNIS) WÄHLEN:")
        for k, (code, desc, _) in ASPECT_PRESETS.items():
            print(f"   [{k}] {desc}")
        c = input("   Deine Auswahl [1-8, Standard: 1 (Auto)]: ").strip()
        aspect_code = ASPECT_PRESETS.get(c, ASPECT_PRESETS["1"])[0]
    elif not aspect_code:
        aspect_code = "auto"

    # 4. Auflösung (Megapixel), Dauer & Qualitäts-Steps wählen
    mp = args.mp
    duration = args.duration
    turbo = not args.no_turbo
    steps = args.steps
    if not mp and interactive:
        print("\n🔍 [4/6] AUFLÖSUNG (MEGAPIXEL), DAUER & SAMPLING-QUALITÄT:")
        print("   [1] ⚡ 0.4 MP (z.B. 544x832 / 864x480) — Schnell & extrem stabil [Standard]")
        print("   [2] 🌟 0.5 MP (z.B. 608x896 / 960x544) — Höhere Detailschärfe")
        print("   [3] 🎬 0.6 MP (z.B. 640x960 / 1056x608) — High-Detail")
        print("   [4] 💎 0.7 MP (z.B. 704x1056 / 1152x640) — Maximum Native")
        c = input("   Auflösung [1-4, Standard: 1]: ").strip()
        mp = {"2": 0.5, "3": 0.6, "4": 0.7}.get(c, 0.4)

        d_in = input(f"   Dauer pro Segment in Sekunden [3-10, Standard: {duration:.0f}]: ").strip()
        if d_in:
            try:
                duration = max(3.0, min(10.0, float(d_in)))
            except ValueError:
                pass

        if engine.startswith("minimax"):
            default_st = 8 if engine == "minimax_i2v" else 4
            q_in = input(f"   Sampling-Modus: [1] Turbo ({default_st} Steps, schnell) [2] Native Cinema (20 Steps, ohne Turbo-LoRA) [Standard: 1]: ").strip()
            if q_in == "2":
                turbo = False
                steps = 20
            else:
                turbo = True
                steps = default_st
    elif not mp:
        mp = 0.4

    if steps is None:
        if not turbo:
            steps = 20
        elif engine == "minimax_i2v":
            steps = 8
        else:
            steps = 4

    # 5. Vorab-Gesichtsschärfung & 1080p Upscaling
    do_face_restore = args.face_restore
    do_upscale_1080p = args.upscale_1080p
    if interactive:
        if not args.face_restore:
            c = input("\n✨ [5/6] Gesichter vorab mit CodeFormer + GFPGAN v1.4 schärfen (Workflow #1)? [J/n, Standard: J]: ").strip().lower()
            do_face_restore = (c != "n" and c != "nein")
        if not args.upscale_1080p:
            u = input("🔍       Videos direkt mit Real-ESRGAN 4x+ auf 1080p Full-HD hochskalieren (Workflow #9)? [j/N, Standard: N]: ").strip().lower()
            do_upscale_1080p = (u in ("j", "ja", "y", "yes"))

    # 6. Bewegungs-/Blick-Modus & Optionale eigene Musik / Audio-Datei
    motion_style = args.motion_style
    if not motion_style and interactive:
        print("\n👀 [6/7] BEWEGUNGS- & BLICK-MODUS WÄHLEN:")
        print("   [1] 🚶 Nur leichte Bewegungen, kaum gegenseitiges Ansehen (Blick nach vorn/entspannt) [Standard]")
        print("   [2] 🤝 Gegenseitiges Ansehen & Interaktion (Blickkontakt, Nicken, gemeinsames Lächeln - Ist-Stand)")
        ms = input("   Deine Auswahl [1-2, Standard: 1]: ").strip()
        motion_style = "mutual_gaze" if ms == "2" else "minimal_gaze"
    elif not motion_style:
        motion_style = "minimal_gaze"

    bgm_path = Path(args.bgm).expanduser().resolve() if args.bgm else None
    bgm_start = args.bgm_start
    if not bgm_path and interactive:
        bgm_in = input("\n🎵 [7/7] Optional: Pfad zu einer MP3/WAV-Musikdatei zum Unterlegen [Enter = Original/Stumm behalten]: ").strip()
        if bgm_in:
            cand = Path(bgm_in).expanduser().resolve()
            if cand.is_file():
                bgm_path = cand
                s_in = input("         Ab welcher Sekunde soll das Lied starten? [Enter für 0.0]: ").strip()
                if s_in:
                    try:
                        bgm_start = float(s_in)
                    except ValueError:
                        pass
            else:
                print(f"  [!] Datei '{cand}' nicht gefunden – fahre ohne externes Audio fort.")

    if args.prompt:
        base_prompt = args.prompt
    elif args.ref_prompt and args.ref_prompt in REFERENCE_PROMPTS_11:
        base_prompt = REFERENCE_PROMPTS_11[args.ref_prompt]["prompt"]
    else:
        base_prompt = DEFAULT_STATIC_PROMPT

    output_dir = Path(args.output).expanduser().resolve()

    # 7. Interaktive Schleife über jedes Bild: Prompt zeigen & anpassen lassen
    jobs = []
    print("\n======================================================================")
    print(" 📝  BILD-FÜR-BILD VORSCHAU, FORMAT- & REFERENZPROMPT-ANPASSUNG")
    print("======================================================================")

    for idx, img_p in enumerate(images, 1):
        try:
            with Image.open(img_p) as im:
                iw, ih = im.size
        except Exception as e:
            print(f"⚠️ Überspringe '{img_p.name}' (Konnte Bild nicht lesen: {e})")
            continue

        cur_aspect = aspect_code
        cur_mp = mp
        cur_dur = duration
        cur_engine = engine
        cur_upscale = do_upscale_1080p

        if args.prompt or args.ref_prompt:
            cur_prompt = base_prompt
            prompt_source = f"Gewählte Vorlage (#{args.ref_prompt})" if args.ref_prompt else "Benutzer-Prompt"
            detected_faces = detect_person_count(img_p)
        else:
            cur_prompt, prompt_source, detected_faces = suggest_prompt_for_image(
                img_p, base_prompt, cur_engine, motion_style=motion_style
            )

        w, h, label = calc_dimensions(iw, ih, cur_aspect, cur_mp)

        if interactive:
            while True:
                total_dur = cur_dur * 2 if cur_engine == "wan22_long" else cur_dur
                faces_str = f"{detected_faces} Gesicht(er) erkannt" if detected_faces is not None else "Universal (1 bis N Personen)"
                print(f"\n----------------------------------------------------------------------")
                print(f" 🖼️  BILD [{idx}/{len(images)}]: {img_p.name}")
                print(f"    Originalgröße  : {iw} x {ih} px | Personen-Erkennung: {faces_str}")
                print(f"    Ziel-Format    : {w} x {h} px ({label}, {cur_mp} MP, {total_dur:.1f}s)")
                print(f"    Workflow-Modus : {cur_engine.upper()} ({'Turbo' if turbo else 'Native 20-Step'}, {steps} Steps)")
                print(f"    FaceDetailer   : {'JA (CodeFormer + GFPGAN)' if do_face_restore else 'NEIN'} | 1080p Upscale: {'JA' if cur_upscale else 'NEIN'}")
                print(f"    Prompt-Quelle  : {prompt_source}")
                print(f"    Aktueller Prompt:\n    \"{cur_prompt}\"")
                print(f"----------------------------------------------------------------------")
                print("  Optionen für dieses Bild:")
                print("   [Enter] ✅ Prompt & Einstellungen bestätigen (Bild vormerken)")
                print("   [i]     👥 Personenanzahl & Interaktions-Modus wählen (1 Person / 2 Personen / Gruppe / Universal)")
                print("   [p]     ✏️  Eigenen Prompt für dieses Bild frei eintippen")
                print("   [z]     ➕ Spezifische Personen-Aktion an den aktuellen Prompt anhängen")
                print("   [r]     📚 Einen der 11 kuratierten Referenzprompts (1–11) aus der Liste auswählen")
                print("   [f]     📐 Format (Seitenverhältnis / Megapixel / Dauer / 1080p) für dieses Bild ändern")
                print("   [m]     🎥 Videomodell für dieses Bild wechseln (Wan 2.2 / Wan 2.2 Lang / MiniMax I2V / Ref2V)")
                print("   [s]     ⏭️  Dieses Bild überspringen")
                print("   [a]     🚀 Ab hier ALLE restlichen Bilder im Ordner automatisch (mit Auto-Personen-Erkennung) abarbeiten")
                choice = input("  Auswahl [Enter/i/p/z/r/f/m/s/a]: ").strip().lower()

                if choice in ("", "y", "j"):
                    jobs.append((img_p, cur_prompt, w, h, cur_dur, cur_engine, cur_upscale))
                    break
                elif choice == "i":
                    print("  Bewegungs- & Blick-Modus + Personenanzahl wählen:")
                    print("   [1] 🚶 Nur Bewegung, kaum Ansehen (Blick nach vorn/entspannt - NEU)")
                    print("   [2] 🤝 Gegenseitiges Ansehen & Interaktion (Blickkontakt & Lächeln - Ist-Stand)")
                    ms_in = input("  Bewegungs-Modus [1/2, Enter=1]: ").strip()
                    cur_style = "mutual_gaze" if ms_in == "2" else "minimal_gaze"
                    style_map = PROMPT_BY_STYLE_AND_COUNT[cur_style]
                    style_txt = "Gegenseitiges Ansehen" if cur_style == "mutual_gaze" else "Nur Bewegung, kaum Ansehen"

                    print("   Personenanzahl:")
                    print("   [1] 👤 1 Person | [2] 👥 2 Personen | [3] 👨‍👩‍👦 3+ Personen | [4] 🌐 Universal | [0] 🏞️ 0 Personen")
                    ic = input("  Deine Wahl [1/2/3/4/0]: ").strip()
                    if ic == "0":
                        cur_prompt = style_map[0]
                        prompt_source = "Manuell gewählt: 0 Personen (Landschaft / Kulisse)"
                    elif ic == "1":
                        cur_prompt = style_map[1]
                        prompt_source = f"1 Person | {style_txt}"
                    elif ic == "2":
                        cur_prompt = style_map[2]
                        prompt_source = f"2 Personen | {style_txt}"
                    elif ic == "3":
                        n_in = input(f"  Wie viele Personen sind auf dem Bild? [Enter für {max(3, detected_faces or 3)}]: ").strip()
                        n_val = int(n_in) if n_in.isdigit() and int(n_in) >= 2 else max(3, detected_faces or 3)
                        cur_prompt = style_map[3].format(count=n_val)
                        prompt_source = f"{n_val} Personen | {style_txt}"
                    else:
                        cur_prompt = REFERENCE_PROMPTS_11["5"]["prompt"] if cur_style == "mutual_gaze" else PROMPT_BY_STYLE_AND_COUNT["minimal_gaze"][3].format(count="all")
                        prompt_source = f"Universal | {style_txt}"
                elif choice == "p":
                    new_p = input("  👉 Neuer kompletter Prompt (Tipp: 'Static locked-off tripod camera, no zoom' am Anfang behalten):\n  > ").strip()
                    if new_p:
                        cur_prompt = new_p
                        prompt_source = "Manuell angepasst"
                elif choice == "z":
                    extra_p = input("  👉 Welche zusätzliche Aktion oder Interaktion soll stattfinden? (wird an den Prompt angehängt):\n  > ").strip()
                    if extra_p:
                        cur_prompt = f"{cur_prompt.rstrip()} {extra_p}"
                        prompt_source = f"{prompt_source} + Zusatz-Aktion"
                elif choice == "r":
                    print_reference_prompts_library()
                    rk = input("  👉 Nummer des gewünschten Referenzprompts [1-11]: ").strip()
                    if rk in REFERENCE_PROMPTS_11:
                        cur_prompt = REFERENCE_PROMPTS_11[rk]["prompt"]
                        prompt_source = f"Referenzprompt #{rk}: {REFERENCE_PROMPTS_11[rk]['title']}"
                elif choice == "f":
                    print("  Verfügbare Formate: [1] Auto [2] 2:3 [3] 3:4 [4] 9:16 [5] 1:1 [6] 3:2 [7] 4:3 [8] 16:9")
                    fc = input("  Neues Format [1-8, Enter=unverändert]: ").strip()
                    if fc in ASPECT_PRESETS:
                        cur_aspect = ASPECT_PRESETS[fc][0]
                    mpc = input(f"  Megapixel [0.4 / 0.5 / 0.6 / 0.7, Enter für {cur_mp}]: ").strip()
                    if mpc:
                        try:
                            cur_mp = float(mpc)
                        except ValueError:
                            pass
                    dc = input(f"  Dauer in Sekunden [3-10, Enter für {cur_dur:.1f}]: ").strip()
                    if dc:
                        try:
                            cur_dur = max(3.0, min(10.0, float(dc)))
                        except ValueError:
                            pass
                    uc = input(f"  1080p Real-ESRGAN Upscaling für dieses Bild? [j/n, Enter für {'J' if cur_upscale else 'N'}]: ").strip().lower()
                    if uc in ("j", "ja", "y"):
                        cur_upscale = True
                    elif uc in ("n", "nein"):
                        cur_upscale = False
                    w, h, label = calc_dimensions(iw, ih, cur_aspect, cur_mp)
                elif choice == "m":
                    print("  [1] Wan 2.2 (5s Stumm)  [2] Wan 2.2 Langvideo (2x Dauer)  [3] MiniMax I2V (Mit Ton)  [4] MiniMax Ref2V (Charakter-Ref + Ton)")
                    mc = input("  Modell für dieses Bild [1-4]: ").strip()
                    cur_engine = {"2": "wan22_long", "3": "minimax_i2v", "4": "minimax_ref2v"}.get(mc, "wan22")
                elif choice == "s":
                    print(f"  ⏭️  '{img_p.name}' übersprungen.")
                    break
                elif choice == "a":
                    jobs.append((img_p, cur_prompt, w, h, cur_dur, cur_engine, cur_upscale))
                    for rem_p in images[idx:]:
                        try:
                            with Image.open(rem_p) as rim:
                                rw, rh = rim.size
                            tw, th, _ = calc_dimensions(rw, rh, aspect_code, mp)
                            if args.prompt or args.ref_prompt:
                                rem_prompt = base_prompt
                            else:
                                rem_prompt, _, _ = suggest_prompt_for_image(
                                    rem_p, base_prompt, engine, motion_style=motion_style
                                )
                            jobs.append((rem_p, rem_prompt, tw, th, duration, engine, do_upscale_1080p))
                        except Exception:
                            pass
                    interactive = False
                    break
        else:
            jobs.append((img_p, cur_prompt, w, h, cur_dur, cur_engine, cur_upscale))

    if not jobs:
        print("\n⚠️ Keine Bilder zur Verarbeitung ausgewählt. Beende.")
        sys.exit(0)

    print(f"\n======================================================================")
    print(f" 🚀 STARTE VIDEO-GENERIERUNG FÜR {len(jobs)} BILD(ER) -> {output_dir}")
    print(f"======================================================================")

    # VRAM-Schutz: lokalen Personenzähler (RetinaFace) entladen und ComfyUI-Server leeren,
    # bevor die großen Videomodelle (20–34 GB) geladen werden.
    release_face_detector()
    free_comfy_vram()

    completed = []
    prev_family = None
    for j_idx, (img_p, prompt_txt, w, h, job_dur, job_engine, job_upscale) in enumerate(jobs, 1):
        family = "wan22" if job_engine.startswith("wan22") else job_engine
        if prev_family and family != prev_family:
            print(f"  [🧹] Modellwechsel ({prev_family} -> {family}): Entlade alte Modelle aus dem VRAM...")
            free_comfy_vram()
        prev_family = family

        print(f"\n▶️  [{j_idx}/{len(jobs)}] Verarbeite: {img_p.name} ({w}x{h} px, {job_dur:.1f}s, {job_engine.upper()})")
        safe_stem = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in img_p.stem)
        comfy_in_name = f"batch_in_{safe_stem}.png"
        comfy_in_path = COMFY_INPUT / comfy_in_name

        if do_face_restore and "_facedetailed" not in img_p.stem:
            print("  [✨] Schärfe Gesichter mit CodeFormer + GFPGAN v1.4 (Workflow #1)...")
            enhance_face_if_requested(img_p, comfy_in_path)
        else:
            Image.open(img_p).convert("RGB").save(comfy_in_path)

        if job_engine == "minimax_i2v":
            graph = build_minimax_i2v_payload(
                comfy_in_name, prompt_txt, w, h, job_dur, steps=steps, turbo=turbo, upscale_1080p=job_upscale, seed=args.seed
            )
        elif job_engine == "minimax_ref2v":
            graph = build_minimax_ref2v_payload(
                comfy_in_name, prompt_txt, w, h, job_dur, steps=steps, turbo=turbo, upscale_1080p=job_upscale, seed=args.seed
            )
        elif job_engine == "wan22_long":
            graph = build_wan22_i2v_payload(
                comfy_in_name, prompt_txt, w, h, job_dur, long_handoff=True, upscale_1080p=job_upscale, seed=args.seed
            )
        else:
            graph = build_wan22_i2v_payload(
                comfy_in_name, prompt_txt, w, h, job_dur, long_handoff=False, upscale_1080p=job_upscale, seed=args.seed
            )

        suffix = f"{safe_stem}_{job_engine}_{w}x{h}{'_1080p' if job_upscale else ''}"
        out_video = submit_and_wait_comfy(graph, output_dir, suffix)
        if out_video:
            if bgm_path and bgm_path.exists():
                print(f"  [🎵] Hinterlege Audio aus '{bgm_path.name}' (ab {bgm_start:.1f}s)...")
                out_video = mux_external_audio(out_video, bgm_path, bgm_start)
            print(f"  [✅] Fertig gespeichert: {out_video}")
            completed.append(out_video)
        else:
            print(f"  [❌] Fehler bei der Generierung von {img_p.name}")

    print("\n======================================================================")
    print(f" 🎉 ABGESCHLOSSEN: {len(completed)}/{len(jobs)} Videos erfolgreich erstellt!")
    for v in completed:
        print(f"    -> {v}")
    print("======================================================================")


if __name__ == "__main__":
    main()
