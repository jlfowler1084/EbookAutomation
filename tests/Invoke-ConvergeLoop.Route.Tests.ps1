#Requires -Modules Pester
# EB-394 Unit 4: Invoke-ConvergeLoop decides the route once.
#
# The loop runs for real against a TestDrive input. Convert-ToKindle and Test-ConversionQuality are stand-ins; the
# "interpreter" is a PowerShell script that prints a canned preflight answer, so no Python, model or Calibre runs.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Invoke-ConvergeLoop routing (EB-394)' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:Routes = @{
                ocr  = [pscustomobject]@{ Route = 'ocr'; Reason = 'no_text_layer'; Detail = $null; Pages = 4; LowTextPages = 4; LowTextShare = 1.0; Mixed = $false }
                text = [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Detail = $null; Pages = 300; LowTextPages = 3; LowTextShare = 0.01; Mixed = $false }
                hidden = [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Detail = $null; Pages = 300; LowTextPages = 3; LowTextShare = 0.01; Mixed = $false; HiddenTextShare = 1.0; HiddenTextLayer = $true }
            }
            # A preflight answer with the given recipe and classification.
            $script:Preflight = {
                param([string[]]$strategy, [hashtable]$flags, [string]$profile = 'full', [string]$cls = 'scan_no_text', [hashtable]$clsFlags = @{})
                @{
                    page_count = 4
                    analysis   = @{
                        source_classification = @{
                            classification = $cls; confidence = 0.9; recommended_strategies = @('ocr')
                            flags = $clsFlags; signals = @{ total_pages = 4; text_density_per_page = 3; pdf_producer = 'scanner' }
                        }
                    }
                    recipe = @{ profile = $profile; extraction_strategy = $strategy; flags = $flags; confidence = 'high'; reasoning = @('test') }
                } | ConvertTo-Json -Depth 6 -Compress
            }
        }

        BeforeEach {
            $script:OutDir = Join-Path $TestDrive ("out{0}" -f (Get-Random))
            New-Item $script:OutDir -ItemType Directory -Force | Out-Null
            $script:InputPdf = Join-Path $TestDrive 'Some Scan.pdf'
            Set-Content -LiteralPath $script:InputPdf -Value '%PDF-1.4 stub'
            $script:FakePython = Join-Path $TestDrive ("fakepy{0}.ps1" -f (Get-Random))
            Set-Content -LiteralPath $script:FakePython -Value 'exit 1'
            $script:Cfg = [pscustomobject]@{
                paths         = [pscustomobject]@{ python = $script:FakePython; kindle = $script:OutDir }
                converge_loop = $null
                llm           = [pscustomobject]@{ ocr = [pscustomobject]@{ provider = 'local' } }
            }
            $script:Calls = [System.Collections.Generic.List[hashtable]]::new()
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:RouteAnswer = $script:Routes.text
            $script:Score = 95
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            Mock Get-EbookSourceRoute { $script:RouteAnswer }
            Mock Convert-ToKindle {
                $bound = @{}
                foreach ($k in @($PesterBoundParameters.Keys)) { $bound[$k] = $PesterBoundParameters[$k] }
                $script:Calls.Add($bound)
                $out = Join-Path $script:OutDir ("book{0}.kfx" -f $script:Calls.Count)
                Set-Content -LiteralPath $out -Value 'kfx'
                @{ Success = $true; OutputPath = $out }
            }
            Mock Test-ConversionQuality { [pscustomobject]@{ overall_score = $script:Score; overall_pass = ($script:Score -ge 85); category_scores = $null } }
            $script:SetPreflight = {
                param([string]$json)
                Set-Content -LiteralPath $script:FakePython -Value ("Write-Output '{0}'" -f $json.Replace("'", "''"))
            }
            $env:EBOOK_OCR_PROVIDER = $null
        }

        AfterEach {
            Remove-Item Env:EBOOK_OCR_PROVIDER -ErrorAction SilentlyContinue
            Remove-Item Env:GEMINI_API_KEY -ErrorAction SilentlyContinue
        }

        It 'reads a routed book whole once, from the pages already read, with no extractor comparison' {
            $script:RouteAnswer = $script:Routes.ocr
            Invoke-ConvergeLoop -InputFile $script:InputPdf -OutputDir $script:OutDir -SkipPreflight -MaxIterations 5 | Out-Null
            $script:Calls.Count | Should -Be 1
            $script:Calls[0].UseOCR | Should -BeTrue
            $script:Calls[0].ContainsKey('NoCache') | Should -BeFalse
            $script:Calls[0].ContainsKey('CompareExtractors') | Should -BeFalse
            $script:Calls[0].ContainsKey('NoAutoOcr') | Should -BeFalse
            $script:Calls[0].NoTextCheck | Should -BeTrue
            Should -Invoke Get-EbookSourceRoute -Times 1 -Exactly
            $script:Logs | Should -Contain '[INFO] ConvergeLoop: route=ocr reason=no_text_layer low_text_pages=4/4'
        }

        It 'applies none of the scan recipe''s profile or structural flags to a routed book' {
            $script:RouteAnswer = $script:Routes.ocr
            & $script:SetPreflight (& $script:Preflight -strategy @('ocr', 'gemini') -profile 'text-only' `
                -flags @{ UseOCR = $true; NoFootnotes = $true; NoIndex = $true; NoBibliography = $true; NoHyperlinks = $true })
            Invoke-ConvergeLoop -InputFile $script:InputPdf -OutputDir $script:OutDir -MaxIterations 5 | Out-Null
            $script:Calls.Count | Should -Be 1
            foreach ($k in 'NoFootnotes', 'NoIndex', 'NoBibliography', 'NoHyperlinks', 'Profile', 'UseGemini') {
                $script:Calls[0].ContainsKey($k) | Should -BeFalse -Because "the recipe's $k must not reach a routed book"
            }
            ($script:Logs | Where-Object { $_ -like '*route=ocr -- the preflight recipe (profile=text-only) is not applied*' }).Count | Should -Be 1
        }

        It 'keeps a high score on a routed scan: the source''s text density says nothing about OCR text' {
            $script:RouteAnswer = $script:Routes.ocr
            & $script:SetPreflight (& $script:Preflight -strategy @('ocr') -flags @{ UseOCR = $true })
            $report = Invoke-ConvergeLoop -InputFile $script:InputPdf -OutputDir $script:OutDir -MaxIterations 5
            ($script:Logs | Where-Object { $_ -like '*HIGH SCORE*LOW-DENSITY*' }).Count | Should -Be 0
            $report.best_score | Should -Be 95
        }

        It 'drops the ocr strategy of a text-layer book, naming EB-420, and tells each attempt not to route again' {
            & $script:SetPreflight (& $script:Preflight -strategy @('legacy', 'ocr') -flags @{ NoFootnotes = $true } -cls 'scan_with_text')
            $script:Score = 10
            Invoke-ConvergeLoop -InputFile $script:InputPdf -OutputDir $script:OutDir -MaxIterations 5 | Out-Null
            $script:Calls.Count | Should -Be 1
            foreach ($c in $script:Calls) {
                $c.ContainsKey('UseOCR') | Should -BeFalse
                $c.NoAutoOcr | Should -BeTrue
            }
            ($script:Logs | Where-Object { $_ -like "*dropped the 'ocr' strategy*EB-420*" }).Count | Should -Be 1
        }

        It 'names -UseOCR once for a scan with a hidden text layer (EB-479)' {
            $script:RouteAnswer = $script:Routes.hidden
            Invoke-ConvergeLoop -InputFile $script:InputPdf -OutputDir $script:OutDir -SkipPreflight -MaxIterations 2 | Out-Null
            $hint = @($script:Logs | Where-Object { $_ -like '*hidden_text_share=*' })
            $hint.Count | Should -Be 1
            $hint[0] | Should -BeLike '[[]INFO] ConvergeLoop: hidden_text_share=1 *Convert-ToKindle -UseOCR*'
            $script:Calls | ForEach-Object { $_.ContainsKey('UseOCR') | Should -BeFalse }
        }

        It 'falls back to HTML extraction when the ocr strategy was the only one' {
            & $script:SetPreflight (& $script:Preflight -strategy @('ocr') -flags @{ UseOCR = $true })
            Invoke-ConvergeLoop -InputFile $script:InputPdf -OutputDir $script:OutDir -MaxIterations 5 | Out-Null
            $script:Calls.Count | Should -Be 1
            $script:Calls[0].UseHtmlExtraction | Should -BeTrue
            $script:Calls[0].NoAutoOcr | Should -BeTrue
        }

        It 'only recommends a paid Gemini pass, with no classifier_escalation in config, and never turns it on' {
            $env:EBOOK_OCR_PROVIDER = 'gemini'
            $env:GEMINI_API_KEY = 'test-not-a-key'
            & $script:SetPreflight (& $script:Preflight -strategy @('gemini', 'html_extraction') -flags @{} -cls 'scan_with_text' `
                -clsFlags @{ needs_paid_tier = $true; recommended_paid_tier = 'gemini' })
            $script:Score = 10
            Invoke-ConvergeLoop -InputFile $script:InputPdf -OutputDir $script:OutDir -MaxIterations 5 | Out-Null
            @($script:Calls | Where-Object { $_.UseGemini }).Count | Should -Be 0
            ($script:Logs | Where-Object { $_ -like '*RECOMMENDATION: This book needs Gemini extraction*' }).Count | Should -Be 1
            ($script:Logs | Where-Object { $_ -like '*EB-349*' -or $_ -like '*auto_gemini_on_scan*' }).Count | Should -Be 0
            (Get-Command Invoke-ConvergeLoop).Definition | Should -Not -Match '\$cfg\.classifier_escalation'
        }

        It 'asks no route for a book that is not a PDF' {
            $epub = Join-Path $TestDrive 'Novel.epub'
            Set-Content -LiteralPath $epub -Value 'stub'
            Invoke-ConvergeLoop -InputFile $epub -OutputDir $script:OutDir -SkipPreflight -MaxIterations 1 | Out-Null
            Should -Invoke Get-EbookSourceRoute -Times 0
        }
    }
}
