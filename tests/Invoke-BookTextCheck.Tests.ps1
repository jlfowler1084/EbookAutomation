#Requires -Modules Pester
# EB-411: the PowerShell side of the text check of a converted book. Invoke-BookTextCheck runs
# tools\text_check_book.py and reads its one JSON line; Write-BookTextCheckSummary says in the log what it found.
# No test contacts a server: a fake script stands in for python.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Invoke-BookTextCheck' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:FakePython = Join-Path $TestDrive 'fake-python.ps1'
            $script:ArgsFile = Join-Path $TestDrive 'args.txt'
            $script:WriteFake = {
                param([string]$Body, [int]$Exit)
                Set-Content -LiteralPath $script:FakePython -Encoding UTF8 -Value @"
`$args -join "`n" | Set-Content -LiteralPath '$($script:ArgsFile)' -Encoding UTF8
$Body
exit $Exit
"@
            }
        }
        BeforeEach {
            $script:Cfg = [pscustomobject]@{ paths = [pscustomobject]@{ python = $script:FakePython; calibre = 'C:\Calibre2\ebook-convert.exe' } }
            Mock Get-EbookConfig { $script:Cfg }
            Remove-Item -LiteralPath $script:ArgsFile -ErrorAction SilentlyContinue
        }

        It 'runs the tool on the book with the configured Calibre, and reads its last JSON line and exit code' {
            & $script:WriteFake "Write-Output 'some progress'`nWrite-Output '{`"event`": `"text_check_finished`", `"exit_code`": 1, `"claims`": 3}'" 1
            $r = Invoke-BookTextCheck -BookFile 'C:\out\A Book - Author.kfx'
            $r.ExitCode | Should -Be 1
            $r.Result.event | Should -Be 'text_check_finished'
            $r.Result.claims | Should -Be 3
            $argv = @(Get-Content -LiteralPath $script:ArgsFile -Encoding UTF8)
            $argv[0] | Should -BeLike '*tools\text_check_book.py'
            $argv[1..4] | Should -Be @('--input', 'C:\out\A Book - Author.kfx', '--calibre', 'C:\Calibre2\ebook-convert.exe')
        }

        It 'leaves --calibre out when none is configured' {
            $script:Cfg.paths.calibre = $null
            & $script:WriteFake "Write-Output '{`"event`": `"text_check_finished`", `"exit_code`": 0}'" 0
            (Invoke-BookTextCheck -BookFile 'C:\b.kfx').ExitCode | Should -Be 0
            @(Get-Content -LiteralPath $script:ArgsFile -Encoding UTF8) | Should -Not -Contain '--calibre'
        }

        It 'gives no result, and the exit code, when the tool prints no JSON line' {
            & $script:WriteFake "Write-Output 'Traceback (most recent call last):'" 3
            $r = Invoke-BookTextCheck -BookFile 'C:\b.kfx'
            $r.ExitCode | Should -Be 3
            $r.Result | Should -BeNullOrEmpty
        }
    }
}

Describe 'Write-BookTextCheckSummary' {
    InModuleScope EbookAutomation {
        BeforeEach {
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            $script:Line = {
                param([hashtable]$Fields)
                $base = @{ event = 'text_check_finished'; exit_code = 0; reason = $null; seconds = 600.5; pages = 120
                           pages_checked = 118; pages_empty = 2; pages_failed = 0; failed_pages = @(); claims = 0
                           claims_by_kind = @{}; claim_pages = @(); report = 'C:\lad\text-check\book-x.text-check.md' }
                foreach ($k in $Fields.Keys) { $base[$k] = $Fields[$k] }
                [pscustomobject]@{ ExitCode = $base.exit_code; Result = ($base | ConvertTo-Json -Depth 4 | ConvertFrom-Json) }
            }
        }

        It 'says when nothing was claimed, and where the report is' {
            Write-BookTextCheckSummary -Check (& $script:Line @{})
            $script:Logs | Should -Contain '[SUCCESS] Kindle: text check: 118 pages read, nothing claimed (600.5 s)'
            $script:Logs | Should -Contain '[INFO] Kindle: text check report: C:\lad\text-check\book-x.text-check.md'
            ($script:Logs | Where-Object { $_ -like '[[]WARN]*' }).Count | Should -Be 0
        }

        It 'warns with the claims by kind, most first, and the pages they are on' {
            Write-BookTextCheckSummary -Check (& $script:Line @{ exit_code = 1; claims = 12
                claims_by_kind = @{ garbled = 4; split = 5; merged = 3 }; claim_pages = @(2, 5, 9) })
            $script:Logs | Should -Contain ('[WARN] Kindle: text check: 12 claims to look at (split 5, garbled 4, merged 3) ' +
                'in 118 pages read, on pages 2, 5, 9 (600.5 s)')
        }

        It 'warns about pages the machine did not answer, by number' {
            Write-BookTextCheckSummary -Check (& $script:Line @{ exit_code = 1; pages_failed = 2; failed_pages = @(4, 7) })
            $script:Logs | Should -Contain '[INFO] Kindle: text check: 118 pages read, nothing claimed (600.5 s)'
            $script:Logs | Should -Contain '[WARN] Kindle: text check: 2 pages not answered, look at pages 4, 7'
        }

        It 'counts one of a thing as one' {
            Write-BookTextCheckSummary -Check (& $script:Line @{ exit_code = 1; pages_checked = 1; claims = 1
                claims_by_kind = @{ garbled = 1 }; claim_pages = @(7); pages_failed = 1; failed_pages = @(3) })
            $script:Logs | Should -Contain '[WARN] Kindle: text check: 1 claim to look at (garbled 1) in 1 page read, on page 7 (600.5 s)'
            $script:Logs | Should -Contain '[WARN] Kindle: text check: 1 page not answered, look at page 3'
        }

        It 'shortens a long list of pages' {
            Write-BookTextCheckSummary -Check (& $script:Line @{ exit_code = 1; claims = 30; claims_by_kind = @{ garbled = 30 }
                claim_pages = @(1..30) })
            ($script:Logs | Where-Object { $_ -like '*on pages 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, ... (*' }).Count | Should -Be 1
        }

        It 'says the book could not be assessed, with the fixed reason (<reason>)' -ForEach @(
            @{ reason = 'unavailable' }
            @{ reason = 'paid_provider' }
            @{ reason = 'failures_in_a_row' }
        ) {
            Write-BookTextCheckSummary -Check (& $script:Line @{ exit_code = 2; reason = $reason; report = $null })
            $script:Logs | Should -Contain "[WARN] Kindle: text check could not assess the book (reason=$reason); the book is published as converted"
        }

        It 'never logs free text as a reason' {
            Write-BookTextCheckSummary -Check (& $script:Line @{ exit_code = 3; reason = 'Connection refused by 10.0.0.9' })
            $script:Logs | Should -Contain '[WARN] Kindle: text check could not assess the book (reason=exit_3); the book is published as converted'
        }

        It 'warns when there is no result at all' {
            Write-BookTextCheckSummary -Check ([pscustomobject]@{ ExitCode = 1; Result = $null })
            $script:Logs | Should -Contain '[WARN] Kindle: text check could not run (exit 1, no result); the book is published as converted'
            Write-BookTextCheckSummary -Check $null
            $script:Logs | Should -Contain '[WARN] Kindle: text check could not run (exit none, no result); the book is published as converted'
        }
    }
}
