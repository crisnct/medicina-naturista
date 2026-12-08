# Restarts the logon task of the LLM host agent (registered by llm_host_agent_startup.ps1), so it
# runs the agent's current code after an update.
#
# The agent keeps its knowledge queue in memory: restart it while no learning runs (a build started
# before shows afterwards as one started by hand, and the queued levels are lost).
#
#   powershell -ExecutionPolicy Bypass -File src\scripts\restart_llm_host_agent.ps1

$ErrorActionPreference = "Stop"
$TaskName = "medicina-llm-host-agent"

Stop-ScheduledTask -TaskName $TaskName
Start-ScheduledTask -TaskName $TaskName
Get-ScheduledTask -TaskName $TaskName | Select-Object TaskName, State
