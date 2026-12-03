from io import BytesIO
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

class PDFQuizExporter:
    def export_to_pdf(self, quiz_data):
        buffer = BytesIO()
        c = canvas.Canvas(buffer, pagesize=letter)
        width, height = letter
        y = height - 50
        c.setFont("Helvetica-Bold", 16)
        c.drawString(50, y, quiz_data.get("title", "Quiz"))
        y -= 30
        c.setFont("Helvetica", 12)
        for i, q in enumerate(quiz_data.get("questions", []), 1):
            if y < 50: c.showPage(); y = height - 50
            c.drawString(50, y, f"{i}. {q['text']}")
            y -= 20
        c.save()
        buffer.seek(0)
        return buffer
