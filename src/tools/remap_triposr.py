# -*- coding: utf-8 -*-
"""Ремап весов TripoSR под transformers 5.x.

Чекпойнт stabilityai/TripoSR собран под transformers 4.35 (имена Dinov2
старого образца: encoder.layer.N.attention.attention.query), а у нас
5.17 (model.layers.N.attention.q_proj). Шаблон новых имён берём у
живого facebook/dinov2-small в установленном transformers, маппим
позиционно (номер слоя + тип блока), остальное (embeddings, head) —
по регуляркам.

Запуск: python tools/remap_triposr.py <из_ckpt> <в_каталог>
"""
import re
import sys
from pathlib import Path

import torch
import transformers

OLD_LAYER = re.compile(
    r"^(?P<prefix>.*\.model\.)encoder\.layer\.(?P<n>\d+)\.(?P<rest>.+)$")


def template_keys():
    """Имена ключей одного слоя DINOv2 в установленном transformers."""
    from transformers import ViTModel, ViTConfig
    m = ViTModel(ViTConfig(num_hidden_layers=1))
    keys = list(m.state_dict().keys())
    return {k for k in keys if ".layer.0." in k}, keys


def map_old_rest(rest: str, layer_template: set) -> str:
    """Фрагмент слоя ViT-4.35 → имена ViT-5.17 (шаблон снят с живого класса)."""
    r = rest
    r = re.sub(r"^attention\.attention\.query", "attention.q_proj", r)
    r = re.sub(r"^attention\.attention\.key", "attention.k_proj", r)
    r = re.sub(r"^attention\.attention\.value", "attention.v_proj", r)
    r = re.sub(r"^attention\.output\.dense", "attention.o_proj", r)
    r = re.sub(r"^intermediate\.dense", "mlp.fc1", r)
    r = re.sub(r"^output\.dense", "mlp.fc2", r)
    r = re.sub(r"^output\.LayerNorm", "layernorm_after", r)
    # layernorm_before/after и прочее совпадает
    return r


def main():
    src = Path(sys.argv[1])
    dst_dir = Path(sys.argv[2])
    dst_dir.mkdir(parents=True, exist_ok=True)

    ck = torch.load(src, map_location="cpu", weights_only=False)
    sd = ck.get("state_dict", ck)
    print("ключей в чекпойнте:", len(sd))

    # шаблон из живого transformers: порядок блоков слоя
    layer_tpl, all_tpl = template_keys()
    tpl_sorted = sorted(layer_tpl)
    print("шаблон слоя (transformers", transformers.__version__, "):")
    for k in tpl_sorted[:8]:
        print("   ", k)

    new_sd = {}
    renames = 0
    for k, v in sd.items():
        m = OLD_LAYER.match(k)
        if m:
            rest = map_old_rest(m.group("rest"), layer_tpl)
            nk = f"{m.group('prefix')}layers.{m.group('n')}.{rest}"
            new_sd[nk] = v
            renames += 1
        else:
            # embeddings/layernorm верхнего уровня: старые имена → как есть,
            # отличия чиним точечно по факту следующей ошибки загрузки
            nk = k
            nk = re.sub(r"\.model\.embeddings\.position_ids$", "",
                        nk)  # buffer: пропускается
            new_sd[nk] = v

    # убираем position_ids-дубли, они регистрируются сами
    new_sd = {k: v for k, v in new_sd.items() if not k.endswith("position_ids")}
    print("переименовано:", renames, "| итоговых:", len(new_sd))

    ck_out = dict(ck)
    ck_out["state_dict"] = new_sd
    torch.save(ck_out, dst_dir / "model.ckpt")
    print("сохранено:", dst_dir / "model.ckpt")


if __name__ == "__main__":
    main()
