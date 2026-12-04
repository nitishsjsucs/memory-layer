---
id: workflow-discover
name: "Workflow agent: Discover"
description: "Proposes the recurring jobs it finds in the owner's recent work as drafts for the other agents. Runs as one step of the workflow discovery cycle, which decides from the shared workspace which agent goes next."
client_id: workflow_discover
purpose: workflow_mapping
tools: [activity_summary, recent_activity, search_memory, workflow_workspace]
model: sonnet
timeout: 900
schedule: every 24h
on_by_default: false
group: workflows
prompt_files: [workflows/prompts/shared.md, workflows/prompts/discover.md]
---
