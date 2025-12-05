import json
from pathlib import Path

DATA_DIR = Path(__file__).parent.parent / "data"

def get_family_info(query: str) -> str:
    """Retrieves information about family members based on the query."""
    try:
        with open(DATA_DIR / "family.json", "r") as f:
            data = json.load(f)
        
        query_lower = query.lower()
        results = []
        
        # Handle self-reference
        if any(word in query_lower for word in ["my", "me", "myself", "who am i"]):
            for member in data:
                if member["relation"].lower() == "self":
                    results.append(f"You are {member['name']}. {member['description']}")

        # Keyword search for others
        for member in data:
            if member["name"].lower() in query_lower or member["relation"].lower() in query_lower:
                # Avoid duplicating "Self" if already found
                if member["relation"].lower() != "self":
                    results.append(f"{member['name']} ({member['relation']}): {member['description']} Lives in {member['location']}.")
        
        if not results:
            return "I couldn't find specific details about that person in my records."
        return "\n".join(results)
    except Exception as e:
        return f"Error accessing family records: {e}"

from datetime import datetime

def get_current_time(query: str) -> str:
    """Returns the current date and time."""
    now = datetime.now()
    return f"It is currently {now.strftime('%A, %B %d, %Y')} at {now.strftime('%I:%M %p')}."

def get_schedule_info(query: str) -> str:
    """Retrieves daily schedule information."""
    try:
        with open(DATA_DIR / "schedule.json", "r") as f:
            data = json.load(f)
        
        response = "Here is the schedule:\n"
        for time_of_day, events in data.items():
             response += f"{time_of_day.capitalize()}:\n" + "\n".join([f"- {e}" for e in events]) + "\n"
        return response
    except Exception as e:
        return f"Error accessing schedule: {e}"
def add_schedule_event(day: str, event: str) -> str:
    """Adds a new event to the schedule for a specific day."""
    try:
        file_path = DATA_DIR / "schedule.json"
        with open(file_path, "r") as f:
            data = json.load(f)
        
        day_key = day.lower().strip()
        
        # Simple normalization for day names
        valid_days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        
        # Handle "tomorrow" logic if passed directly, though LLM should ideally resolve this.
        # For simplicity, we assume LLM passes the correct day name or we partial match.
        target_day = None
        for d in valid_days:
            if day_key in d:
                target_day = d
                break
        
        if not target_day:
            return f"I couldn't identify which day to add the event to. Please specify a day like Monday or Tuesday."

        if target_day not in data:
            data[target_day] = []
            
        data[target_day].append(event)
        
        with open(file_path, "w") as f:
            json.dump(data, f, indent=4)
            
        return f"Successfully added '{event}' to your {target_day.capitalize()} schedule."
    except Exception as e:
        return f"Error updating schedule: {e}"
