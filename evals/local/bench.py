#!/usr/bin/env python3
"""Score the search with another re-ranker model or ONNX Runtime provider on your computer.

    uv run python evals/local/bench.py --model 32m --int8 --label my-pc
    uv run python evals/local/bench.py --model 150m --sets holdout --label my-pc

Nothing in the search code is changed. Run evals/fetch.py first. One JSON file per run goes to
evals/local/results/<label>/. For a GPU provider see evals/local/README.md.
"""
import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.dont_write_bytecode = True

MODELS = {"32m": ("cross-encoder/ettin-reranker-32m-v1", "b33e5ceb5110773ea9cf5e00c9bedc83a8c2afdd"),
          "150m": ("cross-encoder/ettin-reranker-150m-v1", "025501c4e0f9bbeb4c5b198318e0089ff061cc14")}
PROVIDERS = {"cpu": "CPUExecutionProvider", "dml": "DmlExecutionProvider",
             "cuda": "CUDAExecutionProvider", "coreml": "CoreMLExecutionProvider"}


def out(*command):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def hardware():
    """CPU, RAM, OS and GPU names. No host or user names."""
    system = platform.system()
    if system == "Windows":
        def ask(script):
            return out("powershell", "-NoProfile", "-Command", script)
        cpu = ask("(Get-CimInstance Win32_Processor).Name")
        ram = ask("(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory")
        gpu = ask("(Get-CimInstance Win32_VideoController).Name").splitlines()
    elif system == "Darwin":
        cpu, ram, gpu = out("sysctl", "-n", "machdep.cpu.brand_string"), out("sysctl", "-n", "hw.memsize"), []
    else:
        info = Path("/proc/cpuinfo").read_text().splitlines()
        cpu = next((x.split(":", 1)[1] for x in info if x.startswith("model name")), platform.machine())
        ram = str(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
        gpu = [x.split(": ", 1)[-1] for x in out("lspci").splitlines() if "VGA" in x or "3D controller" in x]
    return {"os": f"{system} {platform.release()}", "cpu": cpu.strip(), "gpu": [x.strip() for x in gpu],
            "ram_gb": round(int(ram or 0) / 2**30, 1)}


def int8_file(cpu):
    """The quantized ONNX file that matches this processor."""
    if platform.machine().lower() in ("arm64", "aarch64"):
        return "onnx/model_qint8_arm64.onnx"
    flags = Path("/proc/cpuinfo")
    text = flags.read_text() if flags.exists() else ""
    vnni = "avx512_vnni" in text or any(x in cpu for x in ("Ryzen 9 7", "Ryzen 7 7", "Ryzen 5 7", "Ryzen AI", "Ryzen 9 9"))
    return "onnx/model_qint8_avx512_vnni.onnx" if vnni else "onnx/model_quint8_avx2.onnx"


def peak_ram_mb():
    if platform.system() == "Windows":
        text = out("powershell", "-NoProfile", "-Command", f"(Get-Process -Id {os.getpid()}).PeakWorkingSet64")
        return int(text or 0) // 2**20
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak // 2**20 if platform.system() == "Darwin" else peak // 1024


def save_run(folder, result):
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{result['name']}-{result['set']}"
    attempt = 1
    while True:
        path = folder / (stem + (f"-{attempt}" if attempt > 1 else "") + ".json")
        try:
            with path.open("x", encoding="utf-8") as output:
                json.dump(result, output, indent=1)
                output.write("\n")
            return path
        except FileExistsError:
            attempt += 1


def variant_name(model, provider, onnx):
    key = hashlib.sha256(onnx.encode()).hexdigest()[:12]
    precision = "-int8" if "int8" in onnx else ""
    return f"{model}-{provider}{precision}-{key}"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="32m", choices=MODELS)
    parser.add_argument("--provider", default="cpu", choices=PROVIDERS)
    parser.add_argument("--int8", action="store_true", help="use the quantized file for this processor (CPU)")
    parser.add_argument("--onnx", help="name another ONNX file in the model repository")
    parser.add_argument("--sets", nargs="+", default=["tune1", "tune2"], help="tune1 tune2, then holdout")
    parser.add_argument("--label", default="my-computer", help="folder name for your results")
    args = parser.parse_args()

    import onnxruntime
    from t3_semantic_search import rerank

    provider = PROVIDERS[args.provider]
    if provider not in onnxruntime.get_available_providers():
        sys.exit(f"{provider} is not in this environment; see evals/local/README.md")
    machine = hardware()
    onnx = args.onnx or (int8_file(machine["cpu"]) if args.int8 else "onnx/model.onnx")
    rerank.MODEL, rerank.REVISION = MODELS[args.model]

    rerank.onnx_file = lambda: onnx  # so a run measures the file it names, not the processor's default
    session = onnxruntime.InferenceSession

    used = []

    def create(path, options=None, providers=None, **kwargs):
        if args.provider == "dml":
            options.enable_mem_pattern = False
        wanted = [provider] if args.provider == "cpu" else [provider, "CPUExecutionProvider"]
        made = session(path, options, providers=wanted, **kwargs)
        used.extend(made.get_providers())
        return made

    onnxruntime.InferenceSession = create

    spent, score = [], rerank.Reranker.score

    def timed(self, query, passages):
        started = time.perf_counter()
        result = score(self, query, passages)
        spent.append((time.perf_counter() - started, len(passages)))
        return result

    rerank.Reranker.score = timed

    import run as evals  # evals/run.py
    from t3_semantic_search.engine import Engine

    engine = Engine()
    for name in args.sets:
        data = json.loads((HERE.parent / f"{name}.json").read_text(encoding="utf-8"))

        def search(item, query, wordings):
            pasted = item["target"].startswith("text:")
            paths = None if pasted else [str(evals.CORPORA / item["target"])]
            text = data["texts"][item["target"][5:]] if pasted else None
            return engine.search(query, paths, text, top_k=10, wordings=wordings)

        print(f"building indexes for {name}", flush=True)
        for item in {x["target"]: x for x in data["evals"]}.values():
            search(item, "warm up", None)  # keep index building out of the timings
        spent.clear()
        rows, times = [], []
        for item in data["evals"]:
            started = time.perf_counter()
            hits = search(item, item["query"], item.get("wordings"))
            times.append(time.perf_counter() - started)
            rank = next((i for i, hit in enumerate(hits, 1) if evals.is_correct(item, hit)), None)
            rows.append({"id": item["id"], "rank": rank})
            print(f"  {item['id']:12} rank {rank or '>10'}", flush=True)
        variant = variant_name(args.model, args.provider, onnx)
        result = {"name": variant, "set": name, "model": MODELS[args.model][0], "revision": MODELS[args.model][1],
                  "onnx_file": onnx, "onnxruntime": onnxruntime.__version__, "providers": sorted(set(used)),
                  "hardware": machine,
                  **{f"top{k}": sum(1 for r in rows if r["rank"] and r["rank"] <= k) for k in (1, 3, 5, 10)},
                  "n": len(rows), "median_search_s": round(statistics.median(times), 1),
                  "rerank_total_s": round(sum(s for s, _ in spent)), "passages": sum(n for _, n in spent),
                  "peak_ram_mb": peak_ram_mb(), "rows": rows}
        print("Saved", save_run(HERE / "results" / args.label, result), flush=True)
        print(f"{variant} {name}: top-1 {result['top1']}/{result['n']}, top-5 {result['top5']}/{result['n']}, "
              f"median search {result['median_search_s']} s", flush=True)


if __name__ == "__main__":
    main()
