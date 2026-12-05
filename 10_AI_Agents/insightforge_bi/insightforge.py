"""InsightForge hybrid engine: Pandas computes the hard numbers, the LLM turns them into strategy.

- InsightForgeRetriever: turns statistical summaries (plus optional text reports) into a FAISS retriever
- build_insight_chain: conversational RAG chain with summary-buffer memory and a strategy prompt
- build_analytics_agent: Pandas DataFrame agent for ad-hoc numeric questions
"""
import pandas as pd
from langchain_core.documents import Document
from langchain_core.prompts import PromptTemplate
from langchain_community.vectorstores import FAISS
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from langchain.chains import ConversationalRetrievalChain
from langchain.memory import ConversationSummaryBufferMemory
from langchain_experimental.agents import create_pandas_dataframe_agent


class InsightForgeRetriever:
    def __init__(self, df):
        self.df = df
        self.embeddings = OpenAIEmbeddings()
        self.vectorstore = None

    def get_statistics(self):
        """Sales, regional, product and customer statistics computed with Pandas."""
        df = self.df
        return {
            "total_sales": int(df["Sales"].sum()),
            "median_sales": float(df["Sales"].median()),
            "std_dev": round(float(df["Sales"].std()), 2),
            "top_region": df.groupby("Region")["Sales"].sum().idxmax(),
            "top_product": df.groupby("Product")["Sales"].sum().idxmax(),
            "customer_segments": df["Segment"].unique().tolist(),
        }

    def get_statistical_summary(self):
        """The statistics as text, so the RAG system can retrieve them."""
        stats = self.get_statistics()
        return (
            f"Business Performance Summary: Total Sales are {stats['total_sales']}. "
            f"Median sale is {stats['median_sales']} with a standard deviation of {stats['std_dev']}. "
            f"The best performing region is {stats['top_region']}. "
            f"The top product category is {stats['top_product']}. "
            f"Customer segments include: {', '.join(stats['customer_segments'])}."
        )

    def sync_to_vector_db(self, business_reports_text=()):
        """Combines the hard stats with any unstructured business reports."""
        stats_doc = Document(page_content=self.get_statistical_summary(), metadata={"source": "stats"})
        report_docs = [Document(page_content=t, metadata={"source": "report"}) for t in business_reports_text]
        self.vectorstore = FAISS.from_documents([stats_doc] + report_docs, self.embeddings)
        return self.vectorstore.as_retriever()


INSIGHT_TEMPLATE = """
You are InsightForge, an expert Business Intelligence Assistant.
Use the following pieces of retrieved context (statistics and reports) to answer the question.
If the data shows a decline, suggest 3 specific actionable recommendations.

Context: {context}
Chat History: {chat_history}
Question: {question}

Strategic Insight:"""


def make_llm():
    return ChatOpenAI(model="gpt-4o", temperature=0)


def build_insight_chain(df, llm, business_reports_text=()):
    retriever = InsightForgeRetriever(df).sync_to_vector_db(business_reports_text)
    memory = ConversationSummaryBufferMemory(
        llm=llm, memory_key="chat_history", return_messages=True, output_key="answer"
    )
    return ConversationalRetrievalChain.from_llm(
        llm=llm,
        retriever=retriever,
        memory=memory,
        combine_docs_chain_kwargs={"prompt": PromptTemplate.from_template(INSIGHT_TEMPLATE)},
    )


def build_analytics_agent(df, llm):
    return create_pandas_dataframe_agent(
        llm, df, verbose=True, allow_dangerous_code=True,  # the agent runs the Python it writes
        agent_executor_kwargs={"handle_parsing_errors": True},
    )


def load_data(path="data/business_data.csv"):
    return pd.read_csv(path, parse_dates=["Date"])
