#!/usr/bin/env bash
set -euo pipefail
cd /home/clemi/Projekte/LLM/image-video-setup
exec ./comfy_env/bin/python scripts/folder_video_ui.py "$@"
