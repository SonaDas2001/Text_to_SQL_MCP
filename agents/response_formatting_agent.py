import os
from dotenv import load_dotenv
from typing import Dict, Any, Optional, TypedDict, Annotated
import pandas as pd
from langgraph.graph import StateGraph, START, END
from models.data_models import QueryContext, AgentResponse
from sqlalchemy import create_engine, text
from langchain_community.llms import Ollama

# Load environment variables
load_dotenv()

class State(TypedDict):
    """State for the response formatting workflow."""
    context: QueryContext
    sql_query: str
    query_results: Optional[pd.DataFrame]
    formatted_response: Optional[str]
    error: Optional[str]
    success: bool

class ResponseFormattingAgent:
    """
    Agent responsible for executing SQL queries and formatting results into natural language responses.
    Uses SQL Server for query execution and Gemini Pro for response formatting.
    """
    
    def __init__(self, server_name: str, database_name: str):
        """Initialize the Response Formatting Agent."""
        self.model = Ollama(
            base_url="http://localhost:11434",
            model="llama3:8b"
        )
        self.server_name = server_name
        self.database_name = database_name
        self.connection_string = f"Driver={{SQL Server}};Server={server_name};Database={database_name};Trusted_Connection=yes;"
        self.engine = create_engine(
            f"mssql+pyodbc:///?odbc_connect={self.connection_string}",
            fast_executemany=True
        )
        self.setup_graph()
        
    def setup_graph(self):
        """Set up the LangGraph workflow."""
        self.graph = StateGraph(State)
        
        # Add nodes
        self.graph.add_node("execute_query", self._execute_query_node)
        self.graph.add_node("format_results", self._format_results_node)
        
        # Add edges
        self.graph.add_edge(START, "execute_query")
        self.graph.add_edge("execute_query", "format_results")
        self.graph.add_edge("format_results", END)
        
        # Compile the graph
        self.workflow = self.graph.compile()
    
    def _execute_query_node(self, state: State) -> State:
        """Execute the SQL query and store results in state."""
        try:
            sql_query = state.get("sql_query")
            if not sql_query:
                state["error"] = "No SQL query provided"
                state["success"] = False
                return state
            
            try:
                # Execute query directly using SQLAlchemy engine
                with self.engine.connect() as connection:
                    result = connection.execute(text(sql_query))
                    # Convert result to DataFrame
                    results = pd.DataFrame(result.fetchall(), columns=result.keys())
                    state["query_results"] = results
                    state["success"] = True
            except Exception as e:
                state["error"] = f"Failed to execute query: {str(e)}"
                state["success"] = False
            
            return state
            
        except Exception as e:
            state["error"] = f"Error executing query: {str(e)}"
            state["success"] = False
            return state
    
    def _format_results_node(self, state: State) -> State:
        """Format the query results using the LLM."""
        try:
            if not state.get("success"):
                return state
                
            results = state.get("query_results")
            context = state.get("context")
            
            if results is None or results.empty:
                # Create formatting prompt for no results case
                no_results_prompt = f"""You are an expert Microsoft SQL Server (MSSQL) database analyst. The user asked a question but no results were found or the query returned empty results.

Original Question: {context.user_question}

Requirements:
1. Start with a direct, clear answer explaining that you couldn't find the information
2. Format the response using Markdown:
   - Use ## for main sections
   - Use **bold** for key points
   - Use bullet points for suggestions
3. Clearly state that you didn't understand the specific term or concept being searched for
4. Provide helpful suggestions on how the user might rephrase their question
5. Avoid technical SQL syntax or jargon

Please provide a formatted response explaining that no results were found and you may not have understood the main keyword/search term in their question:"""
                
                # Get formatted response from LLM even for no results
                response = self.model.generate_content(no_results_prompt)
                state["formatted_response"] = response.text
                return state
            
            # Convert results to a readable format
            results_str = results.to_json(orient='records', indent=2)
            
            # Create the formatting prompt
            formatting_prompt = f"""You are an expert Microsoft SQL Server (MSSQL) database analyst specializing in explaining query results 
in clear, natural language. Your task is to interpret and explain these MSSQL query results in response to the user's question:

Original Question: {context.user_question}

Query Results:
{results_str}

Requirements:
1. Start with a direct, clear answer to the question
2. Format the response using Markdown:
   - Use ## for main sections
   - Use **bold** for key metrics and findings
   - Use bullet points for lists
   - Use tables for structured data comparisons
   - Use `code` for specific database values
3. Include relevant metrics and aggregates
4. Highlight any important patterns or anomalies
5. Format numbers appropriately (e.g., currency, percentages)
6. Avoid technical SQL syntax or jargon
7. If no answer can be found or you don't understand the main keyword/search term, clearly state that you didn't understand the specific term or concept being searched for

Please provide your response:"""
            
            # Get response from LLM
            response = self.model.invoke(formatting_prompt)
            state["formatted_response"] = response
            return state
            
        except Exception as e:
            state["error"] = f"Error formatting results: {str(e)}"
            state["success"] = False
            return state
    
    def process(self, context: QueryContext, sql_query: str) -> AgentResponse:
        """Process the query context through execution and formatting."""
        try:
            # Initialize state
            initial_state = {
                "context": context,
                "sql_query": sql_query,
                "query_results": None,
                "formatted_response": None,
                "error": None,
                "success": True
            }
            
            # Run the workflow
            final_state = self.workflow.invoke(initial_state)
            
            # Check for errors
            if not final_state.get("success"):
                return AgentResponse(
                    success=False,
                    message=final_state.get("error", "Unknown error occurred")
                )
            
            # Return successful response
            return AgentResponse(
                success=True,
                message="Query executed and results formatted successfully",
                data={
                    "formatted_response": final_state.get("formatted_response") if final_state.get("query_results") is not None else None
                }
            )
            
        except Exception as e:
            return AgentResponse(
                success=False,
                message=f"Error in response formatting: {str(e)}"
            )