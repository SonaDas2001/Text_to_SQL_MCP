import gradio as gr
import asyncio
import json
from core.orchestrator import TextToSQLOrchestrator
from agents.database_agent import DatabaseAgent

# Global orchestrator instance
orchestrator = None

async def test_connection(server_name: str, database_name: str) -> str:
    """Test if database connection is possible."""
    try:
        # Initialize database agent for testing
        agent = DatabaseAgent(server_name, database_name)
        
        # Test connection
        is_connected, version, info = await agent.test_connection()
        
        if is_connected:
            return f"""✅ Connection Test Successful!

Server Version: {version}
{info}

Click 'Connect to Database' to establish connection and fetch schema metadata."""
        else:
            return f"❌ Connection test failed: {info}"
            
    except Exception as e:
        return f"❌ Error testing connection: {str(e)}"

async def establish_connection(server_name: str, database_name: str) -> tuple[str, str, str]:
    """Establish database connection and fetch schema metadata."""
    global orchestrator
    try:
        # Initialize orchestrator with database connection
        orchestrator = TextToSQLOrchestrator(server_name, database_name)
        
        # Establish connection and get schema
        success, message, schema_markdown = await orchestrator.database_agent.establish_connection()
        
        if success:
            # If connection successful, also get schema history
            history = orchestrator.database_agent.get_schema_history()
            return (
                f"✅ Connection Established! {message}",
                schema_markdown,  # Current schema
                history  # Schema history
            )
        else:
            orchestrator = None  # Reset on failure
            return (
                f"❌ Failed to establish connection: {message}",
                "No current schema available.",
                "No schema history available."
            )
            
    except Exception as e:
        orchestrator = None  # Reset on error
        return (
            f"❌ Error: {str(e)}",
            "An error occurred while establishing connection.",
            "No schema history available."
        )

def format_step_output(step_results: dict, step_name: str, error: str = None) -> str:
    """Format the output for a specific processing step."""
    if error:
        return f"❌ Error: {error}"
        
    # Intent Classification
    if step_name == "intent" and "intent" in step_results:
        intent_details = step_results.get('intent_details', {})
        return f"""### Intent Classification
**Detected Intent**: {step_results['intent']}
This query appears to be a {step_results['intent'].lower()} request.

**Agent Details**:
```json
{json.dumps(intent_details, indent=2)}
```"""
    
    # Schema Analysis
    if step_name == "schema_analysis" and "schema_analysis" in step_results:
        schema = step_results["schema_analysis"]
        output = "### Schema Analysis\n"
        output += f"**Relevant Tables**: {', '.join(schema.get('relevant_tables', []))}\n\n"
        output += "**Relevant Columns**:\n"
        for table, columns in schema.get('relevant_columns', {}).items():
            output += f"- {table}: {', '.join(columns)}\n"
        output += f"\n**Reasoning**: {schema.get('reasoning', '')}"
        
        # Add agent details
        output += f"\n\n**Agent Details**:\n```json\n{json.dumps(schema.get('agent_details', {}), indent=2)}\n```"
        return output
    
    # SQL Generation
    if step_name == "sql_query" and "sql_query" in step_results:
        sql_details = step_results.get('sql_generation_details', {})
        return f"""### Generated SQL Query
```sql
{step_results['sql_query']}
```

**SQL Generation Details**:
```json
{json.dumps(sql_details, indent=2)}
```"""
    
    # SQL Validation
    if step_name == "validation" and "validation" in step_results:
        validation = step_results["validation"]
        output = "### SQL Validation\n"
        if validation.get("success"):
            output += "✅ Query validated successfully\n"
            if validation.get("data", {}).get("requires_human_approval"):
                output += "⚠️ Requires human review:\n"
                output += f"Reason: {validation['data'].get('review_reason', '')}"
        else:
            output += f"❌ Validation failed: {validation.get('message', '')}"
        
        # Add validation details
        output += f"\n\n**Validation Details**:\n```json\n{json.dumps(validation, indent=2)}\n```"
        return output
    
    # Query Results
    if step_name == "formatted_response" and "formatted_response" in step_results:
        formatted = step_results["formatted_response"]
        output = "### Query Results\n"
        if formatted.get("success"):
            output += formatted.get("data", {}).get("formatted_response", "No results")
            raw_results = formatted.get("data", {}).get("raw_results")
            if raw_results:
                output += "\n\n**Raw Results**:\n```json\n"
                output += json.dumps(raw_results, indent=2)
                output += "\n```"
        else:
            output += f"❌ Formatting failed: {formatted.get('message', '')}"
        
        # Add formatting details
        output += f"\n\n**Formatting Details**:\n```json\n{json.dumps(formatted, indent=2)}\n```"
        return output
    
    return "Waiting for processing..."

def process_query(query: str) -> tuple[str, str, str, str, str, str]:
    """Process the natural language query through all agents."""
    global orchestrator
    try:
        if not orchestrator:
            no_connection_msg = "⚠️ No database connection. Please test connection and connect to database first."
            return (no_connection_msg,) * 6
            
        # Process the query through the orchestrator
        result = orchestrator.process_query(query)
        
        # Check for overall error
        if result.get("error"):
            error_msg = f"❌ Error: {result['error']}"
            return (error_msg,) * 6
        
        # Format each step's output
        step_results = result.get("step_result", {})
        error = result.get("error")
        
        intent_output = format_step_output(step_results, "intent", error)
        schema_output = format_step_output(step_results, "schema_analysis", error)
        sql_output = format_step_output(step_results, "sql_query", error)
        validation_output = format_step_output(step_results, "validation", error)
        results_output = format_step_output(step_results, "formatted_response", error)
        
        # Collect all agent details
        agent_details = {
            "Intent Classification": step_results.get('intent_details', {}),
            "Schema Analysis": step_results.get('schema_analysis', {}).get('agent_details', {}),
            "SQL Generation": step_results.get('sql_generation_details', {}),
            "SQL Validation": step_results.get('validation', {}),
            "Response Formatting": step_results.get('formatted_response', {})
        }
        
        agent_details_output = "### Agent Processing Details\n"
        agent_details_output += "```json\n"
        agent_details_output += json.dumps(agent_details, indent=2)
        agent_details_output += "\n```"
        
        return (
            intent_output,
            schema_output,
            sql_output,
            validation_output,
            results_output,
            agent_details_output
        )
        
    except Exception as e:
        error_msg = f"❌ Error processing query: {str(e)}"
        return (error_msg,) * 6

# Create the Gradio interface
with gr.Blocks(title="Text to SQL Assistant") as demo:
    gr.Markdown("""
    # Text to SQL Assistant
    Convert natural language questions into SQL queries with detailed analysis.
    """)
    
    with gr.Row():
        # Left Column: Input Section
        with gr.Column(scale=1):
            # Database Connection
            gr.Markdown("### 1. Database Connection")
            with gr.Row():
                server_name = gr.Textbox(
                    label="Server Name",
                    placeholder="Enter SQL Server name",
                    value="C2C-LP-25-012"
                )
                database_name = gr.Textbox(
                    label="Database Name",
                    placeholder="Enter database name",
                    value="INSMA"
                )
            with gr.Row():
                test_btn = gr.Button("Test Connection", variant="secondary")
                connect_btn = gr.Button("Connect to Database", variant="primary")
            connection_status = gr.Markdown("Not connected to database")
            
            # Schema Information in Accordions
            with gr.Accordion("Database Schema Information", open=False):
                current_schema = gr.Markdown("No current schema available")
            with gr.Accordion("Schema History", open=False):
                schema_history = gr.Markdown("No schema history available")
            
            # Query Input
            gr.Markdown("### 2. Enter Your Question")
            query_input = gr.Textbox(
                label="Natural Language Query",
                placeholder="e.g., 'What is the name of the equipment with serial number A-177792?'",
                lines=3
            )
            process_btn = gr.Button("Process Query", variant="primary")
            
            # Examples
            gr.Markdown("""
            ### Example Questions
1.	How many compressors are fitted onboard, along with their descriptions?
2.	How many DARTs have been raised on each compressor?
3.	What is the average MTBF (Mean Time Between Failures) for any compressor?
4.	Please provide the Maintops of the main engine.
5.	What is the current running hour of the Reduction Gear Box?
6.	Who is the OEM/supplier for the AC plant?
7.	What is the equipment code of the refrigeration plant?
8.	How much fuel was consumed in February 2024?
9.	How many days has INS ___ sailed in 2024?
10.	What is the maximum number of days at sea in 2024?
11.	Kindly provide the history of Opdefs raised on the AC plant.
12.	What was the last Opdef raised by INS ____?
13. What is the name of the equipment with serial number 'A-177792'?
14. Show me all defects reported for ship DART_NUMBER 12345
15. Find all equipment whose name contains 'BOLLARD'
            """)
        
        # Right Column: Processing Pipeline
        with gr.Column(scale=2):
            gr.Markdown("### Processing Pipeline")
            
            # Step 1 & 2
            with gr.Row():
                with gr.Column():
                    gr.Markdown("#### Step 1: Intent Classification")
                    intent_output = gr.Markdown("Waiting for query...")
                
                with gr.Column():
                    gr.Markdown("#### Step 2: Schema Analysis")
                    schema_output = gr.Markdown("Waiting for query...")
            
            # Step 3 & 4
            with gr.Row():
                with gr.Column():
                    gr.Markdown("#### Step 3: SQL Generation")
                    sql_output = gr.Markdown("Waiting for query...")
                
                with gr.Column():
                    gr.Markdown("#### Step 4: SQL Validation")
                    validation_output = gr.Markdown("Waiting for query...")
            
            # Step 5: Results
            gr.Markdown("#### Step 5: Query Results")
            results_output = gr.Markdown("Waiting for query...")
            
            # New Accordion for Agent Details
            with gr.Accordion("Agent Details", open=False):
                agent_details_output = gr.Markdown("No agent details available")
    
    # Wire up the event handlers
    test_btn.click(
        fn=test_connection,
        inputs=[server_name, database_name],
        outputs=[connection_status]
    )
    
    connect_btn.click(
        fn=establish_connection,
        inputs=[server_name, database_name],
        outputs=[connection_status, current_schema, schema_history]
    )
    
    process_btn.click(
        fn=process_query,
        inputs=[query_input],
        outputs=[
            intent_output,
            schema_output,
            sql_output,
            validation_output,
            results_output,
            agent_details_output
        ]
    )

if __name__ == "__main__":
    demo.launch(
        share=True,
        inbrowser=True
    )