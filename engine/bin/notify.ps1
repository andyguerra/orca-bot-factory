# factory notify on Windows: show the toast whose XML factory/py/factory/notify.py built (title and text already escaped).
# Run with: powershell.exe -NoProfile -ExecutionPolicy Bypass -File notify.ps1 -Xml <toast XML>
param([Parameter(Mandatory = $true)][string]$Xml)
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$doc = New-Object Windows.Data.Xml.Dom.XmlDocument
$doc.LoadXml($Xml)
# Windows PowerShell's own app ID: a toast needs a registered app to show under.
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($doc))
