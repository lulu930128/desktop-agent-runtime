param([switch]$Before)
$ErrorActionPreference = 'Stop'
if (!$env:PROJECT_TEST_TEMP) { throw 'Use ProjectTestTemp.ps1' }
$wav = Join-Path $env:PROJECT_TEST_TEMP fixture.wav
if (!(Test-Path -LiteralPath $wav)) {
    Add-Type -AssemblyName System.Speech
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try {
        $synth.SetOutputToWaveFile($wav)
        $synth.SelectVoiceByHints('NotSet','NotSet',0,[cultureinfo]'ja-JP')
        $synth.Speak('こんにちは。')
    } finally { $synth.Dispose() }
}
$exe = (Resolve-Path 'pet-electron/node_modules/electron/dist/electron.exe').Path
$arguments = @('tests/pi_audio.cjs', '--mute-audio')
if ($Before) { $arguments += '--before' }
$run = Start-Process -WindowStyle Hidden -FilePath $exe -ArgumentList $arguments -Wait -PassThru
if ($run.ExitCode -ne 0) { throw "Audio probe exit $($run.ExitCode)" }

