# KG_projects

A portfolio of agentic AI, NLP, machine learning and reinforcement learning projects.

## About me

I'm looking for **ML / AI engineering roles**, especially in NLP and agentic AI. This repository collects my work, from fine-tuning transformer models to an autonomous agent built on the Claude API.

**Skills:** Python · PyTorch · TensorFlow / Keras · Hugging Face Transformers · scikit-learn · pandas · LLM agents (Anthropic SDK) · reinforcement learning (OpenAI Gym)

**Where to start:** the [trading agent](my_personal_agentic_ai/) for agentic AI and LLM engineering, then the [question-answering capstone](01_NLP_Question_Answering/bert_qa_tuning.ipynb) for model fine-tuning.

GitHub: [@fgbah](https://github.com/fgbah)

## ⭐ Featured: Personal Agentic AI Trading Agent

**[`my_personal_agentic_ai/`](my_personal_agentic_ai/)**: an autonomous agent built on the Claude API that reviews its own stock trades and works out how to improve its strategy.

- **Reflects on its trades.** After each trade and at the end of each day, Claude analyzes performance against the live strategy settings and proposes adjustments.
- **Learns in stages.** Suggestions go to `suggestions.json` for a person to approve. Automatic strategy adjustment unlocks only after 50+ clean trades.
- **Protects its data.** It filters out churn (rapid re-entries and panic trades) and won't run reflection until it has a large enough sample. It reads strategy values from config so the model can't invent them.
- **Saves API cost.** It scores each trade idea from 1 to 10 and skips weak technical signals before calling Claude. Position sizing adjusts to the market regime.

Tech: Python, Anthropic SDK (Claude), structured JSON outputs. `agent.py` is the sanitized core agent; the memory, market-regime and config modules it imports are not included in this repo.

## Highlight: question answering over a teacher's guide (capstone)

**[`01_NLP_Question_Answering/bert_qa_tuning.ipynb`](01_NLP_Question_Answering/bert_qa_tuning.ipynb)**: I fine-tuned DistilBERT to answer "How to …?" questions built from the skills in a grade-5 teacher's guide, finding the answer span in the guide's content.

- Over successive training runs, evaluation accuracy rose from **52% to 95%** on 160 validation examples, scoring the predicted start and end of each answer separately.
- The chart below is from the final run. It compares the predicted answer spans (top) with the actual ones (middle) for each example; in the combined view (bottom) they almost always line up.

![Predicted vs actual answer spans for the fine-tuned DistilBERT model](docs/images/qa_predicted_vs_actual.png)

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

Each folder has its own README describing its files.

## Running the notebooks

Most notebooks were written in 2021 against the libraries of the time (for example `transformers` 4.6). To reproduce them, install the version a notebook imports, for example:

```bash
pip install transformers==4.6.1 torch numpy pandas scikit-learn
```
