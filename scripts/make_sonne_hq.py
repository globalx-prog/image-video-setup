#!/usr/bin/env python3
"""
🌞 make_sonne_hq.py — High-Quality "Guten Morgen Sonnenschein" (20s) Pipeline
=============================================================================
Erzeugt das 20-Sekunden-Sonnenbaby-Video in deutlich höherer Schärfe (0.6 MP nativ
+ optionales 1080x1920 Real-ESRGAN Upscaling) und mit viel natürlicherem Lächeln:

1. Startbild-Veredelung (optional via Flux.2 Edit + CodeFormer/GFPGAN):
   Glättet pixelige Hügelkanten und verwandelt starre Zähne-Artefakte in ein
   weiches, natürliches Kleinkind-Lächeln.
2. 4x 5s Nahtlos-Kette mit Alibaba Wan 2.2 Dual-DiT (0.6 MP = 576x1024):
   Übergibt jeweils den exakt letzten Frame (last_frame) an den nächsten Abschnitt,
   sodass eine durchgehende 20s-Bewegung ohne Sprünge entsteht (inkl. VRAMCleanup).
3. Sauberes Mastering (libx264 CRF 16) + Musik-Unterlegung ("13 - Guten Morgen Sonnenschein.mp3").
4. Optional (--upscale): Post-Flight 1080x1920 Real-ESRGAN Upscaling über ai_video_upscaler.py.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from PIL import Image

PROJECT_ROOT = Path("/home/clemi/Projekte/LLM/image-video-setup")
COMFY_ROOT = PROJECT_ROOT / "ComfyUI"
COMFY_INPUT = COMFY_ROOT / "input"
COMFY_OUTPUT = COMFY_ROOT / "output"
COMFY_URL = "http://localhost:8188"

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
urllib.request.install_opener(_OPENER)

DEFAULT_IMAGE = COMFY_INPUT / "merko_test" / "option2_2_sonne_dezent_blond.png"
DEFAULT_AUDIO = COMFY_INPUT / "merko_test" / "13 - Guten Morgen Sonnenschein.mp3"

SEGMENT_PROMPTS = [
    (
        "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
        "The glowing golden sun with the blonde toddler's face shines warmly above the green hills. "
        "The toddler blinks naturally, tilts their head slightly with gentle curiosity, and begins to form a soft, "
        "natural warm smile with relaxed lips and bright eyes. Soft golden morning sunlight."
    ),
    (
        "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
        "Continuing seamlessly from the previous frame, the blonde toddler's soft smile deepens naturally with rosy "
        "cheeks and bright, joyful eyes, blinking gently and shifting their head slightly to the side in warm sunlight."
    ),
    (
        "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
        "Continuing seamlessly, the toddler radiates a genuine, relaxed joyful expression with a soft natural chuckle, "
        "natural blinking, and subtle lively micro-movements in the warm glowing sunbeams."
    ),
    (
        "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. "
        "Continuing seamlessly, the toddler settles into a peaceful, heartwarming closed-mouth smile, blinking softly "
        "with gentle breathing while the golden sun glows calmly over the green hills."
    ),
]

NEG_PROMPT = (
    "oversaturated, overexposed, blurry, lowres, low quality, JPEG artifacts, pixelated horizon, "
    "jerky motion, camera zoom, camera pan, morphing, warping, flickering, uncanny teeth, dark teeth, "
    "distorted mouth, frozen expression, identity drift"
)


def free_vram() -> None:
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
        req = urllib.request.Request(
            f"{COMFY_URL}/free",
            data=json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=10).read()
        time.sleep(2.0)
    except Exception:
        pass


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


def refine_start_image(src_img: Path, out_img: Path, use_flux: bool = True) -> Path:
    """Veredelt das Startbild (optional Flux.2 Soft-Smile/Kanten) + CodeFormer/GFPGAN."""
    work_name = "sonne_hq_raw.png"
    Image.open(src_img).convert("RGB").save(COMFY_INPUT / work_name)

    if use_flux:
        print("✨ [1/4] Veredele Startbild mit Flux.2 (saubere Hügel & weiches natürliches Lächeln)...")
        g_flux = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux2_dev_fp8mixed.safetensors", "weight_dtype": "default"}},
            "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "mistral_3_small_flux2_fp8.safetensors", "type": "flux2", "device": "default"}},
            "4": {"class_type": "VAELoader", "inputs": {"vae_name": "flux2-vae.safetensors"}},
            "5": {"class_type": "LoadImage", "inputs": {"image": work_name}},
            "51": {"class_type": "ImageScaleToTotalPixels", "inputs": {"image": ["5", 0], "upscale_method": "lanczos", "megapixels": 0.65, "resolution_steps": 16}},
            "6": {"class_type": "VAEEncode", "inputs": {"pixels": ["51", 0], "vae": ["4", 0]}},
            "9": {
                "class_type": "CLIPTextEncode",
                "inputs": {
                    "text": (
                        "Keep the exact composition, glowing sun rays, green hills, and exact blonde toddler facial identity. "
                        "Smooth out pixelated edges on the green hills, blend the toddler's face naturally into the warm sun glow, "
                        "and refine the expression into a soft, natural gentle closed-mouth toddler smile with clear bright eyes."
                    ),
                    "clip": ["3", 0],
                },
            },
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
            "21": {"class_type": "SaveImage", "inputs": {"filename_prefix": "sonne_hq_flux_ref", "images": ["20", 0]}},
        }
        flux_res = submit_and_wait(g_flux, want_type="images")
        shutil.copy2(flux_res, COMFY_INPUT / work_name)
        free_vram()

    print("✨ [1b/4] Schärfe Baby-Gesicht mit CodeFormer + GFPGAN v1.4...")
    g_face = {
        "1": {"class_type": "LoadImage", "inputs": {"image": work_name}},
        "2": {"class_type": "ReActorRestoreFace", "inputs": {"image": ["1", 0], "facedetection": "retinaface_resnet50", "model": "codeformer-v0.1.0.pth", "visibility": 0.75, "codeformer_weight": 0.65}},
        "3": {"class_type": "ReActorRestoreFace", "inputs": {"image": ["2", 0], "facedetection": "retinaface_resnet50", "model": "GFPGANv1.4.pth", "visibility": 0.50, "codeformer_weight": 0.65}},
        "4": {"class_type": "SaveImage", "inputs": {"images": ["3", 0], "filename_prefix": "sonne_hq_face"}},
    }
    face_res = submit_and_wait(g_face, want_type="images")
    shutil.copy2(face_res, out_img)
    return out_img


def render_wan22_segment(start_img: Path, prompt_text: str, width: int, height: int, seg_idx: int, seed: int) -> Path:
    in_name = f"sonne_hq_seg{seg_idx}_in.png"
    shutil.copy2(start_img, COMFY_INPUT / in_name)

    # 81 Frames @ 16 fps = 5.06 Sekunden pro Segment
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
        "18": {"class_type": "SaveVideo", "inputs": {"filename_prefix": f"video/sonne_hq_seg{seg_idx}", "format": "auto", "format.codec": "auto", "codec": "auto", "video": ["17", 0]}},
    }
    return submit_and_wait(graph, want_type="videos")


def extract_last_frame(video_path: Path, dst_png: Path) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-sseof", "-0.1", "-i", str(video_path), "-update", "1", "-q:v", "1", str(dst_png)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )


def main():
    parser = argparse.ArgumentParser(description="High-Quality 20s Sonnenbaby Video Pipeline (Wan 2.2 + CRF16 + Musik)")
    parser.add_argument("--input", default=str(DEFAULT_IMAGE), help="Startbild (Standard: option2_2_sonne_dezent_blond.png)")
    parser.add_argument("--audio", default=str(DEFAULT_AUDIO), help="MP3/WAV Tonspur (Standard: 13 - Guten Morgen Sonnenschein.mp3)")
    parser.add_argument("--audio-start", type=float, default=0.0, help="Startsekunde im Lied")
    parser.add_argument("--output-dir", default="output/sonne_hq_20s", help="Ausgabeordner")
    parser.add_argument("--width", type=int, default=576, help="Native Wan-2.2 Breite (durch 32 teilbar, Standard 576)")
    parser.add_argument("--height", type=int, default=1024, help="Native Wan-2.2 Höhe (durch 32 teilbar, Standard 1024)")
    parser.add_argument("--skip-flux-edit", action="store_true", help="Überspringt die Flux.2 Startbild-Veredelung")
    parser.add_argument("--upscale", action="store_true", help="Führt am Ende separates 1080x1920 Real-ESRGAN Upscaling aus")
    args = parser.parse_args()

    out_dir = (PROJECT_ROOT / args.output_dir).resolve() if not Path(args.output_dir).is_absolute() else Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    src_img = Path(args.input).expanduser().resolve()
    audio_path = Path(args.audio).expanduser().resolve()
    if not src_img.is_file():
        print(f"❌ Startbild nicht gefunden: {src_img}")
        sys.exit(1)

    free_vram()
    refined_start = out_dir / "00_startbild_veredelt.png"
    current_start = refine_start_image(src_img, refined_start, use_flux=not args.skip_flux_edit)

    seg_files = []
    for idx, prompt_txt in enumerate(SEGMENT_PROMPTS, 1):
        print(f"\n🎬 [2/4] Rendere nahtloses Segment {idx}/4 ({args.width}x{args.height}, 5s)...")
        vid = render_wan22_segment(current_start, prompt_txt, args.width, args.height, idx, seed=20261127 + idx)
        seg_local = out_dir / f"seg_{idx:02d}.mp4"
        shutil.copy2(vid, seg_local)
        seg_files.append(seg_local)
        if idx < len(SEGMENT_PROMPTS):
            next_start = out_dir / f"handoff_{idx:02d}.png"
            extract_last_frame(seg_local, next_start)
            current_start = next_start

    print("\n🔗 [3/4] Verbinde 4 Segmente (CRF 16, 24fps) & hinterlege Musik...")
    concat_txt = out_dir / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{p}'" for p in seg_files), encoding="utf-8")
    merged_silent = out_dir / "sonne_20s_master_stumm.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
        "-vf", "fps=24,format=yuv420p",
        "-c:v", "libx264", "-crf", "16", "-preset", "slow", "-movflags", "+faststart",
        str(merged_silent),
    ], check=True)

    final_video = out_dir / "sonne_20s_hq_mit_musik.mp4"
    if audio_path.is_file():
        subprocess.run([
            "ffmpeg", "-y", "-i", str(merged_silent),
            "-ss", str(max(0.0, args.audio_start)), "-i", str(audio_path),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-shortest", "-movflags", "+faststart",
            str(final_video),
        ], check=True)
    else:
        shutil.copy2(merged_silent, final_video)

    if args.upscale:
        print("\n🔍 [4/4] Starte separates 1080p Real-ESRGAN Upscaling...")
        upscaled_out = out_dir / "sonne_20s_1080x1920_master.mp4"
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
