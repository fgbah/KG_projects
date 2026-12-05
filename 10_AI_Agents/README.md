# AI Agents

Agentic AI projects, each using a different architecture. The Claude-powered trading agent is in [`../my_personal_agentic_ai/`](../my_personal_agentic_ai/).

| Project | Architecture | Stack |
|---|---|---|
| [`gtm_multi_agent/`](gtm_multi_agent/) | **Multi-agent pipeline.** A Head Planner, Research, Analyst and Strategy agent turn a product brief into a cited go-to-market plan. Built twice, in n8n and in CrewAI, on one shared MCP research server, to compare the two orchestration platforms. | CrewAI Flows, n8n, MCP, SerpAPI, Streamlit, Google Docs API |
| [`healthcare_assistant/`](healthcare_assistant/) | **Single tool-calling agent.** Plans a multi-step patient request (check history, book a specialist, summarize treatments) with memory and a live reasoning log. | LangChain, GPT-4, FAISS RAG, Streamlit |
| [`insightforge_bi/`](insightforge_bi/) | **Hybrid analytics + RAG.** Pandas computes the numbers and the LLM turns them into strategy, with a BI dashboard. | LangChain, Pandas agent, FAISS, Plotly, Streamlit |
| [`banking_support_multi_agent/`](banking_support_multi_agent/) | **Router + specialist agents (LangGraph).** A classifier sends each message to a feedback handler or a query handler, which open and look up tickets in SQLite. | LangGraph, LangChain, OpenAI, SQLite, Streamlit |
| [`cashflow_agent_ecosystem/`](cashflow_agent_ecosystem/) | **Server-side agent with fallbacks.** Hybrid retrieval and LLM synthesis behind an API, with evaluation, feedback, audit logging and a LoRA fine-tuning script. Runs in deterministic mode without an API key. | Python standard library, SQLite, OpenAI-compatible API, LoRA |

Each folder has its own README covering architecture, setup and testing. None of these was run against a live LLM here, because that needs API keys. Instead, each was tested with stand-in models and offline fixtures: the GTM project with its own 28 tests, the other two with scripted end-to-end runs.
