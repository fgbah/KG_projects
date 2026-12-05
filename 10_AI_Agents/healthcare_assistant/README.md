# Agentic Healthcare Assistant

A virtual medical assistant built as a capstone for the [Applied Generative AI Specialization](../../certifications/) (Purdue University Online, delivered by Simplilearn). One LangChain agent plans a multi-step request, chooses which tools to call, remembers patient context across the conversation, and shows its reasoning live in a Streamlit dashboard.

**Example request:** *"My 70-year-old father has chronic kidney disease. I want to book a nephrologist for him. Also, can you summarize latest treatment methods?"*

The agent works out that it needs three steps and runs them in order:

1. `get_patient_history`: looks up the father's record (stands in for an EHR / patient database)
2. `book_nephrologist_appointment`: books a specialist slot (stands in for a doctor-schedule API)
3. `search_medical_rag`: retrieves treatment guidance from a FAISS vector index (stands in for searching Medline / WHO)

## Architecture

| Component | Implementation |
|---|---|
| Agent | LangChain OpenAI-functions agent with `AgentExecutor`, GPT-4, temperature 0 |
| Planning | A system prompt that tells the agent to check history whenever a relative is mentioned and to use RAG for treatment questions |
| Memory | `ConversationBufferMemory` stored in Streamlit session state, so context carries across turns |
| RAG | FAISS index of synthetic CKD research summaries embedded with OpenAI embeddings (`core_rag.py`) |
| UI | Streamlit chat, a sidebar with the patient context taken from memory, and a live THOUGHT / ACTION / OBSERVATION log fed by a custom callback handler |

The patient record, the booking API and the medical documents are mock or synthetic data. No real patient data is used.

## Files

- `core_rag.py`: builds and saves the FAISS index (`faiss_medical_index/`)
- `agent_ui.py`: the tools, the agent and the Streamlit dashboard
- `requirements.txt`: pinned dependencies (LangChain 0.3 series)

## Run it

```bash
pip install -r requirements.txt
export OPENAI_API_KEY=your-key
python core_rag.py
streamlit run agent_ui.py
```

## Testing

The full flow was checked with stand-ins for OpenAI, so no API key was needed: fake embeddings, and a scripted model that issues the three tool calls. The FAISS index builds; the dashboard renders with no errors; and the agent calls all three tools in order, each step appearing in the sidebar log. It has not yet been run end to end against GPT-4.
