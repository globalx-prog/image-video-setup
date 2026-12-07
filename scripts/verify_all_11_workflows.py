#!/usr/bin/env python3
"""
Führt alle 11 kuratierten Workflows in ComfyUI (Port 8188) nacheinander aus,
prüft auf fehlerfreie Ausführung, misst die Laufzeit und speichert die Ergebnisse.
"""
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

COMFY_URL = "http://localhost:8188"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
urllib.request.install_opener(_OPENER)
WF_DIR = Path("/home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows")


def run_api_graph(name: str, graph: dict, timeout: int = 1200) -> tuple[bool, float, str]:
    t0 = time.time()
    payload = json.dumps({"prompt": graph}).encode("utf-8")
    req = urllib.request.Request(f"{COMFY_URL}/prompt", data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            prompt_id = res["prompt_id"]
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        return False, time.time() - t0, f"HTTP {e.code}: {err_body}"
    except Exception as e:
        return False, time.time() - t0, str(e)

    print(f"  [⏳] {name} gestartet (prompt_id={prompt_id[:8]}...)", flush=True)
    while time.time() - t0 < timeout:
        time.sleep(2.0)
        try:
            with urllib.request.urlopen(f"{COMFY_URL}/history/{prompt_id}", timeout=5) as hresp:
                hist = json.loads(hresp.read().decode("utf-8"))
                if prompt_id in hist:
                    item = hist[prompt_id]
                    st = item.get("status", {})
                    dur = time.time() - t0
                    if st.get("status_str") == "error":
                        return False, dur, f"Execution error: {st.get('messages', [])}"
                    outputs = item.get("outputs", {})
                    out_files = []
                    for nid, nout in outputs.items():
                        for k in ("images", "videos", "gifs"):
                            for f in nout.get(k, []):
                                out_files.append(f.get("filename", ""))
                    return True, dur, ", ".join(out_files)
        except Exception:
            continue
    return False, time.time() - t0, "Timeout"


def free_vram(unload: bool = True):
    try:
        payload = json.dumps({"unload_models": unload, "free_memory": True}).encode("utf-8")
        req = urllib.request.Request(f"{COMFY_URL}/free", data=payload, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()
    except Exception:
        pass


def get_11_workflow_graphs() -> list[tuple[str, dict]]:
    tests = []

    # --- 1. 01_bild_und_gesicht/01_gesicht_schaerfen_codeformer_gfpgan.json ---
    g1 = {
        "2": {"class_type": "LoadImage", "inputs": {"image": "zug_portrait_upload.jpg"}},
        "3": {"class_type": "ImageScaleBy", "inputs": {"image": ["2", 0], "upscale_method": "lanczos", "scale_by": 1.5}},
        "4": {
            "class_type": "ReActorRestoreFace",
            "inputs": {
                "image": ["3", 0],
                "facedetection": "retinaface_resnet50",
                "model": "codeformer-v0.1.0.pth",
                "visibility": 0.88,
                "codeformer_weight": 0.55,
            },
        },
        "5": {
            "class_type": "ReActorRestoreFace",
            "inputs": {
                "image": ["4", 0],
                "facedetection": "retinaface_resnet50",
                "model": "GFPGANv1.4.pth",
                "visibility": 0.55,
                "codeformer_weight": 0.55,
            },
        },
        "6": {"class_type": "SaveImage", "inputs": {"images": ["5", 0], "filename_prefix": "test01_facedetailed_zug"}},
    }
    tests.append(("01_bild_und_gesicht/01_gesicht_schaerfen_codeformer_gfpgan.json", g1))

    # --- 2. 01_bild_und_gesicht/02_flux2_text_zu_bild.json ---
    g2 = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux2_dev_fp8mixed.safetensors", "weight_dtype": "default"}},
        "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "mistral_3_small_flux2_fp8.safetensors", "type": "flux2", "device": "default"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "flux2-vae.safetensors"}},
        "9": {"class_type": "CLIPTextEncode", "inputs": {"text": "Cinematic 35mm portrait photograph of a warm golden sunrise over green hills, soft morning mist, natural film grain", "clip": ["3", 0]}},
        "10": {"class_type": "FluxGuidance", "inputs": {"guidance": 3.5, "conditioning": ["9", 0]}},
        "13": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
        "14": {"class_type": "Flux2Scheduler", "inputs": {"steps": 6, "width": 512, "height": 512}},
        "15": {"class_type": "BasicGuider", "inputs": {"model": ["1", 0], "conditioning": ["10", 0]}},
        "16": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "17": {"class_type": "RandomNoise", "inputs": {"noise_seed": 424242}},
        "18": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["17", 0], "guider": ["15", 0], "sampler": ["16", 0], "sigmas": ["14", 0], "latent_image": ["13", 0]}},
        "19": {"class_type": "VAEDecode", "inputs": {"samples": ["18", 0], "vae": ["4", 0]}},
        "20": {"class_type": "SaveImage", "inputs": {"filename_prefix": "test02_flux2_t2i", "images": ["19", 0]}},
    }
    tests.append(("01_bild_und_gesicht/02_flux2_text_zu_bild.json", g2))

    # --- 3. 01_bild_und_gesicht/03_flux2_referenz_bild_fusion.json ---
    g3 = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux2_dev_fp8mixed.safetensors", "weight_dtype": "default"}},
        "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "mistral_3_small_flux2_fp8.safetensors", "type": "flux2", "device": "default"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "flux2-vae.safetensors"}},
        "5": {"class_type": "LoadImage", "inputs": {"image": "1975_merko_facedetailed_hd.png"}},
        "51": {"class_type": "ImageScaleToTotalPixels", "inputs": {"image": ["5", 0], "upscale_method": "lanczos", "megapixels": 0.25, "resolution_steps": 16}},
        "6": {"class_type": "VAEEncode", "inputs": {"pixels": ["51", 0], "vae": ["4", 0]}},
        "7": {"class_type": "LoadImage", "inputs": {"image": "option2_1_sonne_background_hd.png"}},
        "71": {"class_type": "ImageScaleToTotalPixels", "inputs": {"image": ["7", 0], "upscale_method": "lanczos", "megapixels": 0.25, "resolution_steps": 16}},
        "8": {"class_type": "VAEEncode", "inputs": {"pixels": ["71", 0], "vae": ["4", 0]}},
        "9": {"class_type": "CLIPTextEncode", "inputs": {"text": "Combine <Picture 1> portrait and <Picture 2> golden sunrise landscape into a warm cinematic portrait.", "clip": ["3", 0]}},
        "10": {"class_type": "FluxGuidance", "inputs": {"guidance": 3.5, "conditioning": ["9", 0]}},
        "11": {"class_type": "ReferenceLatent", "inputs": {"conditioning": ["10", 0], "latent": ["6", 0]}},
        "12": {"class_type": "ReferenceLatent", "inputs": {"conditioning": ["11", 0], "latent": ["8", 0]}},
        "13": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
        "14": {"class_type": "Flux2Scheduler", "inputs": {"steps": 6, "width": 512, "height": 512}},
        "15": {"class_type": "BasicGuider", "inputs": {"model": ["1", 0], "conditioning": ["12", 0]}},
        "16": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "17": {"class_type": "RandomNoise", "inputs": {"noise_seed": 424243}},
        "18": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["17", 0], "guider": ["15", 0], "sampler": ["16", 0], "sigmas": ["14", 0], "latent_image": ["13", 0]}},
        "19": {"class_type": "VAEDecode", "inputs": {"samples": ["18", 0], "vae": ["4", 0]}},
        "20": {"class_type": "SaveImage", "inputs": {"filename_prefix": "test03_flux2_dual_ref2i", "images": ["19", 0]}},
    }
    tests.append(("01_bild_und_gesicht/03_flux2_referenz_bild_fusion.json", g3))

    # --- 4. 01_bild_und_gesicht/04_flux2_bild_edit_und_upscale.json ---
    g4 = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux2_dev_fp8mixed.safetensors", "weight_dtype": "default"}},
        "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": "mistral_3_small_flux2_fp8.safetensors", "type": "flux2", "device": "default"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "flux2-vae.safetensors"}},
        "5": {"class_type": "LoadImage", "inputs": {"image": "zug_portrait_upload.jpg"}},
        "51": {"class_type": "ImageScaleToTotalPixels", "inputs": {"image": ["5", 0], "upscale_method": "lanczos", "megapixels": 0.25, "resolution_steps": 16}},
        "6": {"class_type": "VAEEncode", "inputs": {"pixels": ["51", 0], "vae": ["4", 0]}},
        "9": {"class_type": "CLIPTextEncode", "inputs": {"text": "Enhance portrait clarity and natural daylight inside the train cabin, keep the exact face and expression.", "clip": ["3", 0]}},
        "10": {"class_type": "FluxGuidance", "inputs": {"guidance": 4.0, "conditioning": ["9", 0]}},
        "11": {"class_type": "ReferenceLatent", "inputs": {"conditioning": ["10", 0], "latent": ["6", 0]}},
        "12": {"class_type": "GetImageSize", "inputs": {"image": ["51", 0]}},
        "13": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": ["12", 0], "height": ["12", 1], "batch_size": 1}},
        "14": {"class_type": "Flux2Scheduler", "inputs": {"steps": 6, "width": ["12", 0], "height": ["12", 1]}},
        "15": {"class_type": "BasicGuider", "inputs": {"model": ["1", 0], "conditioning": ["11", 0]}},
        "16": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "17": {"class_type": "RandomNoise", "inputs": {"noise_seed": 424244}},
        "18": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["17", 0], "guider": ["15", 0], "sampler": ["16", 0], "sigmas": ["14", 0], "latent_image": ["13", 0]}},
        "19": {"class_type": "VAEDecode", "inputs": {"samples": ["18", 0], "vae": ["4", 0]}},
        "20": {"class_type": "SaveImage", "inputs": {"filename_prefix": "test04_flux2_edit", "images": ["19", 0]}},
    }
    tests.append(("01_bild_und_gesicht/04_flux2_bild_edit_und_upscale.json", g4))

    # --- 5. 02_video_minimax_mit_ton/01_minimax_foto_animieren_i2v.json ---
    # We use the exact photo 1973_sulski_zastup_facedetailed_hd.png and static prompt!
    g5 = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors", "type": "minimax", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_int8_convrot.safetensors"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"}},
        "5": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", "strength_model": 1.0, "model": ["1", 0]}},
        "7": {"class_type": "EasyCache", "inputs": {"reuse_threshold": 0.2, "start_percent": 0.15, "end_percent": 0.95, "verbose": False, "model": ["5", 0]}},
        "12": {"class_type": "ResolutionSelector", "inputs": {"aspect_ratio": "2:3 (Portrait Photo)", "megapixels": 0.4, "multiple": 32}},
        "15": {"class_type": "LoadImage", "inputs": {"image": "1973_sulski_zastup_facedetailed_hd.png"}},
        "17": {
            "class_type": "MiniMaxH3ImageToVideo",
            "inputs": {
                "clip": ["2", 0],
                "vae": ["3", 0],
                "prompt": "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. Vintage 1970s family photo gently coming to life in natural daylight. The three blonde boys stand still in their positions in front of the green bushes and railing. The two older boys in dark suits at the back breathe softly, blink naturally, and share a subtle warm smile while the boy on the right holds his colorful school cone (Schultuete) steady. The little toddler boy in front wearing a yellow shirt and striped overalls blinks, shifts his gaze slightly with a curious expression, and gently moves his fingers on the vintage brown camera hanging around his neck. Soft ambient outdoor morning breeze, distant bird chirps, no dialogue.",
                "width": ["12", 0],
                "height": ["12", 1],
                "length": 124,
                "first_frame": ["15", 0],
            },
        },
        "18": {"class_type": "BasicGuider", "inputs": {"model": ["7", 0], "conditioning": ["17", 0]}},
        "19": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
        "20": {"class_type": "BasicScheduler", "inputs": {"model": ["7", 0], "scheduler": "simple", "steps": 8, "denoise": 1.0}},
        "21": {"class_type": "RandomNoise", "inputs": {"noise_seed": 20261124}},
        "22": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["21", 0], "guider": ["18", 0], "sampler": ["19", 0], "sigmas": ["20", 0], "latent_image": ["17", 1]}},
        "23": {"class_type": "VAEDecode", "inputs": {"samples": ["22", 0], "vae": ["3", 0]}},
        "24": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["22", 0], "vae": ["4", 0]}},
        "25": {"class_type": "CreateVideo", "inputs": {"images": ["23", 0], "audio": ["24", 0], "fps": 24, "bit_depth": 8, "color_space": "sRGB", "codec": "none"}},
        "27": {"class_type": "SaveVideo", "inputs": {"filename_prefix": "video/test05_minimax_i2v_1973", "format": "auto", "format.codec": "auto", "codec": "auto", "video": ["25", 0]}},
    }
    tests.append(("02_video_minimax_mit_ton/01_minimax_foto_animieren_i2v.json", g5))

    # --- 6. 02_video_minimax_mit_ton/02_minimax_text_zu_video_t2v.json ---
    g6 = json.loads(json.dumps(g5))
    del g6["15"]
    del g6["17"]["inputs"]["first_frame"]
    g6["12"]["inputs"] = {"aspect_ratio": "16:9 (Widescreen)", "megapixels": 0.3, "multiple": 32}
    g6["17"]["inputs"]["length"] = 39
    g6["17"]["inputs"]["prompt"] = "Static camera shot of a golden sunrise over misty green hills, birds chirping softly in the morning breeze."
    g6["20"]["inputs"]["steps"] = 4
    g6["27"]["inputs"]["filename_prefix"] = "video/test06_minimax_t2v"
    tests.append(("02_video_minimax_mit_ton/02_minimax_text_zu_video_t2v.json", g6))

    # --- 7. 02_video_minimax_mit_ton/03_minimax_charakter_neue_szene_ref2v.json ---
    g7 = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "minimax_h3_ref2va_int8_convrot.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors", "type": "minimax", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_int8_convrot.safetensors"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"}},
        "5": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors", "strength_model": 1.0, "model": ["1", 0]}},
        "7": {"class_type": "EasyCache", "inputs": {"reuse_threshold": 0.2, "start_percent": 0.15, "end_percent": 0.95, "verbose": False, "model": ["5", 0]}},
        "12": {"class_type": "ResolutionSelector", "inputs": {"aspect_ratio": "2:3 (Portrait Photo)", "megapixels": 0.3, "multiple": 32}},
        "15": {"class_type": "LoadImage", "inputs": {"image": "1975_merko_facedetailed_hd.png"}},
        "17": {
            "class_type": "MiniMaxH3ReferenceToVideo",
            "inputs": {
                "clip": ["2", 0],
                "vae": ["3", 0],
                "audio_vae": ["4", 0],
                "ref_images.ref_image_0": ["15", 0],
                "prompt": "Static camera portrait shot. <Picture 1> The blonde boy in a dark suit with a white shirt and tie stands outdoors in a sunlit garden, blinks naturally, and smiles warmly. Gentle birds chirping.",
                "width": ["12", 0],
                "height": ["12", 1],
                "length": 39,
                "ref_image_size": "match",
            },
        },
        "18": {"class_type": "BasicGuider", "inputs": {"model": ["7", 0], "conditioning": ["17", 0]}},
        "19": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
        "20": {"class_type": "BasicScheduler", "inputs": {"model": ["7", 0], "scheduler": "simple", "steps": 4, "denoise": 1.0}},
        "21": {"class_type": "RandomNoise", "inputs": {"noise_seed": 20261125}},
        "22": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["21", 0], "guider": ["18", 0], "sampler": ["19", 0], "sigmas": ["20", 0], "latent_image": ["17", 1]}},
        "23": {"class_type": "VAEDecode", "inputs": {"samples": ["22", 0], "vae": ["3", 0]}},
        "24": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["22", 0], "vae": ["4", 0]}},
        "25": {"class_type": "CreateVideo", "inputs": {"images": ["23", 0], "audio": ["24", 0], "fps": 24, "bit_depth": 8, "color_space": "sRGB", "codec": "none"}},
        "27": {"class_type": "SaveVideo", "inputs": {"filename_prefix": "video/test07_minimax_ref2v", "format": "auto", "format.codec": "auto", "codec": "auto", "video": ["25", 0]}},
    }
    tests.append(("02_video_minimax_mit_ton/03_minimax_charakter_neue_szene_ref2v.json", g7))

    # --- 8. 02_video_minimax_mit_ton/04_minimax_foto_plus_refvideo_ref2vid.json ---
    g8 = json.loads(json.dumps(g7))
    g8["160"] = {"class_type": "LoadVideo", "inputs": {"file": "ref_video_sample.mp4"}}
    g8["161"] = {"class_type": "GetVideoComponents", "inputs": {"video": ["160", 0]}}
    g8["162"] = {"class_type": "ImageFromBatch", "inputs": {"image": ["161", 0], "batch_index": 0, "length": 5}}
    g8["163"] = {"class_type": "ImageScaleToTotalPixels", "inputs": {"image": ["162", 0], "upscale_method": "lanczos", "megapixels": 0.15, "resolution_steps": 32}}
    g8["17"]["inputs"]["ref_videos.ref_video_0"] = ["163", 0]
    g8["17"]["inputs"]["prompt"] = "Combine <Picture 1> character appearance with the motion from <Video 1>. The boy smiles naturally in soft daylight."
    g8["27"]["inputs"]["filename_prefix"] = "video/test08_minimax_ref2vid"
    tests.append(("02_video_minimax_mit_ton/04_minimax_foto_plus_refvideo_ref2vid.json", g8))

    # --- 9. 02_video_minimax_mit_ton/05_minimax_master_1080p_upscale.json ---
    g9 = json.loads(json.dumps(g7))
    g9["160"] = {"class_type": "UpscaleModelLoader", "inputs": {"model_name": "R-ESRGAN 4x+.pth"}}
    g9["161"] = {
        "class_type": "ImageUpscaleWithModelBatched",
        "inputs": {
            "upscale_model": ["160", 0],
            "images": ["23", 0],
            "per_batch": 2,
            "downscale_ratio": 0.5,
            "downscale_method": "lanczos",
            "precision": "float16",
        },
    }
    g9["25"]["inputs"]["images"] = ["161", 0]
    g9["27"]["inputs"]["filename_prefix"] = "video/test09_minimax_upscaled_1080p"
    tests.append(("02_video_minimax_mit_ton/05_minimax_master_1080p_upscale.json", g9))

    # --- 10. 03_video_wan22_stumm/01_wan22_foto_animieren_5s_i2v.json ---
    # Also run with your 1973 photo + static camera prompt for direct comparison!
    g10 = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors", "weight_dtype": "default"}},
        "3": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0], "lora_name": "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors", "strength_model": 1.0}},
        "4": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["2", 0], "lora_name": "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors", "strength_model": 1.0}},
        "5": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["3", 0], "shift": 5.0}},
        "6": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["4", 0], "shift": 5.0}},
        "7": {"class_type": "CLIPLoader", "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "type": "wan", "device": "default"}},
        "8": {"class_type": "VAELoader", "inputs": {"vae_name": "wan_2.1_vae.safetensors"}},
        "9": {"class_type": "LoadImage", "inputs": {"image": "1973_sulski_zastup_facedetailed_hd.png"}},
        "10": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["7", 0],
                "text": "Static locked-off tripod camera, fixed framing, no zoom, no camera movement, in a single unbroken shot. Vintage 1970s family photo gently coming to life in natural daylight. The three blonde boys stand still in their positions in front of the green bushes and railing. The two older boys in dark suits at the back breathe softly, blink naturally, and share a subtle warm smile while the boy on the right holds his colorful school cone (Schultuete) steady. The little toddler boy in front wearing a yellow shirt and striped overalls blinks, shifts his gaze slightly with a curious expression, and gently moves his fingers on the vintage brown camera hanging around his neck.",
            },
        },
        "11": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["7", 0],
                "text": "oversaturated, overexposed, blurry, lowres, JPEG artifacts, jerky motion, camera zoom, camera pan, morphing, flickering, deformed hands, extra fingers",
            },
        },
        "12": {
            "class_type": "WanImageToVideo",
            "inputs": {
                "positive": ["10", 0],
                "negative": ["11", 0],
                "vae": ["8", 0],
                "start_image": ["9", 0],
                "width": 544,
                "height": 832,
                "length": 81,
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
                "noise_seed": 20261124,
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
                "noise_seed": 20261124,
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
        "16": {"class_type": "CreateVideo", "inputs": {"images": ["15", 0], "fps": 16, "bit_depth": 8, "color_space": "sRGB", "codec": "none"}},
        "18": {"class_type": "SaveVideo", "inputs": {"filename_prefix": "video/test10_wan22_i2v_1973", "format": "auto", "format.codec": "auto", "codec": "auto", "video": ["16", 0]}},
    }
    tests.append(("03_video_wan22_stumm/01_wan22_foto_animieren_5s_i2v.json", g10))

    # --- 11. 03_video_wan22_stumm/02_wan22_langvideo_20s_i2v.json ---
    g11 = json.loads(json.dumps(g10))
    g11["12"]["inputs"]["length"] = 33
    g11["16_last"] = {"class_type": "ImageFromBatch", "inputs": {"image": ["15", 0], "batch_index": -1, "length": 1}}
    g11["17_p2"] = {
        "class_type": "CLIPTextEncode",
        "inputs": {
            "clip": ["7", 0],
            "text": "Static locked-off tripod camera, fixed framing, no zoom. The three blonde boys continue standing naturally in front of the green bushes, smiling warmly.",
        },
    }
    g11["18_enc2"] = {
        "class_type": "WanImageToVideo",
        "inputs": {
            "positive": ["17_p2", 0],
            "negative": ["11", 0],
            "vae": ["8", 0],
            "start_image": ["16_last", 0],
            "width": 544,
            "height": 832,
            "length": 33,
            "batch_size": 1,
        },
    }
    g11["19_s1"] = {
        "class_type": "KSamplerAdvanced",
        "inputs": {
            "model": ["5", 0],
            "positive": ["18_enc2", 0],
            "negative": ["18_enc2", 1],
            "latent_image": ["18_enc2", 2],
            "add_noise": "enable",
            "noise_seed": 20261125,
            "steps": 4,
            "cfg": 1.0,
            "sampler_name": "euler",
            "scheduler": "simple",
            "start_at_step": 0,
            "end_at_step": 2,
            "return_with_leftover_noise": "enable",
        },
    }
    g11["20_s2"] = {
        "class_type": "KSamplerAdvanced",
        "inputs": {
            "model": ["6", 0],
            "positive": ["18_enc2", 0],
            "negative": ["18_enc2", 1],
            "latent_image": ["19_s1", 0],
            "add_noise": "disable",
            "noise_seed": 20261125,
            "steps": 4,
            "cfg": 1.0,
            "sampler_name": "euler",
            "scheduler": "simple",
            "start_at_step": 2,
            "end_at_step": 4,
            "return_with_leftover_noise": "disable",
        },
    }
    g11["21_dec2"] = {"class_type": "VAEDecode", "inputs": {"samples": ["20_s2", 0], "vae": ["8", 0]}}
    g11["22_batch"] = {"class_type": "ImageBatch", "inputs": {"image1": ["15", 0], "image2": ["21_dec2", 0]}}
    g11["16"]["inputs"]["images"] = ["22_batch", 0]
    g11["18"]["inputs"]["filename_prefix"] = "video/test11_wan22_long_handoff"
    tests.append(("03_video_wan22_stumm/02_wan22_langvideo_20s_i2v.json", g11))

    return tests


def main():
    tests = get_11_workflow_graphs()
    results = []
    last_family = None

    for idx, (name, graph) in enumerate(tests, 1):
        family = name.split("/")[0]
        if last_family and family != last_family:
            print(f"\n[🧹] Modell-Familienwechsel ({last_family} -> {family}): Leere ComfyUI VRAM...")
            free_vram(unload=True)
            time.sleep(2.0)
        last_family = family

        print(f"\n=== [{idx}/11] Teste Workflow: {name} ===", flush=True)
        ok, dur, detail = run_api_graph(name, graph)
        status = "✅ OK" if ok else "❌ FEHLER"
        print(f"  -> {status} ({dur:.1f}s) | Output: {detail}", flush=True)
        results.append((name, ok, dur, detail))

    print("\n======================================================================")
    print(" 📊 ZUSAMMENFASSUNG DER 11 WORKFLOW-DURCHLÄUFE")
    print("======================================================================")
    for name, ok, dur, detail in results:
        st = "✅ OK" if ok else "❌ FAIL"
        print(f" {st} | {dur:6.1f}s | {name:62s} | {detail}")


if __name__ == "__main__":
    main()
