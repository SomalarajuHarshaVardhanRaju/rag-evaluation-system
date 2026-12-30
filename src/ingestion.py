from pathlib import Path
from langchain_community.document_loaders import PyPDFLoader

def load_pdf(file_path: str):
    """
    Load a PDF document and extract its text page by page.

    """
    path = Path(file_path)

    if not path.exists():
        raise FileNotFoundError(f"PDF not found: {path}")

    if path.suffix.lower() != ".pdf":
        raise ValueError("Only PDF file are supported.")

    loader = PyPDFLoader(str(path))
    documents = loader.load()


    if not documents:
        raise ValueError("No text could be extraced from the PDF.")

    return documents

if __name__ == "__main__":
    pdf_path =  "data/documents/sample_employee_handbook.pdf"

    docs = load_pdf(pdf_path)
    print(f"Total pages: {len(docs)}")

    for page in docs:
        print("\n--- Page Content ---")
        print(page.page_content[:500])
