# Run the Linux QEMU build in WSL from the Windows workspace.
[CmdletBinding()]
param(
    [switch]$Shell,
    [switch]$Stock,
    [switch]$Smoke,
    [switch]$Camera,
    [switch]$CameraSmoke,
    [switch]$CamUi,
    [ValidateRange(0, 65535)]
    [int]$CamUiPort = 8765,
    [switch]$PanelTest,
    [switch]$VideoSignal,
    [switch]$VirtualImager,
    [switch]$ExperimentalRcStream,
    [switch]$SensorInput,
    [string]$SensorImage,
    [string]$CameraFiles,
    [string]$Inputs,
    [switch]$DebugLog,
    [switch]$Persist,
    [string]$StateDir,
    [switch]$Beaune,
    [switch]$Mode96,
    [switch]$NoPcie,
    [string]$Nand,
    [string]$SdCard,
    [switch]$Sd64,
    [switch]$SdClass10,
    [ValidateSet('raw', 'qcow2')]
    [string]$SdCardFormat = 'raw',
    [string]$Distribution = 'Ubuntu',
    [string]$Qemu,
    [int]$Timeout = 45,
    [switch]$Display
)
$ErrorActionPreference = 'Stop'
$modeCount = [int]$Shell.IsPresent + [int]$Stock.IsPresent + [int]$Smoke.IsPresent +
             [int]$Camera.IsPresent + [int]$CameraSmoke.IsPresent + [int]$CamUi.IsPresent
if ($modeCount -gt 1) {
    throw 'Choose only one of -Shell, -Stock, -Smoke, -Camera, -CameraSmoke, or -CamUi.'
}
$hasCamUiPort = $PSBoundParameters.ContainsKey('CamUiPort')
$useCamUi = $CamUi -or ($modeCount -eq 0 -and (-not $Display -or $hasCamUiPort))
$useCamera = $Camera -or ($modeCount -eq 0 -and $Display -and -not $useCamUi)
if ($hasCamUiPort -and -not $useCamUi) {
    throw '-CamUiPort requires -CamUi.'
}
if ($Sd64 -and $SdCard) { throw 'Choose either -Sd64 or -SdCard.' }
if ($SdClass10 -and -not ($Sd64 -or $SdCard)) { throw '-SdClass10 requires -SdCard or -Sd64.' }
if ($SdCardFormat -ne 'raw' -and -not $SdCard) { throw '-SdCardFormat qcow2 requires -SdCard.' }

function ConvertTo-Fs5LinuxPath([string]$Path) {
    if ($Path.StartsWith('/')) { return $Path }
    $windowsPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
    $linuxPath = & wsl.exe -d $Distribution -- wslpath -a -u $windowsPath
    if ($LASTEXITCODE -ne 0 -or -not $linuxPath) { throw "Cannot translate the path for WSL: $Path" }
    return $linuxPath.Trim()
}

$linuxDir = ConvertTo-Fs5LinuxPath $PSScriptRoot
$runArgs = @('-d', $Distribution, '--', 'python3', "$linuxDir/tools/run.py", '--timeout', "$Timeout")
if ($Shell) { $runArgs += '--shell' }
if ($Inputs) { $runArgs += @('--inputs', (ConvertTo-Fs5LinuxPath $Inputs)) }
if ($CameraFiles) { $runArgs += @('--camera-files', (ConvertTo-Fs5LinuxPath $CameraFiles)) }
if ($Stock) { $runArgs += '--stock' }
if ($useCamera) { $runArgs += '--camera' }
if ($useCamUi) { $runArgs += @('--camui', '--camui-port', "$CamUiPort") }
if ($PanelTest) { $runArgs += '--panel-test' }
if ($VideoSignal) { $runArgs += '--video-signal' }
if ($VirtualImager) { $runArgs += '--virtual-imager' }
if ($ExperimentalRcStream) { $runArgs += '--experimental-rc-stream' }
if ($SensorImage) { $runArgs += @('--sensor-input', (ConvertTo-Fs5LinuxPath $SensorImage)) }
elseif ($SensorInput) { $runArgs += '--sensor-input' }
if ($DebugLog) { $runArgs += '--debug-log' }
if ($StateDir) { $runArgs += @('--persist', (ConvertTo-Fs5LinuxPath $StateDir)) }
elseif ($Persist) { $runArgs += '--persist' }
if ($Beaune) { $runArgs += '--beaune' }
if ($Mode96) { $runArgs += '--mode96' }
if ($Display) { $runArgs += '--display' }
if ($NoPcie) { $runArgs += '--no-pcie' }
if ($Nand) { $runArgs += @('--nand', (ConvertTo-Fs5LinuxPath $Nand)) }
if ($SdCard) { $runArgs += @('--sd-card', (ConvertTo-Fs5LinuxPath $SdCard)) }
if ($SdCard) { $runArgs += @('--sd-card-format', $SdCardFormat) }
if ($Sd64) { $runArgs += '--sd64' }
if ($SdClass10) { $runArgs += '--sd-class10' }
if ($Smoke -or $CameraSmoke) {
    $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
    if ($CameraSmoke) {
        $runArgs += @('--camera-smoke', '--output', "$linuxDir/logs/camera-smoke-$stamp")
    } else {
        $runArgs += @('--smoke', '--output', "$linuxDir/logs/smoke-$stamp")
    }
}
if ($Qemu) { $runArgs += @('--qemu', $Qemu) }
# Windows PowerShell 5 turns redirected native stderr into ErrorRecords.
# QEMU and the handoff helper use stderr for normal progress, so preserve that
# output without treating it as a terminating PowerShell error. The native
# exit code still determines success or failure.
$previousErrorActionPreference = $ErrorActionPreference
$runExitCode = 1
try {
    $ErrorActionPreference = 'Continue'
    & wsl.exe @runArgs
    $runExitCode = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previousErrorActionPreference
}
exit $runExitCode
