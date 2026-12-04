---
id: workflow-review
name: "Workflow agent: Review"
description: "Rereads the sources behind each draft, then publishes it to the catalog or sends it back. Runs as one step of the workflow discovery cycle, which decides from the shared workspace which agent goes next."
client_id: workflow_review
purpose: workflow_mapping
tools: [activity_summary, recent_activity, search_memory, workflow_workspace]
model: sonnet
timeout: 900
schedule: every 24h
on_by_default: false
group: workflows
prompt_files: [workflows/prompts/shared.md, workflows/prompts/review.md]
---
