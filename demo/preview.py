# relcheck:begin preview
from demo.pdf_api import read_page


def preview(pdf, page):
    return read_page(pdf, page - 1).extract_text().strip()
# relcheck:end preview
