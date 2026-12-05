# KG_projects

A collection of machine learning, NLP and reinforcement learning projects, mostly as Jupyter notebooks.

| Folder | Contents |
|---|---|
| [`01_NLP_Question_Answering/`](01_NLP_Question_Answering/) | Extractive question answering with BERT and DistilBERT: fine-tuning, teacher-student training, visualization |
| [`02_Text_Embedding_Similarity/`](02_Text_Embedding_Similarity/) | Sentence embeddings with BERT and sentence-transformers, semantic similarity scoring |
| [`03_Text_Summarization/`](03_Text_Summarization/) | Abstractive summarization (basic and PyTorch versions) |
| [`04_Sentiment_Analysis/`](04_Sentiment_Analysis/) | Aspect-based sentiment analysis demo |
| [`05_Machine_Learning_Projects/`](05_Machine_Learning_Projects/) | Big data processing final project, protein-data clustering (K-means, mixture models), loan prediction, other course projects |
| [`06_Reinforcement_Learning/`](06_Reinforcement_Learning/) | A Pong-playing agent trained with deep Q-learning (DQN) on OpenAI Gym |
| [`07_Utilities_Configuration/`](07_Utilities_Configuration/) | Small helper, tutorial and Streamlit template notebooks |
| [`08_Text_Classification/`](08_Text_Classification/) | TextCNN sentence classifier in TensorFlow |
| [`my_personal_agentic_ai/`](my_personal_agentic_ai/) | A Claude-powered trading agent that reviews its own trades and suggests strategy changes |

Each folder has its own README describing its files.

## Running the notebooks

Most notebooks were written in 2021 against the libraries of the time (for example `transformers` 4.6). To reproduce them, install the version a notebook imports, for example:

```bash
pip install transformers==4.6.1 torch numpy pandas scikit-learn
```
