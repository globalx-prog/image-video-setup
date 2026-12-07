#!/usr/bin/env python3
"""
Führt alle 11 kuratierten Workflows direkt in-process über ComfyUIs internen
PromptExecutor auf der AMD Radeon PRO W7800 aus!
"""
import asyncio
import gc
import json
import os
import sys
import time
from pathlib import Path

COMFY_DIR = Path("/home/clemi/Projekte/LLM/image-video-setup/ComfyUI")
os.chdir(str(COMFY_DIR))

# Put ComfyUI first on sys.path so ReActor finds custom_nodes/comfyui-reactor-node/scripts
sys.path.insert(0, str(COMFY_DIR / "custom_nodes" / "comfyui-reactor-node"))
sys.path.insert(0, str(COMFY_DIR))

import importlib.util
spec = importlib.util.spec_from_file_location(
    "verify_all_11_workflows",
    str(COMFY_DIR.parent / "scripts" / "verify_all_11_workflows.py"),
)
vmod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vmod)
get_11_workflow_graphs = vmod.get_11_workflow_graphs


def run_all_inprocess():
    from app.assets.manager import default_asset_manager
    import nodes
    import execution
    import server
    import comfy.model_management as mm
    import hook_breaker_ac10a0

    print("[⚙️] Initialisiere ComfyUI Server-Instanz, Custom Nodes & PromptExecutor...", flush=True)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    asset_manager = default_asset_manager()
    prompt_server = server.PromptServer(loop, asset_manager)

    hook_breaker_ac10a0.save_functions()
    loop.run_until_complete(nodes.init_extra_nodes(init_custom_nodes=True, init_api_nodes=False))
    hook_breaker_ac10a0.restore_functions()

    executor = execution.PromptExecutor(
        prompt_server,
        cache_type=execution.CacheType.CLASSIC,
        cache_args={"lru": 0, "ram": 4.0, "ram_inactive": 16.0},
        asset_manager=asset_manager,
    )

    tests = get_11_workflow_graphs()
    for name, g in tests:
        if "01_minimax_foto_animieren_i2v" in name:
            g["17"]["inputs"]["length"] = 39
        elif "01_wan22_foto_animieren_5s_i2v" in name:
            g["12"]["inputs"]["length"] = 17
        elif "02_wan22_langvideo_20s_i2v" in name:
            g["12"]["inputs"]["length"] = 17
            g["18_enc2"]["inputs"]["length"] = 17

    only_indices = {int(x) for x in sys.argv[1:]} if len(sys.argv) > 1 else None
    results = []
    last_family = None

    for idx, (name, graph) in enumerate(tests, 1):
        if only_indices and idx not in only_indices:
            continue
        family = name.split("/")[0]
        if last_family and family != last_family:
            print(f"\n[🧹] Modell-Familienwechsel ({last_family} -> {family}): Entlade gecachte Modelle & leere VRAM...", flush=True)
            mm.unload_all_models()
            gc.collect()
            mm.soft_empty_cache()
        last_family = family

        print(f"\n=== [{idx}/11] Führe Workflow aus: {name} ===", flush=True)
        t0 = time.time()
        valid = (
            loop.run_until_complete(execution.validate_prompt(str(idx), graph, None))
            if asyncio.iscoroutinefunction(execution.validate_prompt)
            else execution.validate_prompt(str(idx), graph, None)
        )
        if not valid[0]:
            dur = time.time() - t0
            print(f"  -> ❌ Validierungsfehler: {valid[1]} | {valid[3]}", flush=True)
            results.append((name, False, dur, str(valid[1])))
            continue

        prompt_id = f"test_wf_{idx:02d}"
        executor.execute(graph, prompt_id, {}, valid[2])
        dur = time.time() - t0
        ok = executor.success
        out_files = []
        for nid, nout in executor.history_result.get("outputs", {}).items():
            for k in ("images", "videos", "gifs"):
                for f in nout.get(k, []):
                    out_files.append(f.get("filename", ""))
        detail = ", ".join(out_files) if out_files else "Executed OK"
        status = "✅ OK" if ok else f"❌ FEHLER ({executor.status_messages})"
        print(f"  -> {status} ({dur:.1f}s) | Output: {detail}", flush=True)
        results.append((name, ok, dur, detail))

    mm.unload_all_models()
    mm.soft_empty_cache()

    print("\n======================================================================")
    print(" 📊 ZUSAMMENFASSUNG DER 11 WORKFLOW-DURCHLÄUFE")
    print("======================================================================")
    for name, ok, dur, detail in results:
        st = "✅ OK" if ok else "❌ FAIL"
        print(f" {st} | {dur:6.1f}s | {name:62s} | {detail}")


if __name__ == "__main__":
    run_all_inprocess()
