# Banking customer-support multi-agent system

Capstone for the Purdue / Simplilearn Applied Generative AI Specialization. A LangGraph graph routes each customer message to one of three agents, which read and write a SQLite support-ticket database.

## Architecture

```
customer message ──► Classifier agent ──┬─► Feedback handler ──► thank-you reply, or a new ticket for a complaint
                                        └─► Query handler ─────► looks up ticket status in SQLite
```

| Agent | Job |
|---|---|
| **Classifier** | Labels the message as positive feedback, negative feedback or a query |
| **Feedback handler** | Thanks the customer for positive feedback. For a complaint, opens a ticket and returns its number |
| **Query handler** | Pulls a ticket number out of the message and reports its status, including escalated and missing tickets |

The agents share one typed state object, and the graph logs every step, so each routing decision can be traced.

## What's in the notebook

1. A SQLite support-ticket database seeded with demo tickets
2. The LLM setup and the shared agent state
3. The three agent node functions and the LangGraph graph
4. Seven demos: the three examples from the brief plus edge cases (an escalated ticket, a complex complaint, a ticket that doesn't exist, feedback with no name)
5. LLMOps evaluation: classification accuracy and response similarity using sentence-transformers
6. An agent trace log with a breakdown of each plan
7. A reference Streamlit `app.py` for a chat front end

## Stack

LangGraph, LangChain, OpenAI, SQLite, sentence-transformers, scikit-learn, Streamlit

## Running it

Open `banking_multi_agent_capstone.ipynb` in Google Colab and add `OPENAI_API_KEY` under Colab **Secrets**; the notebook reads the key from there. Customer names in the demos are made up.
