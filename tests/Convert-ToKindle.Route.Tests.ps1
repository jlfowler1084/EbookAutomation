#Requires -Modules Pester
# EB-394 Unit 2: the one routing step in Convert-ToKindle.
#
# A PDF with no text layer is read whole by the local vision model, on the default (or named) OCR machine, or the
# conversion stops with a fixed reason. Convert-ToKindle runs for real against a TestDrive input with every external
# program mocked: the route helper (Get-EbookSourceRoute), the resolver CLI wrapper, Start-Process (the extraction
# child, pattern_db and Calibre), visual QA and the text check. The 'real classifier' context runs the real
# tools\classify_source.py on PDFs it builds, with only the extraction child and Calibre mocked.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Convert-ToKindle routing (EB-394)' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:EnvNames = @('LOCAL_LLM_BASE_URL', 'LOCAL_LLM_VISION_MODEL', 'LOCAL_LLM_N_CTX', 'EBOOK_OCR_PROVIDER',
                                  'EBOOK_OCR_TARGET', 'EBOOK_OCR_TARGET_IDENTITY', 'EBOOK_OCR_DEFAULT_TARGET', 'GEMINI_API_KEY')
            $script:SparkSha = ('ab' * 32)
            $script:SparkRun = 'u20261219-101010-394394ab'
            $script:NewFakeProc = {
                $p = [pscustomobject]@{ HasExited = $true; ExitCode = 0 }
                $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
            }
            $script:Refused = {
                param($refusal, $reason)
                [pscustomobject]@{ ExitCode = 2; Result = [pscustomobject]@{ ok = $false; refusal = $refusal; reason = $reason } }
            }
            $script:DefaultPlan = {
                param($command, $cliArgs)
                switch ($command) {
                    'check-input' { [pscustomobject]@{ ExitCode = 0; Result = [pscustomobject]@{ ok = $true } } }
                    'resolve' {
                        if ($cliArgs -contains 'r9700') {
                            [pscustomobject]@{ ExitCode = 0; Result = [pscustomobject]@{
                                ok = $true; task = 'ocr'; target = 'r9700'; directed = $false; identity_sha = ('cd' * 32) } }
                        } else {
                            [pscustomobject]@{ ExitCode = 0; Result = [pscustomobject]@{
                                ok = $true; task = 'ocr'; target = 'spark'; directed = $true
                                base_url = 'http://127.0.0.1:13000/v1'; model = 'sb-flash-unc'; timeout_s = 600; n_ctx = 131072
                                identity_sha = $script:SparkSha; run_id = $script:SparkRun } }
                        }
                    }
                    'check' { [pscustomobject]@{ ExitCode = 0; Result = [pscustomobject]@{ ok = $true } } }
                }
            }
            # What the route helper answers, by name.
            $script:Routes = @{
                ocr    = [pscustomobject]@{ Route = 'ocr'; Reason = 'no_text_layer'; Detail = $null; Pages = 4; LowTextPages = 4; LowTextShare = 1.0; Mixed = $false }
                text   = [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Detail = $null; Pages = 300; LowTextPages = 6; LowTextShare = 0.02; Mixed = $false }
                mixed  = [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Detail = $null; Pages = 20; LowTextPages = 7; LowTextShare = 0.35; Mixed = $true }
                hidden = [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Detail = $null; Pages = 300; LowTextPages = 6; LowTextShare = 0.02; Mixed = $false; HiddenTextShare = 0.998; HiddenTextLayer = $true }
                failed = [pscustomobject]@{ Route = 'text'; Reason = 'classifier_failed'; Detail = 'timeout'; Pages = 0; LowTextPages = 0; LowTextShare = 0.0; Mixed = $false }
            }
            $script:OcrResultLine = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 4, "reused": 0}}'
            $script:Calibre = Join-Path $TestDrive 'calibre.exe'
            Set-Content -LiteralPath $script:Calibre -Value 'stub'
        }

        BeforeEach {
            $script:savedEnv = @{}
            foreach ($n in $script:EnvNames) {
                $script:savedEnv[$n] = if (Test-Path "Env:$n") { (Get-Item "Env:$n").Value } else { $null }
                Remove-Item "Env:$n" -ErrorAction SilentlyContinue
            }
            $script:TempDir = Join-Path $TestDrive ("tmp{0}" -f (Get-Random))
            New-Item $script:TempDir -ItemType Directory -Force | Out-Null
            $script:OutDir = Join-Path $TestDrive ("out{0}" -f (Get-Random))
            New-Item $script:OutDir -ItemType Directory -Force | Out-Null
            $script:InputPdf = Join-Path $TestDrive 'Some Scan - Some Author.pdf'
            Set-Content -LiteralPath $script:InputPdf -Value '%PDF-1.4 stub'
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:CliCalls = [System.Collections.Generic.List[string]]::new()
            $script:ChildArgs = [System.Collections.Generic.List[string]]::new()
            $script:RouteCalls = [System.Collections.Generic.List[string]]::new()
            $script:CalibreRuns = 0
            $script:CliPlan = $script:DefaultPlan
            $script:RouteAnswer = $script:Routes.text
            $script:ChildJson = $null

            $script:Cfg = [pscustomobject]@{
                paths        = [pscustomobject]@{ calibre = $script:Calibre; python = 'ebook-test-no-python'; tesseract = $null; poppler = $null; kindle = $script:OutDir; logs = $TestDrive }
                kindle       = [pscustomobject]@{ enabled = $true; input_formats = @('pdf', 'epub'); output_format = 'kfx'; calibre_options = '' }
                visual_qa    = [pscustomobject]@{ pass_threshold = 70 }
                llm          = [pscustomobject]@{ ocr = [pscustomobject]@{ provider = 'local'; default_target = 'spark' } }
                quality_gate = $null
            }
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            Mock Resolve-PopplerBinDir { $null }
            Mock Get-EbookSourceRoute { $script:RouteCalls.Add($Path); $script:RouteAnswer }
            Mock Invoke-LlmTargetCli {
                $script:CliCalls.Add("$Command $($CliArgs -join ' ')")
                & $script:CliPlan $Command $CliArgs
            }
            Mock Test-ConversionQuality { [pscustomobject]@{ overall_pass = $true; overall_score = 95; category_scores = $null; pages_total = 1 } }
            Mock Invoke-BookTextCheck { [pscustomobject]@{ ExitCode = 0; Result = [pscustomobject]@{ event = 'text_check_finished'; exit_code = 0; seconds = 1.0; pages_checked = 4; pages_failed = 0; claims = 0 } } }
            Mock Start-Process {
                $argText = "$ArgumentList"
                if ($FilePath -eq $script:Calibre) {
                    $script:CalibreRuns++
                    if ($argText -match '^"[^"]+" "([^"]+)"') { Set-Content -LiteralPath $Matches[1] -Value 'kfx stub' }
                } elseif ($argText -match 'extract_tts_text\.py') {
                    $script:ChildArgs.Add($argText)
                    if ($argText -match '--output-dir "([^"]+)"') {
                        Set-Content -LiteralPath (Join-Path $Matches[1] 'book_kindle.html') -Value '<html><body><h1>One</h1></body></html>'
                    }
                    if ($script:ChildJson -and $RedirectStandardOutput) {
                        Set-Content -LiteralPath $RedirectStandardOutput -Value $script:ChildJson -Encoding utf8
                    }
                    return (& $script:NewFakeProc)
                }
                if ($PassThru) { & $script:NewFakeProc }
            }
            $script:RouteLine = { @($script:Logs | Where-Object { $_ -like '*Kindle: route=*' }) }
        }

        AfterEach {
            foreach ($n in $script:EnvNames) {
                if ($null -eq $script:savedEnv[$n]) { Remove-Item "Env:$n" -ErrorAction SilentlyContinue }
                else { Set-Item "Env:$n" -Value $script:savedEnv[$n] }
            }
        }

        Context 'the route decides whether the book is read whole' {
            It 'reads a PDF with no text layer whole on the default machine, with --use-local-ocr and HTML extraction' {
                $script:RouteAnswer = $script:Routes.ocr
                $script:ChildJson = $script:OcrResultLine
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
                $result.Success | Should -BeTrue
                $result.Route | Should -Be 'ocr'
                $result.RouteReason | Should -Be 'no_text_layer'
                $script:RouteCalls.Count | Should -Be 1
                $script:ChildArgs.Count | Should -Be 1
                $script:ChildArgs[0] | Should -Match '--html-extraction'
                $script:ChildArgs[0] | Should -Match '--use-local-ocr'
                $script:ChildArgs[0] | Should -Not -Match '--use-gemini'
                $script:ChildArgs[0] | Should -Not -Match ' --ocr( |$)'
                $script:CliCalls | Should -Contain 'resolve --task ocr --target spark'
                $script:Logs | Should -Contain '[INFO] Kindle: route=ocr reason=no_text_layer low_text_pages=4/4'
                $script:Logs | Should -Contain '[INFO] Kindle: ocr-target default target=spark source=llm.ocr.default_target'
            }

            It 'converts a PDF with a text layer from that layer: no OCR argument and no resolver call' {
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
                $result.Success | Should -BeTrue
                $result.Route | Should -Be 'text'
                $result.RouteReason | Should -Be 'text_layer'
                $script:ChildArgs[0] | Should -Match '--html-extraction'
                $script:ChildArgs[0] | Should -Not -Match '--use-local-ocr|--use-gemini|--use-vision| --ocr( |$)'
                $script:CliCalls.Count | Should -Be 0
                $script:Logs | Should -Contain '[INFO] Kindle: route=text reason=text_layer low_text_pages=6/300'
            }

            It 'turns -UseOCR into the OCR route without asking the classifier, and never needs Tesseract' {
                $script:ChildJson = $script:OcrResultLine
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseOCR
                $result.Success | Should -BeTrue
                $result.Route | Should -Be 'ocr'
                $result.RouteReason | Should -Be 'forced'
                $script:RouteCalls.Count | Should -Be 0
                $script:ChildArgs[0] | Should -Match '--html-extraction'
                $script:ChildArgs[0] | Should -Match '--use-local-ocr'
                $script:ChildArgs[0] | Should -Not -Match ' --ocr( |$)|--tesseract-path|--poppler-path'
                ($script:Logs | Where-Object { $_ -like '*Tesseract*' }).Count | Should -Be 0
                $script:Logs | Should -Contain '[INFO] Kindle: route=ocr reason=forced'
            }

            It 'with -NoAutoOcr skips the classifier, converts from the text layer and bypasses both caches' {
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -NoAutoOcr
                $result.Success | Should -BeTrue
                $result.Route | Should -Be 'text'
                $result.RouteReason | Should -Be 'off'
                $script:RouteCalls.Count | Should -Be 0
                $script:ChildArgs[0] | Should -Match '--no-cache'
                $script:ChildArgs[0] | Should -Not -Match '--use-local-ocr'
                $script:Logs | Should -Contain '[INFO] Kindle: route=text reason=off'
            }

            It 'leaves the choice to a caller that chose the OCR itself (-<name>)' -ForEach @(
                @{ name = 'UseGemini'; params = @{ UseGemini = $true } }
                @{ name = 'UseVision'; params = @{ UseVision = $true } }
                @{ name = 'GeminiRemediate'; params = @{ GeminiRemediate = $true } }
                @{ name = 'OcrPages'; params = @{ OcrPages = @(2) } }
                @{ name = 'DirectConversion'; params = @{ DirectConversion = $true } }
            ) {
                $script:ChildJson = $script:OcrResultLine
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir @params
                $script:RouteCalls.Count | Should -Be 0
                $result.Route | Should -Be 'caller'
                $script:Logs | Should -Contain '[INFO] Kindle: route=caller reason=caller'
                foreach ($a in $script:ChildArgs) { $a | Should -Not -Match '--use-local-ocr' }
            }

            It 'gives an EPUB no route step' {
                $epub = Join-Path $TestDrive 'book.epub'
                Set-Content -LiteralPath $epub -Value 'stub'
                $result = Convert-ToKindle -InputFile $epub -OutputDir $script:OutDir
                $result.Success | Should -BeTrue
                $script:RouteCalls.Count | Should -Be 0
                (& $script:RouteLine).Count | Should -Be 0
            }

            It 'reads a routed book whole even with -ForceColumns, and says the switch was ignored' {
                $script:RouteAnswer = $script:Routes.ocr
                $script:ChildJson = $script:OcrResultLine
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -ForceColumns
                $result.Success | Should -BeTrue
                $script:ChildArgs[0] | Should -Match '--use-local-ocr'
                $script:ChildArgs[0] | Should -Not -Match '--force-columns'
                $script:Logs | Should -Contain '[INFO] Kindle: route=ocr reason=no_text_layer low_text_pages=4/4 ignores=-ForceColumns'
            }

            It 'keeps the OCR in the chapter-hints second pass of a routed book, from the pages just read' {
                $script:RouteAnswer = $script:Routes.ocr
                $script:ChildJson = $script:OcrResultLine
                $hints = Join-Path $TestDrive 'hints.json'
                Set-Content -LiteralPath $hints -Value '[]'
                Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -ChapterHintsFile $hints | Out-Null
                $script:ChildArgs.Count | Should -Be 2
                $script:ChildArgs[1] | Should -Match '--chapter-hints'
                $script:ChildArgs[1] | Should -Match '--use-local-ocr'
                $script:ChildArgs[1] | Should -Match '--reuse-ocr-pages'
                $script:ChildArgs[1] | Should -Not -Match '--use-gemini'
            }

            It 'says a named machine reads no whole book when the route is text' {
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget r9700
                $result.Success | Should -BeTrue
                $result.Route | Should -Be 'text'
                $script:ChildArgs[0] | Should -Not -Match '--use-local-ocr'
                $script:Logs | Should -Contain '[INFO] Kindle: route=text reason=text_layer low_text_pages=6/300 ocr_target_unused=r9700'
            }

            It 'routes a book with many low-text pages to text, but says so at WARN with its counts' {
                $script:RouteAnswer = $script:Routes.mixed
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
                $result.Success | Should -BeTrue
                $script:ChildArgs[0] | Should -Not -Match '--use-local-ocr'
                $line = @(& $script:RouteLine)
                $line.Count | Should -Be 1
                $line[0] | Should -BeLike '[[]WARN] Kindle: route=text reason=text_layer low_text_pages=7/20 *'
            }

            It 'converts from the text layer, with a WARN, when the classifier fails' {
                $script:RouteAnswer = $script:Routes.failed
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
                $result.Success | Should -BeTrue
                $result.RouteReason | Should -Be 'classifier_failed'
                $script:ChildArgs[0] | Should -Not -Match '--use-local-ocr'
                $line = @(& $script:RouteLine)
                $line[0] | Should -BeLike '[[]WARN] Kindle: route=text reason=classifier_failed detail=timeout*'
            }

            It 'names -UseOCR once for a scan with a hidden text layer, and converts it from its text all the same (EB-479)' {
                $script:RouteAnswer = $script:Routes.hidden
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
                $result.Success | Should -BeTrue
                $result.Route | Should -Be 'text'
                $result.HiddenTextShare | Should -Be 0.998
                $script:ChildArgs[0] | Should -Not -Match '--use-local-ocr'
                $script:CliCalls.Count | Should -Be 0
                @(& $script:RouteLine) | Should -Be @('[INFO] Kindle: route=text reason=text_layer low_text_pages=6/300')
                $hint = @($script:Logs | Where-Object { $_ -like '*hidden_text_share=*' })
                $hint.Count | Should -Be 1
                $hint[0] | Should -BeLike '[[]INFO] Kindle: hidden_text_share=0.998 *Convert-ToKindle -UseOCR*'
            }

            It 'gives no hint when <what> (EB-479)' -ForEach @(
                @{ what = 'the text is visible'; answer = 'text'; extra = @{} }
                @{ what = 'the caller turned routing off'; answer = 'hidden'; extra = @{ NoAutoOcr = $true } }
                @{ what = 'the caller asked for whole-book OCR'; answer = 'hidden'; extra = @{ UseOCR = $true } }
            ) {
                $script:RouteAnswer = $script:Routes[$answer]
                $script:ChildJson = $script:OcrResultLine
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir @extra
                $result.Success | Should -BeTrue
                $result.HiddenTextShare | Should -Be $null
                @($script:Logs | Where-Object { $_ -like '*hidden_text_share=*' }).Count | Should -Be 0
            }
        }

        Context 'a routed book stops with a reason, and nothing moves' {
            BeforeEach { $script:RouteAnswer = $script:Routes.ocr }

            It 'refuses a paid OCR provider (route:paid_provider) before the resolver or any child' {
                $env:EBOOK_OCR_PROVIDER = 'gemini'
                $env:GEMINI_API_KEY = 'test-not-a-key'
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
                $result.Success | Should -BeFalse
                $result.Route | Should -Be 'ocr'
                $script:CliCalls.Count | Should -Be 0
                $script:ChildArgs.Count | Should -Be 0
                $script:CalibreRuns | Should -Be 0
                ($script:Logs | Where-Object { $_ -like '*[[]ERROR]*route refused reason=route:paid_provider*-UseGemini*' }).Count | Should -Be 1
            }

            It 'refuses when no OCR machine is set (route:no_target), naming -OcrTarget' {
                $env:EBOOK_OCR_DEFAULT_TARGET = 'none'
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
                $result.Success | Should -BeFalse
                $result.Route | Should -Be 'ocr'
                $script:CliCalls.Count | Should -Be 0
                $script:ChildArgs.Count | Should -Be 0
                ($script:Logs | Where-Object { $_ -like '*[[]ERROR]*route refused reason=route:no_target*-OcrTarget r9700*' }).Count | Should -Be 1
            }

            It 'reads the book on a named machine when no default is set' {
                $env:EBOOK_OCR_DEFAULT_TARGET = 'none'
                $script:ChildJson = $script:OcrResultLine
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget r9700
                $result.Success | Should -BeTrue
                $script:CliCalls | Should -Contain 'resolve --task ocr --target r9700'
                $script:ChildArgs[0] | Should -Match '--use-local-ocr'
            }

            It 'stops when the default machine is refused (<reason>), with both hints and no fallback' -ForEach @(
                @{ command = 'resolve'; refusal = 'unavailable'; reason = 'unavailable:tunnel:not_listening' }
                @{ command = 'check-input'; refusal = 'intake_source'; reason = 'intake_source:under_root' }
            ) {
                $script:Refusal = @($command, $refusal, $reason)
                $script:CliPlan = {
                    param($c, $cliArgs)
                    if ($c -eq $script:Refusal[0]) { & $script:Refused $script:Refusal[1] $script:Refusal[2] }
                    else { & $script:DefaultPlan $c $cliArgs }
                }
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
                $result.Success | Should -BeFalse
                $result.Route | Should -Be 'ocr'
                $script:ChildArgs.Count | Should -Be 0
                $script:CalibreRuns | Should -Be 0
                ($script:Logs | Where-Object { $_ -like "*[[]ERROR]*refused*$reason*" }).Count | Should -Be 1
                ($script:Logs | Where-Object { $_ -like '*[[]WARN]*-OcrTarget r9700*' }).Count | Should -Be 1
                ($script:Logs | Where-Object { $_ -like '*[[]WARN]*-NoAutoOcr*' }).Count | Should -Be 1
                ($script:Logs | Where-Object { $_ -like '*resolve --task ocr --target r9700*' }).Count | Should -Be 0
                $script:CliCalls | Should -Not -Contain 'resolve --task ocr --target r9700'
            }

            It 'carries the route on the result when the OCR itself fails' {
                $script:ChildJson = $null   # the child does not say the book was read
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir
                $result.Success | Should -BeFalse
                $result.Route | Should -Be 'ocr'
                $script:CalibreRuns | Should -Be 0
            }
        }

        Context 'switches that cannot go together' {
            It 'refuses -UseOCR with -NoAutoOcr (conflict:NoAutoOcr)' {
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseOCR -NoAutoOcr
                $result.Success | Should -BeFalse
                $script:RouteCalls.Count | Should -Be 0
                $script:ChildArgs.Count | Should -Be 0
                ($script:Logs | Where-Object { $_ -like '*[[]ERROR]*route refused reason=conflict:NoAutoOcr*' }).Count | Should -Be 1
            }

            It 'refuses -UseOCR on a file that is not a PDF (route:not_pdf)' {
                $epub = Join-Path $TestDrive 'book2.epub'
                Set-Content -LiteralPath $epub -Value 'stub'
                $result = Convert-ToKindle -InputFile $epub -OutputDir $script:OutDir -UseOCR
                $result.Success | Should -BeFalse
                $script:CalibreRuns | Should -Be 0
                ($script:Logs | Where-Object { $_ -like '*[[]ERROR]*route refused reason=route:not_pdf*' }).Count | Should -Be 1
            }
        }
    }
}

Describe 'Get-HiddenTextHint (EB-479)' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:Hidden = [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Pages = 300; HiddenTextShare = 0.998; HiddenTextLayer = $true }
        }
        It 'says what the text is, names -UseOCR, and gives the default machine and a rough time' {
            Mock Get-EbookOcrDefaultTarget { [pscustomobject]@{ Target = 'spark'; Source = 'llm.ocr.default_target' } }
            $hint = Get-HiddenTextHint -Routing $script:Hidden
            $hint | Should -BeLike 'hidden_text_share=0.998 *own OCR*Convert-ToKindle -UseOCR*300 pages*spark*about 70 min*'
        }
        It 'names the machine the caller named, and gives no time for one that was not measured' {
            Mock Get-EbookOcrDefaultTarget { [pscustomobject]@{ Target = 'spark'; Source = 'llm.ocr.default_target' } }
            $hint = Get-HiddenTextHint -Routing $script:Hidden -OcrTarget 'r9700'
            $hint | Should -BeLike '*-UseOCR -OcrTarget r9700*'
            $hint | Should -Not -BeLike '*spark*'
            $hint | Should -Not -BeLike '*min*'
        }
        It 'asks for a machine when there is no default (<why>)' -ForEach @(
            @{ why = 'none is set'; answer = { $null } }
            @{ why = 'the setting is wrong'; answer = { throw 'unsupported OCR default target' } }
        ) {
            Mock Get-EbookOcrDefaultTarget $answer
            Get-HiddenTextHint -Routing $script:Hidden | Should -BeLike '*-UseOCR -OcrTarget spark (or r9700)*'
        }
        It 'gives nothing for <what>' -ForEach @(
            @{ what = 'no route answer'; routing = $null }
            @{ what = 'a visible text layer'; routing = [pscustomobject]@{ Route = 'text'; Pages = 300; HiddenTextShare = 0.0; HiddenTextLayer = $false } }
            @{ what = 'an answer without the signal'; routing = [pscustomobject]@{ Route = 'text'; Pages = 300 } }
            @{ what = 'a book that is read whole'; routing = [pscustomobject]@{ Route = 'ocr'; Pages = 300; HiddenTextShare = 1.0; HiddenTextLayer = $true } }
        ) {
            Get-HiddenTextHint -Routing $routing | Should -BeNullOrEmpty
        }
    }
}

Describe 'Get-EbookSourceRoute (EB-394)' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:Python = (Get-Command python -ErrorAction SilentlyContinue).Source
            $script:Cfg = [pscustomobject]@{ paths = [pscustomobject]@{ python = $script:Python } }
            $script:Pdf = Join-Path $TestDrive 'any.pdf'
            Set-Content -LiteralPath $script:Pdf -Value '%PDF-1.4 stub'
            $script:Tool = {
                param($name, $body)
                $p = Join-Path $TestDrive $name
                Set-Content -LiteralPath $p -Value $body -Encoding utf8
                $p
            }
        }
        BeforeEach { Mock Get-EbookConfig { $script:Cfg } }

        It 'reads the classifier''s indented, many-line JSON' {
            $tool = & $script:Tool 'ok.py' @'
import json
print(json.dumps({"classification": "scan_no_text", "route": "ocr", "route_reason": "no_text_layer",
                  "page_yield": {"pages": 765, "low_text_pages": 765, "low_text_share": 1.0, "low_text_chars": 50, "mixed": False}}, indent=2))
'@
            $r = Get-EbookSourceRoute -Path $script:Pdf -ToolPath $tool
            $r.Route | Should -Be 'ocr'
            $r.Reason | Should -Be 'no_text_layer'
            $r.Pages | Should -Be 765
            $r.LowTextPages | Should -Be 765
            $r.Mixed | Should -BeFalse
            $r.Detail | Should -BeNullOrEmpty
            # EB-479: an answer without the hidden-text signal is no error, and says so with $null, not 0.
            $r.HiddenTextShare | Should -Be $null
            $r.HiddenTextLayer | Should -BeFalse
        }

        It 'carries the hidden-text signal (EB-479)' {
            $tool = & $script:Tool 'hidden.py' @'
import json
print(json.dumps({"route": "text", "route_reason": "text_layer",
                  "page_yield": {"pages": 300, "low_text_pages": 6, "low_text_share": 0.02, "mixed": False,
                                 "hidden_text_share": 0.998, "hidden_text_layer": True}}, indent=2))
'@
            $r = Get-EbookSourceRoute -Path $script:Pdf -ToolPath $tool
            $r.HiddenTextShare | Should -Be 0.998
            $r.HiddenTextLayer | Should -BeTrue
        }

        It 'gives classifier_failed (<detail>) and never throws' -ForEach @(
            @{ detail = 'exit_1'; body = 'import sys; sys.exit(1)' }
            @{ detail = 'unparseable'; body = 'print("not json")' }
            @{ detail = 'unparseable'; body = 'import json; print(json.dumps({"route": "maybe", "route_reason": "x", "page_yield": {}}))' }
            @{ detail = 'reported'; body = 'import json; print(json.dumps({"route": "text", "route_reason": "classifier_failed", "page_yield": {"pages": 0, "low_text_pages": 0, "low_text_share": 0.0, "mixed": False}}))' }
        ) {
            $tool = & $script:Tool ("f{0}.py" -f (Get-Random)) $body
            $r = Get-EbookSourceRoute -Path $script:Pdf -ToolPath $tool
            $r.Route | Should -Be 'text'
            $r.Reason | Should -Be 'classifier_failed'
            $r.Detail | Should -Be $detail
        }

        It 'stops a classifier that runs too long (timeout)' {
            $tool = & $script:Tool 'slow.py' 'import time; time.sleep(30)'
            $sw = [System.Diagnostics.Stopwatch]::StartNew()
            $r = Get-EbookSourceRoute -Path $script:Pdf -ToolPath $tool -TimeoutSec 2
            $sw.Elapsed.TotalSeconds | Should -BeLessThan 15
            $r.Route | Should -Be 'text'
            $r.Detail | Should -Be 'timeout'
        }

        It 'gives classifier_failed (no_interpreter) when the interpreter is missing' {
            $script:Cfg = [pscustomobject]@{ paths = [pscustomobject]@{ python = 'ebook-test-no-python' } }
            $r = Get-EbookSourceRoute -Path $script:Pdf
            $r.Route | Should -Be 'text'
            $r.Detail | Should -Be 'no_interpreter'
            $script:Cfg = [pscustomobject]@{ paths = [pscustomobject]@{ python = $script:Python } }
        }
    }
}

Describe 'Convert-ToKindle with the real classifier (EB-394 seam)' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:Python = (Get-Command python -ErrorAction SilentlyContinue).Source
            $script:HaveFitz = $false
            if ($script:Python) {
                & $script:Python -c 'import fitz' 2>$null
                $script:HaveFitz = ($LASTEXITCODE -eq 0)
            }
            $script:Calibre = Join-Path $TestDrive 'calibre.exe'
            Set-Content -LiteralPath $script:Calibre -Value 'stub'
            $script:RealRoute = (Get-Command Get-EbookSourceRoute -ErrorAction SilentlyContinue).ScriptBlock
            $script:ScanPdf = Join-Path $TestDrive 'scan.pdf'
            $script:TextPdf = Join-Path $TestDrive 'text.pdf'
            if ($script:HaveFitz) {
                $builder = Join-Path $TestDrive 'build_pdfs.py'
                Set-Content -LiteralPath $builder -Encoding utf8 -Value @'
import sys
import fitz
scan, text = sys.argv[1], sys.argv[2]
d = fitz.open()
for _ in range(2):
    page = d.new_page()
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 200, 200), False)
    pix.clear_with(200)
    page.insert_image(page.rect, pixmap=pix)
d.save(scan)
d = fitz.open()
for _ in range(2):
    page = d.new_page()
    page.insert_textbox(fitz.Rect(50, 50, 550, 750), "A page of ordinary words that any extractor can read. " * 20)
d.save(text)
'@
                & $script:Python $builder $script:ScanPdf $script:TextPdf
            }
        }

        BeforeEach {
            $script:OutDir = Join-Path $TestDrive ("out{0}" -f (Get-Random))
            New-Item $script:OutDir -ItemType Directory -Force | Out-Null
            $script:ChildArgs = [System.Collections.Generic.List[string]]::new()
            # Every other Python step (cache lookup, metadata, the pattern-db write) gets an interpreter that does not
            # exist, as in the other Convert-ToKindle tests, so nothing reaches the real pattern database. Only the
            # route helper is given the real interpreter, by swapping it in around the original function.
            $script:Cfg = [pscustomobject]@{
                paths        = [pscustomobject]@{ calibre = $script:Calibre; python = 'ebook-test-no-python'; tesseract = $null; poppler = $null; kindle = $script:OutDir; logs = $TestDrive }
                kindle       = [pscustomobject]@{ enabled = $true; input_formats = @('pdf'); output_format = 'kfx'; calibre_options = '' }
                visual_qa    = [pscustomobject]@{ pass_threshold = 70 }
                llm          = [pscustomobject]@{ ocr = [pscustomobject]@{ provider = 'local'; default_target = 'r9700' } }
                quality_gate = $null
            }
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { }
            Mock Get-EbookSourceRoute {
                $script:Cfg.paths.python = $script:Python
                try { & $script:RealRoute -Path $Path } finally { $script:Cfg.paths.python = 'ebook-test-no-python' }
            }
            Mock Invoke-LlmTargetCli {
                [pscustomobject]@{ ExitCode = 0; Result = [pscustomobject]@{ ok = $true; task = 'ocr'; target = 'r9700'; directed = $false; identity_sha = ('cd' * 32) } }
            }
            Mock Invoke-BookTextCheck { $null }
            # Only the extraction child, pattern_db and Calibre are stand-ins; the classifier runs for real.
            Mock Start-Process {
                $argText = "$ArgumentList"
                if ($FilePath -eq $script:Calibre) {
                    if ($argText -match '^"[^"]+" "([^"]+)"') { Set-Content -LiteralPath $Matches[1] -Value 'kfx stub' }
                } elseif ($argText -match 'extract_tts_text\.py') {
                    $script:ChildArgs.Add($argText)
                    if ($argText -match '--output-dir "([^"]+)"') {
                        Set-Content -LiteralPath (Join-Path $Matches[1] 'book_kindle.html') -Value '<html><body><h1>One</h1></body></html>'
                    }
                    if ($RedirectStandardOutput) {
                        Set-Content -LiteralPath $RedirectStandardOutput -Encoding utf8 -Value '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 2, "reused": 0}}'
                    }
                }
                if ($PassThru) {
                    $p = [pscustomobject]@{ HasExited = $true; ExitCode = 0 }
                    $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
                }
            }
        }

        It 'reads a real no-text PDF whole, and converts a real text PDF from its text' {
            $scan = Convert-ToKindle -InputFile $script:ScanPdf -OutputDir $script:OutDir
            $text = Convert-ToKindle -InputFile $script:TextPdf -OutputDir $script:OutDir
            $scan.Route | Should -Be 'ocr'
            $scan.RouteReason | Should -Be 'no_text_layer'
            $text.Route | Should -Be 'text'
            $text.RouteReason | Should -Be 'text_layer'
            $script:ChildArgs.Count | Should -Be 2
            $script:ChildArgs[0] | Should -Match '--use-local-ocr'
            $script:ChildArgs[1] | Should -Not -Match '--use-local-ocr'
        }
    }
}
