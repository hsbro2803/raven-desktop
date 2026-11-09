# -*- coding: utf-8 -*-
"""Гейт качества дообучения I.R. (реинкарнация старого quality-gate).

Цикл: GGUF-кандидат → переключение живого Raven на него → прогон ВНЕШНЕГО
контрольного набора (50 свежих вопросов, benchmark_v15 --fresh) → сравнение
композитного балла с .best_eval → хуже = автоматический откат на прежний
GGUF. Боевому мозгу невозможно стать хуже.

Использование (Raven должен быть запущен):
  python tools/ft_gate.py --baseline                    # зафиксировать текущую модель как эталон
  python tools/ft_gate.py --candidate ..\\app\\models\\ir-v15b-q4_k_m.gguf
                                                        # прогнать кандидата через гейт

Отчёты: app/data/ft_gate_<tag>.json, эталон: app/data/ft_best.json.
"""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "app" / "data"
BEST = DATA / "ft_best.json"
OUTDIR = DATA
BENCH = Path(__file__).resolve().parent / "benchmark_v15.py"

TOLERANCE = 0.5     # композита: шум прогона, не регресс
READY_TIMEOUT = 900  # с: загрузка 8B GGUF в VRAM занимает минуты


def _get(url, path):
    with urllib.request.urlopen(url + path, timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _post(url, path, payload):
    req = urllib.request.Request(
        url + path, method="POST",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": url})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def wait_ready(base_url, want_file, timeout=READY_TIMEOUT):
    """Ждать model_state == ready И нужный файл модели."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            st = _get(base_url, "/api/status")
            if st.get("model_state") == "ready":
                if want_file and st.get("model_file") \
                        and Path(st["model_file"]).name != Path(want_file).name:
                    print(f"[!] активна {st.get('model_file')}, ждали "
                          f"{Path(want_file).name} — продолжаю ждать")
                else:
                    return True
        except Exception:
            pass
        time.sleep(5)
    return False


def run_fresh_bench(base_url, tag, limit=None):
    """Внешний контрольный прогон в подпроцессе → (summary, путь_отчёта)."""
    cmd = [sys.executable, str(BENCH), "--fresh", "--url", base_url,
           "--tag", tag]
    if limit:
        cmd += ["--limit", str(limit)]
    print("прогон контрольного набора:", " ".join(cmd), flush=True)
    rc = subprocess.run(cmd, cwd=str(BENCH.parent)).returncode
    out = OUTDIR / f"bench_fresh_{tag}.json"
    if rc != 0 or not out.exists():
        raise RuntimeError(f"бенчмарк упал (код {rc}), отчёта нет")
    return json.loads(out.read_text("utf-8"))["summary"], out


def switch_model(base_url, model_path):
    st = _get(base_url, "/api/status")
    if st.get("generating"):
        raise RuntimeError("мозг сейчас генерирует — дождись окончания")
    r = _post(base_url, "/api/settings",
              {"settings": {"model_path": str(model_path)}})
    return r


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8767")
    ap.add_argument("--candidate", default="",
                    help="GGUF кандидата (относительный путь от app/models "
                         "или полный); пусто вместе с --baseline = текущая")
    ap.add_argument("--baseline", action="store_true",
                    help="не сравнивать: зафиксировать результат как эталон")
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M"))
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    base = args.url.rstrip("/")

    st = _get(base, "/api/status")
    old_path = st.get("model_path") or ""
    old_name = st.get("model_file") or "(нет)"
    if st.get("model_state") != "ready":
        raise SystemExit(f"мозг не готов: {st.get('model_state')}")

    if args.baseline:
        print(f"базлайн: оцениваю текущую модель {old_name}")
        summary, out = run_fresh_bench(base, f"gate_{args.tag}", args.limit)
        BEST.write_text(json.dumps(
            {"composite": summary.get("composite", 0),
             "summary": summary, "model": old_path or old_name,
             "tag": args.tag, "date": time.strftime("%Y-%m-%d %H:%M")},
            ensure_ascii=False, indent=1), "utf-8")
        print(json.dumps(summary, ensure_ascii=False))
        print(f"ЭТАЛОН ЗАФИКСИРОВАН: {summary.get('composite')} · "
              f"модель {old_name} · {BEST}")
        return

    if not args.candidate:
        raise SystemExit("нужен --candidate <gguf> или --baseline")
    cand = Path(args.candidate)
    if not cand.is_absolute():
        cand = ROOT / "app" / "models" / cand
    if not cand.exists():
        raise SystemExit(f"кандидат не найден: {cand}")
    if old_path and Path(old_path).resolve() == cand.resolve():
        raise SystemExit("кандидат уже активен — прогони --baseline для него")

    report = {"tag": args.tag, "candidate": cand.name, "old": old_name,
              "date": time.strftime("%Y-%m-%d %H:%M")}
    print(f"гейт: {old_name} → {cand.name}")

    # 1. переключиться на кандидата
    try:
        switch_model(base, cand)
    except Exception as e:
        raise SystemExit(f"переключение не удалось: {e}")
    if not wait_ready(base, cand.name):
        print("[!] кандидат не стал ready — откат")
        switch_model(base, old_path)
        wait_ready(base, old_path)
        raise SystemExit("ОТКАТ: кандидат не поднялся")

    # 2. внешний контрольный прогон
    verdict, summary, bench_out = "ERROR", {}, None
    try:
        summary, bench_out = run_fresh_bench(base, f"gate_{args.tag}",
                                             args.limit)
        new_score = summary.get("composite", 0)
        best = (json.loads(BEST.read_text("utf-8"))
                if BEST.exists() else None)
        best_score = best["composite"] if best else 0.0
        report["new"] = {"composite": new_score, "summary": summary}
        report["best"] = {"composite": best_score,
                          "model": best.get("model") if best else None,
                          "tag": best.get("tag") if best else None}
        if best is None:
            verdict = "ACCEPT (первый эталон)"
            BEST.write_text(json.dumps(
                {"composite": new_score, "summary": summary,
                 "model": str(cand), "tag": args.tag,
                 "date": time.strftime("%Y-%m-%d %H:%M")},
                ensure_ascii=False, indent=1), "utf-8")
        elif new_score >= best_score - TOLERANCE:
            verdict = f"ACCEPT ({new_score} ≥ {best_score} − {TOLERANCE})"
            BEST.write_text(json.dumps(
                {"composite": new_score, "summary": summary,
                 "model": str(cand), "tag": args.tag,
                 "date": time.strftime("%Y-%m-%d %H:%M")},
                ensure_ascii=False, indent=1), "utf-8")
        else:
            verdict = f"ROLLBACK ({new_score} < {best_score} − {TOLERANCE})"
    except Exception as e:
        report["error"] = str(e)[:300]
        verdict = f"ROLLBACK (прогон упал: {str(e)[:120]})"

    # 3. вердикт
    print(json.dumps(summary, ensure_ascii=False))
    if verdict.startswith("ROLLBACK"):
        print("откатываю на", old_name, flush=True)
        try:
            switch_model(base, old_path)
            ok = wait_ready(base, old_path)
            print("восстановлен:", old_name, "ready" if ok else "(не ready!)")
            report["rolled_back_to"] = old_name
        except Exception as e:
            report["rollback_error"] = str(e)[:200]
            print("[!] откат упал:", e)
    else:
        report["kept"] = cand.name
    report["verdict"] = verdict
    out = OUTDIR / f"ft_gate_{args.tag}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    print("ВЕРДИКТ:", verdict)
    print("отчёт:", out)


if __name__ == "__main__":
    main()
