# Run from the desktop-agent-runtime checkout. The per-run profile and build
# never share the live Electron userData, model directory or renderer-dist.
# -Hardware allows the standard desktop GPU selection. The observed renderer
# in graphics.json distinguishes actual hardware from a software fallback.
param([switch] $Hardware, [switch] $Live2D)

$ErrorActionPreference = "Stop"
$project = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
& 'C:/work/engineering/_shared/project-test-temp/ProjectTestTemp.ps1' -ProjectRoot $project -Test {
    $run = $env:PROJECT_TEST_TEMP
    Write-Output $run
    $env:NPM_CONFIG_CACHE = Join-Path $run "npm"
    $env:NPM_CONFIG_UPDATE_NOTIFIER = "false"
    $cases = @(
        "tests/kuro_idle.test.cjs", "tests/k09_performance.test.cjs",
        "tests/pet_vrm_space.test.cjs", "tests/pet_vrm_gestures.test.cjs", "tests/pet_exploration.test.cjs",
        "tests/pet_3d.test.cjs", "tests/pet_3d_switch.test.cjs",
        "tests/g3_presentation.test.cjs", "pet-electron/tests/appearance.test.cjs",
        "tests/pet_native_frame.test.cjs", "tests/pet_transform_revision.test.mjs",
        "tests/pet_command_geometry.test.mjs", "tests/pet_viewport_geometry.test.mjs",
        "tests/pet_render_surface_geometry.test.mjs", "tests/pet_zoom_geometry.test.mjs"
    )
    node --test $cases *> "$run/units.log"
    if ($LASTEXITCODE) {
        Get-Content "$run/units.log" -Tail 40
        throw "Unit tests failed"
    }
    Get-Content "$run/units.log" -Tail 8
    $runner = (Resolve-Path "tests/pet_3d_smoke.cjs").Path
    Push-Location pet-electron
    try {
        npm.cmd --offline run check:renderer
        if ($LASTEXITCODE) { throw "Renderer type check failed" }
        # runner avoids Vite writing a bundled config into node_modules. The
        # production config expects CommonJS __dirname when loaded by the CLI.
        node --input-type=module -e "import {build} from 'vite';globalThis.__dirname=process.cwd();const t=process.env.PROJECT_TEST_TEMP;await build({configLoader:'runner',configFile:'vite.renderer.config.ts',cacheDir:t+'/vite',build:{outDir:t+'/renderer-dist'}})"
        if ($LASTEXITCODE) { throw "Renderer build failed" }
        if ($Live2D) {
            py -3.12 -B ../tests/pi_presentation.py
            if ($LASTEXITCODE) { throw "Live2D dialogue failed" }
        }
        $exe = (Resolve-Path "node_modules/electron/dist/electron.exe").Path
        $flags = @(
            ('"--user-data-dir=' + $run + '/browser"'), ('"--disk-cache-dir=' + $run + '/chrome-cache"'),
            ('"--crash-dumps-dir=' + $run + '/dumps"'), "--disable-background-networking", "--disable-component-update",
            "--mute-audio", "--disable-breakpad", "--disable-gpu-shader-disk-cache"
        )
        if (!$Hardware) { $flags += @("--use-gl=angle", "--use-angle=swiftshader") }
        $flags += ('"' + $runner + '"')
        $process = Start-Process -WindowStyle Hidden -FilePath $exe -ArgumentList $flags -WorkingDirectory $run -Wait -PassThru -RedirectStandardOutput "$run/stdout.log" -RedirectStandardError "$run/stderr.log"
        Get-Content "$run/stdout.log" -Tail 65
        if ($process.ExitCode -ne 0) {
            Get-Content "$run/stderr.log" -Tail 25
            throw "Hidden Electron failed with code $($process.ExitCode)"
        }
        $graphics = Get-Content -Raw "$run/graphics.json" | ConvertFrom-Json
        $mode = if ($Hardware) { "desktop-default" } else { "forced-software" }
        if ($graphics.requested -ne $mode) { throw "Wrong GPU selection mode" }
        Write-Output ("WebGL 2  " + $graphics.requested + " / " + $graphics.observed)
    } finally {
        Pop-Location
    }
}
