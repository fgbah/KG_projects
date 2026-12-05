"""InsightForge Streamlit app: BI dashboard plus a chat assistant.

Run:  streamlit run app.py
"""
import plotly.express as px
import streamlit as st

from insightforge import build_analytics_agent, build_insight_chain, load_data, make_llm

NUMERIC_WORDS = ("median", "average", "mean", "total", "sum", "how many", "std", "count", "max", "min")


def show_dashboard(df):
    st.header("📊 InsightForge Analytics Dashboard")
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Sales Trends")
        st.plotly_chart(px.line(df, x="Date", y="Sales", title="Revenue Over Time"))
    with col2:
        st.subheader("Regional Performance")
        st.plotly_chart(px.bar(df, x="Region", y="Sales", color="Product", barmode="group"))
    st.subheader("Customer Segmentation")
    st.plotly_chart(px.pie(df, values="Sales", names="Segment", hole=0.3))


def generate_visuals(df, query):
    """Shows the chart that matches the question."""
    query = query.lower()
    if "trend" in query or "time" in query:
        st.plotly_chart(px.line(df, x="Date", y="Sales", title="Sales Trend Analysis"))
    elif "region" in query:
        st.plotly_chart(px.bar(df, x="Region", y="Sales", color="Segment", title="Regional Breakdown"))
    elif "product" in query:
        st.plotly_chart(px.sunburst(df, path=["Region", "Product"], values="Sales"))


st.set_page_config(page_title="InsightForge", layout="wide")
df = load_data()

if "chain" not in st.session_state:
    llm = make_llm()
    st.session_state.chain = build_insight_chain(df, llm)
    st.session_state.analytics = build_analytics_agent(df, llm)
    st.session_state.history = []

dashboard_tab, chat_tab = st.tabs(["Dashboard", "Ask InsightForge"])

with dashboard_tab:
    show_dashboard(df)

with chat_tab:
    for role, text in st.session_state.history:
        with st.chat_message(role):
            st.write(text)
    question = st.chat_input("Ask about sales, regions, products or customers…")
    if question:
        with st.chat_message("user"):
            st.write(question)
        with st.chat_message("assistant"):
            # Hybrid routing: numeric questions go to the Pandas agent, strategy questions to the RAG chain
            if any(w in question.lower() for w in NUMERIC_WORDS):
                answer = st.session_state.analytics.invoke({"input": question})["output"]
            else:
                answer = st.session_state.chain.invoke({"question": question})["answer"]
            st.write(answer)
            generate_visuals(df, question)
        st.session_state.history += [("user", question), ("assistant", answer)]
