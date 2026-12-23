#Requires -Modules Pester
# EB-407 Unit 9 (OCR part): Convert-ToKindle -OcrTarget.
#
# Convert-ToKindle runs for real here, against a TestDrive input, with every external program mocked:
# Start-Process (the extraction child, pattern_db, fix_engine and Calibre), the resolver CLI wrapper
# (Invoke-LlmTargetCli), and visual QA. No test contacts a server, a tunnel or a model.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Convert-ToKindle -OcrTarget' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:EnvNames = @('LOCAL_LLM_BASE_URL', 'LOCAL_LLM_VISION_MODEL', 'LOCAL_LLM_N_CTX', 'EBOOK_OCR_PROVIDER',
                                  'EBOOK_OCR_TARGET', 'EBOOK_OCR_TARGET_IDENTITY', 'EBOOK_OCR_DEFAULT_TARGET', 'GEMINI_API_KEY')
            $script:SparkSha = ('ab' * 32)
            $script:SparkRun = 'u20261025-221040-17cadc49'

            # The environment as a child (or a later step) would see it: the value, or '<absent>'.
            $script:EnvView = {
                $view = [ordered]@{}
                foreach ($n in $script:EnvNames) {
                    $view[$n] = if (Test-Path "Env:$n") { (Get-Item "Env:$n").Value } else { '<absent>' }
                }
                $view
            }
            $script:NewFakeProc = {
                $p = [pscustomobject]@{ HasExited = $true; ExitCode = 0 }
                $p | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { } -PassThru
            }
            $script:SparkOk = {
                [pscustomobject]@{ ExitCode = 0; Result = [pscustomobject]@{
                    ok = $true; task = 'ocr'; target = 'spark'; directed = $true
                    base_url = 'http://127.0.0.1:13000/v1'; model = 'sb-flash-unc'; timeout_s = 600; n_ctx = 131072
                    identity_sha = $script:SparkSha; run_id = $script:SparkRun
                    pin = [pscustomobject]@{ target = 'spark'; identity_sha = $script:SparkSha; run_id = $script:SparkRun }
                } }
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
                        } else { & $script:SparkOk }
                    }
                    'check' { [pscustomobject]@{ ExitCode = 0; Result = [pscustomobject]@{ ok = $true } } }
                }
            }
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
            $script:InputPdf = Join-Path $TestDrive 'Some Book - Some Author.pdf'
            Set-Content -LiteralPath $script:InputPdf -Value '%PDF-1.4 stub'
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            $script:CliCalls = [System.Collections.Generic.List[string]]::new()
            $script:ChildViews = [System.Collections.Generic.List[object]]::new()
            $script:ChildArgs = [System.Collections.Generic.List[string]]::new()
            $script:CalibreRuns = 0
            $script:VqaView = $null
            $script:CliPlan = $script:DefaultPlan
            $script:ChildMode = 'ok'   # ok | throw | fail | nofile
            $script:ChildJson = $null  # the result line the extraction child prints, if any

            $cfgObject = [pscustomobject]@{
                paths         = [pscustomobject]@{ calibre = $script:Calibre; python = 'ebook-test-no-python'; tesseract = $null; poppler = $null; kindle = $script:OutDir; logs = $TestDrive }
                kindle        = [pscustomobject]@{ enabled = $true; input_formats = @('pdf', 'epub'); output_format = 'kfx'; calibre_options = '' }
                visual_qa     = [pscustomobject]@{ pass_threshold = 70 }
                llm           = [pscustomobject]@{ ocr = [pscustomobject]@{ provider = 'local' } }
                quality_gate  = $null
            }
            $script:Cfg = $cfgObject
            Mock Get-EbookConfig { $script:Cfg }
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            Mock Resolve-PopplerBinDir { $null }
            # EB-394: the route helper would run the classifier with the stub interpreter; a PDF with a text layer.
            Mock Get-EbookSourceRoute { [pscustomobject]@{ Route = 'text'; Reason = 'text_layer'; Detail = $null; Pages = 9; LowTextPages = 0; LowTextShare = 0.0; Mixed = $false } }
            Mock Invoke-LlmTargetCli {
                $script:CliCalls.Add("$Command $($CliArgs -join ' ')")
                & $script:CliPlan $Command $CliArgs
            }
            Mock Test-ConversionQuality {
                $script:VqaView = & $script:EnvView
                [pscustomobject]@{ overall_pass = $true; overall_score = 95; category_scores = $null; pages_total = 1 }
            }
            # EB-411: the text check of the published book. Records what it was given and what it saw.
            $script:TextChecks = [System.Collections.Generic.List[object]]::new()
            $script:TextCheckAnswer = {
                [pscustomobject]@{ ExitCode = 0; Result = [pscustomobject]@{
                    event = 'text_check_finished'; exit_code = 0; reason = $null; seconds = 12.5; pages = 9; pages_checked = 9
                    pages_failed = 0; claims = 0; report = 'C:\lad\text-check\book.text-check.md' } }
            }
            Mock Invoke-BookTextCheck {
                $script:TextChecks.Add([pscustomobject]@{
                    Book = $BookFile; Exists = (Test-Path -LiteralPath $BookFile); Calibre = $script:CalibreRuns; Env = (& $script:EnvView) })
                & $script:TextCheckAnswer
            }
            Mock Start-Process {
                $argText = "$ArgumentList"
                if ($FilePath -eq $script:Calibre) {
                    $script:CalibreRuns++
                    if ($argText -match '^"[^"]+" "([^"]+)"') { Set-Content -LiteralPath $Matches[1] -Value 'kfx stub' }
                } elseif ($argText -match 'extract_tts_text\.py') {
                    $script:ChildViews.Add((& $script:EnvView))
                    $script:ChildArgs.Add($argText)
                    if ($script:ChildMode -eq 'throw') { throw 'child launch failed' }
                    if ($script:ChildMode -eq 'ok' -and $argText -match '--output-dir "([^"]+)"') {
                        Set-Content -LiteralPath (Join-Path $Matches[1] 'book_kindle.html') -Value '<html><body><h1>One</h1></body></html>'
                    }
                    if ($script:ChildJson -and $RedirectStandardOutput) {
                        Set-Content -LiteralPath $RedirectStandardOutput -Value $script:ChildJson -Encoding utf8
                    }
                    $proc = & $script:NewFakeProc
                    if ($script:ChildMode -eq 'fail') { $proc.ExitCode = 1 }
                    return $proc
                }
                if ($PassThru) { & $script:NewFakeProc }
            }
        }

        AfterEach {
            foreach ($n in $script:EnvNames) {
                if ($null -eq $script:savedEnv[$n]) { Remove-Item "Env:$n" -ErrorAction SilentlyContinue }
                else { Set-Item "Env:$n" -Value $script:savedEnv[$n] }
            }
        }

        It 'passes the cleared Spark values to the extraction child only, and restores every variable (absent stays absent, empty stays empty)' {
            $env:LOCAL_LLM_BASE_URL = 'http://prior.example/v1'
            $env:LOCAL_LLM_N_CTX = ''          # present but empty
            # LOCAL_LLM_VISION_MODEL and EBOOK_OCR_PROVIDER stay absent
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark
            $result.Success | Should -BeTrue
            $script:ChildViews.Count | Should -Be 1
            $view = $script:ChildViews[0]
            $view['LOCAL_LLM_BASE_URL'] | Should -Be 'http://127.0.0.1:13000/v1'
            $view['LOCAL_LLM_VISION_MODEL'] | Should -Be 'sb-flash-unc'
            $view['LOCAL_LLM_N_CTX'] | Should -Be '131072'
            $view['EBOOK_OCR_PROVIDER'] | Should -Be 'local'
            $view['EBOOK_OCR_TARGET'] | Should -Be 'spark'
            $view['EBOOK_OCR_TARGET_IDENTITY'] | Should -Be $script:SparkSha
            (Test-Path Env:EBOOK_OCR_TARGET) | Should -BeFalse
            (Test-Path Env:EBOOK_OCR_TARGET_IDENTITY) | Should -BeFalse
            (Get-Item Env:LOCAL_LLM_BASE_URL).Value | Should -Be 'http://prior.example/v1'
            (Test-Path Env:LOCAL_LLM_N_CTX) | Should -BeTrue
            (Get-Item Env:LOCAL_LLM_N_CTX).Value | Should -Be ''
            (Test-Path Env:LOCAL_LLM_VISION_MODEL) | Should -BeFalse
            (Test-Path Env:EBOOK_OCR_PROVIDER) | Should -BeFalse
        }

        It 'does the start checks in order, the end check before Calibre, and logs both' {
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark
            $result.Success | Should -BeTrue
            $script:CliCalls.Count | Should -Be 3
            $script:CliCalls[0] | Should -BeLike 'check-input --path *'
            $script:CliCalls[1] | Should -Be 'resolve --task ocr --target spark'
            $script:CliCalls[2] | Should -Be "check --target spark --pin-sha $($script:SparkSha) --pin-run-id $($script:SparkRun)"
            $script:Logs | Should -Contain ("[INFO] Kindle: ocr-target start target=spark identity_sha=$($script:SparkSha) run_id=$($script:SparkRun) base_url=http://127.0.0.1:13000/v1 model=sb-flash-unc n_ctx=131072")
            ($script:Logs | Where-Object { $_ -like '*ocr-target end target=spark result=ok*' }).Count | Should -Be 1
        }

        It 'forces a fresh conversion for the Spark (no cache hit can skip the requested machine)' {
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark | Out-Null
            $script:ChildArgs[0] | Should -Match '--no-cache'
        }

        It 'does not let a later visual QA step see the Spark values' {
            $env:LOCAL_LLM_BASE_URL = 'http://prior.example/v1'
            $env:LOCAL_LLM_VISION_MODEL = 'prior-model'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark -ValidateVisual | Out-Null
            Should -Invoke Test-ConversionQuality -Times 1 -Exactly
            $script:VqaView['LOCAL_LLM_BASE_URL'] | Should -Be 'http://prior.example/v1'
            $script:VqaView['LOCAL_LLM_VISION_MODEL'] | Should -Be 'prior-model'
            $script:VqaView['LOCAL_LLM_N_CTX'] | Should -Be '<absent>'
            $script:VqaView['EBOOK_OCR_PROVIDER'] | Should -Be '<absent>'
        }

        It 'also directs the chapter-hints re-extraction (pass 2) and restores afterwards' {
            $hints = Join-Path $TestDrive 'hints.json'
            Set-Content -LiteralPath $hints -Value '[]'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark -ChapterHintsFile $hints | Out-Null
            $script:ChildViews.Count | Should -Be 2
            $script:ChildArgs[1] | Should -Match '--chapter-hints'
            foreach ($v in $script:ChildViews) {
                $v['LOCAL_LLM_BASE_URL'] | Should -Be 'http://127.0.0.1:13000/v1'
                $v['LOCAL_LLM_N_CTX'] | Should -Be '131072'
            }
            (Test-Path Env:LOCAL_LLM_BASE_URL) | Should -BeFalse
        }

        It 'stops before starting the child when the resolver says not_cleared, and leaves the variables unchanged' {
            $env:LOCAL_LLM_BASE_URL = 'http://prior.example/v1'
            $script:CliPlan = {
                param($command, $cliArgs)
                if ($command -eq 'resolve') { & $script:Refused 'not_cleared' 'not_cleared' }
                else { & $script:DefaultPlan $command $cliArgs }
            }
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark
            $result.Success | Should -BeFalse
            $script:ChildViews.Count | Should -Be 0
            $script:CalibreRuns | Should -Be 0
            ($script:CliCalls | Where-Object { $_ -like 'check *' }).Count | Should -Be 0
            ($script:Logs | Where-Object { $_ -like '*[[]ERROR]*ocr-target*refused*not_cleared*' }).Count | Should -Be 1
            (Get-Item Env:LOCAL_LLM_BASE_URL).Value | Should -Be 'http://prior.example/v1'
            (Test-Path Env:LOCAL_LLM_N_CTX) | Should -BeFalse
            @(Get-ChildItem $script:OutDir -Force).Count | Should -Be 0
        }

        It 'refuses on <refusal> from the resolver without starting any work' -ForEach @(
            @{ refusal = 'conflict'; reason = 'conflict:EBOOK_OCR_PROVIDER' }
            @{ refusal = 'unavailable'; reason = 'unavailable:tunnel:script_missing' }
            @{ refusal = 'reopen_eligible'; reason = 'reopen_eligible' }
        ) {
            $script:Refusal = @($refusal, $reason)
            $script:CliPlan = {
                param($command, $cliArgs)
                if ($command -eq 'resolve') { & $script:Refused $script:Refusal[0] $script:Refusal[1] }
                else { & $script:DefaultPlan $command $cliArgs }
            }
            (Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark).Success | Should -BeFalse
            $script:ChildViews.Count | Should -Be 0
            $script:CalibreRuns | Should -Be 0
            ($script:Logs | Where-Object { $_ -like "*$reason*" }).Count | Should -BeGreaterThan 0
        }

        It 'treats an unparseable or crashed resolver as a refusal (fail closed)' {
            $script:CliPlan = {
                param($command, $cliArgs)
                if ($command -eq 'resolve') { [pscustomobject]@{ ExitCode = 1; Result = $null } }
                else { & $script:DefaultPlan $command $cliArgs }
            }
            (Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark).Success | Should -BeFalse
            $script:ChildViews.Count | Should -Be 0
        }

        It 'publishes nothing when the end check fails, and still restores the variables' {
            $env:LOCAL_LLM_VISION_MODEL = 'prior-model'
            $script:CliPlan = {
                param($command, $cliArgs)
                if ($command -eq 'check') { & $script:Refused 'changed' 'changed:run_id' }
                else { & $script:DefaultPlan $command $cliArgs }
            }
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark -ProduceEpub
            $result.Success | Should -BeFalse
            $result.OutputPath | Should -BeNullOrEmpty
            $script:CalibreRuns | Should -Be 0
            @(Get-ChildItem $script:OutDir -Force).Count | Should -Be 0
            ($script:Logs | Where-Object { $_ -like '*ocr-target end target=spark result=refused reason=changed:run_id*' }).Count | Should -Be 1
            (Get-Item Env:LOCAL_LLM_VISION_MODEL).Value | Should -Be 'prior-model'
            (Test-Path Env:LOCAL_LLM_BASE_URL) | Should -BeFalse
            @(Get-ChildItem $script:TempDir -Directory -Filter 'ebook_kindle_*').Count | Should -Be 0
        }

        It 'publishes nothing when the extraction <mode>, for <target> (EB-413)' -ForEach @(
            @{ mode = 'throw'; target = 'spark' }
            @{ mode = 'fail'; target = 'spark' }
            @{ mode = 'nofile'; target = 'spark' }
            @{ mode = 'fail'; target = 'r9700' }
        ) {
            $env:LOCAL_LLM_N_CTX = '8192'
            $script:ChildMode = $mode
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget $target
            $result.Success | Should -BeFalse
            $script:CalibreRuns | Should -Be 0
            @(Get-ChildItem $script:OutDir -Force).Count | Should -Be 0
            @(Get-ChildItem $script:TempDir -Directory -Filter 'ebook_kindle_*').Count | Should -Be 0
            ($script:Logs | Where-Object { $_ -like "*[[]ERROR]*ocr-target end target=$target result=failed*nothing published*" }).Count | Should -Be 1
            ($script:Logs | Where-Object { $_ -like '*using raw PDF*' }).Count | Should -Be 0
            (Get-Item Env:LOCAL_LLM_N_CTX).Value | Should -Be '8192'
            (Test-Path Env:LOCAL_LLM_BASE_URL) | Should -BeFalse
            (Test-Path Env:EBOOK_OCR_TARGET) | Should -BeFalse
        }

        It 'publishes nothing when whole-book OCR was asked for and the child does not say it was done (EB-413)' {
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark -UseGemini
            $result.Success | Should -BeFalse
            $script:CalibreRuns | Should -Be 0
            ($script:Logs | Where-Object { $_ -like '*result=failed reason=no_ocr_result*' }).Count | Should -Be 1
        }

        It 'logs how many pages the machine read and how many were already saved (EB-413)' {
            $script:ChildJson = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 458, "reused": 449}}'
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark -UseGemini
            $result.Success | Should -BeTrue
            ($script:Logs | Where-Object { $_ -like '*ocr-target end target=spark result=ok*pages=458 reused=449*' }).Count | Should -Be 1
        }

        It 'logs what the page layout counted, with no warning when all is well (EB-412)' {
            $script:ChildJson = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 458, "reused": 458}, "ocr_layout": {"h1": 9, "h2": 33, "h3": 1, "contents_entries": 39, "contents_matched": 39, "notes": 532, "notes_linked": 527, "unaccounted_lines": 0, "broken_off_pages": [], "picture_pages": []}}'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini | Out-Null
            ($script:Logs | Where-Object { $_ -like '*[[]INFO]*page layout: 43 headings, 39 of 39 printed contents entries matched, 527 of 532 notes linked*' }).Count | Should -Be 1
            ($script:Logs | Where-Object { $_ -like '*[[]WARN]*page layout*' }).Count | Should -Be 0
        }

        It 'logs how many note marks were put right and how many have no note (EB-468)' {
            $script:ChildJson = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 9, "reused": 9}, "ocr_layout": {"h1": 1, "contents_entries": 0, "contents_matched": 0, "notes": 820, "notes_linked": 794, "endnotes": 819, "repaired_note_marks": 46, "references_without_note": 10, "unaccounted_lines": 0, "broken_off_pages": [], "picture_pages": []}}'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini | Out-Null
            ($script:Logs | Where-Object { $_ -like '*[[]INFO]*page layout: *794 of 820 notes linked; 46 misread marks put right; 10 marks have no note' }).Count | Should -Be 1
        }

        It 'warns about contents entries without a heading and lines that are not in the book (EB-412)' {
            $script:ChildJson = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 9, "reused": 0}, "ocr_layout": {"h1": 2, "contents_entries": 5, "contents_matched": 4, "notes": 0, "notes_linked": 0, "unaccounted_lines": 3, "unaccounted_pages": [4, 7], "broken_off_pages": [5, 6], "picture_pages": [2, 8, 9]}}'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini | Out-Null
            ($script:Logs | Where-Object { $_ -like '*[[]WARN]*page layout: 1 printed contents entries have no heading*' }).Count | Should -Be 1
            ($script:Logs | Where-Object { $_ -like '*[[]WARN]*page layout: 3 lines that were read are not in the book (pages 4, 7)*' }).Count | Should -Be 1
            ($script:Logs | Where-Object { $_ -like '*[[]WARN]*page layout: 2 paragraphs stop in mid-sentence (pages 5, 6)*' }).Count | Should -Be 1
            ($script:Logs | Where-Object { $_ -like '*[[]WARN]*page layout: pictures on 3 pages are not in the book (pages 2, 8, 9)*' }).Count | Should -Be 1
        }

        It 'warns when the pictures cut from most pages cover most of their page (EB-424)' {
            $script:ChildJson = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 5, "reused": 5}, "ocr_layout": {"pages": 5, "h1": 1, "contents_entries": 0, "contents_matched": 0, "notes": 0, "notes_linked": 0, "unaccounted_lines": 0, "broken_off_pages": [], "picture_pages": [], "whole_page_pictures": [2, 3, 4]}}'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini | Out-Null
            ($script:Logs | Where-Object { $_ -like '*[[]WARN]*page layout: the pictures cut from 3 of 5 pages cover most of their page (pages 2, 3, 4)*' }).Count | Should -Be 1
        }

        It 'names the pages without print whose text was left out, and does not when there are none (EB-465)' {
            $script:ChildJson = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 5, "reused": 5}, "ocr_layout": {"pages": 5, "h1": 1, "blank_pages": [2, 4]}}'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini | Out-Null
            ($script:Logs | Where-Object { $_ -like '*[[]INFO]*page layout: no print on 2 pages; the text the OCR gave there is left out (pages 2, 4)*' }).Count | Should -Be 1
            $script:Logs.Clear()
            $script:ChildJson = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 5, "reused": 5}, "ocr_layout": {"pages": 5, "h1": 1, "blank_pages": []}}'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini | Out-Null
            ($script:Logs | Where-Object { $_ -like '*no print*' }).Count | Should -Be 0
        }

        It 'says so when the named machine had nothing to read (EB-413)' {
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark
            $result.Success | Should -BeTrue
            ($script:Logs | Where-Object { $_ -like '*[[]WARN]*no whole-book OCR ran*' }).Count | Should -Be 1
        }

        It 'starts from saved pages unless -NoCache was given (EB-413)' {
            $script:ChildJson = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 9, "reused": 0}}'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark -UseGemini | Out-Null
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark -UseGemini -NoCache | Out-Null
            $script:ChildArgs[0] | Should -Match '--reuse-ocr-pages'
            $script:ChildArgs[1] | Should -Not -Match '--reuse-ocr-pages'
            $script:ChildArgs[1] | Should -Match '--no-cache'
        }

        It 'keeps the OCR in the chapter-hints second pass of a directed job (EB-413)' {
            $script:ChildJson = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 9, "reused": 0}}'
            $hints = Join-Path $TestDrive 'hints2.json'
            Set-Content -LiteralPath $hints -Value '[]'
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark -UseGemini -NoCache -ChapterHintsFile $hints | Out-Null
            $script:ChildArgs.Count | Should -Be 2
            $script:ChildArgs[1] | Should -Match '--chapter-hints'
            $script:ChildArgs[1] | Should -Match '--use-gemini'
            $script:ChildArgs[1] | Should -Match '--reuse-ocr-pages'   # pass 1 has just read them
        }

        It 'refuses an input under an intake source root before the resolver is called' {
            $script:CliPlan = {
                param($command, $cliArgs)
                if ($command -eq 'check-input') { & $script:Refused 'intake_source' 'intake_source:under_root' }
                else { & $script:DefaultPlan $command $cliArgs }
            }
            (Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark).Success | Should -BeFalse
            $script:CliCalls.Count | Should -Be 1
            $script:CliCalls[0] | Should -BeLike 'check-input*'
            $script:ChildViews.Count | Should -Be 0
        }

        It 'for r9700 logs the identity and names the target to the child: no routing is set, nothing is checked at the end' {
            $env:LOCAL_LLM_BASE_URL = 'http://prior.example/v1'
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget r9700
            $result.Success | Should -BeTrue
            $script:ChildViews[0]['LOCAL_LLM_BASE_URL'] | Should -Be 'http://prior.example/v1'
            $script:ChildViews[0]['LOCAL_LLM_N_CTX'] | Should -Be '<absent>'
            $script:ChildViews[0]['EBOOK_OCR_PROVIDER'] | Should -Be '<absent>'
            $script:ChildViews[0]['EBOOK_OCR_TARGET'] | Should -Be 'r9700'
            $script:ChildViews[0]['EBOOK_OCR_TARGET_IDENTITY'] | Should -Be '<absent>'
            (Test-Path Env:EBOOK_OCR_TARGET) | Should -BeFalse
            $script:CliCalls.Count | Should -Be 1
            $script:CliCalls[0] | Should -Be 'resolve --task ocr --target r9700'
            ($script:Logs | Where-Object { $_ -like "*ocr-target start target=r9700*identity_sha=$('cd' * 32)*" }).Count | Should -Be 1
            $script:ChildArgs[0] | Should -Not -Match '--no-cache'
        }

        It 'with no target behaves as before: no resolver call, no new log lines, the child sees the parent environment' {
            $env:LOCAL_LLM_BASE_URL = 'http://prior.example/v1'
            $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -NoCache
            $result.Success | Should -BeTrue
            $script:CliCalls.Count | Should -Be 0
            Should -Invoke Invoke-LlmTargetCli -Times 0
            ($script:Logs | Where-Object { $_ -like '*ocr-target*' }).Count | Should -Be 0
            $script:ChildViews[0]['LOCAL_LLM_BASE_URL'] | Should -Be 'http://prior.example/v1'
            $script:ChildViews[0]['LOCAL_LLM_N_CTX'] | Should -Be '<absent>'
            $script:ChildViews[0]['EBOOK_OCR_TARGET'] | Should -Be '<absent>'
            $script:ChildArgs[0] | Should -Not -Match '--reuse-ocr-pages'
        }

        It 'lets an ordinary OCR job start from saved pages too, unless -NoCache was given (EB-413)' {
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini | Out-Null
            Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini -NoCache | Out-Null
            $script:ChildArgs[0] | Should -Match '--reuse-ocr-pages'
            $script:ChildArgs[1] | Should -Not -Match '--reuse-ocr-pages'
        }

        It 'with no target still converts the raw PDF when the extraction fails (unchanged)' {
            $script:ChildMode = 'fail'
            (Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir).Success | Should -BeTrue
            $script:CalibreRuns | Should -Be 1
            ($script:Logs | Where-Object { $_ -like '*using raw PDF*' }).Count | Should -Be 1
        }

        Context 'EB-416: the default machine for whole-book OCR' {
            BeforeEach {
                $script:Cfg.llm.ocr | Add-Member -NotePropertyName default_target -NotePropertyValue 'spark' -Force
            }

            It 'sends -<ocrFlag> with no -OcrTarget to the default, checked exactly as a named Spark job' -ForEach @(
                @{ ocrFlag = 'UseGemini' }
                @{ ocrFlag = 'UseVision' }
            ) {
                $script:ChildJson = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 9, "reused": 0}}'
                $ocrSwitch = @{ $ocrFlag = $true }
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir @ocrSwitch
                $result.Success | Should -BeTrue
                $script:CliCalls.Count | Should -Be 3
                $script:CliCalls[0] | Should -BeLike 'check-input --path *'
                $script:CliCalls[1] | Should -Be 'resolve --task ocr --target spark'
                $script:CliCalls[2] | Should -Be "check --target spark --pin-sha $($script:SparkSha) --pin-run-id $($script:SparkRun)"
                $script:ChildViews[0]['LOCAL_LLM_BASE_URL'] | Should -Be 'http://127.0.0.1:13000/v1'
                $script:ChildViews[0]['EBOOK_OCR_TARGET'] | Should -Be 'spark'
                $script:Logs | Should -Contain '[INFO] Kindle: ocr-target default target=spark source=llm.ocr.default_target'
                ($script:Logs | Where-Object { $_ -like '*ocr-target end target=spark result=ok*pages=9*' }).Count | Should -Be 1
                (Test-Path Env:LOCAL_LLM_BASE_URL) | Should -BeFalse
                (Test-Path Env:EBOOK_OCR_TARGET) | Should -BeFalse
            }

            It 'stops with the reason and the -OcrTarget r9700 hint when the default is refused (<reason>)' -ForEach @(
                @{ command = 'resolve'; refusal = 'unavailable'; reason = 'unavailable:tunnel:not_listening' }
                @{ command = 'resolve'; refusal = 'not_cleared'; reason = 'not_cleared' }
                @{ command = 'check-input'; refusal = 'intake_source'; reason = 'intake_source:under_root' }
            ) {
                $script:Refusal = @($command, $refusal, $reason)
                $script:CliPlan = {
                    param($c, $cliArgs)
                    if ($c -eq $script:Refusal[0]) { & $script:Refused $script:Refusal[1] $script:Refusal[2] }
                    else { & $script:DefaultPlan $c $cliArgs }
                }
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini
                $result.Success | Should -BeFalse
                $script:ChildViews.Count | Should -Be 0
                $script:CalibreRuns | Should -Be 0
                @(Get-ChildItem $script:OutDir -Force).Count | Should -Be 0
                ($script:Logs | Where-Object { $_ -like "*[[]ERROR]*ocr-target refused target=spark reason=$reason*" }).Count | Should -Be 1
                ($script:Logs | Where-Object { $_ -like '*[[]WARN]*spark is the default OCR machine*pass -OcrTarget r9700*' }).Count | Should -Be 1
            }

            It 'lets an explicit -OcrTarget win over the default, with no default line and no hint' {
                $script:CliPlan = {
                    param($c, $cliArgs)
                    if ($c -eq 'resolve') { & $script:Refused 'unavailable' 'unavailable:server' }
                    else { & $script:DefaultPlan $c $cliArgs }
                }
                Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini -OcrTarget r9700 | Out-Null
                $script:CliCalls.Count | Should -Be 1
                $script:CliCalls[0] | Should -Be 'resolve --task ocr --target r9700'
                ($script:Logs | Where-Object { $_ -like '*ocr-target default*' }).Count | Should -Be 0
                ($script:Logs | Where-Object { $_ -like '*is the default OCR machine*' }).Count | Should -Be 0
            }

            It 'takes a non-empty EBOOK_OCR_DEFAULT_TARGET over the config' {
                $env:EBOOK_OCR_DEFAULT_TARGET = 'r9700'
                Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini | Out-Null
                $script:CliCalls.Count | Should -Be 1
                $script:CliCalls[0] | Should -Be 'resolve --task ocr --target r9700'
                $script:Logs | Should -Contain '[INFO] Kindle: ocr-target default target=r9700 source=EBOOK_OCR_DEFAULT_TARGET'
            }

            It 'with EBOOK_OCR_DEFAULT_TARGET=none (the harness pin) behaves as before' {
                $env:EBOOK_OCR_DEFAULT_TARGET = 'none'
                $env:LOCAL_LLM_BASE_URL = 'http://prior.example/v1'
                Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini | Out-Null
                $script:CliCalls.Count | Should -Be 0
                ($script:Logs | Where-Object { $_ -like '*ocr-target*' }).Count | Should -Be 0
                $script:ChildViews[0]['LOCAL_LLM_BASE_URL'] | Should -Be 'http://prior.example/v1'
                $script:ChildViews[0]['EBOOK_OCR_TARGET'] | Should -Be '<absent>'
            }

            It 'gives a conversion without whole-book OCR (<name>) no default and no resolver call' -ForEach @(
                @{ name = 'text layer'; extra = @{} }
                @{ name = 'page remediation'; extra = @{ GeminiRemediate = $true } }
            ) {
                Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -NoCache @extra | Out-Null
                $script:CliCalls.Count | Should -Be 0
                ($script:Logs | Where-Object { $_ -like '*ocr-target*' }).Count | Should -Be 0
                $script:ChildViews[0]['EBOOK_OCR_TARGET'] | Should -Be '<absent>'
            }

            It 'gives a paid OCR provider no default' {
                $env:EBOOK_OCR_PROVIDER = 'gemini'
                $env:GEMINI_API_KEY = 'test-not-a-key'
                Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini | Out-Null
                $script:CliCalls.Count | Should -Be 0
                $script:ChildViews[0]['EBOOK_OCR_TARGET'] | Should -Be '<absent>'
            }

            It 'refuses an unknown default value as a config error, before any work' {
                $script:Cfg.llm.ocr.default_target = 'blackwell'
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -UseGemini
                $result.Success | Should -BeFalse
                $script:CliCalls.Count | Should -Be 0
                $script:ChildViews.Count | Should -Be 0
                ($script:Logs | Where-Object { $_ -like "*[[]ERROR]*reason=config_error*llm.ocr.default_target*'blackwell'*" }).Count | Should -Be 1
            }
        }

        Context 'EB-411: the text check of a book read by whole-book OCR' {
            BeforeEach {
                $script:ChildJson = '{"html_path": "x", "ocr_book": {"provider": "local", "pages": 9, "reused": 0}}'
            }

            It 'reads the published <target> book once, after Calibre, without the OCR machine values, and returns what it found' -ForEach @(
                @{ target = 'spark' }
                @{ target = 'r9700' }
            ) {
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget $target -UseGemini
                $result.Success | Should -BeTrue
                $script:TextChecks.Count | Should -Be 1
                $script:TextChecks[0].Book | Should -Be $result.OutputPath
                $script:TextChecks[0].Exists | Should -BeTrue
                $script:TextChecks[0].Calibre | Should -Be 1
                $script:TextChecks[0].Env['LOCAL_LLM_BASE_URL'] | Should -Be '<absent>'
                $script:TextChecks[0].Env['EBOOK_OCR_TARGET'] | Should -Be '<absent>'
                $result.TextCheck.exit_code | Should -Be 0
                $script:Logs | Should -Contain '[SUCCESS] Kindle: text check: 9 pages read, nothing claimed (12.5 s)'
                $script:Logs | Should -Contain '[INFO] Kindle: text check report: C:\lad\text-check\book.text-check.md'
            }

            It 'is skipped with -NoTextCheck' {
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark -UseGemini -NoTextCheck
                $result.Success | Should -BeTrue
                $script:TextChecks.Count | Should -Be 0
                $result.TextCheck | Should -BeNullOrEmpty
                ($script:Logs | Where-Object { $_ -like '*text check*' }).Count | Should -Be 0
            }

            It 'does not run when no whole-book OCR ran (<name>)' -ForEach @(
                @{ name = 'text layer, no machine named'; params = @{ NoCache = $true } }
                @{ name = 'a machine named, but no OCR asked for'; params = @{ OcrTarget = 'spark' } }
            ) {
                if ($params.OcrTarget) { $script:ChildJson = $null }
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir @params
                $result.Success | Should -BeTrue
                $script:TextChecks.Count | Should -Be 0
                ($script:Logs | Where-Object { $_ -like '*text check*' }).Count | Should -Be 0
            }

            It 'is advisory: a check that <how> leaves the book published' -ForEach @(
                @{ how = 'throws'; answer = { throw 'python not found' }; expect = '*text check could not run (RuntimeException); the book is published as converted' }
                @{ how = 'finds claims'; expect = '*text check: 4 claims to look at (garbled 3, split 1) in 9 pages read, on pages 2, 6*'
                   answer = { [pscustomobject]@{ ExitCode = 1; Result = [pscustomobject]@{ event = 'text_check_finished'; exit_code = 1
                       seconds = 9.0; pages_checked = 9; pages_failed = 0; claims = 4; claim_pages = @(2, 6)
                       claims_by_kind = [pscustomobject]@{ garbled = 3; split = 1 } } } } }
                @{ how = 'cannot assess the book'; expect = '*text check could not assess the book (reason=unavailable)*'
                   answer = { [pscustomobject]@{ ExitCode = 2; Result = [pscustomobject]@{ event = 'text_check_finished'; exit_code = 2; reason = 'unavailable' } } } }
            ) {
                $script:TextCheckAnswer = $answer
                $result = Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget spark -UseGemini
                $result.Success | Should -BeTrue
                (Test-Path -LiteralPath $result.OutputPath) | Should -BeTrue
                ($script:Logs | Where-Object { $_ -like "[[]WARN]$expect" }).Count | Should -Be 1
            }

            It 'is skipped by the converge loop, which converts the same book several times' {
                (Get-Command Invoke-ConvergeLoop).Definition | Should -Match 'NoTextCheck\s+=\s+\$true'
            }
        }

        It 'requires a PDF input' {
            $epub = Join-Path $TestDrive 'book.epub'
            Set-Content -LiteralPath $epub -Value 'stub'
            (Convert-ToKindle -InputFile $epub -OutputDir $script:OutDir -OcrTarget spark).Success | Should -BeFalse
            $script:CliCalls.Count | Should -Be 0
        }

        It 'accepts only r9700 or spark' {
            { Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget blackwell } | Should -Throw
            { Convert-ToKindle -InputFile $script:InputPdf -OutputDir $script:OutDir -OcrTarget cloud } | Should -Throw
        }

        It 'has no -TextTarget parameter (text failed R2)' {
            (Get-Command Convert-ToKindle).Parameters.ContainsKey('TextTarget') | Should -BeFalse
            (Get-Command Convert-ToKindle).Parameters.ContainsKey('OcrTarget') | Should -BeTrue
        }
    }
}

Describe 'EB-407 PowerShell never computes a hash or reads /tier-status' {
    InModuleScope EbookAutomation {
        It 'keeps both out of the module' {
            $src = Get-Content (Join-Path $script:ModuleRoot 'module\EbookAutomation.psm1') -Raw
            $src | Should -Not -Match 'tier-status'
            $src | Should -Not -Match 'model_identity_sha256'
        }
    }
}
