import json
import os
import config.settings

def get_recent_failures(limit: int = 5) -> str:
    """Retrieve historical failures from the database for contextual analysis."""
    if not config.settings.FAILURE_FORENSICS_ENABLED:
        return "Failure forensics is currently disabled in settings."
        
    db_path = os.path.abspath("database/failures.json")
    if not os.path.exists(db_path):
        return "No historical failures found."
        
    try:
        with open(db_path, "r") as f:
            failures = json.load(f)
            
        if not failures:
            return "No historical failures found."
            
        recent = failures[-limit:]
        
        # Format the output to be readable by the LLM
        output = []
        for i, f in enumerate(reversed(recent)):
            analysis = f.get("forensics_analysis", {})
            summary = [
                f"--- Failure {i+1} ---",
                f"Task: {f.get('task')}",
                f"Step: {f.get('step')}",
                f"Error Type: {f.get('error_type')}",
                f"Error Message: {f.get('error_message')}",
                f"Probable Cause: {analysis.get('probable_cause')}",
                f"Recovery Strategy: {f.get('recovery_strategy')}",
                f"Final Outcome: {f.get('final_outcome')}"
            ]
            if f.get("command"):
                summary.append(f"Command: {f.get('command')}")
            output.append("\n".join(summary))
            
        return "\n\n".join(output)
    except Exception as e:
        return f"Failed to retrieve failures: {e}"
