"""Entry point: python -m mutual_fund_agent

Runs the standalone Mutual Fund Agent API. Port precedence:
MF_AGENT_PORT, else 8002 (backend uses 8001, company agent 8000).
"""

import logging
import os

import uvicorn

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)

host = os.getenv("HOST", "127.0.0.1")
port = int(os.getenv("MF_AGENT_PORT", "8002"))

uvicorn.run(
    "mutual_fund_agent.api:create_app",
    factory=True,
    host=host,
    port=port,
    log_level=os.getenv("LOG_LEVEL", "info").lower(),
)
