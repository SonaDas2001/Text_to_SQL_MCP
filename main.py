import asyncio
import logging
from pathlib import Path
from typing import Optional, Dict, Any

from core.orchestrator import TextToSQLOrchestrator

class TextToSQLSystem:
    """Main system class for Text-to-SQL conversion."""
    
    def __init__(self, config_path: Optional[str] = None):
        # Setup logging
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        )
        self.logger = logging.getLogger(__name__)
        
        # Initialize orchestrator
        self.orchestrator = TextToSQLOrchestrator(config_path)
        
        self.logger.info("Text-to-SQL system initialized")
    
    async def process_query(self, query: str) -> Dict[str, Any]:
        """Process a natural language query."""
        self.logger.info(f"Processing query: {query}")
        
        try:
            result = await self.orchestrator.process_query(query)
            self.logger.info("Query processing completed successfully")
            return result
            
        except Exception as e:
            self.logger.error(f"Error processing query: {str(e)}")
            raise

async def main():
    """Main entry point for the system."""
    # Initialize the system
    system = TextToSQLSystem()
    
    # Example query
    query = "Show me the total sales by product category for the last month"
    
    try:
        # Process the query
        result = await system.process_query(query)
        
        # Print the result
        print("\nQuery Result:")
        print(result)
        
    except Exception as e:
        print(f"Error: {str(e)}")

if __name__ == "__main__":
    asyncio.run(main())