# relcheck:begin export
from pypdf import PdfWriter

from demo.pdf_api import read_page


def export(pdf, page, destination):
    writer = PdfWriter()
    writer.add_page(read_page(pdf, page - 1))
    writer.write(destination)
# relcheck:end export
