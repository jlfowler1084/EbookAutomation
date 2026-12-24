#Requires -Modules Pester
# EB-509: a Kokoro audiobook gets the shared pronunciation lexicon that config/settings.json names (kokoro.lexicon).
# Without the setting nothing changes, and a file that is not there never costs the audiobook.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Invoke-KokoroTTS and the pronunciation lexicon' {
    InModuleScope EbookAutomation {
        BeforeEach {
            $script:Python = Join-Path $TestDrive 'python.exe'
            $script:Book = Join-Path $TestDrive 'Book_balabolka.txt'
            $script:Lexicon = Join-Path $TestDrive 'my lexicon.json'
            foreach ($file in $script:Python, $script:Book, $script:Lexicon) { Set-Content -LiteralPath $file -Value 'stub' }
            $script:Kokoro = [pscustomobject]@{ voice = 'am_michael'; speed = 1.0; model_dir = 'tools\kokoro-models'; device = 'auto'; stitch_m4b = $true }
            Mock Get-EbookConfig {
                [pscustomobject]@{ paths = [pscustomobject]@{ python = $script:Python; ffmpeg = 'ffmpeg' }; kokoro = $script:Kokoro }
            }
            $script:Log = [System.Collections.Generic.List[string]]::new()
            Mock Write-EbookLog { $script:Log.Add("$Level $Message") }
            $script:Given = $null
            Mock Start-Process { $script:Given = "$ArgumentList"; [pscustomobject]@{ ExitCode = 0 } }
        }

        It 'passes the lexicon the settings name' {
            $script:Kokoro | Add-Member lexicon $script:Lexicon
            Invoke-KokoroTTS -InputFile $script:Book -OutputDir $TestDrive | Should -BeTrue
            $script:Given | Should -BeLike "*--lexicon `"$($script:Lexicon)`"*"
            $script:Log | Where-Object { $_ -match 'lexicon=my lexicon\.json' } | Should -HaveCount 1
        }

        It 'reads a relative path from the project folder, as for the other files' {
            $script:Kokoro | Add-Member lexicon 'config\kokoro_lexicon.json'
            Invoke-KokoroTTS -InputFile $script:Book -OutputDir $TestDrive | Should -BeTrue
            $expected = Resolve-ProjectPath 'config\kokoro_lexicon.json'
            Test-Path -LiteralPath $expected | Should -BeTrue
            $script:Given | Should -BeLike "*--lexicon `"$expected`"*"
        }

        It 'passes none when the setting is <Case>' -TestCases @(@{ Case = 'absent' }, @{ Case = 'empty' }) {
            param($Case)
            if ($Case -eq 'empty') { $script:Kokoro | Add-Member lexicon '' }
            Invoke-KokoroTTS -InputFile $script:Book -OutputDir $TestDrive | Should -BeTrue
            $script:Given | Should -Not -BeLike '*--lexicon*'
            $script:Log | Where-Object { $_ -match '^WARN' } | Should -BeNullOrEmpty
        }

        It 'warns about a lexicon that is not there, and still makes the audiobook' {
            $script:Kokoro | Add-Member lexicon (Join-Path $TestDrive 'gone.json')
            Invoke-KokoroTTS -InputFile $script:Book -OutputDir $TestDrive | Should -BeTrue
            $script:Given | Should -BeLike '*kokoro_synth.py*'
            $script:Given | Should -Not -BeLike '*--lexicon*'
            $script:Log | Where-Object { $_ -match '^WARN .*gone\.json' } | Should -HaveCount 1
        }
    }
}

Describe 'The settings of this repository' {
    It 'name a lexicon that exists' {
        $root = Split-Path $PSScriptRoot
        $settings = Get-Content (Join-Path $root 'config\settings.json') -Raw | ConvertFrom-Json
        $settings.kokoro.lexicon | Should -Not -BeNullOrEmpty
        Join-Path $root $settings.kokoro.lexicon | Should -Exist
    }
}
