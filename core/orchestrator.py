from typing import Dict, Any, List, Tuple, Optional
import os
import json
from datetime import datetime
from langchain_core.agents import AgentAction, AgentFinish
from langgraph.graph import END, StateGraph
from sqlalchemy import create_engine, text
import chromadb
from chromadb.config import Settings

from agents.database_agent import DatabaseAgent
from agents.intent_classifier_agent import IntentClassificationAgent
from agents.schema_filtering_agent import SchemaFilteringAgent
from agents.sql_generation_agent import SQLAgentLangGraph
from agents.sql_validation_agent import SQLValidationAgent, QueryContext as ValidationContext
from agents.response_formatting_agent import ResponseFormattingAgent
from models.data_models import QueryContext, AgentResponse

# Initialize ChromaDB paths
CHROMA_DB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agents", "chroma_db")
SCHEMA_JSON_DIR = os.path.join(CHROMA_DB_DIR, "schema_history")

# Ensure directories exist
os.makedirs(CHROMA_DB_DIR, exist_ok=True)
os.makedirs(SCHEMA_JSON_DIR, exist_ok=True)

# Initialize ChromaDB client
chroma_client = chromadb.PersistentClient(path=CHROMA_DB_DIR)
db_collection = chroma_client.get_or_create_collection(
    name="database_metadata",
    metadata={"description": "Stores SQL Server database schema information"}
)

class InMemorySaver:
    def __init__(self):
        self.checkpoints = []
        
    def save_checkpoint(self, state: Dict[str, Any]) -> None:
        self.checkpoints.append(state.copy())
        
    def get_latest_checkpoint(self) -> Optional[Dict[str, Any]]:
        return self.checkpoints[-1] if self.checkpoints else None
        
    def list_checkpoints(self) -> List[Dict[str, Any]]:
        return self.checkpoints.copy()

class TextToSQLOrchestrator:
    """Orchestrator for the Text-to-SQL agent system with LangGraph integration."""
    
    def __init__(self, server_name: str = None, database_name: str = None):
        # Initialize database agent first
        self.database_agent = DatabaseAgent(server_name, database_name) if server_name and database_name else None
        self.server_name = server_name
        self.database_name = database_name
        
        # Initialize other agents
        self.intent_classifier = IntentClassificationAgent()
        self.schema_filter = SchemaFilteringAgent()
        self.sql_generator = SQLAgentLangGraph()
        self.sql_validator = SQLValidationAgent()
        self.response_formatter = ResponseFormattingAgent(server_name=server_name, database_name=database_name) if server_name and database_name else None
        
        # Initialize memory saver for checkpoints
        self.memory_saver = InMemorySaver()
        
        # Load schema from ChromaDB or JSON if available
        self.current_schema = self.load_cached_schema()
        
    def set_database_connection(self, server_name: str, database_name: str):
        """Update database connection information."""
        self.server_name = server_name
        self.database_name = database_name
        self.database_agent = DatabaseAgent(server_name, database_name)
        self.response_formatter = ResponseFormattingAgent(server_name=server_name, database_name=database_name)
        self.current_schema = self.load_cached_schema()
    
    def load_cached_schema(self) -> Dict:
        """Load schema from ChromaDB or JSON files."""
        try:
            # First try ChromaDB
            if self.server_name and self.database_name:
                results = db_collection.get(
                    where={
                        "$and": [
                            {"server_name": {"$eq": self.server_name}},
                            {"database_name": {"$eq": self.database_name}}
                        ]
                    }
                )
                
                if results and results['metadatas']:
                    # Sort by timestamp and get the most recent
                    entries = list(zip(results['ids'], results['metadatas']))
                    entries.sort(key=lambda x: x[1]['timestamp'], reverse=True)
                    return json.loads(entries[0][1]['schema'])
            
            # If not in ChromaDB, try JSON files
            if os.path.exists(SCHEMA_JSON_DIR):
                json_files = [f for f in os.listdir(SCHEMA_JSON_DIR) if f.endswith('.json')]
                if json_files:
                    latest_file = max(json_files, key=lambda x: os.path.getctime(os.path.join(SCHEMA_JSON_DIR, x)))
                    with open(os.path.join(SCHEMA_JSON_DIR, latest_file), 'r') as f:
                        schema_data = json.load(f)
                        return schema_data['schema']
            
            return {}
            
        except Exception as e:
            print(f"Error loading cached schema: {str(e)}")
            return {}
    
    def get_current_schema(self) -> Dict:
        """Get the current database schema."""
        # First try to use cached schema
        if self.current_schema:
            return self.current_schema
            
        # If no cached schema, try to get from database
        if not self.database_agent or not self.database_agent.engine:
            return {}
            
        try:
            with self.database_agent.engine.connect() as connection:
                schema = self.database_agent.get_database_schema(connection)
                if schema:
                    self.current_schema = schema
                return schema
        except Exception as e:
            print(f"Error getting schema from database: {str(e)}")
            return {}
    
    def process_query(self, query: str, user_id: str = "default_user") -> Dict[str, Any]:
        """Process a natural language query through the complete agent workflow."""
        try:
            state = {
                "query": query,
                "user_id": user_id,
                "step_result": {},
                "error": None,
                "history": [],
                "success": True
            }
            
            # Get schema first
            schema = self.get_current_schema()
            if not schema:
                state["error"] = "Could not retrieve database schema"
                return state
            
            # Step 1: Intent Classification
            try:
                intent = self.intent_classifier.classify_intent(query)
                state["step_result"]["intent"] = intent
                state["history"].append({
                    "step": "intent_classification",
                    "result": f"Classified as: {intent}"
                })
            except Exception as e:
                state["error"] = f"Intent classification failed: {str(e)}"
                return state
            
            # Step 2: Schema Analysis
            try:
                schema_analysis = self.schema_filter.analyze_schema_relevance(query, intent, schema)
                state["step_result"]["schema_analysis"] = schema_analysis
                state["history"].append({
                    "step": "schema_filtering",
                    "result": f"Found {len(schema_analysis.get('relevant_tables', []))} relevant tables"
                })
            except Exception as e:
                state["error"] = f"Schema analysis failed: {str(e)}"
                return state
            
            # Step 3: SQL Generation
            try:
                generation_context = {
                    "user_question": query,
                    "schema": schema,
                    "table_name": None,
                    "user_id": user_id,
                    "relevant_metadata": {
                        "relevant_tables": schema_analysis.get('relevant_tables', []),
                        "relevant_columns": schema_analysis.get('relevant_columns', {}),
                        "relationships": schema_analysis.get('relationships', []),
                        "intent": intent
                    }
                }
                sql_result = self.sql_generator.generate_sql_with_cot(generation_context)
                if sql_result.get("sql_query"):
                    state["step_result"]["sql_query"] = sql_result["sql_query"]
                    state["history"].append({
                        "step": "sql_generation",
                        "result": "Generated SQL query"
                    })
                else:
                    state["error"] = "SQL generation failed: No query generated"
                    return state
            except Exception as e:
                state["error"] = f"SQL generation failed: {str(e)}"
                return state
            
            # Step 4: SQL Validation
            try:
                validation_context = ValidationContext(
                    sql_query=sql_result["sql_query"],
                    db_schema=schema
                )
                validation_result = self.sql_validator.process(validation_context)
                state["step_result"]["validation"] = validation_result.dict()
                state["history"].append({
                    "step": "sql_validation",
                    "result": "Validated SQL query"
                })
                
                if not validation_result.success:
                    state["error"] = f"SQL validation failed: {validation_result.message}"
                    return state
                
                validated_sql = validation_result.data.get("sql_query", sql_result["sql_query"])
            except Exception as e:
                state["error"] = f"SQL validation failed: {str(e)}"
                return state
            
            # Step 5: Execute Query and Format Response
            try:
                formatting_context = QueryContext(
                    user_question=query,
                    db_schema=schema,
                    table_name=None,
                    user_id=user_id
                )
                
                formatting_result = self.response_formatter.process(formatting_context, validated_sql)
                state["step_result"]["formatted_response"] = formatting_result.dict()
                state["history"].append({
                    "step": "response_formatting",
                    "result": "Formatted results"
                })
                
                if not formatting_result.success:
                    state["error"] = f"Response formatting failed: {formatting_result.message}"
                    return state
            except Exception as e:
                state["error"] = f"Response formatting failed: {str(e)}"
                return state
            
            # Add completion to history
            state["history"].append({
                "step": "complete",
                "result": "Query processing completed successfully"
            })
            
            return state
            
        except Exception as e:
            return {
                "error": str(e),
                "step_result": {},
                "history": [{"step": "error", "result": str(e)}],
                "success": False
            }