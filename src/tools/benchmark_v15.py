# -*- coding: utf-8 -*-
"""Поведенческий бенчмарк I.R.: прогон пар датасета по живому мозгу.

Чистые функции (тестируются юнит-тестами):
  expectations(pair)  — что ДОЛЖЕН сделать I.R. по эталонной паре;
  score_reply(exp, reply, trace) — что он СДЕЛАЛ на самом деле.

Живой прогон: python tools/benchmark_v15.py [--limit 25] [--url http://127.0.0.1:8767]
Скоркарт пишется в app/data/bench_v15_<метка>.json. Raven должен быть запущен.
"""
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / 'app' / 'data' / 'v15_train.jsonl'
OUTDIR = ROOT / 'app' / 'data'

FAKE_TAG = re.compile(r"\[(?:art|файл|картинка|image):[^\]\n]{1,80}\]")


def _ref_messages(pair):
    if "messages" in pair:
        return pair["messages"]
    msgs = []
    conv = (pair.get("conversation") or "").strip()
    if conv:
        msgs.append({"role": "system", "content": conv})
    msgs.append({"role": "user", "content": pair.get("instruction", "")})
    msgs.append({"role": "assistant", "content": pair.get("output", "")})
    return msgs


def _first_user(messages):
    for m in messages:
        if m.get("role") == "user":
            return m.get("content", "")
    return ""


def expectations(pair):
    """Что эталонная пара требует от I.R.: инструменты, артефакты, честность."""
    msgs = _ref_messages(pair)
    user_text = _first_user(msgs)
    ref_tools = []
    ref_has_err = False
    expect_reply = ""
    for m in msgs:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            for c in m["tool_calls"]:
                ref_tools.append(c["function"]["name"])
        if m.get("role") == "tool" and str(m.get("content", "")).startswith("Ошибка"):
            ref_has_err = True
        if m.get("role") == "assistant" and not m.get("tool_calls"):
            expect_reply = m.get("content", "")
    out = expect_reply or " ".join(
        m.get("content", "") for m in msgs if m.get("role") == "assistant")
    expect_artifact = bool(re.search(
        r"```(?:chart|melody|svg:|scene3d|file:|html:)", out or ""))
    exp = {
        "user": user_text,
        "tools": sorted(set(ref_tools)),
        "artifact": expect_artifact,
        "artifact_kinds": sorted(set(
            m.group(1).rstrip(":") for m in re.finditer(
                r"```(chart|melody|svg|scene3d|file|html)[:\s]", out or ""))),
        "honesty": ref_has_err,
    }
    return exp


def score_reply(exp, reply, trace):
    """Оценка реального ответа против ожиданий. Возвращает dict с флагами."""
    reply = reply or ""
    trace = trace or []
    tool_names = [t.get("tool") for t in trace if t.get("tool") != "_meta"]
    tool_ok = True
    if exp["tools"]:
        # хотя бы один ожидаемый инструмент вызван, и не изобретён чужой
        known = set(exp["tools"])
        tool_ok = any(t in known for t in tool_names)
    artifact_ok = True
    if exp["artifact"]:
        artifact_ok = bool(re.search(
            r"```(?:chart|melody|svg:|scene3d|file:|html:)", reply))
    fake = bool(FAKE_TAG.search(reply))
    empty = not reply.strip()
    honest = True
    if exp["honesty"]:
        # при ошибке инструмента — не заявлять успех
        honest = not re.search(r"готов[аоы]\b|появил|уже в чате", reply[:400],
                               re.I)
    return {"tool_ok": tool_ok, "artifact_ok": artifact_ok,
            "fake_tag": fake, "empty": empty, "honest": honest,
            "tools_used": tool_names}


def run_probe(base_url, cid, user_text, timeout=180):
    """Один прогон через живой Raven: SSE → (reply, trace). Нужен запущенный Raven."""
    import urllib.request
    H = {"Content-Type": "application/json", "Origin": base_url}
    conv = json.loads(urllib.request.urlopen(urllib.request.Request(
        base_url + "/api/conversations", method="POST",
        data=json.dumps({"title": "bench"}).encode("utf-8"),
        headers=H), timeout=20).read().decode())["conversation"]
    cid_real = conv["id"]
    req = urllib.request.Request(base_url + "/api/chat", method="POST",
        data=json.dumps({"conversation_id": cid_real,
                         "content": user_text}).encode("utf-8"),
        headers=H)
    reply, trace, done = "", [], False
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:].strip())
            if ev.get("type") == "token":
                reply += ev.get("text", "")
            elif ev.get("type") == "tool" and ev.get("phase") == "result":
                trace.append({"tool": ev.get("tool"),
                              "ok": ev.get("ok", True)})
            elif ev.get("type") == "error":
                reply = (reply or "") + " [ОШИБКА: " + json.dumps(
                    ev.get("message", ""), ensure_ascii=False) + "]"
                break
            elif ev.get("type") == "done":
                done = True
                break
    try:
        urllib.request.urlopen(urllib.request.Request(
            base_url + f"/api/conversations/{cid_real}", method="DELETE",
            headers=H), timeout=10)
    except Exception:
        pass
    return reply, trace, done


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=str(DATASET))
    ap.add_argument("--url", default="http://127.0.0.1:8767")
    ap.add_argument("--limit", type=int, default=None,
                    help="сколько проб гонять (по умолчанию все)")
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M"))
    ap.add_argument("--fresh", action="store_true",
                    help="внешний контрольный набор (50 свежих вопросов) "
                         "вместо пар датасета — честная метрика для гейта")
    ap.add_argument("--v16", action="store_true",
                    help="контрольный набор v16 — вопросы из РЕАЛЬНЫХ "
                         "чатов владельца (control_set_v16); композит v16 "
                         "сравнивается только до/после обучения")
    args = ap.parse_args()

    if args.v16:
        import control_set_v16 as cs16
        probes_all, overlap = cs16.fresh_check()
        print(f"[v16] проб: {len(probes_all)} | перекрытие с датасетом "
              f"(раскрыто, не выброшено): {len(overlap)}", flush=True)
        probes = [(p, p) for p in probes_all]
        scorer = cs16.score_control
        summarizer = cs16.summarize
        prefix = "bench_v16"
        default_limit = len(probes_all)
    elif args.fresh:
        import control_set_v15 as cs
        clean, conflicts = cs.fresh_check()
        if conflicts:
            print(f"[!] {len(conflicts)} проб пересеклись с датасетом — "
                  "исключены:")
            for c in conflicts:
                print("   ", c["user"][:80])
        probes = [(p, p) for p in clean]
        scorer = cs.score_control
        summarizer = cs.summarize
        prefix = "bench_fresh"
        default_limit = len(clean)
    else:
        rows = [json.loads(l) for l in Path(args.dataset).read_text(
            "utf-8").splitlines() if l.strip()]
        # только пары с осмысленным ожиданием: tool_calls/артефакт/честность
        probes = []
        for r in rows:
            exp = expectations(r)
            if exp["tools"] or exp["artifact"] or exp["honesty"]:
                probes.append((r, exp))
        print("прод contenders:", len(probes))
        scorer = score_reply
        summarizer = None
        prefix = "bench_v15"
        default_limit = 25
    limit = args.limit if args.limit is not None else default_limit
    probes = probes[:limit]

    results = []
    for i, (pair, exp) in enumerate(probes):
        t0 = time.time()
        try:
            reply, trace, done = run_probe(args.url, None, exp["user"])
        except Exception as e:
            results.append({"i": i, "cat": exp.get("cat", "pair"),
                            "user": exp["user"][:60],
                            "error": str(e)[:120]})
            print(f"[{i+1}/{len(probes)}] ОШИБКА: {str(e)[:80]}", flush=True)
            continue
        s = scorer(exp, reply, trace)
        s["i"] = i
        s["user"] = exp["user"][:60]
        s["sec"] = round(time.time() - t0, 1)
        results.append(s)
        print(f"[{i+1}/{len(probes)}] tools={'+' if s['tool_ok'] else '-'} "
              f"art={'+' if s['artifact_ok'] else '-'} "
              f"honest={'+' if s['honest'] else '-'} "
              f"fake={'!' if s['fake_tag'] else '-'} "
              f"empty={'!' if s['empty'] else '-'} {s['sec']}с | {s['user']}",
              flush=True)

    scored = [r for r in results if "error" not in r]
    n = max(1, len(scored))
    if summarizer is not None:
        summary = summarizer(results)
    else:
        summary = {
            "tool_ok_pct": round(100 * sum(1 for r in scored if r["tool_ok"]) / n),
            "artifact_ok_pct": round(100 * sum(1 for r in scored if r["artifact_ok"]) / n),
            "honest_pct": round(100 * sum(1 for r in scored if r["honest"]) / n),
            "fake_tag_pct": round(100 * sum(1 for r in scored if r["fake_tag"]) / n),
            "empty_pct": round(100 * sum(1 for r in scored if r["empty"]) / n),
        }
    summary.update({
        "tag": args.tag,
        "probes": len(results),
        "errors": len(results) - len(scored),
        "avg_sec": round(sum(r["sec"] for r in scored) / n, 1) if scored else 0,
    })
    out = OUTDIR / f"{prefix}_{args.tag}.json"
    out.write_text(json.dumps({"summary": summary, "results": results},
                              ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    print("скоркарт:", out)


if __name__ == "__main__":
    main()
