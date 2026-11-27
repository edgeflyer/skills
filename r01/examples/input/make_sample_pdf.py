# 生成示例用的双栏论文 PDF（需要 PyMuPDF）
import fitz

HEADER = 'Journal of Synthetic Tests, Vol. 1'

def lines(page, x, y, texts, size=10, font="helv"):
    for i, t in enumerate(texts):
        page.insert_text((x, y + i * 13), t, fontsize=size, fontname=font)


def make_pdf(path):
    doc = fitz.open()
    # page 1
    p = doc.new_page(width=595, height=842)
    p.insert_text((50, 30), HEADER, fontsize=8)
    p.insert_text((290, 825), "1", fontsize=8)
    p.insert_text((120, 80), "A Study of Column Order", fontsize=18, fontname="hebo")
    lines(p, 50, 110, ["Abstract. This paper studies how reading order is recovered from two column layouts",
                       "and why naive extraction mixes the left and the right columns of a page."], size=10)
    p.insert_text((50, 180), "1 Introduction", fontsize=12, fontname="hebo")
    lines(p, 50, 200, ["LEFTPARA one explains the problem of",
                       "column order in scientific papers and",
                       "why it matters for later analysis."])
    lines(p, 50, 300, ["Figure 1: A diagram of the setup."], size=9)
    lines(p, 305, 180, ["RIGHTPARA two discusses the experi-",
                        "ment results in detail and gives the",
                        "numbers that later sections rely on."])
    # page 2
    p = doc.new_page(width=595, height=842)
    p.insert_text((50, 30), HEADER, fontsize=8)
    p.insert_text((290, 825), "2", fontsize=8)
    p.insert_text((50, 80), "2 Methods", fontsize=12, fontname="hebo")
    lines(p, 50, 100, ["METHODPARA describes the procedure",
                       "used to build the synthetic corpus."])
    p.insert_text((305, 80), "References", fontsize=12, fontname="hebo")
    lines(p, 305, 100, ["[1] Smith J. A paper on layouts. 2020.",
                        "[2] Doe A. Another paper on order. 2021."], size=9)
    # page 3: table
    p = doc.new_page(width=595, height=842)
    p.insert_text((50, 30), HEADER, fontsize=8)
    p.insert_text((290, 825), "3", fontsize=8)
    p.insert_text((100, 110), "Table 1: Results.", fontsize=10)
    cells = [["Model", "Acc", "F1"], ["A", "0.91", "0.88"], ["B", "0.85", "0.80"]]
    x0, y0, cw, rh = 100, 120, 100, 24
    for r in range(4):
        p.draw_line((x0, y0 + r * rh), (x0 + 3 * cw, y0 + r * rh))
    for c in range(4):
        p.draw_line((x0 + c * cw, y0), (x0 + c * cw, y0 + 3 * rh))
    for r, row in enumerate(cells):
        for c, val in enumerate(row):
            p.insert_text((x0 + c * cw + 8, y0 + r * rh + 16), val, fontsize=10)
    # page 4: no text layer (drawing only)
    p = doc.new_page(width=595, height=842)
    p.draw_rect(fitz.Rect(100, 100, 400, 400), color=(0, 0, 0), fill=(0.8, 0.8, 0.8))
    doc.save(path)


if __name__ == "__main__":
    import sys
    make_pdf(sys.argv[1] if len(sys.argv) > 1 else "paper.pdf")
