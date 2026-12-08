
import pymupdf


def extract_pages(pdf_path):
    with pymupdf.open(pdf_path) as doc:
        """
        Extracts the text from the PDF file.
        The dictionary stores it as a page number (key) and the text on the page (value).
        """
        return [
            {"page": i, "text": page.get_text("text")}
            for i, page in enumerate(doc, start=1)
        ]

def check_empty(content):
    if len(content.strip().split())>=1:
        return False
    return True
