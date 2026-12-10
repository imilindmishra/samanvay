"""Minimal DOCX writer (stdlib zipfile + WordprocessingML); no python-docx.

    d = Docx(); d.para("Subject: ...", bold=True); d.table([["S.No", "Obs"], ["1", "..."]]); d.save(path)
Paragraph runs use Arial; Word, LibreOffice and zipfile/XML readers open the result.
"""
import re, zipfile
from xml.sax.saxutils import escape

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CT = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="xml" ContentType="application/xml"/>'
      '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
      'wordprocessingml.document.main+xml"/></Types>')
RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
        'officeDocument" Target="word/document.xml"/></Relationships>')
_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _run(text, bold=False, size=10, italic=False):
    rpr = (f'<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>{"<w:b/>" if bold else ""}'
           f'{"<w:i/>" if italic else ""}<w:sz w:val="{size * 2}"/></w:rPr>')
    parts = _BAD.sub("", str(text if text is not None else "")).split("\n")
    body = "<w:br/>".join(f'<w:t xml:space="preserve">{escape(p)}</w:t>' for p in parts)
    return f"<w:r>{rpr}{body}</w:r>"


def _p(text, bold=False, size=10, align=None, italic=False, after=120):
    jc = f'<w:jc w:val="{align}"/>' if align else ""
    ppr = f'<w:pPr><w:spacing w:after="{after}"/>{jc}</w:pPr>'
    return f"<w:p>{ppr}{_run(text, bold, size, italic)}</w:p>"


class Docx:
    def __init__(self, landscape=False):
        self.body, self.landscape = [], landscape

    def para(self, text="", bold=False, size=10, align=None, italic=False):
        self.body.append(_p(text, bold, size, align, italic))

    def heading(self, text, size=12):
        self.body.append(_p(text, True, size, after=160))

    def table(self, rows, header=True, size=8):
        """rows: list of lists of cell text; the first row repeats as the header on every page."""
        n = max(len(r) for r in rows)
        borders = "".join(f'<w:{b} w:val="single" w:sz="4" w:space="0" w:color="7B8494"/>'
                          for b in ("top", "left", "bottom", "right", "insideH", "insideV"))
        x = [f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{borders}</w:tblBorders></w:tblPr>'
             "<w:tblGrid>" + '<w:gridCol w:w="1000"/>' * n + "</w:tblGrid>"]
        for i, r in enumerate(rows):
            hd = header and i == 0
            x.append("<w:tr>" + ("<w:trPr><w:tblHeader/></w:trPr>" if hd else ""))
            for cell in list(r) + [""] * (n - len(r)):
                x.append(f"<w:tc>{_p(cell, bold=hd, size=size, after=0)}</w:tc>")
            x.append("</w:tr>")
        self.body.append("".join(x) + "</w:tbl>" + _p("", after=0))

    def xml(self):
        w, h = (16838, 11906) if self.landscape else (11906, 16838)
        orient = ' w:orient="landscape"' if self.landscape else ""
        sect = (f'<w:sectPr><w:pgSz w:w="{w}" w:h="{h}"{orient}/><w:pgMar w:top="1134" w:right="1134" '
                f'w:bottom="1134" w:left="1134" w:header="567" w:footer="567" w:gutter="0"/></w:sectPr>')
        return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}"><w:body>'
                + "".join(self.body) + sect + "</w:body></w:document>")

    def save(self, path):
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", CT)
            z.writestr("_rels/.rels", RELS)
            z.writestr("word/document.xml", self.xml())
        return path
