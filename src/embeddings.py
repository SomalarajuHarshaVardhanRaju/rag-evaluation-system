import os
from dotenv import load_dotenv
from langchain_google_genai import GoogleGenerativeAIEmbeddings

load_dotenv()

def get_embedding_model():
    """
    Initialize Gemini embedding model.
    """
    api_key = os.getenv("GOOGLE_API_KEY")

    if not api_key:
        raise ValueError("GOOGlE_API_KEY is missing in .env")

    model_name = os.getenv(
        "GEMINI_EMBEDDING_MODEL",
        "gemini-embedding-001"
    )

    embeddings = GoogleGenerativeAIEmbeddings(
        model=model_name,
        google_api_key=api_key,
        task_type="RETRIEVAL_DOCUMENT"
    )

    return embeddings

def generate_emibedding(chunks):
    """
    Convert document chunks into numerical vectors.
    """
    if not chunks:
        raise ValueError("No chunks provided for embedding.")

    embedding_model = get_embedding_model()

    texts = [chunk.page_content for chunk in chunks]

    vectors = embedding_model.embed_documents(texts)

    print(f"Total chunks embedded: {len(vectors)}")
    print(f"Embedding dimensions: {len(vectors[0])}")

    return vectors

if __name__ == "__main__":
    from ingestion import load_pdf
    from chunking import split_documents

    pdf_path = "data/documents/sample_employee_handbook.pdf"

    documents = load_pdf(pdf_path)
    chunks =split_documents(documents)

    vectors = generate_emibedding(chunks)

    print("\nFirst embedding preview:")
    print(vectors[0][:10])