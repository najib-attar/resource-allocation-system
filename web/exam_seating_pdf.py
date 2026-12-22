"""Printable, text-searchable seating diagrams."""
from io import BytesIO
from pathlib import Path


def seating_pdf(title, rooms, *, crns=(), exam_time="", locale="en"):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import simpleSplit
    import reportlab
    from .i18n import gettext

    regular, bold = "ExamSeating", "ExamSeatingBold"
    fonts = set(pdfmetrics.getRegisteredFontNames())
    font_directory = Path(reportlab.__file__).resolve().parent / "fonts"
    font_pairs = (
        (Path("C:/Windows/Fonts/arial.ttf"), Path("C:/Windows/Fonts/arialbd.ttf")),
        (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
         Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
        (font_directory / "Vera.ttf", font_directory / "VeraBd.ttf"),
    )
    regular_path, bold_path = next(((normal, strong) for normal, strong in font_pairs
                                    if normal.is_file() and strong.is_file()),
                                   (font_directory / "Vera.ttf", font_directory / "VeraBd.ttf"))
    tr = lambda value: gettext(value, locale)
    if bold not in fonts:
        pdfmetrics.registerFont(TTFont(bold, str(bold_path)))
    if regular not in fonts:
        pdfmetrics.registerFont(TTFont(regular, str(regular_path)))
    output = BytesIO()
    width, height = landscape(A4)
    pdf = Canvas(output, pagesize=(width, height))
    pdf.setTitle(title + " - " + tr("Seating plan"))
    ink, teal = colors.HexColor("#193c50"), colors.HexColor("#007c72")
    details = []
    if crns:
        details.append(tr("CRNs:") + " " + ", ".join(str(crn) for crn in crns))
    if exam_time:
        details.append(str(exam_time))
    detail_lines = simpleSplit(" · ".join(details), regular, 9, width - 60) if details else []
    for room in rooms:
        seats = [seat for row in room["rows"] for block in row["blocks"] for seat in block]
        assigned = sum(seat["student"] is not None for seat in seats)
        unavailable = sum(seat["unavailable"] or seat["reserved"] for seat in seats)
        # Preserve each row's position and aisle boundaries while paginating wide rooms.
        chart = []
        for row in room["rows"]:
            cells = []
            for block in row["blocks"]:
                if cells:
                    cells.append(None)
                cells.extend(block)
            chart.append((row["label"], cells))
        columns = max(len(cells) for _, cells in chart)
        rows_per_page = max(1, int((height - 220 - len(detail_lines) * 12) // 47 + 1))
        for column in range(0, columns, 11):
            for first in range(0, len(chart), rows_per_page):
                pdf.setFillColor(ink)
                title_size = min(18, (width - 60) * 18 / max(1, pdfmetrics.stringWidth(title, bold, 18)))
                pdf.setFont(bold, title_size)
                pdf.drawString(30, height - 38, title)
                pdf.setFont(regular, 12)
                detail_y = height - 56
                pdf.setFont(regular, 9)
                for line in detail_lines:
                    pdf.drawString(30, detail_y, line)
                    detail_y -= 12
                room_y = detail_y - 7
                pdf.setFont(regular, 11)
                pdf.drawString(30, room_y, f"{room['name']}  |  {tr('Seating plan')}")
                desk_y = room_y - 38
                pdf.setFillColor(colors.HexColor("#f1f5f7"))
                pdf.roundRect(30, desk_y, width - 60, 26, 5, fill=1, stroke=0)
                pdf.setFillColor(ink)
                pdf.drawCentredString(width / 2, desk_y + 9, tr("Lecturer's desk"))
                first_row_y = desk_y - 49
                cell_width = min(120, (width - 105) / min(11, columns - column))
                for index, (label, cells) in enumerate(chart[first:first + rows_per_page]):
                    y = first_row_y - index * 47
                    pdf.setFillColor(ink)
                    pdf.setFont(regular, 10)
                    pdf.drawString(31, y + 18, label[:20])
                    for offset, seat in enumerate(cells[column:column + 11]):
                        x = 72 + offset * cell_width
                        if seat is None:
                            pdf.setFillColor(ink)
                            pdf.setFont(regular, 9)
                            pdf.drawCentredString(x + cell_width / 2, y + 17, tr("Aisle"))
                            continue
                        student = seat["student"]
                        pdf.setFillColor(colors.HexColor("#e0f3f0" if student else "#f3f4f5"))
                        pdf.setStrokeColor(teal if student else colors.HexColor("#a6b0bb"))
                        pdf.setDash([] if student or seat["unavailable"] or seat["reserved"] else [3, 2])
                        pdf.roundRect(x, y, cell_width - 5, 39, 5, fill=1, stroke=1)
                        pdf.setDash([])
                        pdf.setFillColor(ink)
                        for value, dy in ((f"{label} {seat['number']}", 25),
                                          (student["number"] if student else
                                           tr("Reserved") if seat["reserved"] else
                                           tr("Unavailable") if seat["unavailable"] else tr("Empty"), 11)):
                            size = min(10, 10 * (cell_width - 11) /
                                       max(1, pdf.stringWidth(value, regular, 10)))
                            pdf.setFont(regular, size)
                            pdf.drawCentredString(x + (cell_width - 5) / 2, y + dy, value)
                pdf.setFillColor(ink)
                pdf.setFont(regular, 10)
                pdf.drawString(30, 55, tr("Assigned seats shown in teal. Empty seats have a dashed outline."))
                pdf.drawString(30, 35, f"{tr('Total')} {len(seats)}  |  {tr('Assigned')} {assigned}  |  "
                                       f"{tr('Empty')} {len(seats) - assigned - unavailable}  |  "
                                       f"{tr('Unavailable')} {unavailable}")
                pdf.drawRightString(width - 30, 35, str(pdf.getPageNumber()))
                pdf.showPage()
    pdf.save()
    output.seek(0)
    return output
