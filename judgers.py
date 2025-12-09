# judgers.py
from typing import Dict, Any


# 各类型对三个指标的权重（你后面随便调）
TYPE_WEIGHTS: Dict[str, Dict[str, float]] = {
    "photo": {
        "semantic": 0.6,
        "faithful": 0.25,
        "formatting": 0.15,
    },
    "diagram": {
        "semantic": 0.5,
        "faithful": 0.4,
        "formatting": 0.1,
    },
    "datachart": {
        "semantic": 0.4,
        "faithful": 0.5,
        "formatting": 0.1,
    },
    "ocrchart": {
        "semantic": 0.4,
        "faithful": 0.4,
        "formatting": 0.2,
    },
    "default": {
        "semantic": 0.5,
        "faithful": 0.3,
        "formatting": 0.2,
    },
}


def _get_metrics_from_engine(item: Dict[str, Any]) -> Dict[str, float]:
    eo = item.get("engine_output") or {}
    m = eo.get("metrics") or {}
    if not isinstance(m, dict):
        return {}

    out: Dict[str, float] = {}
    for k, v in m.items():
        try:
            out[k] = float(v)
        except Exception:
            continue
    return out


def _weighted_sum(metrics: Dict[str, float], weights: Dict[str, float]) -> float:
    s = 0.0
    w_sum = 0.0
    for k, w in weights.items():
        if w <= 0:
            continue
        v = metrics.get(k)
        if v is None:
            # 某个维度没指标，就当 0 分，但权重计入分母
            v = 0.0
        s += v * w
        w_sum += w
    if w_sum <= 0:
        return 0.0
    return s / w_sum


def judge_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """
    L4：per-item 审判层：
      - 不再自己造分数，只吃 engine_output.metrics
      - 按类型选一套权重，算出一个 score_overall
    """
    t = (item.get("type_final") or item.get("type") or "photo").lower()

    metrics = _get_metrics_from_engine(item)
    weights = TYPE_WEIGHTS.get(t, TYPE_WEIGHTS["default"])

    overall = _weighted_sum(metrics, weights)

    eo = item.get("engine_output") or {}
    judge_name = f"{t}_mm_judge_v0"

    return {
        "judge_name": judge_name,
        "score_overall": overall,
        "metrics": metrics,   # 原始三维指标直接透出
        "weights": weights,   # 本类型使用的权重
        "meta": {
            "engine_name": eo.get("engine_name"),
        },
    }
