# IdleCrews Webhook Examples (Windows PowerShell 5.1 & 7+, UTF-8 safe for EN/TH/CJK!)
# Run IdleCrews first (IdleCrews.exe, Start_Overlay.bat, or Start_Preview.bat), then execute any block below.

$Url = if ($env:IDLECREWS_URL) { $env:IDLECREWS_URL } else { "http://127.0.0.1:47821/api/event" }

function Send-IdleCrewsEvent([hashtable]$Payload) {
    $json = $Payload | ConvertTo-Json -Compress
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
    Invoke-RestMethod -Uri $Url -Method Post -ContentType "application/json; charset=utf-8" -Body $bytes
}

# 1. Push a coding agent (e.g. Cursor / Claude Code / Aider / Custom Script)
Send-IdleCrewsEvent @{
    id = "agent-frontend"
    name = "Frontend Agent"
    project = "WebApp"
    role = "captain"
    source = "webhook"
    tool = "cursor"
    activity = "coding"
    zone = "working"
    detail = "Editing layout components"
    progress_pct = 0.45
}

# 2. Push a Local GPU / Render / Build Worker with an AI-to-AI handoff pulse
Send-IdleCrewsEvent @{
    id = "gpu-worker-1"
    name = "Local GPU Worker"
    project = "MLStudio"
    role = "gpu"
    source = "webhook"
    tool = "comfyui"
    activity = "local_ai"
    zone = "working"
    detail = "Rendering batch frames"
    progress_pct = 0.72
    peer_to = "agent-frontend"
    peer_label = "preview"
}

Write-Host "Crews are working on stage! Waiting 4 seconds before marking Frontend Agent ready..."
Start-Sleep -Seconds 4

# 3. Mark the agent finished (walks back to Center HUB with golden result cube!)
Send-IdleCrewsEvent @{
    id = "agent-frontend"
    name = "Frontend Agent"
    project = "WebApp"
    activity = "idle"
    zone = "ready"
    detail = "Ready at HUB"
    progress_pct = 1.0
}
