import os
import re
from typing import Dict, Any, Optional

from dotenv import load_dotenv
from langchain_community.llms import Ollama
from models.data_models import QueryContext, AgentResponse
from langgraph.graph import StateGraph, START, END

# Load environment variables
load_dotenv()


class SQLAgentLangGraph:
    """
    SQL Generation Agent using Ollama orca2:7b.
    """

    def __init__(self, model_name="orca2:7b", max_retries=2):
        self.model = Ollama(
            base_url="http://localhost:11434",
            model=model_name
        )
        self.max_retries = max_retries

    def validate_input(self, state):
        """Validate input for SQL generation"""
        user_id = state.get("user_id")
        schema = state.get("schema") or state.get("db_schema")
        if not user_id:
            state["validation_error"] = "User ID is required for SQL generation."
            state["valid"] = False
            return state
        if not schema:
            state["validation_error"] = "Schema information is required for SQL generation."
            state["valid"] = False
            return state
        state["valid"] = True
        return state

    def generate_sql_with_cot(self, state):
        """Generate SQL with chain of thought"""
        try:
            user_question = state.get("user_question")
            schema = state.get("schema") or state.get("db_schema")
            table_name = state.get("table_name")
            user_id = state.get("user_id")
            relevant_metadata = state.get("relevant_metadata", None)

            sql_query = self._generate_sql_with_cot_impl(user_question, schema, table_name, user_id, relevant_metadata)
            sql_query = self.sanitize_sql_query(sql_query)
            state["sql_query"] = sql_query
            state["sql_generation_error"] = None
            return state
        except Exception as e:
            state["sql_query"] = None
            state["sql_generation_error"] = f"Error generating SQL: {str(e)}"
            return state

    def _generate_sql_with_cot_impl(
        self,
        user_question: str,
        schema: Dict[str, Dict[str, str]],
        table_name: Optional[str],
        user_id: str,
        relevant_metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        # Get filtered schema info from schema_filtering_agent
        schema_info = ""
        if relevant_metadata and "relevant_tables" in relevant_metadata:
            for table in relevant_metadata["relevant_tables"]:
                if table in schema:
                    schema_info += f"Table: {table}\n"
                    if "relevant_columns" in relevant_metadata and table in relevant_metadata["relevant_columns"]:
                        columns = relevant_metadata["relevant_columns"][table]
                        for col in columns:
                            schema_info += f"- {col}\n"
                    schema_info += "\n"
        else:
            # Fallback to full schema if no filtering
            for table, info in schema.items():
                schema_info += f"Table: {table}\n"
                for col, dtype in info.items():
                    schema_info += f"- {col}: {dtype}\n"
                schema_info += "\n"

        # Add relationships info
        relationships_info = ""
        if relevant_metadata and "relationships" in relevant_metadata:
            relationships_info = "Relationships:\n"
            for rel in relevant_metadata["relationships"]:
                relationships_info += f"- {rel['from_table']}.{rel['from_column']} references {rel['to_table']}.{rel['to_column']}\n"

        # Get intent from intent_classifier_agent
        query_intent = relevant_metadata.get("intent", "Data Retrieval Intent") if relevant_metadata else "Data Retrieval Intent"

        prompt = f"""You are an expert SQL Server query generator. Generate a precise SQL query following these strict rules:

1. ONLY use column names that exist in the schema
2. NEVER include explanatory text as part of the SELECT clause
3. Use proper SQL Server syntax
4. Use table aliases for clarity
5. Always qualify column names with table aliases
6. Put each major clause (SELECT, FROM, WHERE, etc.) on a new line
7. Use proper JOINS instead of WHERE clause joins

USER QUESTION: "{user_question}"
QUERY INTENT: {query_intent}

AVAILABLE SCHEMA:
{schema_info}
{relationships_info}

Let's solve this step by step:

1) First, identify the exact columns we need from the schema:
   Thought: Match user requirements to actual column names
   Action: List only existing columns from the schema
   Output: Specific column names with their tables

2) Identify the tables and joins:
   Thought: Which tables have our required columns?
   Action: List tables and their relationships
   Output: FROM clause with proper JOINs

3) Build the WHERE clause:
   Thought: What conditions do we need?
   Action: Translate filters to SQL
   Output: WHERE conditions using proper column names

4) Final query construction:
   Thought: Assemble the query with proper syntax
   Action: Write the complete SQL query
   Output: The SQL query using only valid schema elements

Based on the above analysis, here's the SQL Server query:

"""

        # Generate the SQL with CoT
        response = self.model.invoke(prompt)
        sql_raw = response.strip()
        
        # Extract the final SQL query from the CoT response
        sql_lines = sql_raw.split('\n')
        sql_query = ""
        capture_sql = False
        
        for line in sql_lines:
            if line.strip().upper().startswith("SELECT"):
                capture_sql = True
            if capture_sql:
                sql_query += line + "\n"
                
        return sql_query if sql_query else self._extract_sql_from_response(sql_raw)

    def _extract_sql_from_response(self, response: str) -> str:
        if "```sql" in response:
            start_idx = response.find("```sql") + 6
            end_idx = response.find("```", start_idx)
            sql = response[start_idx:end_idx].strip()
        elif "```" in response:
            start_idx = response.find("```") + 3
            end_idx = response.find("```", start_idx)
            sql = response[start_idx:end_idx].strip()
        else:
            sql = response.strip()
        return sql

    def sanitize_sql_query(self, sql_query: str) -> str:
        sql_query = sql_query.replace('`', '')
        sql_query = re.sub(r'```sql|```', '', sql_query).strip()
        sql_query = re.sub(r'[；｜;]+', ';', sql_query)
        sql_query = re.sub(r';;+', ';', sql_query)
        match = re.search(r"(SELECT .*?;)", sql_query, re.DOTALL | re.IGNORECASE)
        if match:
            sql_query = match.group(1).strip()
        sql_query = sql_query.rstrip(';') + ';'
        ascii_query = ''.join(c for c in sql_query if ord(c) < 128)
        return ascii_query if ascii_query else sql_query


class SQLGenerationAgentGraph:
    def __init__(self, agent: SQLAgentLangGraph):
        self.agent = agent
        
        # Create the graph
        self.graph = StateGraph(dict)
        self.graph.add_node("validate_input", self.agent.validate_input)
        self.graph.add_node("generate_sql", self.agent.generate_sql_with_cot)
        
        # Connect nodes
        self.graph.add_edge(START, "validate_input")
        self.graph.add_edge("validate_input", "generate_sql")
        self.graph.add_edge("generate_sql", END)
        
        # Compile the graph
        self.app = self.graph.compile()

    def run(self, context: QueryContext) -> AgentResponse:
        state = {
            "user_question": context.user_question,
            "schema": context.db_schema,
            "table_name": context.table_name,
            "user_id": context.user_id,
            "relevant_metadata": getattr(context, "relevant_metadata", None)
        }

        result = self.app.invoke(state)

        if result.get("validation_error"):
            return AgentResponse(success=False, message=result.get("validation_error"))

        if result.get("sql_generation_error"):
            return AgentResponse(success=False, message=result.get("sql_generation_error"))

        sql_query = result.get("sql_query", "")
        return AgentResponse(success=True, message="SQL generated successfully", data={"sql_query": sql_query})
