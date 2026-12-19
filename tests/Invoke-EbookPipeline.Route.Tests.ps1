#Requires -Modules Pester
# EB-394 Unit 4: Invoke-EbookPipeline leaves the route to Convert-ToKindle.
#
# The pipeline runs for real against a TestDrive inbox. Convert-ToTTS and Convert-ToKindle are stand-ins that record
# what they were given; nothing reaches Calibre, Python, a model or the real inbox, archive or processed list.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Invoke-EbookPipeline routing (EB-394)' {
    InModuleScope EbookAutomation {
        BeforeEach {
            $root = Join-Path $TestDrive ("p{0}" -f (Get-Random))
            $script:Dirs = @{}
            foreach ($d in 'inbox', 'archive', 'txt', 'kindle', 'audio', 'processing', 'logs') {
                $script:Dirs[$d] = Join-Path $root $d
                New-Item $script:Dirs[$d] -ItemType Directory -Force | Out-Null
            }
            $script:Cfg = [pscustomobject]@{
                paths = [pscustomobject]@{
                    inbox = $script:Dirs.inbox; archive = $script:Dirs.archive; balabolka_txt = $script:Dirs.txt
                    kindle = $script:Dirs.kindle; audiobooks = $script:Dirs.audio; processing = $script:Dirs.processing
                    logs = $script:Dirs.logs; tesseract = $null; python = 'ebook-test-no-python'
                }
                tts               = [pscustomobject]@{ enabled = $true; input_formats = @('pdf', 'epub') }
                kindle            = [pscustomobject]@{ enabled = $true; input_formats = @('pdf', 'epub') }
                mp3               = [pscustomobject]@{ enabled = $false }
                kindle_delivery   = $null
                archive_originals = $true
            }
            $script:KindleCalls = [System.Collections.Generic.List[object]]::new()
            $script:TtsCalls = [System.Collections.Generic.List[object]]::new()
            $script:Processed = [System.Collections.Generic.List[string]]::new()
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:KindleAnswer = { @{ Success = $true; OutputPath = 'x.kfx'; QualityScore = 90; QualityStatus = 'CLEAN'; Route = 'text'; RouteReason = 'text_layer' } }
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            Mock Send-EbookNotification { }
            Mock Test-EbookFile { [pscustomobject]@{ Valid = $true; Retry = $false; Reason = $null } }
            Mock Test-AlreadyProcessed { $false }
            Mock Add-ProcessedFile { $script:Processed.Add($FilePath) }
            Mock Convert-ToTTS { $script:TtsCalls.Add(@{ File = (Split-Path $InputFile -Leaf); UseOCR = [bool]$UseOCR }); $true }
            Mock Convert-ToKindle {
                $script:KindleCalls.Add(@{
                    File = (Split-Path $InputFile -Leaf); Bound = @($PesterBoundParameters.Keys)
                    UseOCR = [bool]$UseOCR; NoAutoOcr = [bool]$NoAutoOcr; OcrTarget = $OcrTarget })
                & $script:KindleAnswer
            }
            # The classifier must not be run by the pipeline any more; it is Convert-ToKindle's to run.
            Mock Get-EbookSourceRoute { throw 'the pipeline must not ask the classifier' }
            $script:AddBook = {
                param($name)
                $p = Join-Path $script:Dirs.inbox $name
                Set-Content -LiteralPath $p -Value 'stub'
                $p
            }
            $script:Strikes = {
                $f = Join-Path $script:Dirs.logs 'failed-books.json'
                if (Test-Path $f) { Get-Content $f -Raw | ConvertFrom-Json } else { $null }
            }
        }

        It 'hands a PDF to Convert-ToKindle with no -UseOCR and runs no classifier itself' {
            & $script:AddBook 'Digital Book.pdf' | Out-Null
            Invoke-EbookPipeline
            $script:KindleCalls.Count | Should -Be 1
            $script:KindleCalls[0].UseOCR | Should -BeFalse
            $script:KindleCalls[0].Bound | Should -Contain 'InputFile'   # the record of bound names is real
            $script:KindleCalls[0].Bound | Should -Not -Contain 'OcrTarget'
            Should -Invoke Get-EbookSourceRoute -Times 0
            (Get-Command Invoke-EbookPipeline).Definition | Should -Not -Match 'classify_source'
        }

        It 'forwards -UseOCR to Convert-ToKindle for a PDF only, and to TTS for every book' {
            & $script:AddBook 'Scan.pdf' | Out-Null
            & $script:AddBook 'Novel.epub' | Out-Null
            Invoke-EbookPipeline -UseOCR
            $pdf  = $script:KindleCalls | Where-Object { $_.File -eq 'Scan.pdf' }
            $epub = $script:KindleCalls | Where-Object { $_.File -eq 'Novel.epub' }
            $pdf.UseOCR | Should -BeTrue
            $epub.UseOCR | Should -BeFalse
            @($script:TtsCalls | Where-Object { $_.UseOCR }).Count | Should -Be 2
        }

        It 'forwards -OcrTarget for a PDF only, and -NoAutoOcr' {
            & $script:AddBook 'Scan.pdf' | Out-Null
            & $script:AddBook 'Novel.epub' | Out-Null
            Invoke-EbookPipeline -OcrTarget r9700 -NoAutoOcr
            $pdf  = $script:KindleCalls | Where-Object { $_.File -eq 'Scan.pdf' }
            $epub = $script:KindleCalls | Where-Object { $_.File -eq 'Novel.epub' }
            $pdf.OcrTarget | Should -Be 'r9700'
            $pdf.NoAutoOcr | Should -BeTrue
            $pdf.Bound | Should -Contain 'OcrTarget'
            $epub.Bound | Should -Not -Contain 'OcrTarget'
            $epub.OcrTarget | Should -BeNullOrEmpty
        }

        It 'keeps a routed book that was not read in the inbox, unprocessed, with one strike, even when TTS succeeded' {
            $book = & $script:AddBook 'No Text Layer.pdf'
            $script:KindleAnswer = { @{ Success = $false; OutputPath = $null; QualityScore = 0; QualityStatus = 'FAILED'; Route = 'ocr'; RouteReason = 'no_text_layer' } }
            Invoke-EbookPipeline
            (Test-Path -LiteralPath $book) | Should -BeTrue
            @(Get-ChildItem $script:Dirs.archive -File).Count | Should -Be 0
            $script:Processed.Count | Should -Be 0
            (& $script:Strikes).'No Text Layer.pdf'.failures | Should -Be 1
            ($script:Logs | Where-Object { $_ -like '*[[]ERROR]*Result: Kindle whole-book OCR did not run or failed (route=ocr) -- file left in inbox*' }).Count | Should -Be 1
            ($script:Logs | Where-Object { $_ -like '*Kindle: converter returned failure (route=ocr*' }).Count | Should -Be 1
        }

        It 'skips a routed book after its third strike, as for any failed book' {
            $book = & $script:AddBook 'No Text Layer.pdf'
            $script:KindleAnswer = { @{ Success = $false; OutputPath = $null; QualityScore = 0; QualityStatus = 'FAILED'; Route = 'ocr'; RouteReason = 'no_text_layer' } }
            1..4 | ForEach-Object { Invoke-EbookPipeline }
            $script:KindleCalls.Count | Should -Be 3
            (& $script:Strikes).'No Text Layer.pdf'.failures | Should -Be 3
            (Test-Path -LiteralPath $book) | Should -BeTrue
        }

        It 'still archives a text book whose Kindle step failed when TTS succeeded (unchanged)' {
            $book = & $script:AddBook 'Text Book.pdf'
            $script:KindleAnswer = { @{ Success = $false; OutputPath = $null; QualityScore = 0; QualityStatus = 'FAILED'; Route = 'text'; RouteReason = 'text_layer' } }
            Invoke-EbookPipeline
            (Test-Path -LiteralPath $book) | Should -BeFalse
            @(Get-ChildItem $script:Dirs.archive -File).Count | Should -Be 1
            (& $script:Strikes) | Should -BeNullOrEmpty
        }

        It 'archives a routed book that was read' {
            $book = & $script:AddBook 'No Text Layer.pdf'
            $script:KindleAnswer = { @{ Success = $true; OutputPath = 'x.kfx'; QualityScore = 90; QualityStatus = 'CLEAN'; Route = 'ocr'; RouteReason = 'no_text_layer' } }
            Invoke-EbookPipeline
            (Test-Path -LiteralPath $book) | Should -BeFalse
            $script:Processed.Count | Should -Be 1
        }

        It 'does not carry one book''s Kindle result into the next' {
            & $script:AddBook 'A Routed Scan.pdf' | Out-Null
            $book2 = & $script:AddBook 'B Text Book.pdf'
            $script:KindleAnswer = {
                if ($script:KindleCalls.Count -eq 1) {
                    @{ Success = $false; OutputPath = $null; QualityScore = 0; QualityStatus = 'FAILED'; Route = 'ocr'; RouteReason = 'no_text_layer' }
                } else { throw 'Calibre crashed' }
            }
            Invoke-EbookPipeline
            # The second book's Kindle step threw: it is judged on its own (TTS succeeded, so it is archived as before).
            (Test-Path -LiteralPath $book2) | Should -BeFalse
            (& $script:Strikes).'B Text Book.pdf' | Should -BeNullOrEmpty
        }
    }
}
