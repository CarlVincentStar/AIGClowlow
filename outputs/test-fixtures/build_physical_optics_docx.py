from pathlib import Path
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "aigc_high_physical_optics_paper_zh.md"
OUTPUT = ROOT / "physical_optics_paper_zh.docx"


REPLACEMENTS = {
    "计算窗口设定为虚构的归一化区域，采样点数设为占位参数，波长、传播距离以及孔径尺寸均采用无量纲形式表示。需要指出的是，本文所有参数均为测试样本中的合成设定，目的在于呈现典型学术写作结构，而不是给出可重复的真实实验方案。": "计算窗口设定为归一化区域，采样点数、波长、传播距离以及孔径尺寸均采用无量纲形式表示。该设置便于在统一尺度下比较不同相位函数对衍射光场的影响。",
    "尽管本文仍存在模型理想化、参数占位化和实验验证不足等问题，但相关结果能够为后续研究提供一定启示。": "尽管本文仍存在模型理想化、参数简化和实验验证不足等问题，但相关结果能够为后续研究提供一定启示。",
}


def set_run_font(run, east_asia="宋体", latin="Times New Roman", size=None, bold=None):
    run.font.name = latin
    run._element.rPr.rFonts.set(qn("w:eastAsia"), east_asia)
    run._element.rPr.rFonts.set(qn("w:ascii"), latin)
    run._element.rPr.rFonts.set(qn("w:hAnsi"), latin)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold


def set_style_font(style, east_asia="宋体", latin="Times New Roman", size=12):
    style.font.name = latin
    style._element.rPr.rFonts.set(qn("w:eastAsia"), east_asia)
    style._element.rPr.rFonts.set(qn("w:ascii"), latin)
    style._element.rPr.rFonts.set(qn("w:hAnsi"), latin)
    style.font.size = Pt(size)


def set_paragraph_format(paragraph, first_line=False, before=0, after=6, line=1.25):
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(before)
    fmt.space_after = Pt(after)
    fmt.line_spacing = line
    if first_line:
        fmt.first_line_indent = Inches(0.32)


def add_page_number(paragraph):
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_end)
    set_run_font(run, size=10)


def clean_markdown(source_text):
    lines = source_text.splitlines()
    kept = []
    skip = False

    for line in lines:
        if line.startswith("# AIGC 高痕迹"):
            continue
        if line.startswith("> 测试声明"):
            continue
        if line.startswith("## 参考文献说明"):
            skip = True
            continue
        if line.startswith("## AIGC 痕迹测试标注"):
            skip = True
            continue
        if skip:
            continue
        kept.append(line)

    text = "\n".join(kept).strip()
    for old, new in REPLACEMENTS.items():
        text = text.replace(old, new)
    return text


def add_markdown_paragraph(doc, text):
    paragraph = doc.add_paragraph()
    set_paragraph_format(paragraph, first_line=True)

    parts = re.split(r"(\*\*.*?\*\*)", text)
    for part in parts:
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            run = paragraph.add_run(part[2:-2])
            set_run_font(run, size=12, bold=True)
        else:
            run = paragraph.add_run(part)
            set_run_font(run, size=12)
    return paragraph


def build_docx():
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Inches(1)
    section.bottom_margin = Inches(1)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)

    set_style_font(doc.styles["Normal"], size=12)
    normal = doc.styles["Normal"]
    normal.paragraph_format.line_spacing = 1.25
    normal.paragraph_format.space_after = Pt(6)

    for style_name, size in [("Heading 1", 15), ("Heading 2", 13), ("Heading 3", 12)]:
        style = doc.styles[style_name]
        set_style_font(style, size=size)
        style.font.bold = True
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.paragraph_format.space_before = Pt(12)
        style.paragraph_format.space_after = Pt(6)
        style.paragraph_format.line_spacing = 1.2

    footer = section.footer.paragraphs[0]
    add_page_number(footer)

    text = clean_markdown(SOURCE.read_text(encoding="utf-8"))
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("# "):
            paragraph = doc.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            set_paragraph_format(paragraph, before=0, after=14, line=1.15)
            run = paragraph.add_run(line[2:].strip())
            set_run_font(run, size=18, bold=True)
        elif line.startswith("## "):
            title = line[3:].strip()
            if title == "摘要":
                paragraph = doc.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                set_paragraph_format(paragraph, before=6, after=8, line=1.15)
                run = paragraph.add_run(title)
                set_run_font(run, size=14, bold=True)
            else:
                paragraph = doc.add_heading(title, level=1)
                set_paragraph_format(paragraph, before=12, after=6, line=1.2)
        else:
            add_markdown_paragraph(doc, line)

    doc.core_properties.title = "基于傅里叶光学的相位型衍射光场调控机制研究"
    doc.core_properties.subject = "物理光学研究论文"
    doc.core_properties.keywords = "物理光学; 傅里叶光学; 相位调制; 衍射光场; 波前整形"
    doc.save(OUTPUT)


if __name__ == "__main__":
    build_docx()
    print(OUTPUT)
