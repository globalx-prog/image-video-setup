#!/usr/bin/env python3
"""
scripts/combine_person_images.py

Kombiniert zwei Bilder über die vorhandenen lokalen ComfyUI-Workflows:
  1. Modus 'replace': Ersetzt die Person in Bild 1 durch die Person aus Bild 2
     (nutzt den lokalen Flux 2 Dual Reference-to-Image Workflow:
      configs/flux2_dual_ref2i_api.json / 03_flux2_referenz_bild_fusion.json).
  2. Modus 'position': Stellt die Person aus Bild 2 frei (RMBG-2.0 / BiRefNet),
     platziert sie an Position (x, y) in Bild 1 (ImageCompositeMasked) und
     harmonisiert Beleuchtung, Schatten und Kanten optional über den lokalen
     Flux 2 Reference-Edit Workflow (04_flux2_bild_edit_und_upscale.json).
"""

import argparse
import json
import os
import random
import shutil
import sys
import time
import urllib.error
import urllib.request
from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)
DEFAULT_COMFY_URL = "http://127.0.0.1:8188"
INPUT_DIR = os.path.join(PROJECT_ROOT, "ComfyUI", "input")
COMFY_OUTPUT_DIR = os.path.join(PROJECT_ROOT, "ComfyUI", "output")
TARGET_OUTPUT_DIR = os.path.join(PROJECT_ROOT, "output", "combined_persons")
REF2I_TEMPLATE_PATH = os.path.join(PROJECT_ROOT, "configs", "flux2_dual_ref2i_api.json")

DEFAULT_BG_MODEL = "RMBG-2.0.safetensors"
DEFAULT_UNET = "flux2_dev_fp8mixed.safetensors"
DEFAULT_CLIP = "mistral_3_small_flux2_fp8.safetensors"
DEFAULT_VAE = "flux2-vae.safetensors"

COLOR_RESET = "\033[0m"
COLOR_GREEN = "\033[92m"
COLOR_BLUE = "\033[94m"
COLOR_YELLOW = "\033[93m"
COLOR_RED = "\033[91m"
COLOR_CYAN = "\033[96m"
COLOR_BOLD = "\033[1m"


def log(msg: str, level: str = "INFO") -> None:
    ts = time.strftime("%H:%M:%S")
    prefix_map = {
        "INFO": f"{COLOR_BLUE}[INFO {ts}]{COLOR_RESET}",
        "SUCCESS": f"{COLOR_GREEN}[OK {ts}]{COLOR_RESET}",
        "WARN": f"{COLOR_YELLOW}[WARN {ts}]{COLOR_RESET}",
        "ERROR": f"{COLOR_RED}[ERROR {ts}]{COLOR_RESET}",
    }
    print(f"{prefix_map.get(level, f'[{level}]')} {msg}")


def check_comfyui_online(base_url: str) -> bool:
    try:
        req = urllib.request.Request(f"{base_url}/system_stats")
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status == 200
    except Exception:
        return False


def resolve_and_stage_image(image_path: str, target_input_dir: str) -> tuple[str, tuple[int, int]]:
    """Kopiert ein Bild nach ComfyUI/input (falls nötig) und liefert (Dateiname, (Breite, Höhe))."""
    os.makedirs(target_input_dir, exist_ok=True)
    if os.path.exists(image_path):
        filename = os.path.basename(image_path)
        dest = os.path.join(target_input_dir, filename)
        if os.path.abspath(image_path) != os.path.abspath(dest):
            if not os.path.exists(dest) or os.path.getsize(dest) != os.path.getsize(image_path):
                shutil.copy2(image_path, dest)
                log(f"Bild nach ComfyUI/input kopiert: {image_path} -> {dest}")
        src_for_size = dest
    else:
        in_comfy = os.path.join(target_input_dir, image_path)
        if os.path.exists(in_comfy):
            filename = image_path
            src_for_size = in_comfy
        else:
            raise FileNotFoundError(f"Bild nicht gefunden: {image_path}")

    with Image.open(src_for_size) as im:
        size = im.size
    return filename, size


def compute_flux2_dimensions(
    src_size: tuple[int, int],
    width: int | None,
    height: int | None,
    max_side: int = 1280,
) -> tuple[int, int]:
    """Berechnet durch 16 teilbare Zielmaße passend zum Seitenverhältnis von Bild 1."""
    if width is not None and height is not None:
        return max(64, (width // 16) * 16), max(64, (height // 16) * 16)

    w0, h0 = src_size
    if width is not None:
        scale = width / w0
    elif height is not None:
        scale = height / h0
    else:
        scale = min(1.0, max_side / max(w0, h0)) if max(w0, h0) > max_side else 1.0

    w = max(64, int(round((w0 * scale) / 16.0)) * 16)
    h = max(64, int(round((h0 * scale) / 16.0)) * 16)
    return w, h


def compute_position_px(
    bg_size: tuple[int, int],
    fg_size: tuple[int, int],
    x: float,
    y: float,
    scale: float,
    relative: bool,
    anchor: str,
) -> tuple[int, int]:
    """Berechnet die Pixel-Zielkoordinate (x, y) für ImageCompositeMasked (min=0)."""
    bg_w, bg_h = bg_size
    fg_w, fg_h = fg_size[0] * scale, fg_size[1] * scale

    px_x = x * bg_w if relative else x
    px_y = y * bg_h if relative else y

    if anchor == "center":
        px_x -= fg_w / 2.0
        px_y -= fg_h / 2.0

    return max(0, int(round(px_x))), max(0, int(round(px_y)))


def add_flux2_base_loaders(api_dict: dict, unet: str, clip: str, vae: str) -> None:
    """Fügt die standardisierten Flux-2-Loader-Nodes (1, 3, 4) hinzu."""
    api_dict["1"] = {
        "inputs": {"unet_name": unet, "weight_dtype": "default"},
        "class_type": "UNETLoader",
    }
    api_dict["3"] = {
        "inputs": {"clip_name": clip, "type": "flux2", "device": "default"},
        "class_type": "CLIPLoader",
    }
    api_dict["4"] = {
        "inputs": {"vae_name": vae},
        "class_type": "VAELoader",
    }


def add_flux2_sampling_chain(
    api_dict: dict,
    conditioning_ref: list,
    width: int,
    height: int,
    steps: int,
    seed: int,
    prefix: str,
    model_ref: list | None = None,
) -> None:
    """Fügt Scheduler, SamplerCustomAdvanced, VAEDecode und SaveImage (13..20) hinzu."""
    api_dict["13"] = {
        "inputs": {"width": int(width), "height": int(height), "batch_size": 1},
        "class_type": "EmptyFlux2LatentImage",
    }
    api_dict["14"] = {
        "inputs": {"steps": int(steps), "width": int(width), "height": int(height)},
        "class_type": "Flux2Scheduler",
    }
    api_dict["15"] = {
        "inputs": {
            "model": model_ref if model_ref is not None else ["1", 0],
            "conditioning": conditioning_ref,
        },
        "class_type": "BasicGuider",
    }
    api_dict["16"] = {
        "inputs": {"sampler_name": "euler"},
        "class_type": "KSamplerSelect",
    }
    api_dict["17"] = {
        "inputs": {"noise_seed": int(seed)},
        "class_type": "RandomNoise",
    }
    api_dict["18"] = {
        "inputs": {
            "noise": ["17", 0],
            "guider": ["15", 0],
            "sampler": ["16", 0],
            "sigmas": ["14", 0],
            "latent_image": ["13", 0],
        },
        "class_type": "SamplerCustomAdvanced",
    }
    api_dict["19"] = {
        "inputs": {"samples": ["18", 0], "vae": ["4", 0]},
        "class_type": "VAEDecode",
    }
    api_dict["20"] = {
        "inputs": {"filename_prefix": prefix, "images": ["19", 0]},
        "class_type": "SaveImage",
    }


def build_replace_workflow(
    image1_name: str,
    image2_name: str,
    prompt_text: str,
    width: int,
    height: int,
    steps: int,
    guidance: float,
    seed: int,
    prefix: str = "PersonReplace_Flux2",
) -> dict:
    """
    Nutzt das lokale API-Template configs/flux2_dual_ref2i_api.json (ohne Turbo-LoRA,
    da LoRA-Patching auf dem 35 GB FP8-Modell laut Workflow-Doku Swap-Thrashing auslöst).
    """
    if os.path.exists(REF2I_TEMPLATE_PATH):
        with open(REF2I_TEMPLATE_PATH, "r", encoding="utf-8") as f:
            api_dict = json.load(f)
        api_dict.pop("2", None)  # Keine LoRA auf FP8-Modell
        api_dict["5"]["inputs"]["image"] = image1_name
        api_dict["7"]["inputs"]["image"] = image2_name
        api_dict["9"]["inputs"]["text"] = prompt_text
        api_dict["10"]["inputs"]["guidance"] = float(guidance)
        api_dict["13"]["inputs"]["width"] = int(width)
        api_dict["13"]["inputs"]["height"] = int(height)
        api_dict["14"]["inputs"]["steps"] = int(steps)
        api_dict["14"]["inputs"]["width"] = int(width)
        api_dict["14"]["inputs"]["height"] = int(height)
        api_dict["15"]["inputs"]["model"] = ["1", 0]
        api_dict["17"]["inputs"]["noise_seed"] = int(seed)
        api_dict["20"]["inputs"]["filename_prefix"] = prefix
        return api_dict

    api_dict: dict = {}
    add_flux2_base_loaders(api_dict, DEFAULT_UNET, DEFAULT_CLIP, DEFAULT_VAE)
    api_dict["5"] = {"inputs": {"image": image1_name}, "class_type": "LoadImage"}
    api_dict["6"] = {"inputs": {"pixels": ["5", 0], "vae": ["4", 0]}, "class_type": "VAEEncode"}
    api_dict["7"] = {"inputs": {"image": image2_name}, "class_type": "LoadImage"}
    api_dict["8"] = {"inputs": {"pixels": ["7", 0], "vae": ["4", 0]}, "class_type": "VAEEncode"}
    api_dict["9"] = {"inputs": {"text": prompt_text, "clip": ["3", 0]}, "class_type": "CLIPTextEncode"}
    api_dict["10"] = {"inputs": {"guidance": float(guidance), "conditioning": ["9", 0]}, "class_type": "FluxGuidance"}
    api_dict["11"] = {"inputs": {"conditioning": ["10", 0], "latent": ["6", 0]}, "class_type": "ReferenceLatent"}
    api_dict["12"] = {"inputs": {"conditioning": ["11", 0], "latent": ["8", 0]}, "class_type": "ReferenceLatent"}
    add_flux2_sampling_chain(api_dict, ["12", 0], width, height, steps, seed, prefix)
    return api_dict


def build_position_workflow(
    image1_name: str,
    image2_name: str,
    x_px: int,
    y_px: int,
    scale: float,
    bg_model: str,
    harmonize: bool,
    prompt_text: str,
    width: int,
    height: int,
    steps: int,
    guidance: float,
    seed: int,
    prefix: str = "PersonPosition_Flux2",
) -> dict:
    """
    Stellt Bild 2 mit RMBG-2.0 / BiRefNet frei, skaliert optional, platziert es per
    ImageCompositeMasked an (x_px, y_px) in Bild 1 und harmonisiert das Ergebnis
    optional über den lokalen Flux 2 Reference-Edit-Workflow.
    """
    api_dict: dict = {
        "5": {"inputs": {"image": image1_name}, "class_type": "LoadImage"},
        "7": {"inputs": {"image": image2_name}, "class_type": "LoadImage"},
        "21": {"inputs": {"bg_removal_name": bg_model}, "class_type": "LoadBackgroundRemovalModel"},
        "22": {
            "inputs": {
                "image": ["7", 0],
                "upscale_method": "lanczos",
                "scale_by": float(scale),
            },
            "class_type": "ImageScaleBy",
        },
        "23": {
            "inputs": {"bg_removal_model": ["21", 0], "image": ["22", 0]},
            "class_type": "RemoveBackground",
        },
        "24": {
            "inputs": {
                "destination": ["5", 0],
                "source": ["22", 0],
                "x": int(x_px),
                "y": int(y_px),
                "resize_source": False,
                "mask": ["23", 0],
            },
            "class_type": "ImageCompositeMasked",
        },
    }

    if not harmonize:
        api_dict["20"] = {
            "inputs": {"filename_prefix": f"{prefix}_RawComposite", "images": ["24", 0]},
            "class_type": "SaveImage",
        }
        return api_dict

    add_flux2_base_loaders(api_dict, DEFAULT_UNET, DEFAULT_CLIP, DEFAULT_VAE)
    api_dict["6"] = {"inputs": {"pixels": ["24", 0], "vae": ["4", 0]}, "class_type": "VAEEncode"}
    api_dict["8"] = {"inputs": {"pixels": ["7", 0], "vae": ["4", 0]}, "class_type": "VAEEncode"}
    api_dict["9"] = {"inputs": {"text": prompt_text, "clip": ["3", 0]}, "class_type": "CLIPTextEncode"}
    api_dict["10"] = {"inputs": {"guidance": float(guidance), "conditioning": ["9", 0]}, "class_type": "FluxGuidance"}
    api_dict["11"] = {"inputs": {"conditioning": ["10", 0], "latent": ["6", 0]}, "class_type": "ReferenceLatent"}
    api_dict["12"] = {"inputs": {"conditioning": ["11", 0], "latent": ["8", 0]}, "class_type": "ReferenceLatent"}
    add_flux2_sampling_chain(api_dict, ["12", 0], width, height, steps, seed, prefix)
    return api_dict


def queue_prompt(prompt_dict: dict, base_url: str) -> str:
    payload = json.dumps({"prompt": prompt_dict}).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/prompt",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req) as resp:
        res = json.loads(resp.read().decode())
        return res["prompt_id"]


def wait_for_completion(prompt_id: str, base_url: str, timeout: int = 600) -> tuple[str, str]:
    start = time.time()
    last_dot = start
    while time.time() - start < timeout:
        elapsed = time.time() - start
        try:
            req = urllib.request.Request(f"{base_url}/history/{prompt_id}")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode())
                if prompt_id in data:
                    item = data[prompt_id]
                    status_info = item.get("status", {})
                    if status_info.get("status_str") == "error":
                        raise RuntimeError(f"ComfyUI Ausführungsfehler: {status_info.get('messages', [])}")
                    for out in item.get("outputs", {}).values():
                        if out.get("images"):
                            img_info = out["images"][0]
                            print()
                            log(f"Workflow {prompt_id} abgeschlossen in {elapsed:.1f}s!", "SUCCESS")
                            return img_info.get("subfolder", ""), img_info.get("filename")
        except urllib.error.URLError:
            pass

        if time.time() - last_dot >= 3.0:
            sys.stdout.write(".")
            sys.stdout.flush()
            last_dot = time.time()
        time.sleep(1.0)
    raise TimeoutError(f"Rendering hat das Timeout von {timeout}s überschritten.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Kombiniert zwei Bilder über lokale ComfyUI-Workflows (Person ersetzen oder an XY positionieren)."
    )
    parser.add_argument(
        "--mode",
        choices=["replace", "position"],
        required=True,
        help="'replace': Person in Bild 1 durch Person aus Bild 2 ersetzen. "
             "'position': Person aus Bild 2 freistellen und an (x, y) in Bild 1 setzen.",
    )
    parser.add_argument("--image1", required=True, help="Pfad zu Bild 1 (Szene / Hintergrund / Zielbild).")
    parser.add_argument("--image2", required=True, help="Pfad zu Bild 2 (Person-Referenz).")

    # Optionen für Modus 'position'
    parser.add_argument("--x", type=float, default=0.5, help="X-Position in Bild 1 (Pixel oder 0.0-1.0 mit --relative).")
    parser.add_argument("--y", type=float, default=0.5, help="Y-Position in Bild 1 (Pixel oder 0.0-1.0 mit --relative).")
    parser.add_argument(
        "--relative",
        action="store_true",
        help="Interpretiert --x und --y als relative Koordinaten (0.0 bis 1.0).",
    )
    parser.add_argument(
        "--anchor",
        choices=["topleft", "center"],
        default="center",
        help="Bezugspunkt für (x, y) bei Modus 'position' (Standard: center).",
    )
    parser.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="Skalierungsfaktor für die freigestellte Person aus Bild 2 (Standard: 1.0).",
    )
    parser.add_argument(
        "--bg-model",
        default=DEFAULT_BG_MODEL,
        choices=["RMBG-2.0.safetensors", "birefnet.safetensors"],
        help=f"Modell für die Freistellung in Modus 'position' (Standard: {DEFAULT_BG_MODEL}).",
    )
    parser.add_argument(
        "--no-harmonize",
        dest="harmonize",
        action="store_false",
        default=True,
        help="Nur freistellen und exakt an (x, y) einkopieren, ohne anschließende Flux-2-Harmonisierung.",
    )

    # Optionen für Flux 2
    parser.add_argument("--prompt", type=str, default=None, help="Eigener Regie-Prompt für Flux 2.")
    parser.add_argument("--width", type=int, default=None, help="Zielbreite (Standard: automatisch aus Bild 1).")
    parser.add_argument("--height", type=int, default=None, help="Zielhöhe (Standard: automatisch aus Bild 1).")
    parser.add_argument("--steps", type=int, default=20, help="Sampling Steps für Flux 2 (Standard: 20).")
    parser.add_argument("--guidance", type=float, default=3.5, help="Flux Guidance Scale (Standard: 3.5).")
    parser.add_argument("--seed", type=int, default=None, help="Noise Seed (Standard: Zufall).")

    # Ausgabe & System
    parser.add_argument("--output", "-o", type=str, default=None, help="Zielpfad oder Dateiname für das Ergebnisbild.")
    parser.add_argument("--comfy-url", type=str, default=DEFAULT_COMFY_URL, help="ComfyUI API URL.")
    parser.add_argument("--save-workflow", type=str, default=None, help="Speichert den erzeugten API-Workflow als JSON.")
    parser.add_argument("--dry-run", action="store_true", help="Baut nur den Workflow, ohne ihn an ComfyUI zu senden.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    seed = args.seed if args.seed is not None else random.randint(100000000, 999999999999999)

    print(f"\n{COLOR_CYAN}{COLOR_BOLD}=================================================================={COLOR_RESET}")
    print(f"{COLOR_CYAN}{COLOR_BOLD} 🧩 PERSON COMPOSITING / REPLACE (LOKALER COMFYUI WORKFLOW){COLOR_RESET}")
    print(f"{COLOR_CYAN}{COLOR_BOLD}=================================================================={COLOR_RESET}\n")

    img1_name, img1_size = resolve_and_stage_image(args.image1, INPUT_DIR)
    img2_name, img2_size = resolve_and_stage_image(args.image2, INPUT_DIR)
    target_w, target_h = compute_flux2_dimensions(img1_size, args.width, args.height)

    log(f"Modus: {args.mode} | Bild 1: {img1_name} {img1_size} | Bild 2: {img2_name} {img2_size}")

    if args.mode == "replace":
        prompt_text = args.prompt or (
            "In <Picture 1>, replace the person with the exact person from <Picture 2>, "
            "preserving the exact facial identity, hair, skin tone, and features of the person in <Picture 2>, "
            "while keeping the background, environment, lighting, pose, and composition of <Picture 1>. "
            "Photorealistic, natural shadows, seamless integration."
        )
        workflow = build_replace_workflow(
            image1_name=img1_name,
            image2_name=img2_name,
            prompt_text=prompt_text,
            width=target_w,
            height=target_h,
            steps=args.steps,
            guidance=args.guidance,
            seed=seed,
        )
    else:
        x_px, y_px = compute_position_px(
            bg_size=img1_size,
            fg_size=img2_size,
            x=args.x,
            y=args.y,
            scale=args.scale,
            relative=args.relative,
            anchor=args.anchor,
        )
        log(f"Positionierung an ({x_px}, {y_px}) px | Scale: {args.scale} | Harmonize: {args.harmonize}")
        prompt_text = args.prompt or (
            "In <Picture 1>, seamlessly integrate the positioned person at their exact location, "
            "preserving the exact facial identity and appearance from <Picture 2> and the exact background "
            "of <Picture 1>. Match ambient lighting, color temperature, realistic ground shadows, and soft natural edges."
        )
        workflow = build_position_workflow(
            image1_name=img1_name,
            image2_name=img2_name,
            x_px=x_px,
            y_px=y_px,
            scale=args.scale,
            bg_model=args.bg_model,
            harmonize=args.harmonize,
            prompt_text=prompt_text,
            width=target_w,
            height=target_h,
            steps=args.steps,
            guidance=args.guidance,
            seed=seed,
        )

    if args.save_workflow:
        os.makedirs(os.path.dirname(os.path.abspath(args.save_workflow)), exist_ok=True)
        with open(args.save_workflow, "w", encoding="utf-8") as f:
            json.dump(workflow, f, indent=2, ensure_ascii=False)
        log(f"API-Workflow gespeichert unter: {args.save_workflow}", "SUCCESS")

    if args.dry_run:
        log("Dry-Run aktiv – kein Versand an ComfyUI.", "INFO")
        return

    if not check_comfyui_online(args.comfy_url):
        log(f"ComfyUI ist unter {args.comfy_url} nicht erreichbar!", "ERROR")
        log("Starte ComfyUI mit: ./start_comfyui.sh", "INFO")
        sys.exit(1)

    log(f"Sende Workflow an ComfyUI ({target_w}x{target_h}, Steps={args.steps}, Seed={seed})...")
    prompt_id = queue_prompt(workflow, args.comfy_url)
    log(f"Prompt in Queue (ID: {prompt_id}). Warte auf Ergebnis...")

    subfolder, filename = wait_for_completion(prompt_id, args.comfy_url)
    src_path = os.path.join(COMFY_OUTPUT_DIR, subfolder, filename)

    if args.output:
        if os.path.dirname(args.output):
            target_path = os.path.abspath(args.output)
            os.makedirs(os.path.dirname(target_path), exist_ok=True)
        else:
            os.makedirs(TARGET_OUTPUT_DIR, exist_ok=True)
            name = args.output if args.output.lower().endswith(".png") else f"{args.output}.png"
            target_path = os.path.join(TARGET_OUTPUT_DIR, name)
    else:
        os.makedirs(TARGET_OUTPUT_DIR, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        target_path = os.path.join(TARGET_OUTPUT_DIR, f"{args.mode}_{ts}.png")

    if os.path.exists(src_path):
        shutil.copy2(src_path, target_path)
        log(f"Ergebnisbild gespeichert unter: {COLOR_BOLD}{target_path}{COLOR_RESET}", "SUCCESS")
    else:
        log(f"Quelldatei in ComfyUI nicht gefunden: {src_path}", "WARN")


if __name__ == "__main__":
    main()
