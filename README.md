# AI Engineering Portfolio

A portfolio of agentic AI, NLP, machine learning and reinforcement learning projects.

## About me

I'm looking for **ML / AI engineering roles**, especially in NLP and agentic AI. This repository collects my work, from fine-tuning transformer models to an autonomous agent built on the Claude API.

**Skills:** Python · LLM agents (Anthropic SDK, LangChain, CrewAI, n8n) · MCP · RAG (FAISS) · PyTorch · Hugging Face Transformers & PEFT/LoRA · TensorFlow / Keras · scikit-learn · pandas · Streamlit · reinforcement learning (OpenAI Gym)

**Where to start:** the [trading agent](my_personal_agentic_ai/) and the [multi-agent GTM system](10_AI_Agents/gtm_multi_agent/) for agentic AI, then the [question-answering capstone](01_NLP_Question_Answering/bert_qa_tuning.ipynb) for model fine-tuning.

**Certifications:** Applied Agentic AI: Systems, Design & Impact (Microsoft and Simplilearn) · Applied Generative AI Specialization (Purdue University Online) · Advanced Generative AI: Image Generation (Simplilearn). [Details and certificates](certifications/)

GitHub: [@fgbah](https://github.com/fgbah)

## ⭐ Featured: Personal Agentic AI Trading Agent

**[`my_personal_agentic_ai/`](my_personal_agentic_ai/)**: an autonomous agent built on the Claude API that reviews its own stock trades and works out how to improve its strategy.

- **Reflects on its trades.** After each trade and at the end of each day, Claude analyzes performance against the live strategy settings and proposes adjustments.
- **Learns in stages.** Suggestions go to `suggestions.json` for a person to approve. Automatic strategy adjustment unlocks only after 50+ clean trades.
- **Protects its data.** It filters out churn (rapid re-entries and panic trades) and won't run reflection until it has a large enough sample. It reads strategy values from config so the model can't invent them.
- **Saves API cost.** It scores each trade idea from 1 to 10 and skips weak technical signals before calling Claude. Position sizing adjusts to the market regime.

Tech: Python, Anthropic SDK (Claude), structured JSON outputs. `agent.py` is the sanitized core agent; the memory, market-regime and config modules it imports are not included in this repo.

## AI agents

| Project | What it does | Stack |
|---|---|---|
| [Multi-agent GTM planner](10_AI_Agents/gtm_multi_agent/) | Four agents (Head Planner, Research, Analyst, Strategy) research a market and write a cited go-to-market plan. Built in both **n8n** and **CrewAI** on one shared **MCP** research server, with 28 automated tests. | CrewAI Flows, n8n, MCP, SerpAPI, Google Docs API |
| [Healthcare assistant](10_AI_Agents/healthcare_assistant/) | A tool-calling agent that checks patient history, books a specialist and summarizes treatments, with memory and a live reasoning log. | LangChain, FAISS RAG, Streamlit |
| [InsightForge BI](10_AI_Agents/insightforge_bi/) | Pandas computes exact business metrics and an LLM turns them into strategy, alongside a BI dashboard. | LangChain Pandas agent, FAISS, Plotly |
| [Banking support multi-agent](10_AI_Agents/banking_support_multi_agent/) | A LangGraph classifier routes customer messages to a feedback agent or a query agent, which open and look up tickets in SQLite, with LLMOps evaluation and a trace log. | LangGraph, LangChain, SQLite, sentence-transformers, Streamlit |
| [Cashflow agent ecosystem](10_AI_Agents/cashflow_agent_ecosystem/) | A small-business cashflow agent: hybrid retrieval, server-side LLM calls with a deterministic fallback, evaluation, feedback and audit logging behind a dashboard, plus a LoRA fine-tuning script. Runs without an API key. | Python standard library, SQLite, OpenAI-compatible API, LoRA |

## Highlight: question answering over a teacher's guide (capstone)

**[`01_NLP_Question_Answering/bert_qa_tuning.ipynb`](01_NLP_Question_Answering/bert_qa_tuning.ipynb)**: I fine-tuned DistilBERT to answer "How to …?" questions built from the skills in a grade-5 teacher's guide, finding the answer span in the guide's content.

Across the four training runs saved in the notebook, validation accuracy rose from **52% to 95%**. Accuracy is measured on 160 validation examples: the model must point to where each answer starts and ends in the text, and the start and end are scored separately.

![Bar chart of validation accuracy by training run: 52%, 70%, 94%, 95%](docs/images/qa_accuracy_by_run.png)

## All projects

| Folder | Contents |
|---|---|
| [`my_personal_agentic_ai/`](my_personal_agentic_ai/) | A Claude-powered trading agent that reviews its own trades and suggests strategy changes |
| [`01_NLP_Question_Answering/`](01_NLP_Question_Answering/) | Extractive question answering with BERT and DistilBERT: fine-tuning, teacher-student training, visualization |
| [`02_Text_Embedding_Similarity/`](02_Text_Embedding_Similarity/) | Sentence embeddings with BERT and sentence-transformers, semantic similarity scoring |
| [`03_Text_Summarization/`](03_Text_Summarization/) | Abstractive summarization (basic and PyTorch versions) |
| [`04_Sentiment_Analysis/`](04_Sentiment_Analysis/) | Aspect-based sentiment analysis demo |
| [`05_Machine_Learning_Projects/`](05_Machine_Learning_Projects/) | Big data processing final project, protein-data clustering (K-means, mixture models), loan prediction, other course projects |
| [`06_Reinforcement_Learning/`](06_Reinforcement_Learning/) | A Pong-playing agent trained with deep Q-learning (DQN) on OpenAI Gym |
| [`07_Utilities_Configuration/`](07_Utilities_Configuration/) | Small helper, tutorial and Streamlit template notebooks |
| [`08_Text_Classification/`](08_Text_Classification/) | TextCNN sentence classifier in TensorFlow |
| [`09_Generative_AI/`](09_Generative_AI/) | LoRA fine-tuning of BERT for sentiment (74.5% held-out accuracy training 0.27% of the weights), and CLIP zero-shot image classification |
| [`10_AI_Agents/`](10_AI_Agents/) | Multi-agent GTM planner (n8n + CrewAI + MCP), healthcare assistant, InsightForge BI, banking support multi-agent (LangGraph), cashflow agent ecosystem |
| [`11_Data_Engineering/`](11_Data_Engineering/) | Man of the Match Ledger: a multi-source ingestion agent, SQLite with an audit log, JSON export and a static website |
| [`certifications/`](certifications/) | Certificates in agentic and generative AI |

Each folder has its own README describing its files.

## Running the notebooks

Most notebooks were written in 2021 against the libraries of the time (for example `transformers` 4.6). To reproduce them, install the version a notebook imports, for example:

```bash
pip install transformers==4.6.1 torch numpy pandas scikit-learn
```
