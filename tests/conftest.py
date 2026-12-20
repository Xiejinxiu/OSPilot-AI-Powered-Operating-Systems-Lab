import os

# Imported before test modules, which import app.main/worker at module scope.
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-" + "x" * 48)
os.environ.setdefault("AGENT_TOKEN", "test-agent-token-" + "y" * 48)
