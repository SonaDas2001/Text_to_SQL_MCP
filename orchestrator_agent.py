from typing import Dict, Any, List, Tuple, Optional
from langchain_core.agents import AgentAction, AgentFinish
from langgraph.graph import Graph, StateGraph
from langgraph.checkpoint import InMemorySaver
from langgraph.prebuilt import ToolExecutor

from agents.database_agent import DatabaseAgent
from agents.intent_classifier_agent import IntentClassifierAgent
from agents.schema_understanding_agent import SchemaUnderstandingAgent
from agents.sql_generation_agent import SQLGenerationAgent
from agents.sql_validation_agent import SQLValidationAgent
from agents.response_formatting_agent import ResponseFormattingAgent

class TextToSQLOrchestrator:
    """Orchestrator for the Text-to-SQL agent system with LangGraph integration."""
    
    def __init__(self):
        # Initialize agents
        self.database_agent = DatabaseAgent()
        self.intent_classifier = IntentClassifierAgent()
        self.schema_understanding = SchemaUnderstandingAgent()
        self.sql_generation = SQLGenerationAgent()
        self.sql_validation = SQLValidationAgent()
        self.response_formatting = ResponseFormattingAgent()
        
        # Initialize memory saver for checkpoints
        self.memory_saver = InMemorySaver()
        
        # Build the agent graph
        self.graph = self._build_graph()
    
    def _build_graph(self) -> Graph:
        """Build the LangGraph workflow."""
        # Create a state graph
        workflow = StateGraph(GraphState)
        
        # Add nodes for each agent
        workflow.add_node("database", self.database_agent.handle)
        workflow.add_node("intent", self.intent_classifier.handle)
        workflow.add_node("schema", self.schema_understanding.handle)
        workflow.add_node("generation", self.sql_generation.handle)
        workflow.add_node("validation", self.sql_validation.handle)
        workflow.add_node("formatting", self.response_formatting.handle)
        workflow.add_node("human_verification", self._human_verification)
        
        # Define the workflow edges
        workflow.add_edge("database", "intent")
        workflow.add_edge("intent", "schema")
        workflow.add_edge("schema", "generation")
        workflow.add_edge("generation", "validation")
        workflow.add_edge("validation", "human_verification")
        
        # Add conditional edges for error handling and verification
        workflow.add_conditional_edges(
            "human_verification",
            self._handle_verification_result,
            {
                "continue": "formatting",  # If verification passes
                "retry_generation": "generation",  # If SQL needs regeneration
                "retry_schema": "schema",  # If schema understanding needs revision
                "retry_intent": "intent"  # If intent classification needs revision
            }
        )
        
        # Set the entry point
        workflow.set_entry_point("database")
        
        # Compile the graph
        return workflow.compile()
    
    async def _human_verification(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """Handle human-in-the-loop verification."""
        # Get the current step results
        current_step = state.get("current_step", "")
        step_result = state.get("step_result", {})
        
        # Present the results to human operator
        print(f"\nVerification needed for step: {current_step}")
        print("Current results:", step_result)
        
        # Get human input
        verification = input("Is this step correct? (yes/no): ").lower()
        
        if verification == "yes":
            state["verification_result"] = "continue"
        else:
            # If verification fails, get the retry point
            retry_point = input("Select retry point (generation/schema/intent): ").lower()
            state["verification_result"] = f"retry_{retry_point}"
            
            # Save the current state as a checkpoint before retry
            self.memory_saver.save_checkpoint(state)
        
        return state
    
    def _handle_verification_result(self, state: Dict[str, Any]) -> str:
        """Handle the result of human verification."""
        return state.get("verification_result", "continue")
    
    async def process_query(self, query: str) -> Dict[str, Any]:
        """Process a natural language query through the agent workflow."""
        # Initialize the state
        initial_state = {
            "query": query,
            "current_step": "database",
            "step_result": {},
            "error": None
        }
        
        try:
            # Execute the graph
            final_state = await self.graph.arun(
                initial_state,
                checkpoint_saver=self.memory_saver
            )
            
            return final_state
            
        except Exception as e:
            # If an error occurs, try to recover from the last checkpoint
            last_checkpoint = self.memory_saver.get_latest_checkpoint()
            if last_checkpoint:
                print(f"Error occurred: {str(e)}")
                print("Reverting to last checkpoint...")
                return await self.process_query_from_checkpoint(last_checkpoint)
            else:
                raise e
    
    async def process_query_from_checkpoint(self, checkpoint_state: Dict[str, Any]) -> Dict[str, Any]:
        """Resume processing from a checkpoint state."""
        # Update the checkpoint state with recovery information
        checkpoint_state["recovering"] = True
        checkpoint_state["error"] = None
        
        # Resume execution from checkpoint
        return await self.graph.arun(
            checkpoint_state,
            checkpoint_saver=self.memory_saver
        )

class GraphState(dict):
    """State management class for the graph workflow."""
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setdefault("query", "")
        self.setdefault("current_step", "")
        self.setdefault("step_result", {})
        self.setdefault("error", None)
        self.setdefault("recovering", False)