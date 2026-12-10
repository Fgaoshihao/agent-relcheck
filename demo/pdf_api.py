"""Shared PDF page reader."""
# relcheck:begin read-page
from pypdf import PdfReader


def read_page(pdf, index):
    """Return a page using a zero-based index."""
    pages = PdfReader(pdf).pages
    if not 0 <= index < len(pages):
        raise ValueError(f"page index out of range: {index}")
    return pages[index]
# relcheck:end read-page
