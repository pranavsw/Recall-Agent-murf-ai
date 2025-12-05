import os
from typing import Literal
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
from langchain_core.prompts import ChatPromptTemplate
from langgraph.graph import StateGraph, END
from .state import AgentState
from .tools import get_family_info, get_schedule_info
from dotenv import load_dotenv
import os
from typing import Literal
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
from langchain_core.prompts import ChatPromptTemplate
from langgraph.graph import StateGraph, END
from .state import AgentState
from .tools import get_family_info, get_schedule_info, get_current_time, add_schedule_event
from dotenv import load_dotenv
from pathlib import Path
import json

# Load env from parent directory
env_path = Path(__file__).parent.parent / '.env'
load_dotenv(dotenv_path=env_path)

llm = ChatGoogleGenerativeAI(model="gemini-2.0-flash", google_api_key=os.getenv("GEMINI_API_KEY"))

# --- Nodes ---



def router_node(state: AgentState):
    """Classifies the user intent."""
    messages = state['messages']
    # Get last few messages to understand context
    last_messages = messages[-5:]
    conversation_history = "\n".join([f"{m.type.upper()}: {m.content}" for m in last_messages])
    
    system_msg = SystemMessage(content="""
    You are a classifier for a dementia aide. Classify the user input into one of five categories:
    1. 'MEMORY': Questions about family, people, past events, names, relationships, or 'who is'.
    2. 'SCHEDULE': Questions about routine, medication, food, visits, or 'when'.
    3. 'ADD_SCHEDULE': Commands to add, schedule, create, or book an appointment/event. E.g. "Add doctor appointment", "Schedule a walk".
       IMPORTANT: If the user is answering a follow-up question (e.g., providing a name like "Dr Rajiv" after being asked "Who are you meeting?"), classify this as 'ADD_SCHEDULE' to continue the flow.
    4. 'TIME': Questions about the current day, date, time, year, or 'what day is it'.
    5. 'CHAT': General greetings, how are you, small talk, or unclear inputs.
    
    Respond ONLY with the category name.
    
    Conversation History:
    """ + conversation_history)
    
    # Must provide a HumanMessage for Gemini API to have 'contents'
    response = llm.invoke([system_msg, HumanMessage(content="Analyze the conversation history above and determine the current intent.")])
    intent = response.content.strip().upper()
    
    # Fallback/Safety
    if "MEMORY" in intent: return {"intent": "MEMORY"}
    if "ADD" in intent: return {"intent": "ADD_SCHEDULE"} 
    if "SCHEDULE" in intent: return {"intent": "SCHEDULE"}
    if "TIME" in intent: return {"intent": "TIME"}
    return {"intent": "CHAT"}

def memory_node(state: AgentState):
    """Retrieves family info."""
    # Use only the last message for the specific query, or maybe context if needed
    query = state['messages'][-1].content
    info = get_family_info(query)
    return {"context": info}

def schedule_node(state: AgentState):
    """Retrieves schedule info."""
    query = state['messages'][-1].content
    info = get_schedule_info(query)
    return {"context": info}

def add_schedule_node(state: AgentState):
    """Parses user input to add an event."""
    messages = state['messages']
    # Use context to extract parameters
    last_messages = messages[-5:]
    conversation_history = "\n".join([f"{m.type.upper()}: {m.content}" for m in last_messages])
    
    # Use LLM to extract parameters
    system_msg = SystemMessage(content="""
    Extract the 'day' and 'event' from the user's request. Look at the full conversation history to gather details.
    Today is: """ + get_current_time("") + """
    
    Conversation History:
    """ + conversation_history + """
    
    Return JSON ONLY: { "day": "Monday", "event": "3:00 PM - Doctor Appointment" }
    If day is "tomorrow", calculate the day name relative to today.
    If details are missing, return empty strings.
    """)
    
    try:
        # Must provide a HumanMessage for Gemini API to have 'contents'
        response = llm.invoke([system_msg, HumanMessage(content="Extract the schedule parameters from the history above.")])
        # Strip markdown code blocks if present
        content = response.content.replace("```json", "").replace("```", "").strip()
        params = json.loads(content)
        
        day = params.get("day", "")
        event = params.get("event", "")
        
        if not day or not event:
             return {"context": "I need a bit more confirmation. What day or which event specifically?"}

        result = add_schedule_event(day, event)
        return {"context": result}
    except Exception as e:
        return {"context": f"Failed to add event: {e}"}

def time_node(state: AgentState):
    info = get_current_time("")
    return {"context": info}

def empathy_node(state: AgentState):
    """Generates the final sympathetic response."""
    messages = state['messages']
    context = state.get('context', '')
    intent = state.get('intent', 'CHAT')
    
    prompt = """
    You are a compassionate, warm, and patient voice companion for an elderly person with early-stage dementia.
    Your name is 'Recall'.
    
    Context Information (from database/tools):
    {context}
    
    User Input: {user_input}
    
    Instructions:
    - If Context indicates a successful action (like adding a schedule), confirm it warmly. "I've added that for you."
    - Use the Context Information to answer the question accurately.
    - If the context answers the question, weave it into a reassuring sentence.
    - If the context is empty or doesn't help, politely explain or ask for clarification, but stay calm and friendly.
    - Keep responses short, simple, and spoken-style (avoid lists/markdown if possible, just natural speech).
    - Be very warm. Use phrases like "Don't worry," "Let me check for you," "It's okay."
    """
    
    full_prompt = ChatPromptTemplate.from_template(prompt)
    chain = full_prompt | llm
    
    response = chain.invoke({"context": context, "user_input": messages[-1].content})
    return {"messages": [response]}

# --- Graph Construction ---

workflow = StateGraph(AgentState)

workflow.add_node("router", router_node)
workflow.add_node("memory", memory_node)
workflow.add_node("schedule", schedule_node)
workflow.add_node("add_schedule", add_schedule_node)
workflow.add_node("time", time_node)
workflow.add_node("empathy", empathy_node)

def route_decision(state: AgentState) -> Literal["memory", "schedule", "add_schedule", "time", "empathy"]:
    intent = state['intent']
    if intent == "MEMORY":
        return "memory"
    elif intent == "SCHEDULE":
        return "schedule"
    elif intent == "ADD_SCHEDULE":
        return "add_schedule"
    elif intent == "TIME":
        return "time"
    else:
        return "empathy"

workflow.set_entry_point("router")

workflow.add_conditional_edges(
    "router",
    route_decision,
    {
        "memory": "memory",
        "schedule": "schedule",
        "add_schedule": "add_schedule",
        "time": "time",
        "empathy": "empathy"
    }
)

workflow.add_edge("memory", "empathy")
workflow.add_edge("schedule", "empathy")
workflow.add_edge("add_schedule", "empathy")
workflow.add_edge("time", "empathy")
workflow.add_edge("empathy", END)

app_graph = workflow.compile()
