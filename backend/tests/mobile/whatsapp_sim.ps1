# Talks to the WhatsApp webhook of a backend running in SIMULATION mode and prints the replies.
# Load it from the backend folder:   . .\tests\mobile\whatsapp_sim.ps1
#   Send-Wa "hi"                     type a message
#   Send-Wa -Tap btn_book_appt       tap a button (ids are shown in [brackets] under each reply)
#   Send-Wa "hi" -From 919810009202  write from another phone
# Never point it at the real hospital database: bookings and cancellations are really saved.
$WaUrl = "http://127.0.0.1:8001/api/whatsapp/webhook"
$WaLog = "scratch\whatsapp_outbound.log"
function Send-Wa([string]$Text, [string]$Tap, [string]$From = "919810009201") {
    $msg = @{ from = $From; id = "wamid.test_" + [guid]::NewGuid().ToString("N") }
    if ($Tap) { $msg.type = "interactive"; $msg.interactive = @{ type = "button_reply"; button_reply = @{ id = $Tap; title = $(if ($Text) { $Text } else { $Tap }) } } }
    else { $msg.type = "text"; $msg.text = @{ body = $Text } }
    $body = @{ entry = @(@{ changes = @(@{ value = @{ messages = @($msg) } }) }) } | ConvertTo-Json -Depth 12
    $before = @(Get-Content $WaLog -Encoding UTF8 -ErrorAction SilentlyContinue).Count
    Invoke-RestMethod $WaUrl -Method Post -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body)) | Out-Null
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 500
        $new = @(Get-Content $WaLog -Encoding UTF8 -ErrorAction SilentlyContinue | Select-Object -Skip $before | Where-Object { $_ -match "\[TO: \+?$From\]" })
        if ($new) {
            foreach ($line in $new) {
                if ($line -match "'body': (?:\{'text': )?(?:'(.*?)'|`"(.*?)`")\}") { "BOT: " + ("$($Matches[1])$($Matches[2])" -replace '\\n', "`n") }
                [regex]::Matches($line, "'id': '([^']+)', 'title': '([^']+)'") | ForEach-Object { "   [" + $_.Groups[1].Value + "]  " + $_.Groups[2].Value }
            }
            return
        }
    }
    "NO REPLY after 30 seconds"
}
