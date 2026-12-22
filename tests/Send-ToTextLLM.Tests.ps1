#Requires -Modules Pester
Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Local-first text routing' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:priorCallLog = [Environment]::GetEnvironmentVariable('EBOOK_LLM_CALL_LOG')
            $script:priorJobKind = [Environment]::GetEnvironmentVariable('EBOOK_LLM_JOB_KIND')
            $script:callLog = Join-Path $TestDrive 'calls.jsonl'
            $env:EBOOK_LLM_CALL_LOG = $script:callLog
            [Environment]::SetEnvironmentVariable('EBOOK_LLM_JOB_KIND', $null)
        }
        AfterAll {
            [Environment]::SetEnvironmentVariable('EBOOK_LLM_CALL_LOG', $script:priorCallLog)
            [Environment]::SetEnvironmentVariable('EBOOK_LLM_JOB_KIND', $script:priorJobKind)
        }
        BeforeEach {
            Remove-Item -LiteralPath $script:callLog -Force -ErrorAction SilentlyContinue
            $env:EBOOK_LLM_CALL_LOG = $script:callLog
            $script:TextLLMProbes = @{}
            $script:savedTextEnv = @{}
            foreach ($key in @('EBOOK_TEXT_PROVIDER', 'LOCAL_LLM_TEXT_BASE_URL', 'LOCAL_LLM_TEXT_MODEL', 'LOCAL_LLM_TEXT_TIMEOUT_S', 'ANTHROPIC_API_KEY', 'EBOOK_OCR_PROVIDER')) {
                $script:savedTextEnv[$key] = [Environment]::GetEnvironmentVariable($key)
                [Environment]::SetEnvironmentVariable($key, $null)
            }
            Mock Get-EbookConfig { [pscustomobject]@{ llm = @{ text = @{} } } }
            Mock Write-EbookLog {}
            Mock Send-ToClaudeAPI { 'cloud' }
            Mock Invoke-RestMethod { @{ choices = @(@{ finish_reason = 'stop'; message = @{ content = 'local' } }) } }
        }
        AfterEach {
            foreach ($key in $script:savedTextEnv.Keys) {
                [Environment]::SetEnvironmentVariable($key, $script:savedTextEnv[$key])
            }
        }
        It 'uses local with a paid key present' {
            $env:ANTHROPIC_API_KEY = 'must-not-select-cloud'
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -Be 'local'
            Should -Invoke Invoke-RestMethod -Times 1 -Exactly -ParameterFilter { $Uri -eq 'http://localhost:8000/v1/chat/completions' }
            Should -Invoke Send-ToClaudeAPI -Times 0
        }
        It 'characterization: default target, model and timeout with an empty text config' {
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -Be 'local'
            Should -Invoke Invoke-RestMethod -Times 1 -Exactly -ParameterFilter {
                $Uri -eq 'http://localhost:8000/v1/chat/completions' -and $TimeoutSec -eq 120 -and
                ([System.Text.Encoding]::UTF8.GetString($Body) | ConvertFrom-Json).model -eq 'sb-chat'
            }
        }
        It 'characterization: config timeout_seconds is honoured' {
            Mock Get-EbookConfig { [pscustomobject]@{ llm = @{ text = @{ timeout_seconds = 200 } } } }
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -Be 'local'
            Should -Invoke Invoke-RestMethod -Times 1 -Exactly -ParameterFilter { $TimeoutSec -eq 200 }
        }
        It 'EB-406: LOCAL_LLM_TEXT_TIMEOUT_S overrides the config timeout' {
            Mock Get-EbookConfig { [pscustomobject]@{ llm = @{ text = @{ timeout_seconds = 120 } } } }
            $env:LOCAL_LLM_TEXT_TIMEOUT_S = '300'
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -Be 'local'
            Should -Invoke Invoke-RestMethod -Times 1 -Exactly -ParameterFilter { $TimeoutSec -eq 300 }
        }
        It 'EB-406: a blank LOCAL_LLM_TEXT_TIMEOUT_S means the config value' {
            Mock Get-EbookConfig { [pscustomobject]@{ llm = @{ text = @{ timeout_seconds = 120 } } } }
            $env:LOCAL_LLM_TEXT_TIMEOUT_S = ''
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -Be 'local'
            Should -Invoke Invoke-RestMethod -Times 1 -Exactly -ParameterFilter { $TimeoutSec -eq 120 }
        }
        It 'EB-406: LOCAL_LLM_TEXT_TIMEOUT_S "<value>" is an error and sends nothing' -ForEach @(
            @{ value = '0' }, @{ value = '-5' }, @{ value = 'abc' }, @{ value = 'NaN' }, @{ value = 'Infinity' }
        ) {
            $env:LOCAL_LLM_TEXT_TIMEOUT_S = $value
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -BeNullOrEmpty
            Should -Invoke Invoke-RestMethod -Times 0
            Should -Invoke Send-ToClaudeAPI -Times 0
        }
        It 'does not fall back to cloud when local is unavailable' {
            Mock Invoke-RestMethod { throw 'local offline' }
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -BeNullOrEmpty
            Should -Invoke Send-ToClaudeAPI -Times 0
        }
        It 'uses cloud only with explicit provider selection' {
            $env:EBOOK_TEXT_PROVIDER = 'claude'
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -Be 'cloud'
            Should -Invoke Send-ToClaudeAPI -Times 1 -Exactly
            Should -Invoke Invoke-RestMethod -Times 0
        }
        It 'rejects truncated local output' {
            Mock Invoke-RestMethod { @{ choices = @(@{ finish_reason = 'length'; message = @{ content = 'partial' } }) } }
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -BeNullOrEmpty
            Should -Invoke Send-ToClaudeAPI -Times 0
        }
        It 'EB-410: -TimeoutSec lengthens the wait (<case>) but never shortens it' -ForEach @(
            @{ case = 'longer than config';   config = 120; override = $null; asked = 383; expected = 383 }
            @{ case = 'shorter than config';  config = 120; override = $null; asked = 60;  expected = 120 }
            @{ case = 'shorter than override'; config = 120; override = '300'; asked = 200; expected = 300 }
            @{ case = 'not given';            config = 120; override = $null; asked = 0;   expected = 120 }
        ) {
            $script:cfgTimeout = $config
            Mock Get-EbookConfig { [pscustomobject]@{ llm = @{ text = @{ timeout_seconds = $script:cfgTimeout } } } }
            if ($override) { $env:LOCAL_LLM_TEXT_TIMEOUT_S = $override }
            Send-ToTextLLM -SystemPrompt 'Chapters.' -UserMessage 'Book' -TimeoutSec $asked | Should -Be 'local'
            $script:expectedTimeout = $expected
            Should -Invoke Invoke-RestMethod -Times 1 -Exactly -ParameterFilter {
                $Uri -like '*/chat/completions' -and $TimeoutSec -eq $script:expectedTimeout }
        }
        It 'EB-410: sends the requested answer budget as max_tokens' {
            Send-ToTextLLM -SystemPrompt 'Chapters.' -UserMessage 'Book' -MaxTokens 12904 | Should -Be 'local'
            Should -Invoke Invoke-RestMethod -Times 1 -Exactly -ParameterFilter {
                $Uri -like '*/chat/completions' -and
                ([System.Text.Encoding]::UTF8.GetString($Body) | ConvertFrom-Json).max_tokens -eq 12904 }
        }
        It 'EB-410: logs a cut-off answer as OutputTruncatedError with its token counts' {
            Mock Invoke-RestMethod {
                if ($Uri -like '*/models') { return @{ data = @() } }
                @{ choices = @(@{ finish_reason = 'length'; message = @{ content = '[{"title": "One"' } })
                   usage = @{ prompt_tokens = 17250; completion_tokens = 4096 } }
            }
            Send-ToTextLLM -SystemPrompt 'Chapters.' -UserMessage 'Book' | Should -BeNullOrEmpty
            $lines = @(Get-Content -LiteralPath $script:callLog)
            $lines.Count | Should -Be 1
            $rec = $lines[0] | ConvertFrom-Json
            $rec.outcome | Should -Be 'failed'
            $rec.status | Should -Be 'OutputTruncatedError'
            $rec.prompt_tokens | Should -Be 17250
            $rec.completion_tokens | Should -Be 4096
            $rec.task | Should -Be 'chapter_structure'
        }
        It 'honors the disabled text setting without any request' {
            Mock Get-EbookConfig { @{ llm = @{ text = @{ enabled = $false } } } }
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -BeNullOrEmpty
            Should -Invoke Invoke-RestMethod -Times 0
            Should -Invoke Send-ToClaudeAPI -Times 0
        }
        It 'defaults OCR to local independently of keys' {
            $env:ANTHROPIC_API_KEY = 'unused'
            Get-EbookOCRProvider | Should -Be 'local'
        }
        It 'lets explicit local OCR override cloud configuration' {
            Mock Get-EbookConfig { @{ llm = @{ ocr = @{ provider = 'gemini' } } } }
            $env:EBOOK_OCR_PROVIDER = 'local'
            Get-EbookOCRProvider | Should -Be 'local'
        }
        It 'retains explicitly configured cloud OCR' {
            Mock Get-EbookConfig { @{ llm = @{ ocr = @{ provider = 'gemini' } } } }
            Get-EbookOCRProvider | Should -Be 'gemini'
        }
        It 'rejects ambiguous whole-book and targeted OCR before conversion' {
            $result = Convert-ToKindle -InputFile 'unused.pdf' -OcrPages 2,4 -UseVision
            $result.Success | Should -BeFalse
            Should -Invoke Invoke-RestMethod -Times 0
        }
        It 'reads the final OCR provenance JSON from mixed extraction logs' {
            $logPath = Join-Path $TestDrive 'extraction.log'
            @('progress line', '{"unrelated":true}', '{"html_path":"book.html","ocr_remediation":{"provider":"local","applied_pages":[2,4],"failed_pages":[],"cost_usd":0,"provider_resolved":{"n_ctx":32768}}}') |
                Set-Content -LiteralPath $logPath -Encoding UTF8
            $result = Get-OcrRemediationFromLog -LogPath $logPath
            $result.applied_pages | Should -Be @(2, 4)
            $result.provider_resolved.n_ctx | Should -Be 32768
            Should -Invoke Write-EbookLog -Times 1 -ParameterFilter { $Message -like '*provider=local applied=[[]2,4[]] failed=[[][]] cost=$0.0000*' }
        }
        It 'returns no OCR provenance for ordinary extraction output' {
            $logPath = Join-Path $TestDrive 'ordinary.log'
            '{"html_path":"book.html","size":300}' | Set-Content -LiteralPath $logPath
            Get-OcrRemediationFromLog -LogPath $logPath | Should -BeNullOrEmpty
        }

        # EB-405 Unit 3: the EA call log
        It 'writes one ok line with token counts and no prompt text' {
            Mock Invoke-RestMethod { @{ choices = @(@{ finish_reason = 'stop'; message = @{ content = 'local' } }); usage = @{ prompt_tokens = 12; completion_tokens = 3 } } }
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'ZQX-SENTINEL-PS-9917' | Should -Be 'local'
            $raw = [IO.File]::ReadAllText($script:callLog)
            $raw | Should -Not -Match 'ZQX-SENTINEL-PS-9917'
            $raw | Should -Not -Match "`r"
            $lines = @($raw.TrimEnd("`n") -split "`n")
            $lines.Count | Should -Be 1
            $rec = $lines[0] | ConvertFrom-Json
            $rec.schema | Should -Be 1
            $rec.task | Should -Be 'chapter_structure'
            $rec.endpoint | Should -Be 'localhost:8000'
            $rec.outcome | Should -Be 'ok'
            $rec.prompt_tokens | Should -Be 12
            $rec.completion_tokens | Should -Be 3
            $rec.status | Should -BeNullOrEmpty
            $rec.job_kind | Should -Be 'production'
            $raw | Should -Match '"ts":"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"'
            @($rec.PSObject.Properties.Name | Sort-Object) | Should -Be @('completion_tokens', 'endpoint', 'job_kind', 'outcome', 'prompt_tokens', 'schema', 'seconds', 'status', 'task', 'ts')
        }
        It 'writes one failed line with the exception class name and no message text' {
            Mock Invoke-RestMethod { throw 'local offline ZQX-SENTINEL-PS-9917' }
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -BeNullOrEmpty
            $raw = [IO.File]::ReadAllText($script:callLog)
            $raw | Should -Not -Match 'ZQX-SENTINEL-PS-9917'
            $rec = @($raw.TrimEnd("`n") -split "`n")[0] | ConvertFrom-Json
            $rec.outcome | Should -Be 'failed'
            $rec.status | Should -Be 'RuntimeException'
            @($raw.TrimEnd("`n") -split "`n").Count | Should -Be 1
        }
        It 'writes nothing when the request never started' {
            Mock Get-EbookConfig { [pscustomobject]@{ llm = @{ text = @{ provider = 'bogus' } } } }
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -BeNullOrEmpty
            Test-Path -LiteralPath $script:callLog | Should -BeFalse
        }
        It 'keeps the result unchanged when the log path is unwritable' {
            $blocker = Join-Path $TestDrive 'blocker'
            Set-Content -LiteralPath $blocker -Value 'x'
            $env:EBOOK_LLM_CALL_LOG = Join-Path $blocker 'sub\log.jsonl'
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -Be 'local'
        }
        It 'Write-EbookLlmCall never throws and cleans invalid fields' {
            { Write-EbookLlmCall -Task 'Bad Task' -Endpoint 'x:1' -Outcome 'ok' } | Should -Not -Throw
            Test-Path -LiteralPath $script:callLog | Should -BeFalse
            $env:EBOOK_LLM_JOB_KIND = 'bogus'
            Write-EbookLlmCall -Task 'text' -Endpoint 'https://api.example.test/v1/x' -Outcome 'failed' -Seconds -3 -Status 'Boom: text'
            $rec = ([IO.File]::ReadAllText($script:callLog).TrimEnd("`n")) | ConvertFrom-Json
            $rec.endpoint | Should -Be 'api.example.test:443'
            $rec.status | Should -BeNullOrEmpty
            $rec.seconds | Should -Be 0
            $rec.job_kind | Should -Be 'production'
            [Environment]::SetEnvironmentVariable('EBOOK_LLM_JOB_KIND', $null)
        }
        It 'Write-EbookLlmCall keeps the bench job kind (EB-420)' {
            $env:EBOOK_LLM_JOB_KIND = 'Bench'
            try {
                Write-EbookLlmCall -Task 'chapter_structure' -Endpoint 'x.test:80' -Outcome 'ok' -Seconds 1
            } finally { [Environment]::SetEnvironmentVariable('EBOOK_LLM_JOB_KIND', $null) }
            $rec = ([IO.File]::ReadAllText($script:callLog).TrimEnd("`n")) | ConvertFrom-Json
            $rec.job_kind | Should -Be 'bench'
        }
        It 'treats a status or task ending in a newline as invalid' {
            Write-EbookLlmCall -Task 'text' -Endpoint 'x.test:80' -Outcome 'failed' -Status "TypeError`n"
            $rec = ([IO.File]::ReadAllText($script:callLog).TrimEnd("`n")) | ConvertFrom-Json
            $rec.status | Should -BeNullOrEmpty
            Remove-Item -LiteralPath $script:callLog
            Write-EbookLlmCall -Task "text`n" -Endpoint 'x.test:80' -Outcome 'ok'
            Test-Path -LiteralPath $script:callLog | Should -BeFalse
        }
        It 'appends while another handle holds the file open with FileShare.ReadWrite' {
            $dir = Split-Path -Parent $script:callLog
            if ($dir -and -not (Test-Path -LiteralPath $dir)) { [void](New-Item -ItemType Directory -Path $dir -Force) }
            $holder = New-Object System.IO.FileStream($script:callLog, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
            try {
                Write-EbookLlmCall -Task 'text' -Endpoint 'x.test:80' -Outcome 'ok' -Seconds 1
            } finally { $holder.Dispose() }
            $lines = @([IO.File]::ReadAllText($script:callLog).TrimEnd("`n") -split "`n")
            $lines.Count | Should -Be 1
            ($lines[0] | ConvertFrom-Json).endpoint | Should -Be 'x.test:80'
        }
        It 'honors llm.call_log.enabled = false' {
            Mock Get-EbookConfig { [pscustomobject]@{ llm = [pscustomobject]@{ text = @{}; call_log = [pscustomobject]@{ enabled = $false } } } }
            Send-ToTextLLM -SystemPrompt 'Classify.' -UserMessage 'Book' | Should -Be 'local'
            Test-Path -LiteralPath $script:callLog | Should -BeFalse
        }
    }
}
