from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "physical_optics_paper_zh_humanized.md"
OUTPUT = ROOT / "physical_optics_paper_zh_humanized.docx"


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
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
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


def add_body_paragraph(doc, text):
    paragraph = doc.add_paragraph()
    set_paragraph_format(paragraph, first_line=True)
    run = paragraph.add_run(text)
    set_run_font(run, size=12)


def build_docx():
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Inches(1)
    section.bottom_margin = Inches(1)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)

    normal = doc.styles["Normal"]
    set_style_font(normal, size=12)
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

    add_page_number(section.footer.paragraphs[0])

    for raw_line in SOURCE.read_text(encoding="utf-8").splitlines():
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
            add_body_paragraph(doc, line)

    doc.core_properties.title = "基于傅里叶光学的相位型衍射光场调控机制研究"
    doc.core_properties.subject = "物理光学研究论文"
    doc.core_properties.keywords = "物理光学; 傅里叶光学; 相位调制; 衍射光场; 波前整形"
    doc.save(OUTPUT)


if __name__ == "__main__":
    build_docx()
    print(OUTPUT)
