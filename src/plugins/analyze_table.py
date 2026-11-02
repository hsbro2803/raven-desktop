# -*- coding: utf-8 -*-
"""
Плагин analyze_table: статистический разбор таблицы (CSV/TSV/XLSX) через pandas.

Что возвращает: размер и дубликаты, колонки с типами и пропусками,
описательная статистика чисел, топ-значения категорий, сильные корреляции
и первые строки. I.R. пересказывает это и может построить chart-артефакт
из готовых чисел.

Путь проверяется через tools_def.check_path — те же разрешённые папки,
что и у read_file. Требует pandas (и openpyxl для Excel) в бандле.
"""
import tools_def

TOOL = {
    "name": "analyze_table",
    "description": (
        "Статистический анализ таблицы CSV/TSV/XLSX: размер, дубликаты, "
        "колонки с типами и пропусками, описательная статистика числовых "
        "колонок (среднее/мин/макс/квартили), топ-значения категорий, "
        "сильные корреляции, первые строки. Аргументы: путь к файлу "
        "(обязательно), лимит колонок в отчёте. Для «посчитай по этой "
        "таблице», «что тут по статистике», «какие колонки»."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "path": {"type": "string",
                     "description": "Путь к файлу CSV/TSV/XLSX"},
            "max_columns": {"type": "integer",
                            "description": "Сколько колонок описывать "
                                           "(по умолчанию 12)"},
        },
        "required": ["path"],
    },
    "permission": "auto",  # только читает файл, ничего не меняет
}


def _fmt_num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f) and abs(f) < 1e15:
        return f"{int(f):,}".replace(",", " ")
    return f"{f:,.2f}".replace(",", " ")


def run(args, ctx):
    import pandas as pd

    path = tools_def.check_path(ctx["settings"], str(args.get("path", "")))
    max_cols = int(args.get("max_columns") or 12)
    max_cols = max(1, min(max_cols, 40))

    ext = path.suffix.lower()
    if ext in (".xlsx", ".xls"):
        df = pd.read_excel(path)
    elif ext in (".tsv", ".tab"):
        df = pd.read_csv(path, sep="\t", encoding="utf-8")
    elif ext in (".csv", ".txt"):
        try:
            df = pd.read_csv(path, encoding="utf-8", sep=None,
                             engine="python")
        except UnicodeDecodeError:
            df = pd.read_csv(path, encoding="cp1251", sep=None,
                             engine="python")
    else:
        return (f"Ошибка: не знаю формат {ext}. Поддерживаю "
                "CSV/TSV/XLSX — пересохрани таблицу в один из них.")

    rows, cols = df.shape
    dup = int(df.duplicated().sum())
    out = [f"Таблица: {rows:,} строк × {cols} колонок".replace(",", " "),
           f"Полных дубликатов строк: {dup}", ""]

    # колонки: тип, пропуски, статистика
    out.append("Колонки:")
    for col in list(df.columns)[:max_cols]:
        s = df[col]
        miss = int(s.isna().sum())
        miss_pct = f" ({miss * 100 // max(rows, 1)}%)" if miss else ""
        if pd.api.types.is_numeric_dtype(s) and rows:
            out.append(
                f"  • {col} [{s.dtype}]: пропусков {miss}{miss_pct}, "
                f"среднее {_fmt_num(s.mean())}, мин {_fmt_num(s.min())}, "
                f"макс {_fmt_num(s.max())}"
                + (f", медиана {_fmt_num(s.median())}" if rows > 3 else ""))
        else:
            uniq = int(s.nunique(dropna=True))
            top = s.value_counts().head(3)
            tops = "; ".join(f"«{i}» ×{c}" for i, c in top.items())
            out.append(f"  • {col} [{s.dtype}]: пропусков {miss}{miss_pct}, "
                       f"уникальных {uniq}"
                       + (f" — топ: {tops}" if tops else ""))
    if cols > max_cols:
        rest = [str(c) for c in df.columns[max_cols:]]
        out.append(f"  … ещё {cols - max_cols} колонок: {', '.join(rest)}")

    # сильные корреляции числовых пар
    num = df.select_dtypes("number")
    if num.shape[1] >= 2:
        corr = num.corr(numeric_only=True)
        pairs = []
        cols_n = list(corr.columns)
        for i in range(len(cols_n)):
            for j in range(i + 1, len(cols_n)):
                r = corr.iloc[i, j]
                if pd.notna(r) and abs(r) >= 0.5:
                    pairs.append((abs(r), cols_n[i], cols_n[j], r))
        if pairs:
            pairs.sort(reverse=True)
            out.append("Сильные корреляции (|r| ≥ 0.5):")
            for _, a, b, r in pairs[:5]:
                out.append(f"  • {a} ↔ {b}: r = {r:+.2f}")

    # первые строки — сырьё для chart-артефакта
    head = df.head(3)
    if rows and not head.empty:
        out.append("Первые строки (для графика возьми отсюда значения):")
        for _, row in head.iterrows():
            cells = "; ".join(f"{c}={_fmt_num(v)}" for c, v in
                              row.items())
            out.append(f"  " + cells[:220])

    return "\n".join(out)
