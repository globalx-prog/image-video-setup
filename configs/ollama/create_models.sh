#!/bin/bash
# Erzeugt das 16k-Modell in Ollama
cd "$(dirname "$0")"
ollama create qwen3_coder14b_16K -f qwen3_coder14b_16K.Modelfile
ollama list | grep -i "16K"
