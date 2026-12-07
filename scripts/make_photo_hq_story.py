#!/usr/bin/env python3
"""
✨ make_photo_hq_story.py — Allgemeine High-Quality Foto-zu-Langclip Pipeline (5s–30s)
======================================================================================
Verallgemeinerte Version von make_sonne_hq.py für BELIEBIGE Fotos (1 Person, 2 Personen,
Gruppen oder Landschaften) und nahtlose Integration in die Video-Suite:

1. Optional: Flux.2 Startbild-Veredelung (glättet Artefakte, verfeinert Licht & Mimik)
2. Optional: CodeFormer + GFPGAN v1.4 Gesichtsschärfung (Workflow #1)
3. N × 5s Nahtlos-Kette mit Alibaba Wan 2.2 Dual-DiT (last_frame-Handoff ohne Schnitt)
   - Automatische RetinaFace-Personenerkennung (0, 1, 2 oder N Personen)
   - Wählbarer Blick-Modus: 'minimal_gaze' (Nur Bewegung, kaum Ansehen) oder 'mutual_gaze'
   - Progressive, kausale Mimik-/Bewegungs-Prompts für Segment 1..N (kein Einfrieren)
   - VRAMCleanup (offload_model: True) nach jedem Segment (46 GB VRAM sicher!)
4. Verlustarmes CRF-16 Mastering + optionale MP3/WAV-Musik-Unterlegung
5. Optional (--upscale): Separates Post-Flight 1080p Real-ESRGAN Upscaling
"""

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from PIL import Image

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import folder_images_to_videos as fiv

COMFY_INPUT = fiv.COMFY_INPUT
COMFY_OUTPUT = fiv.COMFY_OUTPUT
COMFY_URL = fiv.COMFY_URL

NEG_PROMPT = (
    "oversaturated, overexposed, blurry, lowres, low quality, JPEG artifacts, pixelated edges, "
    "jerky motion, camera zoom, camera pan, morphing, warping, flickering, uncanny teeth, dark teeth, "
    "distorted mouth, frozen expression, identity drift, extra fingers"
)


def build_progressive_prompts(face_count: int | None, motion_style: str, num_segments: int, custom_subject: str = "") -> list[str]:
    """Erzeugt progressive, nahtlos aufeinander aufbauende Prompts für 1..N 5s-Segmente."""
    base_cam = "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot."
    subj = f" {custom_subject.strip()}" if custom_subject.strip() else ""

    if face_count == 0:
        phases = [
            f"{base_cam}{subj} The scene gently comes to life in natural lighting with soft atmospheric movement and subtle breeze.",
            f"{base_cam}{subj} Continuing seamlessly, soft light and gentle natural motion flow calmly across the scenery.",
            f"{base_cam}{subj} Continuing seamlessly, peaceful ambient movement in foliage, light, and atmosphere.",
            f"{base_cam}{subj} Continuing seamlessly, the scenery settles calmly in warm, balanced natural light.",
        ]
    elif face_count == 1:
        phases = [
            f"{base_cam}{subj} The portrait comes to life in natural light, preserving exact facial identity. The person breathes softly, blinks naturally, and begins a gentle, relaxed smile.",
            f"{base_cam}{subj} Continuing seamlessly from the previous frame, the person shifts their posture slightly, blinks gently, and shows a warm, natural expression with relaxed lips.",
            f"{base_cam}{subj} Continuing seamlessly, the person makes a subtle natural head tilt with bright eyes and calm, lifelike micro-expressions.",
            f"{base_cam}{subj} Continuing seamlessly, the person settles into a peaceful, genuine warm smile and calm breathing.",
        ]
    else:
        gaze_txt = (
            "while keeping their gaze mostly forward or naturally relaxed with barely any mutual eye contact"
            if motion_style == "minimal_gaze"
            else "exchanging brief warm glances, slight nods, and a natural shared smile"
        )
        n_txt = f"all {face_count} people" if (face_count and face_count >= 2) else "everyone visible"
        phases = [
            f"{base_cam}{subj} The photograph gently comes to life in natural daylight, preserving exact facial identities. {n_txt.capitalize()} breathe softly, blink naturally, and make subtle posture movements {gaze_txt}.",
            f"{base_cam}{subj} Continuing seamlessly from the previous frame, {n_txt} continue subtle natural micro-movements in place, blinking calmly with relaxed, warm expressions {gaze_txt}.",
            f"{base_cam}{subj} Continuing seamlessly, {n_txt} show gentle, lifelike breathing and relaxed hand or shoulder shifts {gaze_txt}.",
            f"{base_cam}{subj} Continuing seamlessly, {n_txt} settle calmly into natural, warm, relaxed expressions in steady daylight.",
        ]

    return [phases[i % len(phases)] for i in range(num_segments)]


def submit_and_wait(graph: dict, want_type: str = "videos", timeout: int = 2400) -> Path:
    payload = json.dumps({"prompt": graph}).encode("utf-8")
    req = urllib.request.Request(f"{COMFY_URL}/prompt", data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        prompt_id = json.loads(resp.read().decode("utf-8"))["prompt_id"]

    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(2.0)
        print(f"\r   Laufzeit: {int(time.time() - t0)}s ...", end="", flush=True)
        try:
            with urllib.request.urlopen(f"{COMFY_URL}/history/{prompt_id}", timeout=5) as hresp:
                hist = json.loads(hresp.read().decode("utf-8"))
        except Exception:
            continue
        if prompt_id not in hist:
            continue
        print()
        st = hist[prompt_id].get("status", {})
        if st.get("status_str") == "error":
            raise RuntimeError(f"ComfyUI Fehler: {st.get('messages')}")
        for nout in hist[prompt_id].get("outputs", {}).values():
            for k in ("videos", "gifs", "images"):
                for item in nout.get(k, []):
                    fname = item.get("filename", "")
                    if want_type == "videos" and not fname.endswith((".mp4", ".webm", ".mov")):
                        continue
                    sub = item.get("subfolder", "")
                    p = COMFY_OUTPUT / sub / fname if sub else COMFY_OUTPUT / fname
                    if p.is_file():
                        return p
        raise RuntimeError("Kein Output von ComfyUI erhalten.")
    raise TimeoutError("Timeout beim Warten auf ComfyUI.")


def refine_start_image(src_img: Path, out_img: Path, use_flux: bool, use_face_restore: bool, flux_prompt: str, mp: float) -> Path:
    work_name = "hq_story_raw.png"
    Image.open(src_img).convert("RGB").save(COMFY_INPUT / work_name)

    if use_flux:
        print(f"✨ [1/4] Veredele Startbild mit Flux.2 ({mp} MP)...")
        prompt_txt = flux_prompt.strip() or (
            "Keep the exact composition, background, and exact facial identities of every person. "
            "Smooth out compression artifacts and pixelated edges, enhance natural skin texture, sharp eyes, "
            "and refine expressions into a soft, natural relaxed smile in balanced natural lighting."
        )
        g_flux = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux2_dev_fp8mixed.safetensors", "weight_dtype": "default"}},
            "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "mistral_3_small_flux2_fp8.safetensors", "type": "flux2", "device": "default"}},
            "4": {"class_type": "VAELoader", "inputs": {"vae_name": "flux2-vae.safetensors"}},
            "5": {"class_type": "LoadImage", "inputs": {"image": work_name}},
            "51": {"class_type": "ImageScaleToTotalPixels", "inputs": {"image": ["5", 0], "upscale_method": "lanczos", "megapixels": mp, "resolution_steps": 16}},
            "6": {"class_type": "VAEEncode", "inputs": {"pixels": ["51", 0], "vae": ["4", 0]}},
            "9": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_txt, "clip": ["3", 0]}},
            "10": {"class_type": "FluxGuidance", "inputs": {"guidance": 3.2, "conditioning": ["9", 0]}},
            "11": {"class_type": "ReferenceLatent", "inputs": {"conditioning": ["10", 0], "latent": ["6", 0]}},
            "12": {"class_type": "GetImageSize", "inputs": {"image": ["51", 0]}},
            "13": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": ["12", 0], "height": ["12", 1], "batch_size": 1}},
            "14": {"class_type": "Flux2Scheduler", "inputs": {"steps": 8, "width": ["12", 0], "height": ["12", 1]}},
            "15": {"class_type": "BasicGuider", "inputs": {"model": ["1", 0], "conditioning": ["11", 0]}},
            "16": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
            "17": {"class_type": "RandomNoise", "inputs": {"noise_seed": 20261127}},
            "18": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["17", 0], "guider": ["15", 0], "sampler": ["16", 0], "sigmas": ["14", 0], "latent_image": ["13", 0]}},
            "19": {"class_type": "VAEDecode", "inputs": {"samples": ["18", 0], "vae": ["4", 0]}},
            "20": {"class_type": "VRAMCleanup", "inputs": {"offload_model": True, "offload_cache": True, "anything": ["19", 0]}},
            "21": {"class_type": "SaveImage", "inputs": {"filename_prefix": "hq_story_flux_ref", "images": ["20", 0]}},
        }
        flux_res = submit_and_wait(g_flux, want_type="images")
        shutil.copy2(flux_res, COMFY_INPUT / work_name)
        fiv.free_comfy_vram()

    if use_face_restore:
        print("✨ [1b/4] Schärfe Gesichter mit CodeFormer + GFPGAN v1.4...")
        fiv.enhance_face_if_requested(COMFY_INPUT / work_name, out_img, visibility=0.80, weight=0.60)
    else:
        shutil.copy2(COMFY_INPUT / work_name, out_img)
    return out_img


def render_wan22_segment(start_img: Path, prompt_text: str, width: int, height: int, seg_idx: int, seed: int) -> Path:
    in_name = f"hq_story_seg{seg_idx}_in.png"
    shutil.copy2(start_img, COMFY_INPUT / in_name)
    graph = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors", "weight_dtype": "default"}},
        "3": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0], "lora_name": "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors", "strength_model": 1.0}},
        "4": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["2", 0], "lora_name": "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors", "strength_model": 1.0}},
        "5": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["3", 0], "shift": 5.0}},
        "6": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["4", 0], "shift": 5.0}},
        "7": {"class_type": "CLIPLoader", "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "type": "wan", "device": "default"}},
        "8": {"class_type": "VAELoader", "inputs": {"vae_name": "wan_2.1_vae.safetensors"}},
        "9": {"class_type": "LoadImage", "inputs": {"image": in_name}},
        "10": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["7", 0], "text": prompt_text}},
        "11": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["7", 0], "text": NEG_PROMPT}},
        "12": {"class_type": "WanImageToVideo", "inputs": {"positive": ["10", 0], "negative": ["11", 0], "vae": ["8", 0], "start_image": ["9", 0], "width": width, "height": height, "length": 81, "batch_size": 1}},
        "13": {"class_type": "KSamplerAdvanced", "inputs": {"model": ["5", 0], "positive": ["12", 0], "negative": ["12", 1], "latent_image": ["12", 2], "add_noise": "enable", "noise_seed": seed, "steps": 4, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "start_at_step": 0, "end_at_step": 2, "return_with_leftover_noise": "enable"}},
        "14": {"class_type": "KSamplerAdvanced", "inputs": {"model": ["6", 0], "positive": ["12", 0], "negative": ["12", 1], "latent_image": ["13", 0], "add_noise": "disable", "noise_seed": seed, "steps": 4, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "start_at_step": 2, "end_at_step": 4, "return_with_leftover_noise": "disable"}},
        "15": {"class_type": "VAEDecode", "inputs": {"samples": ["14", 0], "vae": ["8", 0]}},
        "16": {"class_type": "CreateVideo", "inputs": {"images": ["15", 0], "fps": 16, "bit_depth": 8, "color_space": "sRGB", "codec": "none"}},
        "17": {"class_type": "VRAMCleanup", "inputs": {"offload_model": True, "offload_cache": True, "anything": ["16", 0]}},
        "18": {"class_type": "SaveVideo", "inputs": {"filename_prefix": f"video/hq_story_seg{seg_idx}", "format": "auto", "format.codec": "auto", "codec": "auto", "video": ["17", 0]}},
    }
    return submit_and_wait(graph, want_type="videos")


def extract_last_frame(video_path: Path, dst_png: Path) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-sseof", "-0.1", "-i", str(video_path), "-update", "1", "-q:v", "1", str(dst_png)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )


def main():
    parser = argparse.ArgumentParser(description="Allgemeine High-Quality Foto-zu-Langclip Pipeline (Wan 2.2 + CRF16 + Musik)")
    parser.add_argument("--input", required=True, help="Pfad zum Startfoto")
    parser.add_argument("--output-dir", default="output/photo_hq_story", help="Ausgabeordner")
    parser.add_argument("--segments", type=int, default=4, help="Anzahl 5s-Segmente (z.B. 4 = 20s)")
    parser.add_argument("--aspect", default="auto", help="Seitenverhältnis: auto, 2:3, 3:4, 9:16, 1:1, 3:2, 4:3, 16:9")
    parser.add_argument("--mp", type=float, default=0.6, help="Native Auflösung in Megapixeln (Standard: 0.6)")
    parser.add_argument("--motion-style", choices=["minimal_gaze", "mutual_gaze"], default="minimal_gaze", help="Blick- & Bewegungs-Modus")
    parser.add_argument("--subject-prompt", default="", help="Optionale Zusatz-Beschreibung zum Bildinhalt")
    parser.add_argument("--flux-edit", action="store_true", help="Startbild vorab per Flux.2 glätten/veredeln")
    parser.add_argument("--flux-prompt", default="", help="Optionaler eigener Flux.2 Edit-Prompt")
    parser.add_argument("--face-restore", action="store_true", help="Gesichter vorab mit CodeFormer + GFPGAN schärfen")
    parser.add_argument("--audio", default="", help="Optionale MP3/WAV-Tonspur")
    parser.add_argument("--audio-start", type=float, default=0.0, help="Startsekunde im Lied")
    parser.add_argument("--upscale", action="store_true", help="Separates 1080p Real-ESRGAN Upscaling am Ende")
    args = parser.parse_args()

    src_img = Path(args.input).expanduser()
    if not src_img.is_absolute():
        src_img = (PROJECT_ROOT / src_img).resolve()
    if not src_img.is_file():
        print(f"❌ Startbild nicht gefunden: {src_img}")
        sys.exit(1)

    out_dir = Path(args.output_dir).expanduser()
    if not out_dir.is_absolute():
        out_dir = (PROJECT_ROOT / out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    with Image.open(src_img) as im:
        iw, ih = im.size
    w, h, label = fiv.calc_dimensions(iw, ih, args.aspect, args.mp)
    faces = fiv.detect_person_count(src_img)
    fiv.release_face_detector()
    fiv.free_comfy_vram()

    print(f"📐 Zielauflösung: {w}x{h} ({label}, {args.mp} MP) | Erkannte Personen: {faces}")
    prompts = build_progressive_prompts(faces, args.motion_style, max(1, args.segments), args.subject_prompt)

    refined_start = out_dir / "00_startbild_veredelt.png"
    current_start = refine_start_image(src_img, refined_start, args.flux_edit, args.face_restore, args.flux_prompt, args.mp)

    seg_files = []
    for idx, prompt_txt in enumerate(prompts, 1):
        print(f"\n🎬 [2/4] Rendere nahtloses Segment {idx}/{len(prompts)} ({w}x{h}, ~5s)...")
        vid = render_wan22_segment(current_start, prompt_txt, w, h, idx, seed=20261127 + idx)
        seg_local = out_dir / f"seg_{idx:02d}.mp4"
        shutil.copy2(vid, seg_local)
        seg_files.append(seg_local)
        if idx < len(prompts):
            next_start = out_dir / f"handoff_{idx:02d}.png"
            extract_last_frame(seg_local, next_start)
            current_start = next_start

    print("\n🔗 [3/4] Verbinde Segmente (CRF 16, 24fps)...")
    concat_txt = out_dir / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{p}'" for p in seg_files), encoding="utf-8")
    merged_silent = out_dir / f"{src_img.stem}_hq_stumm.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
        "-vf", "fps=24,format=yuv420p",
        "-c:v", "libx264", "-crf", "16", "-preset", "slow", "-movflags", "+faststart",
        str(merged_silent),
    ], check=True)

    final_video = merged_silent
    if args.audio.strip():
        audio_p = Path(args.audio).expanduser()
        if not audio_p.is_absolute():
            audio_p = (PROJECT_ROOT / audio_p).resolve()
        if audio_p.is_file():
            final_video = out_dir / f"{src_img.stem}_hq_mit_musik.mp4"
            subprocess.run([
                "ffmpeg", "-y", "-i", str(merged_silent),
                "-ss", str(max(0.0, args.audio_start)), "-i", str(audio_p),
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-shortest", "-movflags", "+faststart",
                str(final_video),
            ], check=True)

    if args.upscale:
        print("\n🔍 [4/4] Starte separates 1080p Real-ESRGAN Upscaling...")
        upscaled_out = out_dir / f"{src_img.stem}_hq_1080p_master.mp4"
        subprocess.run([
            sys.executable, str(PROJECT_ROOT / "scripts" / "ai_video_upscaler.py"),
            "--input", str(final_video),
            "--output", str(upscaled_out),
            "--res", "1080p",
            "--free-vram",
        ], check=True)
        final_video = upscaled_out

    print(f"\n✅ Fertiges High-Quality Video gespeichert unter:\n   {final_video}")


if __name__ == "__main__":
    main()
