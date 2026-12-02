services:
  agentloop:
    build: .
    volumes:
      - agent-data:/app/data
volumes:
  agent-data:
