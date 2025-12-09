"""
角争正是支撑世界的引擎
"""
# engines.py
import os
from typing import Dict, Any, List


def _join_paragraphs(item: Dict[str, Any]) -> str:
    paras = item.get("paragraphs") or []
    if isinstance(paras, list):
        return "\n".join(str(p) for p in paras)
    return str(paras)


def _norm_len(x: int, max_len: int) -> float:
    if max_len <= 0:
        max_len = 1
    v = max(0.0, min(1.0, x / max_len))
    return float(v)


# ========== 1) VQA / photo / diagram ==========
def run_vqa(item: Dict[str, Any]) -> Dict[str, Any]:
    """
    针对 photo / diagram：
      - 直接在这里算好 semantic / faithful / formatting（0~1）
      - 第四层只做加权，不再造指标
    """
    caption = item.get("caption", "") or ""
    ctx = _join_paragraphs(item)
    img_path = item.get("image_path", "")

    # 占位 answer
    answer = f"这是一张与说明“{caption[:30]}...”相关的图片。上下文提到：{ctx[:80]}..."

    ans_len = len(answer)

    metrics = {
        # 以后你可以把这个替换成 CLIPScore / VQA 正确率等
        "semantic": _norm_len(ans_len, max_len=600),
        # 这里先给个固定占位，后面可以接 image-text consistency 等
        "faithful": 0.80,
        # 表达结构：现在默认 OK，后面可以改成 CoT 评分之类
        "formatting": 0.80,
    }

    return {
        "engine_name": "vqa_engine_v0",
        "answer": answer,
        "metrics": metrics,
        "meta": {
            "image_path": img_path,
            "caption": caption,
        },
    }


# ========== 2) datachart ==========
def run_chart_qa(item: Dict[str, Any]) -> Dict[str, Any]:
    caption = item.get("caption", "") or ""
    ctx = _join_paragraphs(item)

    answer = (
        f"根据图表“{caption[:30]}...”，可以粗略认为图中展示了某种趋势。"
        f"文内说明提到：{ctx[:80]}..."
    )
    ans_len = len(answer)

    metrics = {
        # 语义：只是长度占位，你后面可以替换成 ChartQA 正确率之类
        "semantic": _norm_len(ans_len, max_len=800),
        # 图表类非常看重 faithful，先给高占位，之后你可以改成真实指标
        "faithful": 0.90,
        "formatting": 0.80,
    }

    return {
        "engine_name": "chart_qa_engine_v0",
        "answer": answer,
        "metrics": metrics,
        "meta": {
            "caption": caption,
        },
    }


# ========== 3) 文本表格（无需 OCR） ==========
def run_table_text_llm(item: Dict[str, Any]) -> Dict[str, Any]:
    caption = item.get("caption", "") or ""
    table_text = _join_paragraphs(item)

    answer = (
        f"这是一个文本表格：“{caption}”。表格包含若干行列，用于对比不同要素。"
        f"原始内容片段：{table_text[:120]}..."
    )
    ans_len = len(answer)

    metrics = {
        "semantic": _norm_len(ans_len, max_len=1000),
        # 文本表格，一般 fidelity 比较好
        "faithful": 0.88,
        "formatting": 0.85,
    }

    return {
        "engine_name": "table_text_engine_v0",
        "answer": answer,
        "metrics": metrics,
        "meta": {
            "caption": caption,
        },
    }


# ========== 4) 截图表格（需要 OCR） ==========
def run_table_ocr_llm(item: Dict[str, Any]) -> Dict[str, Any]:
    caption = item.get("caption", "") or ""
    img_path = item.get("image_path", "")

    # 这里未来应该是真 OCR + 总结，现在先占位
    fake_ocr_text = "（这里是 OCR 提取的表格文本占位）"
    answer = (
        f"这是一个截图表格：“{caption}”。初步 OCR 文本为：{fake_ocr_text}。"
        f"可以据此分析主要行列与对比关系。"
    )
    ans_len = len(answer)

    metrics = {
        "semantic": _norm_len(ans_len, max_len=1000),
        # OCR 有噪声，faithful 略低一点
        "faithful": 0.80,
        "formatting": 0.85,
    }

    return {
        "engine_name": "table_ocr_engine_v0",
        "answer": answer,
        "metrics": metrics,
        "meta": {
            "caption": caption,
            "image_path": img_path,
        },
    }


# ========== 5) 兜底 ==========
def run_generic_mm_llm(item: Dict[str, Any]) -> Dict[str, Any]:
    caption = item.get("caption", "") or ""
    ctx = _join_paragraphs(item)

    answer = f"这是一个通用多模态条目，caption 为“{caption}”，上下文为：{ctx[:100]}..."
    ans_len = len(answer)

    metrics = {
        "semantic": _norm_len(ans_len, max_len=600),
        "faithful": 0.80,
        "formatting": 0.80,
    }

    return {
        "engine_name": "generic_engine_v0",
        "answer": answer,
        "metrics": metrics,
        "meta": {
            "caption": caption,
        },
    }
