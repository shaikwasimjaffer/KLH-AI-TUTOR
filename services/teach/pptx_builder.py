from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

# KLH University brand palette (maroon + navy + neutral background)
KLH_MAROON = RGBColor(0x80, 0x00, 0x00)
KLH_NAVY = RGBColor(0x00, 0x21, 0x47)
KLH_LIGHT = RGBColor(0xF6, 0xF7, 0xFB)
KLH_BORDER = RGBColor(0xD5, 0xDA, 0xE5)
KLH_TEXT = RGBColor(0x1E, 0x29, 0x3B)
KLH_MUTED = RGBColor(0x52, 0x60, 0x75)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)


def _add_header_and_footer(
    slide,
    *,
    slide_title: str,
    course_title: str,
    slide_num: int,
    total_slides: int,
    sources_text: str,
) -> None:
    # Subtle light background
    bg = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(7.5))
    bg.fill.solid()
    bg.fill.fore_color.rgb = KLH_LIGHT
    bg.line.fill.background()

    # Top navy bar
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(0.95))
    bar.fill.solid()
    bar.fill.fore_color.rgb = KLH_NAVY
    bar.line.fill.background()

    # Maroon accent stripe
    stripe = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(0.95), Inches(13.333), Inches(0.08))
    stripe.fill.solid()
    stripe.fill.fore_color.rgb = KLH_MAROON
    stripe.line.fill.background()

    # Slide Title
    title_box = slide.shapes.add_textbox(Inches(0.6), Inches(0.18), Inches(10.6), Inches(0.62))
    tf = title_box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = slide_title
    p.font.size = Pt(26)
    p.font.bold = True
    p.font.color.rgb = WHITE

    # KLH logo badge top right
    badge = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, Inches(11.65), Inches(0.18), Inches(1.15), Inches(0.58)
    )
    badge.fill.solid()
    badge.fill.fore_color.rgb = KLH_MAROON
    badge.line.color.rgb = WHITE
    badge.line.width = Pt(1.2)
    btf = badge.text_frame
    btf.vertical_anchor = MSO_ANCHOR.MIDDLE
    bp = btf.paragraphs[0]
    bp.text = "KLH"
    bp.alignment = PP_ALIGN.CENTER
    bp.font.size = Pt(20)
    bp.font.bold = True
    bp.font.color.rgb = WHITE

    # Footer separator
    fline = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.5), Inches(6.88), Inches(12.33), Inches(0.02))
    fline.fill.solid()
    fline.fill.fore_color.rgb = KLH_BORDER
    fline.line.fill.background()

    # Footer citation
    fbox = slide.shapes.add_textbox(Inches(0.55), Inches(6.95), Inches(10.5), Inches(0.42))
    ftf = fbox.text_frame
    ftf.word_wrap = True
    fp = ftf.paragraphs[0]
    fp.text = f"{course_title}  |  Source: {sources_text or 'Course Pack'}"
    fp.font.size = Pt(10)
    fp.font.color.rgb = KLH_MUTED

    # Slide counter
    cbox = slide.shapes.add_textbox(Inches(11.2), Inches(6.95), Inches(1.6), Inches(0.42))
    ctf = cbox.text_frame
    cp = ctf.paragraphs[0]
    cp.text = f"Slide {slide_num} / {total_slides}"
    cp.alignment = PP_ALIGN.RIGHT
    cp.font.size = Pt(10)
    cp.font.bold = True
    cp.font.color.rgb = KLH_NAVY


def _render_bullets_card(slide, left: float, top: float, width: float, height: float, heading: str, bullets: List[Dict[str, Any]], accent: RGBColor = KLH_NAVY) -> None:
    card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height))
    card.fill.solid()
    card.fill.fore_color.rgb = WHITE
    card.line.color.rgb = KLH_BORDER
    card.line.width = Pt(1.2)

    strip = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(0.12))
    strip.fill.solid()
    strip.fill.fore_color.rgb = accent
    strip.line.fill.background()

    tx = slide.shapes.add_textbox(Inches(left + 0.35), Inches(top + 0.3), Inches(width - 0.7), Inches(height - 0.5))
    tf = tx.text_frame
    tf.word_wrap = True
    if heading:
        hp = tf.paragraphs[0]
        hp.text = heading
        hp.font.size = Pt(20)
        hp.font.bold = True
        hp.font.color.rgb = accent
        hp.space_after = Pt(12)
        first = False
    else:
        first = True

    for b in bullets:
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        src = b.get("source") or {}
        cite = f"  [{src.get('file', '')}, p. {src.get('page', 1)}]" if src.get("file") else ""
        p.text = f"• {b.get('text', '')}{cite}"
        p.font.size = Pt(16)
        p.font.color.rgb = KLH_TEXT
        p.space_after = Pt(14)


def build_lesson_pptx(lesson: Dict[str, Any], course_title: str, notice: Optional[str], out_path: Path) -> Path:
    """Generate a KLH 16:9 .pptx deck with 4+ layouts, footer citations, notice, and speaker notes."""
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    slides_data = lesson.get("slides", [])
    total = len(slides_data)

    for s in slides_data:
        slide = prs.slides.add_slide(blank)
        layout = str(s.get("layout", "bullets")).lower()
        bullets = s.get("bullets", [])
        slide_num = int(s.get("n", 1))
        title = str(s.get("title", f"Slide {slide_num}"))

        # Gather unique citations for footer
        seen = []
        for b in bullets:
            src = b.get("source") or {}
            label = f"{src.get('file', '')}, p. {src.get('page', 1)}" if src.get("file") else ""
            if label and label not in seen:
                seen.append(label)
        sources_text = "; ".join(seen[:3])

        if layout == "title":
            # Hero title slide (navy background + maroon accent + KLH badge)
            hero = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(7.5))
            hero.fill.solid()
            hero.fill.fore_color.rgb = KLH_NAVY
            hero.line.fill.background()

            accent_bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(5.65), Inches(13.333), Inches(0.14))
            accent_bar.fill.solid()
            accent_bar.fill.fore_color.rgb = KLH_MAROON
            accent_bar.line.fill.background()

            badge = slide.shapes.add_shape(
                MSO_SHAPE.ROUNDED_RECTANGLE, Inches(11.3), Inches(0.45), Inches(1.45), Inches(0.72)
            )
            badge.fill.solid()
            badge.fill.fore_color.rgb = KLH_MAROON
            badge.line.color.rgb = WHITE
            btf = badge.text_frame
            btf.vertical_anchor = MSO_ANCHOR.MIDDLE
            bp = btf.paragraphs[0]
            bp.text = "KLH"
            bp.alignment = PP_ALIGN.CENTER
            bp.font.size = Pt(24)
            bp.font.bold = True
            bp.font.color.rgb = WHITE

            kicker = slide.shapes.add_textbox(Inches(0.9), Inches(1.4), Inches(10.0), Inches(0.6))
            kp = kicker.text_frame.paragraphs[0]
            kp.text = f"{course_title.upper()}  •  {str(lesson.get('level', 'beginner')).upper()} LEVEL"
            kp.font.size = Pt(14)
            kp.font.bold = True
            kp.font.color.rgb = RGBColor(0xE2, 0xE8, 0xF0)

            tbox = slide.shapes.add_textbox(Inches(0.9), Inches(2.15), Inches(11.4), Inches(1.9))
            ttf = tbox.text_frame
            ttf.word_wrap = True
            tp = ttf.paragraphs[0]
            tp.text = title or lesson.get("topic", "KLH-AI Tutor Lesson")
            tp.font.size = Pt(44)
            tp.font.bold = True
            tp.font.color.rgb = WHITE

            sub = slide.shapes.add_textbox(Inches(0.9), Inches(4.25), Inches(11.2), Inches(1.1))
            stf = sub.text_frame
            stf.word_wrap = True
            sp = stf.paragraphs[0]
            sp.text = "  •  ".join(b.get("text", "") for b in bullets[:2]) or "Grounded AI Lecture with Voice-Over"
            sp.font.size = Pt(18)
            sp.font.color.rgb = RGBColor(0xCB, 0xD5, 0xE1)

            if notice:
                nbox = slide.shapes.add_shape(
                    MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.9), Inches(6.05), Inches(11.5), Inches(0.85)
                )
                nbox.fill.solid()
                nbox.fill.fore_color.rgb = KLH_MAROON
                nbox.line.fill.background()
                ntf = nbox.text_frame
                ntf.word_wrap = True
                ntf.vertical_anchor = MSO_ANCHOR.MIDDLE
                np = ntf.paragraphs[0]
                np.text = f"NOTICE: {notice}"
                np.font.size = Pt(13)
                np.font.bold = True
                np.font.color.rgb = WHITE
        else:
            _add_header_and_footer(
                slide,
                slide_title=title,
                course_title=course_title,
                slide_num=slide_num,
                total_slides=total,
                sources_text=sources_text,
            )

            if layout == "compare" and len(bullets) >= 2:
                mid = (len(bullets) + 1) // 2
                _render_bullets_card(slide, 0.65, 1.45, 5.8, 5.05, "Key Aspect A", bullets[:mid], KLH_NAVY)
                _render_bullets_card(slide, 6.88, 1.45, 5.8, 5.05, "Key Aspect B", bullets[mid:], KLH_MAROON)
            elif layout == "diagram":
                # Flow-box visual diagram layout built natively with editable PPTX shapes
                n = max(1, min(len(bullets), 4))
                gap = 0.35
                box_w = (12.0 - gap * (n - 1)) / n
                for idx, b in enumerate(bullets[:n]):
                    x = 0.66 + idx * (box_w + gap)
                    box = slide.shapes.add_shape(
                        MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(2.2), Inches(box_w), Inches(3.2)
                    )
                    box.fill.solid()
                    box.fill.fore_color.rgb = WHITE
                    box.line.color.rgb = KLH_NAVY if idx % 2 == 0 else KLH_MAROON
                    box.line.width = Pt(2.0)
                    tf = box.text_frame
                    tf.word_wrap = True
                    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
                    p0 = tf.paragraphs[0]
                    p0.text = f"Step {idx + 1}"
                    p0.alignment = PP_ALIGN.CENTER
                    p0.font.size = Pt(14)
                    p0.font.bold = True
                    p0.font.color.rgb = KLH_MAROON if idx % 2 else KLH_NAVY
                    p0.space_after = Pt(10)
                    p1 = tf.add_paragraph()
                    p1.text = b.get("text", "")
                    p1.alignment = PP_ALIGN.CENTER
                    p1.font.size = Pt(15)
                    p1.font.color.rgb = KLH_TEXT
                    if idx < n - 1:
                        arrow = slide.shapes.add_shape(
                            MSO_SHAPE.RIGHT_ARROW,
                            Inches(x + box_w + 0.05),
                            Inches(3.6),
                            Inches(gap - 0.1),
                            Inches(0.4),
                        )
                        arrow.fill.solid()
                        arrow.fill.fore_color.rgb = KLH_MAROON
                        arrow.line.fill.background()
            elif layout == "table":
                rows = len(bullets) + 1
                tbl_shape = slide.shapes.add_table(rows, 2, Inches(0.7), Inches(1.55), Inches(11.9), Inches(4.85))
                table = tbl_shape.table
                table.columns[0].width = Inches(8.6)
                table.columns[1].width = Inches(3.3)
                table.cell(0, 0).text = "Key Concept"
                table.cell(0, 1).text = "Source Citation"
                for c in range(2):
                    cell = table.cell(0, c)
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = KLH_NAVY
                    cell.text_frame.paragraphs[0].font.color.rgb = WHITE
                    cell.text_frame.paragraphs[0].font.bold = True
                    cell.text_frame.paragraphs[0].font.size = Pt(15)
                for idx, b in enumerate(bullets, start=1):
                    src = b.get("source") or {}
                    table.cell(idx, 0).text = b.get("text", "")
                    table.cell(idx, 1).text = f"{src.get('file', '')}, p. {src.get('page', 1)}"
                    for c in range(2):
                        p = table.cell(idx, c).text_frame.paragraphs[0]
                        p.font.size = Pt(14)
                        p.font.color.rgb = KLH_TEXT
            elif layout == "worked_example":
                _render_bullets_card(slide, 0.7, 1.45, 11.9, 5.05, "Step-by-Step Worked Example", bullets, KLH_MAROON)
            elif layout == "summary":
                _render_bullets_card(slide, 0.7, 1.45, 11.9, 3.6, "Key Takeaways", bullets, KLH_NAVY)
                chk = s.get("check_question")
                if chk:
                    qbox = slide.shapes.add_shape(
                        MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.7), Inches(5.3), Inches(11.9), Inches(1.25)
                    )
                    qbox.fill.solid()
                    qbox.fill.fore_color.rgb = KLH_MAROON
                    qbox.line.fill.background()
                    qtf = qbox.text_frame
                    qtf.word_wrap = True
                    qtf.vertical_anchor = MSO_ANCHOR.MIDDLE
                    qp = qtf.paragraphs[0]
                    qp.text = f"Quick Check Question: {chk}"
                    qp.font.size = Pt(16)
                    qp.font.bold = True
                    qp.font.color.rgb = WHITE
            else:
                heading = "Objectives" if layout == "objectives" else "Key Points"
                _render_bullets_card(slide, 0.7, 1.45, 11.9, 5.05, heading, bullets, KLH_NAVY)

        # Full narration in speaker notes (Module 1 requirement p. 4)
        notes_lines = [b.get("narration", "") for b in bullets if b.get("narration")]
        if s.get("check_question"):
            notes_lines.append(f"Check question: {s['check_question']}")
        if notes_lines:
            slide.notes_slide.notes_text_frame.text = "\n\n".join(notes_lines)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".tmp.pptx")
    prs.save(str(tmp))
    tmp.replace(out_path)
    return out_path
