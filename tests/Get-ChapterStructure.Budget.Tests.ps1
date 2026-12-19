#Requires -Modules Pester
# EB-410: Get-ChapterStructure sizes its answer budget and its wait to the chapter list.
#
# A long chapter list (198 headings in Python in Easy Steps) did not fit the old 4,096-token default, and a larger
# budget alone would have outrun the 120 s text timeout. No test here contacts a server: the font detector is a fake
# script standing in for python, and Invoke-RestMethod is mocked.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Get-ChapterStructureBudget (EB-410)' {
    InModuleScope EbookAutomation {
        It 'gives <count> candidates max_tokens <tokens> and a wait of <wait> s' -ForEach @(
            @{ count = 0;    tokens = 4096;  wait = 163 }   # nothing to count: today's budget, a little more wait
            @{ count = 30;   tokens = 4096;  wait = 163 }   # a short list still fits the old budget
            @{ count = 113;  tokens = 10064; wait = 312 }   # Python in Easy Steps' font candidates
            @{ count = 209;  tokens = 17744; wait = 504 }   # its marked headings (the answer was 7,003 tokens)
            @{ count = 1000; tokens = 24576; wait = 675 }   # capped
            @{ count = -5;   tokens = 4096;  wait = 163 }
        ) {
            $b = Get-ChapterStructureBudget -CandidateCount $count
            $b.MaxTokens | Should -Be $tokens
            $b.TimeoutSec | Should -Be $wait
        }
    }
}

Describe 'Get-ChapterStructure with a long chapter list (EB-410)' {
    InModuleScope EbookAutomation {
        BeforeAll {
            $script:priorEnv = @{}
            foreach ($k in @('EBOOK_LLM_CALL_LOG', 'EBOOK_LLM_JOB_KIND', 'EBOOK_TEXT_PROVIDER', 'LOCAL_LLM_TEXT_BASE_URL',
                             'LOCAL_LLM_TEXT_MODEL', 'LOCAL_LLM_TEXT_TIMEOUT_S')) {
                $script:priorEnv[$k] = [Environment]::GetEnvironmentVariable($k)
                [Environment]::SetEnvironmentVariable($k, $null)
            }
            $env:EBOOK_LLM_CALL_LOG = Join-Path $TestDrive 'calls.jsonl'

            # A stand-in for python running detect_headings_font.py: prints 198 heading candidates as JSON.
            $script:FakePython = Join-Path $TestDrive 'fake-python.ps1'
            Set-Content -LiteralPath $script:FakePython -Encoding UTF8 -Value @'
$c = foreach ($i in 1..198) { [ordered]@{ level = 'H2'; page = $i; confidence = 'high'; text = "Chapter $i"; font_size = 14; is_bold = $true } }
[ordered]@{ heading_candidates = @($c) } | ConvertTo-Json -Depth 4 -Compress
'@
            $script:Pdf = Join-Path $TestDrive 'Python in easy steps.pdf'
            Set-Content -LiteralPath $script:Pdf -Value '%PDF-1.4 stub'
            $script:Answer = '[' + ((1..200 | ForEach-Object {
                '{"title": "Chapter ' + $_ + '", "level": 2, "is_back_matter": false, "page_estimate": ' + $_ + ', "confidence": 0.9, "notes": ""}'
            }) -join ', ') + ']'
        }
        AfterAll {
            foreach ($k in $script:priorEnv.Keys) { [Environment]::SetEnvironmentVariable($k, $script:priorEnv[$k]) }
        }
        BeforeEach {
            $script:TextLLMProbes = @{}
            $script:Requests = [System.Collections.Generic.List[object]]::new()
            Mock Get-EbookConfig {
                [pscustomobject]@{ paths = [pscustomobject]@{ python = $script:FakePython }; llm = @{ text = @{ timeout_seconds = 120 } } }
            }
            Mock Write-EbookLog {}
            Mock Send-ToClaudeAPI { throw 'no cloud call may happen' }
            # A server that cuts the answer off at the old 4,096-token budget, as sb-chat and the Spark did.
            Mock Invoke-RestMethod {
                if ($Uri -like '*/models') { return @{ data = @() } }
                $req = [System.Text.Encoding]::UTF8.GetString($Body) | ConvertFrom-Json
                $script:Requests.Add([pscustomobject]@{ MaxTokens = $req.max_tokens; TimeoutSec = $TimeoutSec })
                if ($req.max_tokens -le 4096) {
                    return @{ choices = @(@{ finish_reason = 'length'; message = @{ content = $script:Answer.Substring(0, 900) } })
                              usage = @{ prompt_tokens = 17000; completion_tokens = 4096 } }
                }
                @{ choices = @(@{ finish_reason = 'stop'; message = @{ content = $script:Answer } })
                   usage = @{ prompt_tokens = 17000; completion_tokens = 11000 } }
            }
        }

        It 'asks for a budget and a wait sized to 198 candidates, and the 200-entry list comes back whole' {
            $chapters = Get-ChapterStructure -TextContent ((1..12000 | ForEach-Object { 'word' }) -join ' ') -InputFile $script:Pdf
            @($chapters).Count | Should -Be 200
            $chapters[199].title | Should -Be 'Chapter 200'
            $script:Requests.Count | Should -Be 1
            $script:Requests[0].MaxTokens | Should -Be 16864
            $script:Requests[0].TimeoutSec | Should -Be 482
            Should -Invoke Send-ToClaudeAPI -Times 0
        }

        It 'also counts the headings marked in the text, which Convert-ToKindle sends as HTML' {
            $html = (1..300 | ForEach-Object { "<h3 class=`"sub`">Section $_</h3><p>text</p>" }) -join "`n"
            Get-ChapterStructure -TextContent $html | Out-Null   # no source file: no font candidates
            $script:Requests[0].MaxTokens | Should -Be 24576
            $script:Requests[0].TimeoutSec | Should -Be 675
        }

        It 'with the old 4,096 budget the same server cuts the answer off and nothing is applied (the EB-410 fault)' {
            Mock Get-ChapterStructureBudget { [pscustomobject]@{ MaxTokens = 4096; TimeoutSec = 120 } }
            $chapters = Get-ChapterStructure -TextContent 'Sample text' -InputFile $script:Pdf
            $chapters | Should -BeNullOrEmpty
            $script:Requests[0].MaxTokens | Should -Be 4096
        }
    }
}
