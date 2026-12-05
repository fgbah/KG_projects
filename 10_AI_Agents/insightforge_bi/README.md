# InsightForge: Business Intelligence Assistant

A BI assistant built as a capstone for the [Applied Generative AI Specialization](../../certifications/) (Purdue University Online, delivered by Simplilearn). It combines **Pandas for exact numbers** with **an LLM for strategy**, because LLMs are unreliable at arithmetic: the numbers are computed in code and the model only interprets them.

## How it works

| Component | Implementation |
|---|---|
| Analytics engine | Pandas DataFrame agent (LangChain) that writes and runs Python to answer numeric questions such as medians, totals and counts |
| Hybrid retriever | `InsightForgeRetriever` computes sales, regional, product and customer statistics with Pandas, turns them into text, and indexes them in FAISS together with any text business reports |
| Strategy chain | `ConversationalRetrievalChain` with a custom prompt; when the data shows a decline, it gives 3 actionable recommendations |
| Memory | `ConversationSummaryBufferMemory`, so follow-ups like "why did that happen?" keep their context |
| Routing | Questions with numeric words (median, total, how many…) go to the Pandas agent; everything else goes to the strategy chain |
| UI | A Streamlit dashboard with sales trend, regional and segment charts, plus a chat tab that also draws the chart relevant to each question |

## Files

- `insightforge.py`: retriever, strategy chain and analytics agent
- `app.py`: the Streamlit dashboard and chat
- `data/business_data.csv`: a 12-row sample dataset (2023 sales by region, product and customer segment)
- `requirements.txt`: pinned dependencies (LangChain 0.3 series)

## Run it

```bash
pip install -r requirements.txt
export OPENAI_API_KEY=your-key
streamlit run app.py
```

The Pandas agent executes Python that the model writes (`allow_dangerous_code=True`), so run it only on data and machines you trust.

## Testing

Tested with stand-ins for OpenAI, so no API key was needed: fake embeddings and scripted model replies. On the sample data the statistics come out as total sales 278,000, median 23,000, standard deviation 6,713, with East the top region and Electronics the top product. The dashboard renders all three charts with no errors. A strategy question is answered through the RAG chain. A numeric question is routed to the Pandas agent, which ran `df['Sales'].median()` and returned 23,000. It has not yet been run end to end against GPT-4o.
