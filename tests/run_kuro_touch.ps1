$ErrorActionPreference = "Stop"
$project = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
& 'C:/work/engineering/_shared/project-test-temp/ProjectTestTemp.ps1' -ProjectRoot $project -Test {
    $run = $env:PROJECT_TEST_TEMP
    Write-Output $run
    $env:NPM_CONFIG_CACHE = Join-Path $run "npm"
    node --test tests/kuro_idle.test.cjs
    if ($LASTEXITCODE) { throw "Idle tests failed" }
    $runner = (Resolve-Path "tests/kuro_touch_smoke.cjs").Path
    Push-Location pet-electron
    try {
        npm.cmd --offline run check:renderer
        if ($LASTEXITCODE) { throw "Renderer type check failed" }
        # runner avoids Vite writing a bundled config into node_modules. The
        # production config expects CommonJS __dirname when loaded by the CLI.
        node --input-type=module -e "import {build} from 'vite';globalThis.__dirname=process.cwd();const t=process.env.PROJECT_TEST_TEMP;await build({configLoader:'runner',configFile:'vite.renderer.config.ts',cacheDir:t+'/vite',build:{outDir:t+'/renderer-dist'}})"
        if ($LASTEXITCODE) { throw "Renderer build failed" }
        $exe = (Resolve-Path "node_modules/electron/dist/electron.exe").Path
        $flags = @(
            ('"--user-data-dir=' + $run + '/browser"'), ('"--disk-cache-dir=' + $run + '/chrome-cache"'),
            ('"--crash-dumps-dir=' + $run + '/dumps"'), "--disable-background-networking", "--disable-component-update",
            "--mute-audio", "--disable-breakpad", "--disable-gpu-shader-disk-cache"
        )

        $flags += ('"' + $runner + '"')
        $process = Start-Process -WindowStyle Hidden -FilePath $exe -ArgumentList $flags -WorkingDirectory $run -Wait -PassThru -RedirectStandardOutput "$run/stdout.log" -RedirectStandardError "$run/stderr.log"
        Get-Content "$run/stdout.log" -Tail 65
        if ($process.ExitCode -ne 0) {
            Get-Content "$run/stderr.log" -Tail 25
            throw "Hidden Electron failed with code $($process.ExitCode)"
        }
    } finally { Pop-Location }
}
