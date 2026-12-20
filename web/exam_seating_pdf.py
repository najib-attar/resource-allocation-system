"""Printable, text-searchable seating diagrams."""
from io import BytesIO


def seating_pdf(title, rooms):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas

    regular, bold = "ExamSeating", "ExamSeatingBold"
    if regular not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(bold, "VeraBd.ttf"))
        pdfmetrics.registerFont(TTFont(regular, "Vera.ttf"))
    output = BytesIO()
    width, height = landscape(A4)
    pdf = Canvas(output, pagesize=(width, height))
    pdf.setTitle(title + " - Seating plan")
    ink, teal = colors.HexColor("#193c50"), colors.HexColor("#007c72")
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
        for column in range(0, columns, 11):
            for first in range(0, len(chart), 8):
                pdf.setFillColor(ink)
                pdf.setFont(bold, 18)
                pdf.drawString(30, height - 42, title)
                pdf.setFont(regular, 12)
                pdf.drawString(30, height - 62, f"{room['name']}  |  Seating plan")
                pdf.setFillColor(colors.HexColor("#f1f5f7"))
                pdf.roundRect(30, height - 105, width - 60, 26, 5, fill=1, stroke=0)
                pdf.setFillColor(ink)
                pdf.drawCentredString(width / 2, height - 96, "Lecturer's desk")
                cell_width = min(120, (width - 105) / min(11, columns - column))
                for index, (label, cells) in enumerate(chart[first:first + 8]):
                    y = height - 162 - index * 47
                    pdf.setFillColor(ink)
                    pdf.setFont(regular, 10)
                    pdf.drawString(31, y + 18, label[:20])
                    for offset, seat in enumerate(cells[column:column + 11]):
                        x = 72 + offset * cell_width
                        if seat is None:
                            pdf.setFillColor(ink)
                            pdf.setFont(regular, 9)
                            pdf.drawCentredString(x + cell_width / 2, y + 17, "Aisle")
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
                                           "Reserved" if seat["reserved"] else
                                           "Unavailable" if seat["unavailable"] else "Empty", 11)):
                            size = min(10, 10 * (cell_width - 11) /
                                       max(1, pdf.stringWidth(value, regular, 10)))
                            pdf.setFont(regular, size)
                            pdf.drawCentredString(x + (cell_width - 5) / 2, y + dy, value)
                pdf.setFillColor(ink)
                pdf.setFont(regular, 10)
                pdf.drawString(30, 55, "Assigned seats shown in teal. Empty seats have a dashed outline.")
                pdf.drawString(30, 35, f"Total {len(seats)}  |  Assigned {assigned}  |  "
                                       f"Empty {len(seats) - assigned - unavailable}  |  Unavailable {unavailable}")
                pdf.drawRightString(width - 30, 35, str(pdf.getPageNumber()))
                pdf.showPage()
    pdf.save()
    output.seek(0)
    return output
