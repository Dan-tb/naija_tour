import os

# Before CrewAI is imported. Test runs must never upload traces, whatever the shell or a CrewAI login says.
os.environ["CREWAI_TRACING_ENABLED"] = "false"
