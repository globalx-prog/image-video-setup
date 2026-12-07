#!/usr/bin/env bash
# ==============================================================================
# 🧊 Hunyuan3D 2.1 Downloader für ComfyUI Core (AMD Radeon PRO W7800 48 GB)
# ==============================================================================
# Nutzt die native ComfyUI 0.38+ Core-Integration (comfy_extras/nodes_hunyuan3d.py)
# auf PyTorch 2.9.1+rocm6.4 — KEINE fehleranfälligen CUDA-C++-Extensions nötig!
#
# Lädt das offizielle Comfy-Org Repackaged All-in-One Checkpoint-Modell:
#   - hunyuan_3d_v2.1.safetensors -> ComfyUI/models/checkpoints/
# ==============================================================================
set -euo pipefail

COMFY_DIR="/home/clemi/Projekte/LLM/image-video-setup/ComfyUI"
CKPT_DIR="$COMFY_DIR/models/checkpoints"
WF_DIR="$COMFY_DIR/user/default/workflows/04_3d_hunyuan3d_glb"
MODEL_URL="https://huggingface.co/Comfy-Org/hunyuan3D_2.1_repackaged/resolve/main/hunyuan_3d_v2.1.safetensors"
TARGET_FILE="$CKPT_DIR/hunyuan_3d_v2.1.safetensors"

mkdir -p "$CKPT_DIR" "$WF_DIR"

echo "=================================================================="
echo " 🧊 Hunyuan3D 2.1 Setup für ComfyUI (ROCm 6.4 Nativ · W7800 48 GB)"
echo "=================================================================="
echo " Ziel: $TARGET_FILE"
echo " Quelle: $MODEL_URL"
echo ""

wget -c --show-progress -O "$TARGET_FILE" "$MODEL_URL"

echo ""
echo "✅ hunyuan_3d_v2.1.safetensors erfolgreich bereitgestellt!"
echo "👉 Öffne ComfyUI (http://127.0.0.1:8188) -> Workflows -> 04_3d_hunyuan3d_glb"
echo "👉 Fertige .glb-Modelle erscheinen automatisch im 3D-Hub (http://127.0.0.1:3005)!"
