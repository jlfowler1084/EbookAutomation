#Requires -Modules @{ ModuleName = 'Pester'; ModuleVersion = '5.0.0' }
<#
.SYNOPSIS
    EB-442: -Resume -DryRun passes --dry-run; -List/-Stats/-History with -DryRun
    fail before Python is called.

.DESCRIPTION
    Python is replaced by a stub script that logs its arguments, so no download
    and no network call is possible. Run with:
        Invoke-Pester -Path tests/Invoke-EbookBookDownload.DryRunQuery.Tests.ps1
#>

BeforeAll {
    Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force
}

Describe 'Invoke-EbookBookDownload query switches with -DryRun (EB-442)' {

    BeforeEach {
        $script:outDir = Join-Path $TestDrive "bf_out_$(Get-Random)"
        $script:argLog = Join-Path $TestDrive "args_$(Get-Random).txt"
        $stub = Join-Path $TestDrive "stub_$(Get-Random).ps1"
        'param() ; $args | Out-File -FilePath $env:EB442_ARGLOG -Encoding utf8' |
            Set-Content -Path $stub -Encoding utf8
        $env:EB442_ARGLOG = $script:argLog
        $env:EB442_STUB = $stub
        Mock -ModuleName EbookAutomation Get-EbookConfig {
            [pscustomobject]@{ paths = [pscustomobject]@{ python = $env:EB442_STUB } }
        }
    }

    AfterEach {
        Remove-Item Env:\EB442_STUB -ErrorAction SilentlyContinue
        Remove-Item Env:\EB442_ARGLOG -ErrorAction SilentlyContinue
    }

    It '-Resume -DryRun passes both --resume and --dry-run' {
        Invoke-EbookBookDownload -Resume -DryRun -OutputDir $script:outDir *>&1 | Out-Null
        $logged = (Get-Content $script:argLog) -join ' '
        $logged | Should -Match '--resume'
        $logged | Should -Match '--dry-run'
    }

    It '-Resume alone passes --resume and no --dry-run' {
        Invoke-EbookBookDownload -Resume -OutputDir $script:outDir *>&1 | Out-Null
        $logged = (Get-Content $script:argLog) -join ' '
        $logged | Should -Match '--resume'
        $logged | Should -Not -Match '--dry-run'
    }

    It '-<Switch> -DryRun never calls Python and names the combination' -ForEach @(
        @{ Switch = 'List' }, @{ Switch = 'Stats' }, @{ Switch = 'History' }
    ) {
        $splat = @{ DryRun = $true; OutputDir = $script:outDir; $Switch = $true }
        $out = Invoke-EbookBookDownload @splat *>&1 | Out-String
        Test-Path $script:argLog | Should -BeFalse
        $out | Should -Match "-$Switch"
        $out | Should -Match '-DryRun'
    }
}
