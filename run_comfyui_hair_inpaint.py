#!/usr/bin/env python3
"""
Führt lokal einen ComfyUI SDXL-Inpainting-Workflow (Juggernaut-XL_v9_RunDiffusionPhoto.safetensors)
nur auf der überbelichteten Haar-Krone von merko_mjezwoco_hd_clean.png aus, um echte,
fotorealistische blonde Kinderhaar-Strähnen zu generieren, und kombiniert sie mit dem
CodeFormer/GFPGAN-optimierten Originalgesicht.
"""
import math
import sys
from pathlib import Path
import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFilter, ImageEnhance

COMFY_DIR = Path("/home/clemi/Projekte/LLM/image-video-setup/ComfyUI")
REACTOR_DIR = COMFY_DIR / "custom_nodes" / "comfyui-reactor-node"
sys.path.insert(0, str(COMFY_DIR))
import nodes as comfy_nodes

sys.path.insert(0, str(REACTOR_DIR))
import importlib.util
spec = importlib.util.spec_from_file_location("reactor_nodes", str(REACTOR_DIR / "nodes.py"))
reactor_nodes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reactor_nodes)
RestoreFace = reactor_nodes.RestoreFace

INPUT_DIR = COMFY_DIR / "input"
HEAD_SCALE_IN_SUN = 0.56
EDGE_FEATHER_PX = 16.0
RIM_GLOW_PX = 12.0


def pil_to_tensor(img: Image.Image) -> torch.Tensor:
    arr = np.array(img.convert("RGB")).astype(np.float32) / 255.0
    return torch.from_numpy(arr).unsqueeze(0)


def tensor_to_pil(t: torch.Tensor) -> Image.Image:
    arr = np.clip(t.detach().squeeze(0).cpu().numpy() * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(arr)


def run_comfyui_hair_and_face_workflow():
    orig = Image.open(INPUT_DIR / "merko_mjezwoco.JPG").convert("RGB")
    mw, mh = orig.size

    # 1. Auf 1024x1024 skalieren (optimale SDXL Juggernaut-XL Auflösung)
    W, H = 960, 1024
    up_orig = orig.resize((W, H), Image.Resampling.LANCZOS)

    # 2. ComfyUI RestoreFace (CodeFormer + GFPGAN) für das perfekte Originalgesicht
    restorer = RestoreFace()
    t_in = pil_to_tensor(up_orig)
    (t_cf,) = restorer.execute(
        image=t_in,
        model="codeformer-v0.1.0.pth",
        visibility=0.92,
        codeformer_weight=0.55,
        facedetection="retinaface_resnet50",
    )
    (t_gfp,) = restorer.execute(
        image=t_in,
        model="GFPGANv1.4.pth",
        visibility=0.92,
        codeformer_weight=0.55,
        facedetection="retinaface_resnet50",
    )
    restored_face_img = Image.blend(tensor_to_pil(t_cf), tensor_to_pil(t_gfp), 0.45)

    # 3. Vor-Tönung des ausgebrannten grünstichigen Haarbereichs auf ein neutrales, warmes Blond als Init-Image für SDXL,
    #    mit fließendem, butterweichem Übergang zur Stirn (keine harte Ellipsen-Kante!)
    arr = np.array(restored_face_img).astype(np.float32)
    hair_mask_np = np.zeros((H, W), dtype=np.float32)
    for y in range(int(H * 0.56)):
        yw = 1.0 if y < int(H * 0.36) else max(0.0, (H * 0.54 - y) / (H * 0.18))
        for x in range(W):
            r, g, b = arr[y, x]
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            # Im überstrahlten Haar ist g >= r - 2; auf der Stirnhaut ist r deutlich größer als g (r - g > 6)
            skin_warmth = max(0.0, min(1.0, (r - g + 1.0) / 10.0))
            # Sanfte weiche Schutz-Zone über den Augenbrauen (ab y > 0.44*H)
            d_forehead = math.sqrt(((x - W * 0.50) / (W * 0.26)) ** 2 + ((y - H * 0.53) / (H * 0.13)) ** 2)
            forehead_keep = max(0.0, min(1.0, (d_forehead - 0.65) / 0.45))
            if lum > 170:
                hm = yw * (1.0 - skin_warmth) * forehead_keep * min(1.0, (lum - 170.0) / 48.0)
                if hm > 0.01:
                    hair_mask_np[y, x] = hm

    # Zuerst die Maske stark weichzeichnen (Radius 26px), BEVOR damit die Vor-Tönung angewendet wird -> 0% harte Kante!
    hair_mask_pil = Image.fromarray(np.clip(hair_mask_np * 255.0, 0, 255).astype(np.uint8))
    hair_mask_pil = hair_mask_pil.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(radius=28.0))
    hm_smooth = np.array(hair_mask_pil).astype(np.float32) / 255.0

    for c_idx, target_val in enumerate([230.0, 198.0, 146.0]):
        arr[:, :, c_idx] = arr[:, :, c_idx] * (1.0 - hm_smooth * 0.65) + target_val * (hm_smooth * 0.65)

    init_for_sdxl = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))

    # 4. ComfyUI CheckpointLoaderSimple -> Juggernaut-XL_v9_RunDiffusionPhoto.safetensors
    print("Lade ComfyUI Checkpoint: Juggernaut-XL_v9_RunDiffusionPhoto.safetensors...")
    ckpt_loader = comfy_nodes.CheckpointLoaderSimple()
    model, clip, vae = ckpt_loader.load_checkpoint("Juggernaut-XL_v9_RunDiffusionPhoto.safetensors")

    pos_prompt = (
        "closeup studio portrait of a cute happy smiling young toddler boy with natural soft golden blonde hair, "
        "fine realistic hair strands, soft natural hair texture, warm lighting, photorealistic, 8k, detailed hair"
    )
    neg_prompt = (
        "overexposed white hair, glowing green hair, neon yellow, bald, plastic, Hat, cap, deformed, "
        "blurry, harsh lines, striped pattern"
    )

    clip_enc = comfy_nodes.CLIPTextEncode()
    (cond_pos,) = clip_enc.encode(clip, pos_prompt)
    (cond_neg,) = clip_enc.encode(clip, neg_prompt)

    vae_enc = comfy_nodes.VAEEncode()
    (latent,) = vae_enc.encode(vae, pil_to_tensor(init_for_sdxl))

    # SetLatentNoiseMask auf die Haarmaske beschränken, damit das Gesicht zu 100% original bleibt!
    mask_tensor = torch.from_numpy(np.array(hair_mask_pil).astype(np.float32) / 255.0).unsqueeze(0)
    set_mask = comfy_nodes.SetLatentNoiseMask()
    (latent_masked,) = set_mask.set_mask(latent, mask_tensor)

    ksampler = comfy_nodes.KSampler()
    vae_dec = comfy_nodes.VAEDecode()

    results = []
    for denoise_val, seed_val, tag in [(0.42, 42001, "dezent_blond"), (0.54, 42007, "strukturiert_blond")]:
        print(f"Starte ComfyUI KSampler für Haar-Restaurierung (denoise={denoise_val})...")
        (samples,) = ksampler.sample(
            model=model,
            seed=seed_val,
            steps=22,
            cfg=5.5,
            sampler_name="dpmpp_2m",
            scheduler="karras",
            positive=cond_pos,
            negative=cond_neg,
            latent_image=latent_masked,
            denoise=denoise_val,
        )
        (decoded,) = vae_dec.decode(vae, samples)
        sdxl_img = tensor_to_pil(decoded)
        # Mische über die weiche Haarmaske ausschließlich die neu generierten Haare auf das restaurierte Originalgesicht
        combined = Image.composite(sdxl_img, restored_face_img, hair_mask_pil)
        combined_orig_res = combined.resize((int(mw * 2.5), int(mh * 2.5)), Image.Resampling.LANCZOS)
        combined_orig_res.save(INPUT_DIR / f"merko_comfyui_{tag}.png", quality=95)
        results.append((tag, combined_orig_res))

    return results


def build_sun_head(comfy_portrait_hd: Image.Image) -> Image.Image:
    orig = Image.open(INPUT_DIR / "merko_mjezwoco.JPG").convert("RGB")
    mw, mh = orig.size
    uw, uh = comfy_portrait_hd.size

    head_alpha = Image.new("L", (mw, mh), 0)
    for y in range(mh):
        for x in range(mw):
            r, g, b = orig.getpixel((x, y))
            l_val = 0.299 * r + 0.587 * g + 0.114 * b
            warmth = r - g

            in_core = math.sqrt(((x - 210.0) / 86.0) ** 2 + ((y - 262.0) / 118.0) ** 2) < 0.95
            in_chin_core = math.sqrt(((x - 228.0) / 56.0) ** 2 + ((y - 365.0) / 42.0) ** 2) < 0.95
            if in_core or in_chin_core:
                head_alpha.putpixel((x, y), 255)
                continue

            if y <= 290:
                if l_val < 52:
                    head_alpha.putpixel((x, y), 0)
                elif l_val < 100:
                    head_alpha.putpixel((x, y), int(255 * (l_val - 52.0) / 48.0))
                else:
                    head_alpha.putpixel((x, y), 255)
            else:
                if l_val < 85 or warmth < 7:
                    head_alpha.putpixel((x, y), 0)
                elif warmth < 14:
                    a_w = (warmth - 7.0) / 7.0
                    a_l = min(1.0, (l_val - 85.0) / 35.0)
                    head_alpha.putpixel((x, y), int(255 * a_w * a_l))
                else:
                    head_alpha.putpixel((x, y), 255)

    head_alpha = head_alpha.filter(ImageFilter.MedianFilter(size=7)).filter(ImageFilter.MinFilter(5))
    head_alpha_up = head_alpha.resize((uw, uh), Image.Resampling.BICUBIC)
    head_alpha_smooth = head_alpha_up.filter(ImageFilter.GaussianBlur(radius=9.0))
    head_alpha_round = head_alpha_smooth.point(
        lambda p: 0 if p < 70 else (255 if p > 185 else int(255 * ((p - 70.0) / 115.0) ** 1.2))
    )
    head_alpha_hd = head_alpha_round.filter(ImageFilter.GaussianBlur(radius=EDGE_FEATHER_PX))

    head_rgb_hd = comfy_portrait_hd.copy()
    inner_core_hd = head_alpha_round.filter(ImageFilter.MinFilter(int(RIM_GLOW_PX * 1.5) | 1)).filter(
        ImageFilter.GaussianBlur(radius=RIM_GLOW_PX)
    )
    sun_gold_hd = Image.new("RGB", (uw, uh), (255, 226, 88))
    head_rgb_hd = Image.composite(head_rgb_hd, sun_gold_hd, inner_core_hd)

    canvas_s = 640
    canvas_rgb = Image.new("RGB", (canvas_s, canvas_s), (255, 224, 82))
    canvas_a = Image.new("L", (canvas_s, canvas_s), 0)

    fw_fit, fh_fit = int(uw * HEAD_SCALE_IN_SUN), int(uh * HEAD_SCALE_IN_SUN)
    head_fit_rgb = head_rgb_hd.resize((fw_fit, fh_fit), Image.Resampling.LANCZOS)
    head_fit_a = head_alpha_hd.resize((fw_fit, fh_fit), Image.Resampling.LANCZOS)

    ox = (canvas_s - fw_fit) // 2 - 6
    oy = (canvas_s - fh_fit) // 2 + 6
    canvas_rgb.paste(head_fit_rgb, (ox, oy))
    canvas_a.paste(head_fit_a, (ox, oy))

    rot_deg = -11.5
    canvas_rgb = canvas_rgb.rotate(rot_deg, resample=Image.Resampling.BICUBIC, center=(canvas_s // 2, canvas_s // 2))
    canvas_a = canvas_a.rotate(rot_deg, resample=Image.Resampling.BICUBIC, center=(canvas_s // 2, canvas_s // 2))

    full_head_rgba = canvas_rgb.copy()
    full_head_rgba.putalpha(canvas_a)
    return full_head_rgba


def warp_full_head(
    rgba_img: Image.Image,
    smile_level: float = 0.75,
    blink_level: float = 0.0,
    brow_lift: float = 0.45,
    gaze_x: float = 0.0,
    mouth_open: float = 0.20,
    head_tilt_deg: float = 0.0,
) -> Image.Image:
    S = rgba_img.size[0]
    k = S / 640.0
    grid_n = 24
    step = S / grid_n

    def get_source_uv(x: float, y: float):
        dx, dy = 0.0, 0.0
        for sign, mcx, mcy in [(-1.0, 268.0 * k, 498.0 * k), (1.0, 385.0 * k, 498.0 * k)]:
            dist2 = ((x - mcx) / (58.0 * k)) ** 2 + ((y - mcy) / (58.0 * k)) ** 2
            if dist2 < 4.0:
                w = math.exp(-dist2 * 1.15)
                dx += sign * 15.0 * k * smile_level * w
                dy += -19.0 * k * smile_level * w
        for sign, ccx, ccy in [(-1.0, 228.0 * k, 440.0 * k), (1.0, 425.0 * k, 440.0 * k)]:
            dist2 = ((x - ccx) / (72.0 * k)) ** 2 + ((y - ccy) / (64.0 * k)) ** 2
            if dist2 < 4.0:
                w = math.exp(-dist2 * 1.15)
                dx += sign * 5.5 * k * smile_level * w
                dy += -10.5 * k * smile_level * w
        dist_lip = ((x - 326.0 * k) / (64.0 * k)) ** 2 + ((y - 522.0 * k) / (40.0 * k)) ** 2
        if dist_lip < 4.0:
            w = math.exp(-dist_lip * 1.2)
            dy += 12.0 * k * mouth_open * w
        for ecx, ecy in [(265.0 * k, 372.0 * k), (395.0 * k, 372.0 * k)]:
            dist_eye = ((x - ecx) / (40.0 * k)) ** 2 + ((y - ecy) / (28.0 * k)) ** 2
            if dist_eye < 4.0:
                w = math.exp(-dist_eye * 1.35)
                if y < ecy + 12.0 * k:
                    dy += 22.0 * k * blink_level * w
                if y > ecy:
                    dy += -4.5 * k * max(0.0, smile_level) * w
                dist_iris = ((x - ecx) / (20.0 * k)) ** 2 + ((y - ecy) / (16.0 * k)) ** 2
                if dist_iris < 2.5:
                    wi = math.exp(-dist_iris * 1.6) * (1.0 - blink_level)
                    dx += 7.5 * k * gaze_x * wi
        for bcx, bcy in [(262.0 * k, 322.0 * k), (398.0 * k, 322.0 * k)]:
            dist_brow = ((x - bcx) / (52.0 * k)) ** 2 + ((y - bcy) / (32.0 * k)) ** 2
            if dist_brow < 4.0:
                w = math.exp(-dist_brow * 1.2)
                dy += -9.0 * k * brow_lift * w
        return (x - dx, y - dy)

    mesh = []
    for r in range(grid_n):
        for c in range(grid_n):
            x0, y0 = int(round(c * step)), int(round(r * step))
            x1, y1 = int(round((c + 1) * step)), int(round((r + 1) * step))
            u0, v0 = get_source_uv(x0, y0)
            u1, v1 = get_source_uv(x0, y1)
            u2, v2 = get_source_uv(x1, y1)
            u3, v3 = get_source_uv(x1, y0)
            mesh.append(((x0, y0, x1, y1), (u0, v0, u1, v1, u2, v2, u3, v3)))

    warped = rgba_img.transform((S, S), Image.Transform.MESH, mesh, resample=Image.Resampling.BILINEAR)
    if abs(head_tilt_deg) > 0.01:
        warped = warped.rotate(head_tilt_deg, resample=Image.Resampling.BICUBIC, center=(S * 0.5, S * 0.5))
    return warped


def main():
    results = run_comfyui_hair_and_face_workflow()
    bg_result1 = Image.open(INPUT_DIR / "option2_1_sonne_background_hd.png").convert("RGB")

    crops = []
    for tag, portrait_hd in results:
        head_640 = build_sun_head(portrait_hd)
        smiling_640 = warp_full_head(head_640, smile_level=0.55, brow_lift=0.35, mouth_open=0.12)
        sun_full = bg_result1.copy()
        sun_full.paste(smiling_640, (1080 // 2 - 320, 740 - 320), smiling_640)
        sun_full.save(INPUT_DIR / f"option2_2_sonne_{tag}.png", quality=95)
        if tag == "strukturiert_blond":
            head_640.save(INPUT_DIR / "merko_comfyui_head_640.png")
            sun_full.save(INPUT_DIR / "option2_2_sonne_mit_gesicht_hd.png", quality=95)
            comp2 = Image.new("RGB", (1080 * 2 + 20, 1920), (20, 20, 20))
            comp2.paste(bg_result1, (0, 0))
            comp2.paste(sun_full, (1080 + 20, 0))
            comp2.resize((1090, 960), Image.Resampling.LANCZOS).save(
                INPUT_DIR / "option2_beide_ergebnisse_vergleich.jpg", quality=92
            )
        crops.append((tag, sun_full.crop((200, 400, 880, 1080)).resize((460, 460), Image.Resampling.LANCZOS)))

    grid = Image.new("RGB", (460 * 2 + 12, 500), (24, 24, 28))
    draw = ImageDraw.Draw(grid)
    for i, (tag, c_im) in enumerate(crops):
        x0 = i * (460 + 12)
        grid.paste(c_im, (x0, 36))
        draw.text((x0 + 16, 10), f"ComfyUI Juggernaut-XL + CodeFormer ({tag})", fill=(255, 230, 120))
    grid.save(INPUT_DIR / "comfyui_haar_inpaint_vergleich.jpg", quality=94)
    print("Fertig! ComfyUI Haar- & Gesichts-Optimierung abgeschlossen.")


if __name__ == "__main__":
    main()
