#Requires -Modules Pester
# EB-423: a Calibre step has a time limit. Kindle Previewer, which Calibre's KFX Output runs, sometimes hangs on its
# own retry; Convert-ToKindle used to wait for ever and never reach the AZW3 fallback that works.
#
# Invoke-CalibreStep and Stop-EbookProcessTree run real processes here: a stand-in "Calibre" (pwsh) that starts a
# grandchild and never finishes, as ebook-convert does with Kindle Previewer. Each stand-in exits by itself after
# 60 s, so a missing limit fails a test instead of hanging the suite. Convert-ToKindle's fallback is tested with
# the Calibre step mocked.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Invoke-CalibreStep' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:Pwsh = (Get-Process -Id $PID).Path
            $script:ChildScript = Join-Path $TestDrive 'hung-calibre.ps1'
            $script:GrandScript = Join-Path $TestDrive 'hung-previewer.ps1'
            # The stand-in Calibre: starts a "Kindle Previewer" under itself, then waits.
            Set-Content -LiteralPath $script:ChildScript -Value @'
param($Marker, $Ready, $Pwsh, $Grand)
Start-Process -FilePath $Pwsh -ArgumentList @('-NoProfile', '-File', "`"$Grand`"", $Marker, "`"$Ready`"") -WindowStyle Hidden
Start-Sleep -Seconds 60
'@
            Set-Content -LiteralPath $script:GrandScript -Value @'
param($Marker, $Ready)
Set-Content -LiteralPath $Ready -Value 'up'
Start-Sleep -Seconds 60
'@
            $script:MarkerProcs = {
                param($marker)
                @(Get-CimInstance Win32_Process -Filter "CommandLine LIKE '%$marker%'" -ErrorAction SilentlyContinue)
            }
        }

        BeforeEach {
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            $script:Marker = 'eb423-' + [guid]::NewGuid().ToString('N')
            $script:Ready = Join-Path $TestDrive "$($script:Marker).ready"
            $script:Out = Join-Path $TestDrive "$($script:Marker).out"
            $script:Err = Join-Path $TestDrive "$($script:Marker).err"
        }

        AfterEach {
            # Never leave a stand-in behind, whatever the test found.
            foreach ($p in (& $script:MarkerProcs $script:Marker)) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
        }

        It 'stops a step that passes its limit, with everything it started, and says so' {
            $argText = "-NoProfile -File `"$($script:ChildScript)`" $($script:Marker) `"$($script:Ready)`" `"$($script:Pwsh)`" `"$($script:GrandScript)`""
            $clock = [System.Diagnostics.Stopwatch]::StartNew()
            $step = Invoke-CalibreStep -Calibre $script:Pwsh -ArgumentList $argText -StdOut $script:Out -StdErr $script:Err `
                -TimeLimitSec 8 -Step 'KFX' -Progress 'converting' -PollSec 1
            $clock.Elapsed.TotalSeconds | Should -BeLessThan 25
            $step.TimedOut | Should -BeTrue
            $step.ExitCode | Should -BeNullOrEmpty
            Test-Path -LiteralPath $script:Ready | Should -BeTrue -Because 'the grandchild was running when the limit came'
            Start-Sleep -Seconds 1
            (& $script:MarkerProcs $script:Marker).Count | Should -Be 0 -Because 'the stand-in and the process under it are both stopped'
            @($step.Stopped).Count | Should -BeGreaterOrEqual 2
            ($script:Logs -join "`n") | Should -Match '\[WARN\] Kindle: Calibre \(KFX\) passed its time limit of 8 s'
        }

        It 'returns the exit code of a step that ends in time' {
            $step = Invoke-CalibreStep -Calibre $script:Pwsh -ArgumentList '-NoProfile -Command "exit 3"' -StdOut $script:Out `
                -StdErr $script:Err -TimeLimitSec 60 -Step 'KFX' -Progress 'converting' -PollSec 1
            $step.TimedOut | Should -BeFalse
            $step.ExitCode | Should -Be 3
            @($step.Stopped).Count | Should -Be 0
            ($script:Logs -join "`n") | Should -Not -Match 'time limit'
        }
    }
}

Describe 'Stop-EbookProcessTree' {
    InModuleScope EbookAutomation {
        It 'leaves alone a process that is not under the one it stops' {
            $pwsh = (Get-Process -Id $PID).Path
            $other = Start-Process -FilePath $pwsh -ArgumentList '-NoProfile -Command "Start-Sleep -Seconds 60"' -WindowStyle Hidden -PassThru
            $target = Start-Process -FilePath $pwsh -ArgumentList '-NoProfile -Command "Start-Sleep -Seconds 60"' -WindowStyle Hidden -PassThru
            try {
                Start-Sleep -Seconds 1
                $stopped = Stop-EbookProcessTree -ProcessId $target.Id
                # A process given its own window has a console host under it; that one belongs to it too.
                @($stopped | Where-Object { $_ -ne 'conhost.exe' }) | Should -Be @('pwsh.exe')
                $target.WaitForExit(5000) | Should -BeTrue
                $other.HasExited | Should -BeFalse
            } finally {
                Stop-Process -Id $other.Id, $target.Id -Force -ErrorAction SilentlyContinue
            }
        }

        It 'returns nothing for a process that is already gone' {
            @(Stop-EbookProcessTree -ProcessId 999999).Count | Should -Be 0
        }
    }
}

Describe 'Get-CalibreTimeLimit' {
    InModuleScope EbookAutomation {
        BeforeEach {
            $script:Dir = Join-Path $TestDrive ("in{0}" -f (Get-Random))
            New-Item (Join-Path $script:Dir 'images') -ItemType Directory -Force | Out-Null
            $script:Html = Join-Path $script:Dir 'book_kindle.html'
            [IO.File]::WriteAllBytes($script:Html, [byte[]]::new(2MB))
            [IO.File]::WriteAllBytes((Join-Path $script:Dir 'images\a.jpg'), [byte[]]::new(3MB))
        }

        It 'is 300 s plus 4 s for each MB Calibre is given, the pictures beside an HTML file included' {
            Get-CalibreTimeLimit -InputPath $script:Html -Config $null | Should -Be 320
        }

        It 'counts only the file itself for a book that is not HTML' {
            $epub = Join-Path $script:Dir 'book.epub'
            [IO.File]::WriteAllBytes($epub, [byte[]]::new(5MB))
            Get-CalibreTimeLimit -InputPath $epub -Config $null | Should -Be 320
        }

        It 'reads the base and the rate from the kindle settings, and ignores a value that is not above zero' {
            $cfg = [pscustomobject]@{ kindle = [pscustomobject]@{ calibre_timeout_base_s = 600; calibre_timeout_per_mb_s = 10 } }
            Get-CalibreTimeLimit -InputPath $script:Html -Config $cfg | Should -Be 650
            $bad = [pscustomobject]@{ kindle = [pscustomobject]@{ calibre_timeout_base_s = 0; calibre_timeout_per_mb_s = -1 } }
            Get-CalibreTimeLimit -InputPath $script:Html -Config $bad | Should -Be 320
        }

        It 'never gives more than a day, the most a Calibre step accepts' {
            $huge = [pscustomobject]@{ kindle = [pscustomobject]@{ calibre_timeout_per_mb_s = 1000000 } }
            Get-CalibreTimeLimit -InputPath $script:Html -Config $huge | Should -Be 86400
        }
    }
}

Describe 'Convert-ToKindle when a Calibre step reaches its limit' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:Calibre = Join-Path $TestDrive 'calibre.exe'
            Set-Content -LiteralPath $script:Calibre -Value 'stub'
        }

        BeforeEach {
            $script:TempDir = Join-Path $TestDrive ("tmp{0}" -f (Get-Random))
            New-Item $script:TempDir -ItemType Directory -Force | Out-Null
            $script:OutDir = Join-Path $TestDrive ("out{0}" -f (Get-Random))
            New-Item $script:OutDir -ItemType Directory -Force | Out-Null
            $script:InputPdf = Join-Path $TestDrive 'Some Book - Some Author.pdf'
            Set-Content -LiteralPath $script:InputPdf -Value '%PDF-1.4 stub'
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:Steps = [System.Collections.Generic.List[object]]::new()
            # What each Calibre step does: ok (writes its output), late (writes part of it, then reaches its limit).
            $script:Plan = @{ 'KFX' = 'ok'; 'AZW3 fallback' = 'ok'; 'AZW3->KFX' = 'ok' }
            $script:Cfg = [pscustomobject]@{
                paths        = [pscustomobject]@{ calibre = $script:Calibre; python = 'ebook-test-no-python'; tesseract = $null; poppler = $null; kindle = $script:OutDir; logs = $TestDrive }
                kindle       = [pscustomobject]@{ enabled = $true; input_formats = @('pdf', 'epub'); output_format = 'kfx'; calibre_options = '' }
                visual_qa    = [pscustomobject]@{ pass_threshold = 70 }
                llm          = [pscustomobject]@{ ocr = [pscustomobject]@{ provider = 'local' } }
                quality_gate = $null
            }
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            Mock Resolve-PopplerBinDir { $null }
            Mock Get-EbookSourceRoute { [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Detail = $null; Pages = 9; LowTextPages = 0; LowTextShare = 0.0; Mixed = $false } }
            Mock Start-Process {
                $argText = "$ArgumentList"
                if ($argText -match 'extract_tts_text\.py' -and $argText -match '--output-dir "([^"]+)"') {
                    Set-Content -LiteralPath (Join-Path $Matches[1] 'book_kindle.html') -Value '<html><body><h1>One</h1></body></html>'
                }
                if ($PassThru) {
                    $p = [pscustomobject]@{ HasExited = $true; ExitCode = 0 }
                    $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
                }
            }
            Mock Invoke-CalibreStep {
                $script:Steps.Add([pscustomobject]@{ Step = $Step; Calibre = $Calibre; Limit = $TimeLimitSec; Args = $ArgumentList })
                $target = if ($ArgumentList -match '^"[^"]+" "([^"]+)"') { $Matches[1] } else { $null }
                switch ($script:Plan[$Step]) {
                    'ok'   { if ($target) { Set-Content -LiteralPath $target -Value "made by $Step" }
                             [pscustomobject]@{ ExitCode = 0; TimedOut = $false; Seconds = 1.0; Stopped = @() } }
                    'late' { if ($target) { Set-Content -LiteralPath $target -Value 'half-written' }
                             [pscustomobject]@{ ExitCode = $null; TimedOut = $true; Seconds = $TimeLimitSec; Stopped = @('ebook-convert.exe', 'Kindle Previewer 3.exe') } }
                }
            }
        }

        It 'gives the KFX step a limit sized to what Calibre is given, and runs one step when it ends in time' {
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
            $result.Success | Should -BeTrue
            @($script:Steps.Step) | Should -Be @('KFX')
            $script:Steps[0].Calibre | Should -Be $script:Calibre
            $script:Steps[0].Limit | Should -BeGreaterOrEqual 300
        }

        It 'goes on to the AZW3 fallback when the KFX step reaches its limit, and publishes the KFX made from it' {
            $script:Plan['KFX'] = 'late'
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
            $result.Success | Should -BeTrue
            @($script:Steps.Step) | Should -Be @('KFX', 'AZW3 fallback', 'AZW3->KFX')
            $result.OutputPath | Should -BeLike '*.kfx'
            Get-Content -LiteralPath $result.OutputPath | Should -Be 'made by AZW3->KFX'
            $log = $script:Logs -join "`n"
            $log | Should -Match '\[WARN\] Kindle: KFX conversion stopped at its time limit \(\d+ s\) .* trying AZW3 fallback'
        }

        It 'keeps the AZW3, and no half-written KFX, when the AZW3 to KFX step reaches its limit too' {
            $script:Plan['KFX'] = 'late'
            $script:Plan['AZW3->KFX'] = 'late'
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
            $result.Success | Should -BeTrue
            $result.OutputPath | Should -BeLike '*.azw3'
            @(Get-ChildItem -LiteralPath $script:OutDir -Filter '*.kfx' -File).Count | Should -Be 0
            ($script:Logs -join "`n") | Should -Match '\[WARN\] Kindle: AZW3->KFX stopped at its time limit .* keeping AZW3'
        }

        It 'fails the book, leaving no output, when the AZW3 fallback reaches its limit as well' {
            $script:Plan['KFX'] = 'late'
            $script:Plan['AZW3 fallback'] = 'late'
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
            $result.Success | Should -BeFalse
            @($script:Steps.Step) | Should -Be @('KFX', 'AZW3 fallback')
            @(Get-ChildItem -LiteralPath $script:OutDir -File | Where-Object Extension -in '.kfx', '.azw3').Count | Should -Be 0
            ($script:Logs -join "`n") | Should -Match '\[ERROR\] Kindle: AZW3 fallback stopped at its time limit'
        }

        It 'fails the book when AZW3 is the output format and its only step reaches its limit' {
            $script:Cfg.kindle.output_format = 'azw3'
            $script:Plan['AZW3'] = 'late'
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
            $result.Success | Should -BeFalse
            @($script:Steps.Step) | Should -Be @('AZW3')
            @(Get-ChildItem -LiteralPath $script:OutDir -File | Where-Object Extension -eq '.azw3').Count | Should -Be 0
            ($script:Logs -join "`n") | Should -Match '\[ERROR\] Kindle: Calibre stopped at its time limit'
        }
    }
}
