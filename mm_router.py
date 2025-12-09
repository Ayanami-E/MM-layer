# mm_router.py
import os
import re
import json
from dataclasses import dataclass
from typing import List, Dict, Any, Optional
import io

# ------- 通用数据结构 & 公共工具 -------

@dataclass
class MMItem:
    index: int
    image_path: str                # url / 本地路径 / 占位符 image1 等
    paragraphs: List[str]          # 与图对齐的文本（上下文/说明）
    type: str                      # diagram / datachart / ocrchart / photo
    caption: str
    cross_page: bool = False       # pdf 跨页合并
    page: Optional[int] = None     # pdf 页码，markdown 为 None
    doc_type: str = "markdown"     # "markdown" 或 "pdf"
    missing_image: bool = False    # 文本中引用但没有真实图片时为 True


def classify_image_type_from_text(text: str) -> str:
    """
    根据说明文字粗分类图像类型：
      - diagram: 流程/结构/示意/架构/关系图
      - datachart: 图表/折线/柱状/趋势/%/graph/chart 等
      - ocrchart: 表格/清单/数据表/table/screenshot
      - photo: 其他兜底
    """
    t = text.lower()

    # diagram
    if any(k in text for k in ["示意图", "结构图", "流程图", "架构图", "关系图"]):
        return "diagram"
    if any(k in t for k in ["diagram", "architecture", "flowchart"]):
        return "diagram"

    # datachart
    if any(k in text for k in ["图表", "折线图", "柱状图", "饼图", "统计图", "趋势图", "增长"]):
        return "datachart"
    if any(k in t for k in ["chart", "graph", "%", "trend"]):
        return "datachart"

    # ocrchart / table-like
    if any(k in text for k in ["表格", "清单", "明细表", "数据表", "截图"]):
        return "ocrchart"
    if any(k in t for k in ["table", "spreadsheet", "screenshot"]):
        return "ocrchart"

    return "photo"


# =======================
#      Markdown Router
# =======================

def _is_image_line(line: str) -> bool:
    """
    判断一行是否是“图像/图表链接”：
    - 标准 markdown 图片： ![alt](url)
    - 报告里的两类： [网络图片链接：xxx](url)、[图表链接：xxx](url)
    """
    line = line.strip()
    if not line:
        return False
    # 标准 markdown 图片： ![alt](url)
    if re.search(r"!\[[^\]]*\]\([^)]+\)", line):
        return True
    # 外链形式： [网络图片链接：...](url) / [图表链接：...](url)
    if re.search(r"\[[^\]]*(图片链接|图表链接)[^\]]*\]\([^)]+\)", line):
        return True
    return False


def _extract_image_url(line: str) -> str:
    """从 markdown 行中提取第一个 () 里的链接"""
    m = re.search(r"\(([^)]+)\)", line)
    return m.group(1).strip() if m else ""


def parse_markdown_blocks(md_path: str) -> List[Dict[str, Any]]:
    """
    把 md 文件拆成按顺序的 blocks:
      - {'type': 'paragraph', 'text': ...}
      - {'type': 'image', 'raw': ..., 'url': ...}
    按空行分段。
    """
    with open(md_path, "r", encoding="utf-8") as f:
        lines = f.read().splitlines()

    blocks: List[Dict[str, Any]] = []
    cur_para: List[str] = []

    def flush_para():
        nonlocal cur_para
        if cur_para:
            text = "\n".join(cur_para).strip()
            if text:
                blocks.append({"type": "paragraph", "text": text})
            cur_para = []

    for line in lines:
        stripped = line.strip()

        # 空行 = 段落结束
        if stripped == "":
            flush_para()
            continue

        # 图片 / 图表行
        if _is_image_line(stripped):
            flush_para()
            url = _extract_image_url(stripped)
            blocks.append({"type": "image", "raw": stripped, "url": url})
            continue

        # 普通文本（包括标题、粗体等）
        cur_para.append(line)

    flush_para()
    return blocks


def _is_table_figure_block(text: str) -> bool:
    """
    识别 “图X…表” + markdown 表格 的段落，用来给 图10 这类表格建 ocrchart item。
    条件：
      1. 段落里有 “图 + 数字 + 表”
      2. 段落里有 '|'（markdown 表格）
    """
    has_fig_table = bool(re.search(r"图\s*\d+.*表", text))
    has_pipe = "|" in text
    return has_fig_table and has_pipe


def _extract_figure_index_rows(blocks: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """
    从类似下面的表格里抽出 图1/图2/图3 的信息：
      | 图号 | 场景描述 | 摄影技法特征 |
      | :--- | :--- | :--- |
      | 图1 | 酒店大堂礼宾部 | 严格的水平和垂直对称... |
      | 图2 | ... | ... |
      | 图3 | ... | ... |
    返回: [{'fig_id': '图1', 'scene': '...', 'tech': '...'}, ...]
    """
    rows: List[Dict[str, str]] = []
    for blk in blocks:
        if blk["type"] != "paragraph":
            continue
        txt = blk["text"]
        if "| 图号 |" not in txt or "场景描述" not in txt:
            continue

        lines = [l.strip() for l in txt.splitlines() if l.strip()]
        for line in lines:
            if not line.startswith("|"):
                continue
            parts = [p.strip() for p in line.strip("|").split("|")]
            if len(parts) < 3:
                continue

            fig_id = parts[0]
            # 跳过表头
            if fig_id in ("图号", ":---"):
                continue

            if re.fullmatch(r"图\s*\d+", fig_id):
                scene = parts[1]
                tech = parts[2]
                rows.append({"fig_id": fig_id.replace(" ", ""), "scene": scene, "tech": tech})
    return rows


def _resolve_figure_image_path(fig_id: str, figure_image_map: Optional[Dict[str, str]]) -> str:
    """
    根据 fig_id 在 figure_image_map 里找路径。
    支持 key 形式：
      - "图1"
      - "1"
      - "image1"
      - "图片1"
    """
    if not figure_image_map:
        return ""

    num_match = re.findall(r"\d+", fig_id)
    num = num_match[0] if num_match else fig_id

    candidates = [
        fig_id,            # "图1"
        f"图{num}",
        num,               # "1"
        f"image{num}",
        f"图片{num}",
    ]
    for key in candidates:
        if key in figure_image_map:
            return figure_image_map[key]
    return ""


def build_mm_items_from_markdown(
    blocks: List[Dict[str, Any]],
    figure_image_map: Optional[Dict[str, str]] = None
) -> List[MMItem]:
    """
    顺序扫一遍 blocks：
      - 先从“图号-场景描述-摄影技法特征”表里
        为 图1/图2/图3 这类图号构造 MMItem（支持没有真实图片 → missing_image=True）
      - 再处理 image blocks（图4～9）
      - 最后处理 “图X…表 + markdown 表格”（图10）→ ocrchart
    """
    items: List[MMItem] = []
    idx_counter = 1

    # 0）图1/图2/图3 这种“只在表里出现”的图 —— 即使没有真实图片也进 JSON
    fig_rows = _extract_figure_index_rows(blocks)
    for row in fig_rows:
        fig_id = row["fig_id"]   # e.g. "图1"

        # 先尝试从 figure_image_map 里找真实路径
        img_path = _resolve_figure_image_path(fig_id, figure_image_map)

        # 如果没提供映射，就用占位符：image1 / image2 / image3，并标记 missing_image=True
        if not img_path:
            num_match = re.findall(r"\d+", fig_id)
            num = num_match[0] if num_match else fig_id
            img_path = f"image{num}"
            missing_image = True
        else:
            missing_image = False

        scene = row["scene"]
        tech = row["tech"]
        caption = f"{fig_id}：{scene}"
        paragraphs = [
            f"场景描述：{scene}",
            f"摄影技法特征：{tech}",
        ]
        type_text = caption + "\n" + "\n".join(paragraphs)
        img_type = classify_image_type_from_text(type_text)

        items.append(
            MMItem(
                index=idx_counter,
                image_path=img_path,
                paragraphs=paragraphs,
                type=img_type,
                caption=caption,
                cross_page=False,
                page=None,
                doc_type="markdown",
                missing_image=missing_image,
            )
        )
        idx_counter += 1

    # 1）图像 / 图表链接 → Photo / DataChart / Diagram（图4～9）
    for i, blk in enumerate(blocks):
        if blk["type"] != "image":
            continue

        img_url = blk["url"]
        raw = blk.get("raw", "")

        # 找 caption：前一个 paragraph 里经常会有 "图X：" 这类描述
        caption = ""
        if i > 0 and blocks[i - 1]["type"] == "paragraph":
            prev_text = blocks[i - 1]["text"].strip()
            if re.search(r"图\s*\d+", prev_text):
                caption = prev_text

        if not caption:
            caption = raw  # 没有就用原始 image 行兜底

        # 找上下文段落：前后各取一个 paragraph
        paragraphs: List[str] = []

        # 向前找第一个 paragraph（跳过和 caption 完全相同的那段）
        for back in range(i - 1, -1, -1):
            if blocks[back]["type"] == "paragraph":
                para_text = blocks[back]["text"].strip()
                if para_text and para_text != caption:
                    paragraphs.insert(0, para_text)
                    break

        # 向后找第一个 paragraph
        for fwd in range(i + 1, len(blocks)):
            if blocks[fwd]["type"] == "paragraph":
                para_text = blocks[fwd]["text"].strip()
                if para_text:
                    paragraphs.append(para_text)
                    break

        # 分类所用文本：caption + 上下文 + raw（raw 里有“图表链接”关键词）
        type_text = caption + "\n" + "\n".join(paragraphs) + "\n" + raw
        img_type = classify_image_type_from_text(type_text)

        items.append(
            MMItem(
                index=idx_counter,
                image_path=img_url,
                paragraphs=paragraphs,
                type=img_type,
                caption=caption,
                cross_page=False,
                page=None,
                doc_type="markdown",
                missing_image=False,
            )
        )
        idx_counter += 1

    # 2）“图X…表” + markdown 表格 → OcrChart（图10）
    for blk in blocks:
        if blk["type"] != "paragraph":
            continue

        text = blk["text"]
        if not _is_table_figure_block(text):
            continue

        lines = [l for l in text.splitlines() if l.strip()]
        first_line = lines[0] if lines else text.strip()

        # caption：取第一行里带“图X…表”的部分
        m = re.search(r"图\s*\d+[^*\n]*表", first_line)
        caption = m.group(0) if m else first_line

        paragraphs = [text]  # 整段（caption + 表格 + *表1…*）

        items.append(
            MMItem(
                index=idx_counter,
                image_path="",          # 表格没有真实图片，但有结构化文本，不算 missing_image
                paragraphs=paragraphs,
                type="ocrchart",
                caption=caption,
                cross_page=False,
                page=None,
                doc_type="markdown",
                missing_image=False,
            )
        )
        idx_counter += 1

    return items


def route_markdown(
    md_path: str,
    json_output: Optional[str] = None,
    figure_image_map: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    """
    Markdown 适配入口：
    - 输入：markdown 报告路径
    - figure_image_map: 可选，给 “图1/图2/图3...” 提供真实图片路径:
        {
          "图1": "shot1.png",
          "image2": "shot2.png",
          "图片3": "shot3.png",
          ...
        }
      如果不传，就自动用 image1/image2/image3 这种占位符，并标 missing_image=True。
    - 输出：统一 schema 的 list[dict]
    """
    blocks = parse_markdown_blocks(md_path)
    mm_items = build_mm_items_from_markdown(blocks, figure_image_map=figure_image_map)

    result: List[Dict[str, Any]] = []
    for item in mm_items:
        result.append(
            {
                "index": item.index,
                "doc_type": item.doc_type,
                "page": item.page,
                "image_path": item.image_path,
                "paragraphs": item.paragraphs,
                "type": item.type,
                "caption": item.caption,
                "cross_page": item.cross_page,
                "missing_image": item.missing_image,
            }
        )

    if json_output is not None:
        os.makedirs(os.path.dirname(json_output), exist_ok=True)
        with open(json_output, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)

    return result


# =======================
#        PDF Router
# =======================
# 依赖 PyMuPDF (fitz) + Pillow
# =======================
#        PDF Router
# =======================
# 依赖 PyMuPDF (fitz) + Pillow

try:
    import fitz          # PyMuPDF
    from PIL import Image
except Exception:  # pragma: no cover
    fitz = None
    Image = None


def merge_images_vertically(img1: Image.Image, img2: Image.Image) -> Image.Image:
    """简单的上下拼接两张图"""
    w = max(img1.width, img2.width)
    h = img1.height + img2.height
    merged = Image.new("RGB", (w, h), (255, 255, 255))
    merged.paste(img1, (0, 0))
    merged.paste(img2, (0, img1.height))
    return merged


def extract_and_merge_clean(pdf_path: str, output_dir: str) -> List[Dict[str, Any]]:
    """
    从 PDF 中提取图片，做跨页检测和合并，返回中间结果（只含图片）：
    [
      {
        "kind": "image",
        "page": 3,
        "image": "split_output_final/example/page3_img1.png",
        "caption": "...",
        "context": "...",
        "type": "diagram",
        "cross_page": false,
        "pos": 123.4,   # 在当前页的 y0，用来排序
      },
      ...
    ]
    """
    if fitz is None or Image is None:
        raise ImportError("需要安装 PyMuPDF 和 Pillow 才能处理 PDF: pip install pymupdf pillow")

    doc = fitz.open(pdf_path)
    results: List[Dict[str, Any]] = []   # 暂存所有图片（包括后面可能被合并/删除的）
    temp_paths: List[str] = []           # 记录要删掉的临时图片路径

    prev_img: Optional[Image.Image] = None
    prev_path: Optional[str] = None
    prev_bottom: Optional[float] = None
    prev_page_index: Optional[int] = None

    os.makedirs(output_dir, exist_ok=True)

    for i, page in enumerate(doc):
        text_blocks = page.get_text("blocks")
        img_list = page.get_images(full=True)

        for j, img in enumerate(img_list):
            xref = img[0]
            base_img = doc.extract_image(xref)
            image = Image.open(io.BytesIO(base_img["image"]))
            bbox = page.get_image_bbox(img)

            # 最近说明文字（默认找在图上方、竖直距离最近的块）
            nearest_text = ""
            min_dist = 9999.0
            for blk in text_blocks:
                # blk: (x0, y0, x1, y1, "text", block_no, block_type, ...)
                x0, y0, x1, y1, text, *_ = blk
                if y1 < bbox.y0 and (bbox.y0 - y1) < min_dist:
                    min_dist = bbox.y0 - y1
                    nearest_text = str(text).strip()

            # caption：优先匹配 “图X：xxx”，否则截取前 60 个字
            caption_match = re.findall(r"(图[\d]+[：: ]?.{0,40})", nearest_text)
            cap = caption_match[0] if caption_match else nearest_text[:60]
            context = nearest_text  # 作为 router / 各层的段落文本

            img_path = os.path.join(output_dir, f"page{i+1}_img{j+1}.png")
            image.save(img_path)

            # 默认当前图的信息对象
            cur_record = {
                "kind": "image",
                "page": i + 1,
                "image": img_path,
                "caption": cap,
                "context": context,
                "type": classify_image_type_from_text(context),
                "cross_page": False,
                "pos": float(bbox.y0),
            }

            # 检查是否需要与上一页的图像垂直合并（跨页图）
            if (
                prev_img
                and prev_page_index == i - 1
                and prev_bottom is not None
                and prev_bottom > page.rect.height * 0.9
                and bbox.y0 < page.rect.height * 0.15
            ):
                merged_img = merge_images_vertically(prev_img, image)
                merged_path = os.path.join(output_dir, f"merged_page{i}_img{j}.png")
                merged_img.save(merged_path)

                # 删除旧的两张图（只保留融合后的）
                if os.path.exists(prev_path):
                    os.remove(prev_path)
                    temp_paths.append(prev_path)
                if os.path.exists(img_path):
                    os.remove(img_path)
                    temp_paths.append(img_path)

                # 把上一条记录删掉
                results = [r for r in results if r["image"] != prev_path]

                # 重新构造合并后的记录（caption/context 用本页的为主，也可以按需改）
                merged_record = {
                    "kind": "image",
                    "page": i + 1,
                    "image": merged_path,
                    "caption": cap,
                    "context": context,
                    "type": classify_image_type_from_text(context),
                    "cross_page": True,
                    "pos": 0.0,   # 跨页图就简单放在本页靠前的位置
                }
                results.append(merged_record)

                # 清空 prev
                prev_img = None
                prev_path = None
                prev_bottom = None
                prev_page_index = None
                continue

            # 不需要合并的情况，直接加入结果
            results.append(cur_record)

            # 更新 prev
            prev_img = image
            prev_path = img_path
            prev_bottom = bbox.y1
            prev_page_index = i

    # 仅保留最终有效（未被删除的）记录
    final_results: List[Dict[str, Any]] = []
    seen: set = set()
    for r in results:
        if r["image"] not in temp_paths and r["image"] not in seen:
            seen.add(r["image"])
            final_results.append(r)

    return final_results


def extract_pdf_tables(pdf_path: str) -> List[Dict[str, Any]]:
    """
    只用 PyMuPDF 的文本来找 PDF 里的文字表格：
    - 以 “Table ...” 作为表格块的开始
    - 一直截到 “来源...” 行（如果有），否则截到下一次 Table 或本页结尾
    返回结构：
    [
      {
        "kind": "table",
        "page": 2,
        "caption": "Table 1: ...",
        "text": "Table 1: ...\\n... 整个表格文本 ...",
        "pos": 123.4   # caption 在页上的 y0，用来和图片一起排序
      }, ...
    ]
    """
    if fitz is None:
        raise ImportError("需要安装 PyMuPDF 才能处理 PDF: pip install pymupdf")

    doc = fitz.open(pdf_path)
    table_records: List[Dict[str, Any]] = []

    for page_index, page in enumerate(doc):
        text = page.get_text("text")
        if "Table" not in text:
            continue

        cursor = 0
        length = len(text)
        while True:
            start = text.find("Table", cursor)
            if start == -1:
                break

            # 下一次 Table 的位置（用来作为兜底结束点）
            next_table = text.find("Table", start + 5)
            if next_table == -1:
                next_table = length

            # 优先在当前块里找“来源”
            src_idx = text.find("来源", start)
            end_candidates = []
            if src_idx != -1 and src_idx < next_table:
                # 截到“来源 ...”这一行的末尾
                line_end = text.find("\n", src_idx)
                end_candidates.append(line_end if line_end != -1 else length)

            # 兜底：至少截到下一次 Table 或本页结尾
            end_candidates.append(next_table)
            end = min(e for e in end_candidates if e > start)

            table_text = text[start:end].strip()
            cursor = end

            if not table_text:
                continue

            lines = [l.strip() for l in table_text.splitlines() if l.strip()]
            caption_line = lines[0] if lines else "Table"

            # 用 caption（前 30 个字符）在页面里 search_for 一下，拿到大概的 y0 作为排序用
            pos_y = 0.0
            try:
                search_target = caption_line[:30]
                rects = page.search_for(search_target)
                if rects:
                    pos_y = float(rects[0].y0)
                else:
                    rects = page.search_for("Table")
                    if rects:
                        pos_y = float(rects[0].y0)
            except Exception:
                pos_y = 0.0

            table_records.append(
                {
                    "kind": "table",
                    "page": page_index + 1,
                    "caption": caption_line,
                    "text": table_text,
                    "pos": pos_y,
                }
            )

    return table_records


def build_mm_items_from_pdf(pdf_path: str, output_dir: str) -> List[MMItem]:
    # 图片中间结果（含 kind="image", pos）
    image_records = extract_and_merge_clean(pdf_path, output_dir)
    # 文字表格（Table 1/2/3）中间结果（kind="table", pos）
    table_records = extract_pdf_tables(pdf_path)

    combined: List[Dict[str, Any]] = []

    # 统一整理成一个 combined 列表，后面按 (page, pos) 排序
    for r in image_records:
        combined.append(
            {
                "kind": "image",
                "page": r["page"],
                "pos": r.get("pos", 0.0),
                "image": r["image"],
                "caption": r.get("caption", ""),
                "context": r.get("context", "") or "",
                "type": r.get("type", "photo"),
                "cross_page": r.get("cross_page", False),
            }
        )

    for t in table_records:
        combined.append(
            {
                "kind": "table",
                "page": t["page"],
                "pos": t.get("pos", 0.0),
                "image": "",                      # 文字表格没有图片
                "caption": t.get("caption", ""),
                "context": t.get("text", ""),
                "type": "ocrchart",               # 强制送到表格 / OCR 层
                "cross_page": False,
            }
        )

    # 按页码 + 在页里的 y 坐标排序，尽量接近阅读顺序
    combined.sort(key=lambda r: (r["page"], r.get("pos", 0.0)))

    items: List[MMItem] = []
    idx = 1
    for r in combined:
        para = r.get("context") or r.get("caption") or ""
        items.append(
            MMItem(
                index=idx,
                image_path=r["image"],
                paragraphs=[para],
                type=r["type"],
                caption=r["caption"],
                cross_page=r["cross_page"],
                page=r["page"],
                doc_type="pdf",
                # 这里的 table 虽然没有图片，但有结构化文本，因此不算 missing_image
                missing_image=False,
            )
        )
        idx += 1

    return items


def route_pdf(
    pdf_path: str,
    image_output_dir: str = "split_output_final",
    json_output: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    PDF 适配入口：
    - 输入：PDF 路径
    - 输出：统一 schema 的 list[dict]
      既包含图片 (photo / diagram / datachart)，也包含文字表格 (ocrchart)
    """
    mm_items = build_mm_items_from_pdf(pdf_path, image_output_dir)

    result: List[Dict[str, Any]] = []
    for item in mm_items:
        result.append(
            {
                "index": item.index,
                "doc_type": item.doc_type,
                "page": item.page,
                "image_path": item.image_path,
                "paragraphs": item.paragraphs,
                "type": item.type,
                "caption": item.caption,
                "cross_page": item.cross_page,
                "missing_image": item.missing_image,
            }
        )

    if json_output is not None:
        os.makedirs(os.path.dirname(json_output), exist_ok=True)
        with open(json_output, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)

    return result



# =======================
#      统一入口 Router
# =======================

def route_document(
    path: str,
    json_output: Optional[str] = None,
    figure_image_map: Optional[Dict[str, str]] = None,
    pdf_image_output_dir: str = "split_output_final",
) -> List[Dict[str, Any]]:
    """
    统一入口：
      - 根据文件后缀自动判断是 markdown 还是 pdf
      - 调用对应的 router，返回统一 JSON schema
    """
    ext = os.path.splitext(path)[1].lower()
    if ext in [".md", ".markdown"]:
        return route_markdown(path, json_output=json_output, figure_image_map=figure_image_map)
    elif ext == ".pdf":
        return route_pdf(path, image_output_dir=pdf_image_output_dir, json_output=json_output)
    else:
        raise ValueError(f"不支持的文件类型: {ext}")


if __name__ == "__main__":
    import sys

    # 1. 要处理的文件列表：
    #    - 如果命令行有参数，就用参数；
    #    - 否则默认处理 example.md + example.pdf
    if len(sys.argv) > 1:
        files_to_process = sys.argv[1:]
    else:
        files_to_process = ["example.md", "example.pdf","example2.pdf"]

    all_results: List[Dict[str, Any]] = []

    for file_path in files_to_process:
        if not os.path.exists(file_path):
            print(f"⚠️ 跳过 (文件不存在): {file_path}")
            continue

        ext = os.path.splitext(file_path)[1].lower()
        basename = os.path.basename(file_path)
        stem = os.path.splitext(basename)[0]

        print(f"正在处理: {file_path} ...")

        try:
            if ext == ".pdf":
                # 每个 PDF 单独一个图片目录：split_output_final/<stem>/
                pdf_img_dir = os.path.join("split_output_final", stem)
                os.makedirs(pdf_img_dir, exist_ok=True)

                items = route_document(
                    file_path,
                    json_output=None,
                    pdf_image_output_dir=pdf_img_dir,
                )
            else:
                # markdown 不需要额外的图片目录
                items = route_document(file_path, json_output=None)

            all_results.extend(items)
            print(f"  -> 找到 {len(items)} 个图表/条目")
        except Exception as e:
            print(f"  -> 处理失败: {e}")

    # 3. (可选) 重新生成连续的 index 编号
    for i, item in enumerate(all_results):
        item["index"] = i + 1

    # 4. 统一保存结果到 JSON 文件
    output_json_path = "mm_router_results.json"
    with open(output_json_path, "w", encoding="utf-8") as f:
        json.dump(all_results, f, ensure_ascii=False, indent=2)

    print("=" * 40)
    print(f"✅ 全部完成！共收集 {len(all_results)} 条数据。")
    print(f"✅ 最终结果已保存至: {output_json_path}")
