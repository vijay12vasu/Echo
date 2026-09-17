from datetime import datetime


class ContextBuilder:

    def build(self, perception):

        # Convert any sets to lists to ensure JSON serializability
        safe_perception = {}
        for k, v in perception.items():
            if isinstance(v, set):
                # Ensure Enums inside the set are converted to their names/values
                safe_perception[k] = [item.name if hasattr(item, "name") else str(item) for item in v]
            else:
                safe_perception[k] = v

        return {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            **safe_perception,
        }