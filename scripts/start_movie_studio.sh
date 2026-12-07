#!/usr/bin/env bash
set -euo pipefail
cd /home/clemi/Projekte/LLM/image-video-setup
exec ./comfy_env/bin/python scripts/movie_studio_ui.py "$@"
