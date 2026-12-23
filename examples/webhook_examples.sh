#!/usr/bin/env bash
# IdleCrews Webhook Examples (macOS / Linux)
# Run IdleCrews first (`idlecrews`, ./Start_Mac.command, or ./Start_Linux.sh), then run any curl command below.

URL="${IDLECREWS_URL:-http://127.0.0.1:47821/api/event}"

# 1. Push a coding agent (Claude Code / Cursor / Codex / Aider / Custom Script)
curl -fsS -X POST "$URL" \
  -H "Content-Type: application/json" \
  -d '{"id":"agent-frontend","name":"Frontend Agent","project":"WebApp","role":"captain","source":"webhook","tool":"claude","activity":"coding","zone":"working","detail":"Editing layout components","progress_pct":0.45}'
echo ""

# 2. Push a Local GPU / Render / CI worker with an AI-to-AI handoff pulse
curl -fsS -X POST "$URL" \
  -H "Content-Type: application/json" \
  -d '{"id":"gpu-worker-1","name":"Local GPU Worker","project":"MLStudio","role":"gpu","source":"webhook","tool":"ollama","activity":"local_ai","zone":"working","detail":"Generating embeddings","progress_pct":0.72,"peer_to":"agent-frontend","peer_label":"vectors"}'
echo ""

echo "Crews are working on stage! Waiting 4 seconds before marking Frontend Agent ready..."
sleep 4

# 3. Mark the agent finished (walks back to Center HUB with golden result cube!)
curl -fsS -X POST "$URL" \
  -H "Content-Type: application/json" \
  -d '{"id":"agent-frontend","name":"Frontend Agent","project":"WebApp","activity":"idle","zone":"ready","detail":"Ready at HUB","progress_pct":1.0}'
echo ""
