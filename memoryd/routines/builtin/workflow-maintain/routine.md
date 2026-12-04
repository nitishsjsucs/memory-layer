---
id: workflow-maintain
name: "Workflow agent: Maintain"
description: "Checks the owner's feedback and keeps saved workflows current. Runs as one step of the workflow discovery cycle, which decides from the shared workspace which agent goes next."
client_id: workflow_maintain
purpose: workflow_mapping
tools: [activity_summary, recent_activity, search_memory, workflow_workspace]
model: sonnet
timeout: 900
schedule: every 24h
on_by_default: false
group: workflows
prompt_files: [workflows/prompts/shared.md, workflows/prompts/maintain.md]
---
