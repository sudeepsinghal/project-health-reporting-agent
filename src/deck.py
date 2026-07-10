"""Builds the monthly executive presentation as a real, editable .pptx.

Six slides (within the 5-7 requirement):
  1. Title
  2. Portfolio health at a glance (RAG mix + headline)
  3. Cross-project trends
  4. Emerging risks
  5. Project status snapshot (table with RAG chips)
  6. Recommendations & next steps

Design goals: clean, on-brand-neutral, minimal edits needed by the presenter.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.util import Emu, Inches, Pt

# Palette
INK = RGBColor(0x1A, 0x1F, 0x36)
MUTED = RGBColor(0x5B, 0x61, 0x77)
ACCENT = RGBColor(0x2B, 0x59, 0xC3)
BG = RGBColor(0xF4, 0xF6, 0xFB)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
RAG_COLORS = {
    "GREEN": RGBColor(0x1E, 0x9E, 0x62),
    "AMBER": RGBColor(0xE0, 0x9F, 0x1E),
    "RED": RGBColor(0xD1, 0x4B, 0x3F),
    "UNKNOWN": RGBColor(0x8A, 0x90, 0xA2),  # grey: insufficient data to rate
}
SLIDE_W, SLIDE_H = Inches(13.333), Inches(7.5)


def _blank(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def _rect(slide, x, y, w, h, fill=None, line=None):
    from pptx.enum.shapes import MSO_SHAPE
    shp = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, x, y, w, h)
    shp.shadow.inherit = False
    if fill is None:
        shp.fill.background()
    else:
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line
    return shp


def _text(slide, x, y, w, h, text, size=18, bold=False, color=INK,
          align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, font="Calibri"):
    tb = slide.shapes.add_textbox(x, y, w, h)
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = font
    return tb


def _bullets(slide, x, y, w, h, items, size=16, color=INK, gap=6):
    tb = slide.shapes.add_textbox(x, y, w, h)
    tf = tb.text_frame
    tf.word_wrap = True
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(gap)
        run = p.add_run()
        run.text = "•  " + item
        run.font.size = Pt(size)
        run.font.color.rgb = color
        run.font.name = "Calibri"
    return tb


def _footer(slide, idx):
    _text(slide, Inches(0.5), Inches(7.05), Inches(8), Inches(0.3),
          "Project Health Portfolio Review  ·  Professional Services",
          size=9, color=MUTED)
    _text(slide, Inches(11.5), Inches(7.05), Inches(1.3), Inches(0.3),
          str(idx), size=9, color=MUTED, align=PP_ALIGN.RIGHT)


def _chip(slide, x, y, rag, w=Inches(1.15), h=Inches(0.4)):
    _rect(slide, x, y, w, h, fill=RAG_COLORS.get(rag, MUTED))
    _text(slide, x, y - Inches(0.02), w, h, rag, size=13, bold=True,
          color=WHITE, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)


# --------------------------------------------------------------------------- #
def build_deck(synthesis: dict, out_path: str | Path = "output/Monthly_Portfolio_Review.pptx"
               ) -> Path:
    agg = synthesis["aggregate"]
    prs = Presentation()
    prs.slide_width, prs.slide_height = SLIDE_W, SLIDE_H

    _slide_title(prs, agg)
    _slide_glance(prs, synthesis, agg)
    _slide_list(prs, "Cross-Project Trends", synthesis["trends"], 3, ACCENT)
    _slide_list(prs, "Emerging Risks", synthesis["risks"], 4, RAG_COLORS["RED"])
    _slide_snapshot(prs, agg)
    _slide_list(prs, "Recommendations & Next Steps",
                synthesis["recommendations"], 6, RAG_COLORS["GREEN"])

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(out_path)
    return out_path


def _slide_title(prs, agg):
    s = _blank(prs)
    _rect(s, 0, 0, SLIDE_W, SLIDE_H, fill=INK)
    _rect(s, 0, Inches(4.55), SLIDE_W, Inches(0.06), fill=ACCENT)
    _text(s, Inches(0.9), Inches(2.6), Inches(11.5), Inches(1.2),
          "Monthly Project Health Review", size=44, bold=True, color=WHITE)
    _text(s, Inches(0.9), Inches(3.7), Inches(11.5), Inches(0.6),
          "Professional Services  ·  Portfolio Status for Leadership",
          size=20, color=RGBColor(0xC5, 0xCD, 0xE0))
    asof = agg.get("as_of") or datetime.now().strftime("%Y-%m-%d")
    _text(s, Inches(0.9), Inches(4.8), Inches(11.5), Inches(0.5),
          f"As of {asof}  ·  {agg['n_projects']} active projects", size=16,
          color=RGBColor(0x9A, 0xA5, 0xC0))


def _slide_glance(prs, synthesis, agg):
    s = _blank(prs)
    _rect(s, 0, 0, SLIDE_W, SLIDE_H, fill=BG)
    _text(s, Inches(0.6), Inches(0.4), Inches(12), Inches(0.7),
          "Portfolio Health at a Glance", size=30, bold=True, color=INK)
    _rect(s, Inches(0.6), Inches(1.15), Inches(4.2), Inches(0.045), fill=ACCENT)

    # RAG count cards
    rc = agg["rag_counts"]
    x = Inches(0.6)
    for rag in ("RED", "AMBER", "GREEN"):
        _rect(s, x, Inches(1.6), Inches(3.9), Inches(1.9), fill=WHITE)
        _rect(s, x, Inches(1.6), Inches(0.14), Inches(1.9), fill=RAG_COLORS[rag])
        _text(s, x + Inches(0.35), Inches(1.75), Inches(3.4), Inches(1.0),
              str(rc[rag]), size=54, bold=True, color=RAG_COLORS[rag])
        _text(s, x + Inches(0.35), Inches(2.95), Inches(3.4), Inches(0.5),
              f"{rag} projects", size=16, bold=True, color=MUTED)
        x += Inches(4.15)

    _rect(s, Inches(0.6), Inches(3.9), Inches(12.1), Inches(1.0), fill=INK)
    _text(s, Inches(0.9), Inches(4.02), Inches(11.6), Inches(0.8),
          synthesis["headline"], size=19, bold=True, color=WHITE,
          anchor=MSO_ANCHOR.MIDDLE)

    # Direction of travel
    deteriorating = [n for n, d in agg["directions"].items() if d == "deteriorating"]
    improving = [n for n, d in agg["directions"].items() if d == "improving"]
    dt = []
    if deteriorating:
        dt.append(f"Deteriorating: {', '.join(deteriorating)}")
    if improving:
        dt.append(f"Improving: {', '.join(improving)}")
    unknown = [n for n, r in agg["latest"].items() if r["rag"] == "UNKNOWN"]
    if unknown:
        dt.append(f"Insufficient data to rate: {', '.join(unknown)}")
    if not dt:
        dt.append("Direction of travel: stable across the portfolio "
                  "(single reporting period).")
    _text(s, Inches(0.6), Inches(5.15), Inches(12), Inches(0.4),
          "Direction of travel", size=15, bold=True, color=INK)
    _bullets(s, Inches(0.6), Inches(5.55), Inches(12), Inches(1.2), dt, size=15,
             color=MUTED)
    _footer(s, 2)


def _slide_list(prs, title, items, idx, bar_color):
    s = _blank(prs)
    _rect(s, 0, 0, SLIDE_W, SLIDE_H, fill=BG)
    _text(s, Inches(0.6), Inches(0.4), Inches(12), Inches(0.7),
          title, size=30, bold=True, color=INK)
    _rect(s, Inches(0.6), Inches(1.15), Inches(4.2), Inches(0.045), fill=bar_color)
    card_y = Inches(1.6)
    items = items[:5]
    for it in items:
        h = Inches(0.95) if len(it) > 90 else Inches(0.75)
        _rect(s, Inches(0.6), card_y, Inches(12.1), h, fill=WHITE)
        _rect(s, Inches(0.6), card_y, Inches(0.1), h, fill=bar_color)
        _text(s, Inches(0.95), card_y + Inches(0.05), Inches(11.5), h - Inches(0.1),
              it, size=16, color=INK, anchor=MSO_ANCHOR.MIDDLE)
        card_y += h + Inches(0.18)
    _footer(s, idx)


def _slide_snapshot(prs, agg):
    s = _blank(prs)
    _rect(s, 0, 0, SLIDE_W, SLIDE_H, fill=BG)
    _text(s, Inches(0.6), Inches(0.4), Inches(12), Inches(0.7),
          "Project Status Snapshot", size=30, bold=True, color=INK)
    _rect(s, Inches(0.6), Inches(1.15), Inches(4.2), Inches(0.045), fill=ACCENT)

    y = Inches(1.6)
    # header row
    cols = [("Project", Inches(3.6)), ("RAG", Inches(1.4)),
            ("Risk", Inches(1.2)), ("Key driver", Inches(5.9))]
    x = Inches(0.6)
    for label, w in cols:
        _text(s, x, y, w, Inches(0.4), label, size=13, bold=True, color=MUTED)
        x += w
    y += Inches(0.5)

    for name, r in sorted(agg["latest"].items(),
                          key=lambda kv: kv[1]["risk_score"], reverse=True):
        _rect(s, Inches(0.6), y, Inches(12.1), Inches(0.75), fill=WHITE)
        _text(s, Inches(0.75), y, Inches(3.5), Inches(0.75), name, size=14,
              bold=True, color=INK, anchor=MSO_ANCHOR.MIDDLE)
        _chip(s, Inches(4.2), y + Inches(0.17), r["rag"])
        _text(s, Inches(5.6), y, Inches(1.2), Inches(0.75),
              f"{r['risk_score']:.2f}", size=14, color=MUTED,
              anchor=MSO_ANCHOR.MIDDLE)
        driver = next((f["evidence"] for f in r["factors"].values()
                       if f["available"] and f["score"]),
                      "No adverse signals in available data.")
        _text(s, Inches(6.8), y, Inches(5.75), Inches(0.75), driver, size=12,
              color=INK, anchor=MSO_ANCHOR.MIDDLE)
        y += Inches(0.9)

    _text(s, Inches(0.6), Inches(6.7), Inches(12), Inches(0.35),
          "RAG derived deterministically from schedule, progress, milestones, "
          "blockers and critical-path signals.", size=11, color=MUTED)
    _footer(s, 5)
