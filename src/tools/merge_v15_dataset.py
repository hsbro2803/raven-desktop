# -*- coding: utf-8 -*-
"""Слияние датасетов для V15: основной (v14_dataset.jsonl) + кураторский
(v15_curated.jsonl) → один файл без дубликатов инструкций.

Запуск: python tools/merge_v15_dataset.py [out]
По умолчанию: app/data/v15_train.jsonl — его и подавать в
train_v14_qlora.py --dataset.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / 'app' / 'data' / 'v14_dataset.jsonl'
CURATED = ROOT / 'app' / 'data' / 'v15_curated.jsonl'
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else \
    ROOT / 'app' / 'data' / 'v15_train.jsonl'


def key(row):
    return (row.get('instruction')
            or row.get('messages', [{}])[0].get('content', '')
            or json.dumps(row.get('messages', []),
                          ensure_ascii=False)[:150])


seen = set()
total = 0
with open(OUT, 'w', encoding='utf-8') as f:
    for path in (MAIN, CURATED):
        if not path.is_file():
            continue
        for line in path.read_text('utf-8').splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            k = key(row)
            if k in seen:
                continue
            seen.add(k)
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
            total += 1
print('итог в', str(OUT) + ':', total, 'пар (дубликаты отброшены)')
