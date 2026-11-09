# -*- coding: utf-8 -*-
"""
Калькулятор не должен зависать: арифметика приходит от модели, и раньше
2**10**10 считалось честно — то есть вечно, с заполнением памяти.
"""
import time

import pytest

from tools_def import _safe_calc


def test_обычная_арифметика_работает():
    assert _safe_calc("(2+3)*4") == 20
    assert abs(_safe_calc("sqrt(16)") - 4.0) < 1e-12
    assert _safe_calc("2**10") == 1024
    assert _safe_calc("factorial(5)") == 120


@pytest.mark.parametrize("expr", [
    "2**10**10",          # огромный показатель
    "9**9**9**9",         # даже вычисление показателя — гигантское число
    "10**10**10**10",
    "factorial(10**7)",   # факториал астрономического числа
    "10**40000000000",
    "(10**9999)**9999",   # промежуточная степень раздувает результат
])
def test_взрывные_выражения_отклоняются_быстро(expr):
    t0 = time.time()
    with pytest.raises(ValueError):
        _safe_calc(expr)
    assert time.time() - t0 < 2.0, f"выражение считалось слишком долго: {expr}"


def test_слишком_длинное_выражение_отклоняется():
    with pytest.raises(ValueError):
        _safe_calc("1+" * 2000 + "1")
