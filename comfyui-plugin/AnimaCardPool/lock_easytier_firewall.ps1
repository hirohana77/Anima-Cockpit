param(
    [string]$EasyTierSubnet = "10.126.126.0/24",
    [int]$AdminPort = 8188,
    [int]$FriendPort = 8199,
    [switch]$Remove
)

$ErrorActionPreference = "Stop"

$ruleBlockName = "Anima_Block_EasyTier_Admin8188"
$ruleAllowName = "Anima_Allow_EasyTier_Friend8199"

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    Write-Host "[ERROR] Please run PowerShell as Administrator." -ForegroundColor Red
    exit 1
}

Get-NetFirewallRule -DisplayName $ruleBlockName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Get-NetFirewallRule -DisplayName $ruleAllowName -ErrorAction SilentlyContinue | Remove-NetFirewallRule

if ($Remove) {
    Write-Host "[OK] Removed EasyTier firewall isolation rules." -ForegroundColor Green
    exit 0
}

New-NetFirewallRule `
    -DisplayName $ruleBlockName `
    -Direction Inbound `
    -Action Block `
    -Protocol TCP `
    -LocalPort $AdminPort `
    -RemoteAddress $EasyTierSubnet `
    -Profile Any | Out-Null

New-NetFirewallRule `
    -DisplayName $ruleAllowName `
    -Direction Inbound `
    -Action Allow `
    -Protocol TCP `
    -LocalPort $FriendPort `
    -RemoteAddress $EasyTierSubnet `
    -Profile Any | Out-Null

Write-Host "[OK] Firewall rules applied:" -ForegroundColor Green
Write-Host "  - BLOCK TCP $AdminPort from $EasyTierSubnet (ComfyUI + Owner Pool + ANIMA12)"
Write-Host "  - ALLOW TCP $FriendPort from $EasyTierSubnet (Friend Isolated Space Only)"
Write-Host "  - Home LAN (192.168.x.x) and localhost remain untouched."
