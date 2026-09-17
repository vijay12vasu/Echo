from brain.memory.knowledge_base import KnowledgeBase
import config.settings

def search_knowledge(query: str) -> str:
    """Retrieves relevant project knowledge/documentation based on a search query."""
    if not config.settings.KNOWLEDGE_ENABLED:
        return "Knowledge base retrieval is currently disabled in settings."
        
    kb = KnowledgeBase()
    results = kb.search(query)
    
    if not results:
        return "No relevant knowledge found for the given query."
        
    if "error" in results[0]:
        return results[0]["error"]
        
    # Format the output for the LLM
    output = []
    output.append(f"Found {len(results)} relevant knowledge chunks:\n")
    
    for i, res in enumerate(results):
        score_pct = int(res.get("score", 0) * 100)
        output.append(f"--- Result {i+1} (Relevance: {score_pct}%) ---")
        output.append(f"Source: {res['filepath']}")
        output.append("Content:")
        output.append(res['content'].strip())
        output.append("")
        
    return "\n".join(output)
