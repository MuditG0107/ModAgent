import io
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from src.schemas import MasterDeckSpec, SlideSpec, SlideTable
from src.security import PathGuard

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)

NAVY = RGBColor(0x0F, 0x17, 0x2A)
NAVY_SOFT = RGBColor(0x1E, 0x29, 0x3B)
SLATE_BG = RGBColor(0xF8, 0xFA, 0xFC)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
TEXT_DARK = RGBColor(0x0F, 0x17, 0x2A)
TEXT_MUTED = RGBColor(0x47, 0x55, 0x69)
TEXT_LIGHT = RGBColor(0xE2, 0xE8, 0xF0)
INDIGO = RGBColor(0x4F, 0x46, 0xE5)
INDIGO_SOFT = RGBColor(0xEE, 0xF2, 0xFF)
CYAN = RGBColor(0x38, 0xBD, 0xF8)
BORDER = RGBColor(0xCB, 0xD5, 0xE1)

BODY_FONT = "Segoe UI"
MONO_FONT = "Consolas"


def _set_bg(slide, color: RGBColor) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def _add_rect(slide, left, top, width, height, fill_color: RGBColor, line_color: RGBColor | None = None):
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill_color
    if line_color is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = line_color
        shape.line.width = Pt(0.75)
    return shape


def _add_textbox(slide, left, top, width, height, text: str, font_size: int = 16, bold: bool = False, color: RGBColor = TEXT_DARK, font_name: str = BODY_FONT, align=PP_ALIGN.LEFT):
    box = slide.shapes.add_textbox(left, top, width, height)
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.TOP
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run()
    run.text = text
    run.font.name = font_name
    run.font.size = Pt(font_size)
    run.font.bold = bold
    run.font.color.rgb = color
    return box


def _add_slide_number(slide, idx: int, dark: bool = False) -> None:
    color = RGBColor(0x94, 0xA3, 0xB8) if dark else TEXT_MUTED
    _add_textbox(
        slide,
        Inches(11.9),
        Inches(6.95),
        Inches(1.0),
        Inches(0.35),
        str(idx),
        font_size=11,
        color=color,
        align=PP_ALIGN.RIGHT,
    )


def _add_header_bar(slide, title: str, subtitle: str = "") -> float:
    _set_bg(slide, SLATE_BG)
    _add_rect(slide, Inches(0), Inches(0), SLIDE_W, Inches(0.1), INDIGO)
    _add_textbox(slide, Inches(0.75), Inches(0.38), Inches(11.6), Inches(0.65), title, font_size=28, bold=True, color=TEXT_DARK)
    if subtitle:
        _add_textbox(slide, Inches(0.75), Inches(1.0), Inches(11.6), Inches(0.38), subtitle, font_size=14, color=TEXT_MUTED)
        return 1.52
    _add_rect(slide, Inches(0.75), Inches(1.08), Inches(1.8), Inches(0.05), CYAN)
    return 1.32


def _add_takeaway_box(slide, text: str) -> None:
    if not text.strip():
        return
    _add_rect(slide, Inches(0.75), Inches(6.08), Inches(11.8), Inches(0.74), INDIGO_SOFT, line_color=INDIGO)
    _add_rect(slide, Inches(0.75), Inches(6.08), Inches(0.1), Inches(0.74), INDIGO)
    _add_textbox(slide, Inches(1.0), Inches(6.22), Inches(11.35), Inches(0.5), f"Key Takeaway: {text}", font_size=13, bold=True, color=TEXT_DARK)


def _render_title_slide(prs: Presentation, title: str, subtitle: str) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _set_bg(slide, NAVY)
    _add_rect(slide, Inches(0), Inches(0), Inches(0.28), SLIDE_H, INDIGO)
    _add_rect(slide, Inches(0.95), Inches(2.25), Inches(1.4), Inches(0.07), CYAN)
    _add_textbox(slide, Inches(0.95), Inches(2.5), Inches(11.2), Inches(1.6), title, font_size=44, bold=True, color=WHITE)
    _add_textbox(slide, Inches(0.95), Inches(4.2), Inches(10.5), Inches(1.0), subtitle, font_size=20, color=TEXT_LIGHT)
    _add_textbox(slide, Inches(0.95), Inches(6.65), Inches(6.0), Inches(0.4), "ModAgent Study Deck", font_size=12, color=CYAN)


def _render_divider_slide(prs: Presentation, idx: int, spec: SlideSpec) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _set_bg(slide, NAVY_SOFT)
    _add_rect(slide, Inches(0), Inches(3.25), SLIDE_W, Inches(0.05), INDIGO)
    _add_textbox(slide, Inches(0.95), Inches(2.35), Inches(11.2), Inches(0.9), spec.title, font_size=36, bold=True, color=WHITE)
    if spec.subtitle:
        _add_textbox(slide, Inches(0.95), Inches(3.55), Inches(10.6), Inches(1.0), spec.subtitle, font_size=18, color=TEXT_LIGHT)
    _add_slide_number(slide, idx, dark=True)


def _estimate_lines(bullet: str, chars_per_line: int = 86) -> int:
    return max(1, (len(bullet) + chars_per_line - 1) // chars_per_line)


def _split_bullets(bullets: list[str], max_bullets: int = 6, max_lines: int = 10) -> list[list[str]]:
    if not bullets:
        return [[]]
    pages: list[list[str]] = []
    current: list[str] = []
    lines = 0
    for bullet in bullets:
        est = _estimate_lines(bullet)
        if current and (len(current) >= max_bullets or lines + est > max_lines):
            pages.append(current)
            current = [bullet]
            lines = est
        else:
            current.append(bullet)
            lines += est
    if current:
        pages.append(current)
    return pages


def _split_code_lines(code: str, max_lines: int = 18) -> list[str]:
    all_lines = code.splitlines()
    if len(all_lines) <= max_lines:
        return [code]
    return ["\n".join(all_lines[i : i + max_lines]) for i in range(0, len(all_lines), max_lines)]


def _split_table(table: SlideTable, max_rows: int = 7) -> list[SlideTable]:
    if len(table.rows) <= max_rows:
        return [table]
    chunks: list[SlideTable] = []
    for i in range(0, len(table.rows), max_rows):
        chunks.append(SlideTable(headers=table.headers, rows=table.rows[i : i + max_rows]))
    return chunks


def _render_content_slide(prs: Presentation, idx: int, title: str, subtitle: str, bullets: list[str], takeaway: str) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    top_y = _add_header_bar(slide, title, subtitle)
    box_height = 4.3 if takeaway else 5.15
    box = slide.shapes.add_textbox(Inches(0.85), Inches(top_y + 0.12), Inches(11.6), Inches(box_height))
    tf = box.text_frame
    tf.word_wrap = True
    for b_idx, bullet in enumerate(bullets):
        p = tf.paragraphs[0] if b_idx == 0 else tf.add_paragraph()
        p.space_after = Pt(12)
        run = p.add_run()
        run.text = f"▪  {bullet}"
        run.font.name = BODY_FONT
        run.font.size = Pt(17)
        run.font.color.rgb = TEXT_DARK
    _add_takeaway_box(slide, takeaway)
    _add_slide_number(slide, idx)


def _render_code_slide(prs: Presentation, idx: int, title: str, caption: str, code: str, bullets: list[str], takeaway: str) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    top_y = _add_header_bar(slide, title, caption)
    code_h = 3.35 if bullets else 4.25
    _add_rect(slide, Inches(0.75), Inches(top_y + 0.08), Inches(11.8), Inches(code_h), NAVY)
    _add_textbox(
        slide,
        Inches(0.95),
        Inches(top_y + 0.2),
        Inches(11.4),
        Inches(code_h - 0.2),
        code,
        font_size=12,
        color=TEXT_LIGHT,
        font_name=MONO_FONT,
    )
    if bullets:
        note_text = "\n".join(f"• {b}" for b in bullets[:3])
        _add_textbox(
            slide,
            Inches(0.8),
            Inches(top_y + code_h + 0.2),
            Inches(11.7),
            Inches(0.95),
            note_text,
            font_size=13,
            color=TEXT_MUTED,
        )
    _add_takeaway_box(slide, takeaway)
    _add_slide_number(slide, idx)


def _render_table_slide(prs: Presentation, idx: int, title: str, subtitle: str, table_spec: SlideTable, takeaway: str) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    top_y = _add_header_bar(slide, title, subtitle)
    cols = max(len(table_spec.headers), 1)
    rows_count = len(table_spec.rows) + 1
    row_h = min(0.58, 4.15 / max(rows_count, 1))
    shape = slide.shapes.add_table(rows_count, cols, Inches(0.75), Inches(top_y + 0.14), Inches(11.8), Inches(row_h * rows_count))
    tbl = shape.table
    for c_idx, header in enumerate(table_spec.headers):
        cell = tbl.cell(0, c_idx)
        cell.fill.solid()
        cell.fill.fore_color.rgb = NAVY
        cell.text = header
        for p in cell.text_frame.paragraphs:
            for run in p.runs:
                run.font.name = BODY_FONT
                run.font.size = Pt(13)
                run.font.bold = True
                run.font.color.rgb = WHITE
    for r_idx, row in enumerate(table_spec.rows, start=1):
        bg = WHITE if r_idx % 2 == 1 else RGBColor(0xF1, 0xF5, 0xF9)
        for c_idx in range(cols):
            cell = tbl.cell(r_idx, c_idx)
            cell.fill.solid()
            cell.fill.fore_color.rgb = bg
            cell.text = row[c_idx] if c_idx < len(row) else ""
            for p in cell.text_frame.paragraphs:
                for run in p.runs:
                    run.font.name = BODY_FONT
                    run.font.size = Pt(12)
                    run.font.color.rgb = TEXT_DARK
    _add_takeaway_box(slide, takeaway)
    _add_slide_number(slide, idx)


def build_master_deck(spec: MasterDeckSpec, output_path: Path, guard: PathGuard) -> Path:
    prs = Presentation()
    prs.slide_width = SLIDE_W
    prs.slide_height = SLIDE_H

    _render_title_slide(prs, spec.deck_title, spec.deck_subtitle)
    slide_num = 2

    for s in spec.slides:
        if s.slide_type == "title":
            continue
        if s.slide_type == "divider":
            _render_divider_slide(prs, slide_num, s)
            slide_num += 1
            continue
        if s.slide_type == "code" and s.code_snippet.strip():
            code_parts = _split_code_lines(s.code_snippet)
            for p_idx, chunk in enumerate(code_parts):
                t = s.title if p_idx == 0 else f"{s.title} (cont.)"
                tk = s.takeaway if p_idx == len(code_parts) - 1 else ""
                _render_code_slide(prs, slide_num, t, s.code_caption or s.subtitle, chunk, s.bullets if p_idx == 0 else [], tk)
                slide_num += 1
            continue
        if s.slide_type == "table" and s.table and s.table.headers:
            table_parts = _split_table(s.table)
            for p_idx, tbl_chunk in enumerate(table_parts):
                t = s.title if p_idx == 0 else f"{s.title} (cont.)"
                tk = s.takeaway if p_idx == len(table_parts) - 1 else ""
                _render_table_slide(prs, slide_num, t, s.subtitle, tbl_chunk, tk)
                slide_num += 1
            continue
        bullet_pages = _split_bullets(s.bullets)
        for p_idx, b_page in enumerate(bullet_pages):
            t = s.title if p_idx == 0 else f"{s.title} (cont.)"
            tk = s.takeaway if p_idx == len(bullet_pages) - 1 else ""
            _render_content_slide(prs, slide_num, t, s.subtitle, b_page, tk)
            slide_num += 1

    buf = io.BytesIO()
    prs.save(buf)
    return guard.write_bytes(output_path, buf.getvalue())
