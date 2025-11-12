import asyncio
from orchestrator_agent import TextToSQLOrchestrator

async def main():
    # Initialize the orchestrator
    orchestrator = TextToSQLOrchestrator()
    
    # Example natural language query
    query = "Show me the total sales by product category for the last month"
    
    try:
        # Process the query through the agent workflow
        result = await orchestrator.process_query(query)
        
        # Print the final result
        print("\nFinal Result:")
        print(result.get("step_result", {}))
        
    except Exception as e:
        print(f"Error processing query: {str(e)}")

if __name__ == "__main__":
    asyncio.run(main())