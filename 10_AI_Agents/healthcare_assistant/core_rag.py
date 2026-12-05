"""Builds a local FAISS vector index from synthetic medical documents (the RAG knowledge base).

Run once before starting the dashboard:  python core_rag.py
"""
from langchain_community.vectorstores import FAISS
from langchain_openai import OpenAIEmbeddings
from langchain_text_splitters import CharacterTextSplitter
from langchain_core.documents import Document

def create_synthetic_medical_index():
    """Simulates a RAG pipeline by creating a local FAISS index
    from synthetic medical documents (e.g., CKD research summaries).
    """
    # 1. Synthetic documents ("Medline" data)
    raw_text_data = [
        "CKD TREATMENT: Standard care involves SGLT2 inhibitors and blood pressure management.",
        "SGLT2 inhibitors (e.g., dapagliflozin) have shown a significant reduction in CKD progression.",
        "Blood pressure control (goal <130/80) using ACE inhibitors or ARBs is critical for kidney protection.",
        "DIET: Dietary protein restriction (0.6-0.8 g/kg/day) is recommended for patients with advanced CKD.",
        "WHO alert: Chronic Kidney Disease affects 10% of the population globally; early detection is key."
    ]

    docs = [Document(page_content=t, metadata={"source": "SyntheticMedline"}) for t in raw_text_data]

    # 2. Split documents
    text_splitter = CharacterTextSplitter(chunk_size=200, chunk_overlap=20)
    split_docs = text_splitter.split_documents(docs)

    # 3. Create Vector DB
    embeddings = OpenAIEmbeddings()
    vectorstore = FAISS.from_documents(split_docs, embeddings)

    # 4. Save locally (for persistence)
    vectorstore.save_local("faiss_medical_index")
    print("Vector database created successfully.")

if __name__ == "__main__":
    create_synthetic_medical_index()
