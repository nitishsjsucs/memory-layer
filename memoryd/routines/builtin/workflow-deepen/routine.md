---
id: workflow-deepen
name: "Workflow agent: Deepen"
description: "Reads every occurrence of a proposed job and writes its full procedure with verified quotes. Runs as one step of the workflow discovery cycle, which decides from the shared workspace which agent goes next."
client_id: workflow_deepen
purpose: workflow_mapping
tools: [activity_summary, recent_activity, search_memory, workflow_workspace]
model: sonnet
timeout: 900
schedule: every 24h
on_by_default: false
group: workflows
prompt_files: [workflows/prompts/shared.md, workflows/prompts/deepen.md]
---
