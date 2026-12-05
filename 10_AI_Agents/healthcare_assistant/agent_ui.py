"""Agentic healthcare assistant: a LangChain tool-calling agent with memory, a FAISS RAG tool and a Streamlit dashboard.

Run:  streamlit run agent_ui.py   (after python core_rag.py)
"""
import streamlit as st
import os
from langchain.agents import tool
from langchain_openai import ChatOpenAI
from langchain.agents import AgentExecutor, create_openai_functions_agent
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain.memory import ConversationBufferMemory
from langchain_community.vectorstores import FAISS
from langchain_openai import OpenAIEmbeddings
from langchain.callbacks.base import BaseCallbackHandler

# --- CONFIGURATION ---
st.set_page_config(page_title="Agentic Healthcare Assistant", layout="wide")
st.title("👨‍⚕️ Agentic Virtual Medical Assistant Dashboard")

# (Optional: Add input field for API Key if not set in environment)
# api_key = st.sidebar.text_input("Enter OpenAI API Key", type="password")
# if api_key: os.environ["OPENAI_API_KEY"] = api_key

# --- 1. MEMORY SETUP ---
if 'agent_memory' not in st.session_state:
    # Retains long-term patient context (e.g., "70-year-old father")
    st.session_state.agent_memory = ConversationBufferMemory(
        memory_key="chat_history", return_messages=True
    )

memory = st.session_state.agent_memory

# --- 2. TOOL DEFINITIONS (Updated with RAG) ---

# Load RAG DB
embeddings = OpenAIEmbeddings()
# Load the FAISS index we created in core_rag.py
vectorstore = FAISS.load_local("faiss_medical_index", embeddings, allow_dangerous_deserialization=True)
retriever = vectorstore.as_retriever()

@tool
def get_patient_history(relation: str) -> str:
    """Retrieves medical history for a family member or the user."""
    # This simulates "EHR DB or Patient DB" lookup
    data = {
        "father": "Age 70, diagnosed with Stage 3 Chronic Kidney Disease (CKD) in 2022. Hypertension managed with Lisinopril."
    }
    return data.get(relation.lower(), "No record found.")

@tool
def book_nephrologist_appointment(patient_name: str) -> str:
    """Checks availability and books a slot with a Nephrologist."""
    # This simulates the "Doctor Schedule API" call
    return f"SUCCESS: Appointment booked for {patient_name} with Dr. Smith (Nephrology) next Tuesday at 10:00 AM."

@tool
def search_medical_rag(query: str) -> str:
    """Searches trusted external sources (RAG) for the latest disease treatment methods."""
    # Executes the real FAISS RAG pipeline
    docs = retriever.invoke(query)
    context = "\n".join([doc.page_content for doc in docs])
    return context

tools = [get_patient_history, book_nephrologist_appointment, search_medical_rag]

# --- 3. AGENT DEFINITION & PLANNING PROMPT ---
llm = ChatOpenAI(model="gpt-4", temperature=0)

system_message = (
    "You are a professional Healthcare Assistant. Use tools to help patients. "
    "Always use 'get_patient_history' when a relationship (e.g., father, son) is mentioned to confirm patient details. "
    "When asked for 'latest treatments', use 'search_medical_rag'."
)

prompt = ChatPromptTemplate.from_messages([
    ("system", system_message),
    MessagesPlaceholder(variable_name="chat_history"),
    ("human", "{input}"),
    MessagesPlaceholder(variable_name="agent_scratchpad"),
])

# Define the Agent
agent = create_openai_functions_agent(llm, tools, prompt)
agent_executor = AgentExecutor(agent=agent, tools=tools, memory=memory, verbose=True)

# --- 4. STREAMLIT UI LAYOUT ---

# Sidebar for Context & Logs
with st.sidebar:
    st.header("1. Patient Context (Memory)")
    
    # Custom display of current memory variables
    mem_vars = memory.load_memory_variables({})
    if mem_vars['chat_history']:
        # Simplified context view: Look for "father" or "70" in memory
        st.write("**Identified Relationships:**")
        history_str = str(mem_vars['chat_history'])
        if "father" in history_str.lower(): st.info("- Father (70 y/o, CKD)")
        if "chronic kidney disease" in history_str.lower(): st.success("- Context: CKD Management")
    else:
        st.write("No prior context.")
    
    st.markdown("---")
    st.header("2. Real-Time Agent Logs")
    # This container will show the thought/action/observation loop
    log_container = st.container()

# Custom Callback to stream Agent logs to the UI container
class StreamlitLogHandler(BaseCallbackHandler):
    def on_agent_action(self, action, **kwargs):
        log_container.code(f"THOUGHT: {action.log}", language="markdown")
        log_container.info(f"ACTION: {action.tool}({action.tool_input})")

    def on_tool_end(self, output, **kwargs):
        log_container.success(f"OBSERVATION: {output}")

log_handler = StreamlitLogHandler()

# Main Chat Interface
st.header("Ask the Healthcare Assistant")

# Display conversation history
for message in memory.chat_memory.messages:
    if message.type == "human":
        with st.chat_message("user"): st.write(message.content)
    else:
        with st.chat_message("assistant"): st.write(message.content)

# Input for new query
user_query = st.chat_input("Enter your request...")

if user_query:
    with st.chat_message("user"): st.write(user_query)
    
    with st.chat_message("assistant"):
        with st.spinner("Processing request..."):
            # Execute Agent with callback handler to capture logs
            log_container.empty() # Clear previous logs
            try:
                # Add callback handler during invocation
                response = agent_executor.invoke({"input": user_query}, {"callbacks": [log_handler]})
                st.write(response["output"])
            except Exception as e:
                st.error(f"An error occurred: {e}")
