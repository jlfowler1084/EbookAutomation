#Requires -Modules Pester
# EB-422: the scheduled pipeline's time limit. A scan routed to whole-book OCR (EB-394) takes about 14 s a page on
# the Spark (11.8 s for the OCR over 1,806 production calls, about 2 s for the text check), so the fixed hour the
# task had would stop a 458-page book part way. The limit is now scheduler.time_limit_hours, 8 by default.
#
# EB-459: the task could not be registered, and would not have run if it had been.
# - It was registered at the root as 'EbookAutomation', the name of the \EbookAutomation\ task folder that ClaudeInfra's
#   task standard (INFRA-404) made for this project's tasks. Task Scheduler keeps a folder as a directory and a task as
#   a file under C:\Windows\System32\Tasks, so it refused: "Cannot create a file when that file already exists"
#   (HRESULT 0x800700b7). The task now lives in that folder as EbookAutomation-Pipeline.
# - Its action ran powershell.exe, Windows PowerShell 5.1, which cannot parse the module (?? and the three-argument
#   Join-Path are PowerShell 7 only): every run would have failed at Import-Module. It runs pwsh.exe now.
# - It logs on as S4U, the standard's default (session 0, no console window), unless scheduler.logon_type says
#   Interactive.
# - Every failure was reported as missing administrator rights. The cmdlets throw a CimException whose own HResult is
#   the generic 0x80131500; the Win32 code is only in the error id ("HRESULT 0x80070005,Register-ScheduledTask"), so
#   the hint is chosen from that id.
#
# Nothing here registers a task or writes the launcher: every ScheduledTasks cmdlet and Set-Content are mocked.

Import-Module (Join-Path $PSScriptRoot '..\module\EbookAutomation.psm1') -Force

Describe 'Get-EbookTaskTimeLimit' {
    InModuleScope EbookAutomation {
        It 'is 8 hours when the setting is missing' {
            $cfg = [pscustomobject]@{ scheduler = [pscustomobject]@{ task_name = 'T'; interval_minutes = 15 } }
            (Get-EbookTaskTimeLimit -Config $cfg).TotalHours | Should -Be 8
        }

        It 'is 8 hours with no config at all' {
            (Get-EbookTaskTimeLimit -Config $null).TotalHours | Should -Be 8
        }

        It 'takes scheduler.time_limit_hours' -TestCases @(@{ Hours = 12 }, @{ Hours = 1.5 }, @{ Hours = '3' }) {
            param($Hours)
            $cfg = [pscustomobject]@{ scheduler = [pscustomobject]@{ time_limit_hours = $Hours } }
            (Get-EbookTaskTimeLimit -Config $cfg).TotalHours | Should -Be ([double]$Hours)
        }

        It 'ignores a setting that is not a number above zero: <Hours>' -TestCases @(
            @{ Hours = 0 }, @{ Hours = -2 }, @{ Hours = 'soon' }, @{ Hours = $null }
        ) {
            param($Hours)
            $cfg = [pscustomobject]@{ scheduler = [pscustomobject]@{ time_limit_hours = $Hours } }
            (Get-EbookTaskTimeLimit -Config $cfg).TotalHours | Should -Be 8
        }

        It 'is never above 72 hours, the longest Task Scheduler offers: <Hours>' -TestCases @(
            @{ Hours = 100 }, @{ Hours = 1e9 }
        ) {
            param($Hours)
            $cfg = [pscustomobject]@{ scheduler = [pscustomobject]@{ time_limit_hours = $Hours } }
            (Get-EbookTaskTimeLimit -Config $cfg).TotalHours | Should -Be 72
        }
    }
}

Describe 'Get-EbookTaskTarget' {
    InModuleScope EbookAutomation {
        It 'is \EbookAutomation\EbookAutomation-Pipeline, logged on as S4U, when the settings are missing' {
            foreach ($cfg in @($null, [pscustomobject]@{ scheduler = [pscustomobject]@{ interval_minutes = 15 } })) {
                $t = Get-EbookTaskTarget -Config $cfg
                $t.TaskPath  | Should -Be '\EbookAutomation\'
                $t.TaskName  | Should -Be 'EbookAutomation-Pipeline'
                $t.LogonType | Should -Be 'S4U'
            }
        }

        It 'takes scheduler.task_path, task_name and logon_type' {
            $cfg = [pscustomobject]@{ scheduler = [pscustomobject]@{
                task_path = '\Books\'; task_name = 'Books-Inbox'; logon_type = 'Interactive' } }
            $t = Get-EbookTaskTarget -Config $cfg
            $t.TaskPath  | Should -Be '\Books\'
            $t.TaskName  | Should -Be 'Books-Inbox'
            $t.LogonType | Should -Be 'Interactive'
        }

        It 'writes the folder as Task Scheduler does: <Given> is <Expected>' -TestCases @(
            @{ Given = 'Books'; Expected = '\Books\' }, @{ Given = '\Books'; Expected = '\Books\' },
            @{ Given = ' Books\ '; Expected = '\Books\' }, @{ Given = '\'; Expected = '\' }
        ) {
            param($Given, $Expected)
            $cfg = [pscustomobject]@{ scheduler = [pscustomobject]@{ task_path = $Given } }
            (Get-EbookTaskTarget -Config $cfg).TaskPath | Should -Be $Expected
        }

        It 'reads logon_type in any case: <Given>' -TestCases @(
            @{ Given = 's4u'; Expected = 'S4U' }, @{ Given = 'INTERACTIVE'; Expected = 'Interactive' }
        ) {
            param($Given, $Expected)
            $cfg = [pscustomobject]@{ scheduler = [pscustomobject]@{ logon_type = $Given } }
            (Get-EbookTaskTarget -Config $cfg).LogonType | Should -Be $Expected
        }

        It 'gives no logon type for a setting that is neither S4U nor Interactive, and keeps the setting' {
            $cfg = [pscustomobject]@{ scheduler = [pscustomobject]@{ logon_type = 'Password' } }
            $t = Get-EbookTaskTarget -Config $cfg
            $t.LogonType        | Should -BeNullOrEmpty
            $t.LogonTypeSetting | Should -Be 'Password'
        }
    }
}

Describe 'Get-EbookTaskRegisterHint' {
    InModuleScope EbookAutomation {
        It 'says to run as Administrator when access is denied, as the cmdlet reports it' {
            # The shape Register-ScheduledTask throws: a generic HResult, the Win32 code in the error id.
            $er = [System.Management.Automation.ErrorRecord]::new(
                [Exception]::new('Access is denied.'), 'HRESULT 0x80070005,Register-ScheduledTask', 'PermissionDenied', $null)
            Get-EbookTaskRegisterHint -ErrorRecord $er -TaskPath '\EbookAutomation\' -TaskName 'T' |
                Should -Match 'Administrator'
        }

        It 'says to run as Administrator for an UnauthorizedAccessException' {
            $er = [System.Management.Automation.ErrorRecord]::new(
                [System.UnauthorizedAccessException]::new('Access is denied.'), 'X', 'PermissionDenied', $null)
            Get-EbookTaskRegisterHint -ErrorRecord $er -TaskPath '\' -TaskName 'T' | Should -Match 'Administrator'
        }

        It 'names the folder and the name when they are taken (0x800700b7), without blaming rights' {
            $er = [System.Management.Automation.ErrorRecord]::new(
                [Exception]::new('Cannot create a file when that file already exists.'),
                'HRESULT 0x800700b7,Register-ScheduledTask', 'NotSpecified', $null)
            $hint = Get-EbookTaskRegisterHint -ErrorRecord $er -TaskPath '\' -TaskName 'EbookAutomation'
            $hint | Should -Match "folder or a task named 'EbookAutomation' in '\\'"
            $hint | Should -Not -Match 'Administrator'
        }

        It 'gives no hint for any other failure' {
            $er = [System.Management.Automation.ErrorRecord]::new(
                [Exception]::new('The task XML is malformed.'), 'HRESULT 0x80041318,Register-ScheduledTask', 'NotSpecified', $null)
            Get-EbookTaskRegisterHint -ErrorRecord $er -TaskPath '\EbookAutomation\' -TaskName 'T' | Should -BeNullOrEmpty
        }
    }
}

Describe 'Install-EbookScheduledTask' {
    InModuleScope EbookAutomation {
        BeforeEach {
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            # New-ScheduledTaskAction, -Trigger, -Principal and -SettingsSet only build CIM objects in memory and need no
            # rights, so they run for real: the test reads the objects Task Scheduler would be handed.
            Mock Get-ScheduledTask { $null }
            Mock Set-Content { }
            Mock Register-ScheduledTask { }
            Mock Unregister-ScheduledTask { }
            Mock Get-EbookPwshPath { 'C:\PS7\pwsh.exe' }
            function New-TestConfig([hashtable]$Extra = @{}) {
                $s = @{ task_name = 'T'; interval_minutes = 15; run_on_login = $false }
                foreach ($k in $Extra.Keys) { $s[$k] = $Extra[$k] }
                [pscustomobject]@{ scheduler = [pscustomobject]$s }
            }
        }

        It 'registers the task with the configured time limit' {
            Mock Get-EbookConfig { New-TestConfig @{ time_limit_hours = 10 } }
            Install-EbookScheduledTask
            Should -Invoke Register-ScheduledTask -Times 1 -Exactly -ParameterFilter {
                $TaskName -eq 'T' -and $Settings.ExecutionTimeLimit -eq 'PT10H'
            }
            ($script:Logs -join "`n") | Should -Match "registered \(every 15 min, time limit 10 h\)"
        }

        It 'registers the task with 8 hours when the setting is missing, not the old hour' {
            Mock Get-EbookConfig { New-TestConfig }
            Install-EbookScheduledTask
            Should -Invoke Register-ScheduledTask -Times 1 -Exactly -ParameterFilter { $Settings.ExecutionTimeLimit -eq 'PT8H' }
            ($script:Logs -join "`n") | Should -Match "time limit 8 h"
        }

        It 'writes the launcher only through the mocked Set-Content, with the byte order mark of the tracked copy' {
            # pwsh 7 writes -Encoding UTF8 without a BOM, and module\Run-Pipeline.ps1 is tracked with one: each
            # install showed the launcher as changed.
            Mock Get-EbookConfig { New-TestConfig }
            Install-EbookScheduledTask
            Should -Invoke Set-Content -Times 1 -Exactly -ParameterFilter {
                $Path -like '*Run-Pipeline.ps1' -and $Encoding.GetPreamble().Length -eq 3
            }
        }

        It 'registers in the \EbookAutomation\ folder as EbookAutomation-Pipeline by default, not at the root' {
            Mock Get-EbookConfig { [pscustomobject]@{ scheduler = [pscustomobject]@{ interval_minutes = 15; run_on_login = $false } } }
            Install-EbookScheduledTask
            Should -Invoke Register-ScheduledTask -Times 1 -Exactly -ParameterFilter {
                $TaskPath -eq '\EbookAutomation\' -and $TaskName -eq 'EbookAutomation-Pipeline'
            }
            ($script:Logs -join "`n") | Should -Match ([regex]::Escape("'\EbookAutomation\EbookAutomation-Pipeline' registered"))
        }

        It 'runs PowerShell 7, hidden, from the project folder, not Windows PowerShell 5.1' {
            Mock Get-EbookConfig { New-TestConfig }
            Install-EbookScheduledTask
            Should -Invoke Register-ScheduledTask -Times 1 -Exactly -ParameterFilter {
                $a = @($Action)[0]
                $a.Execute -eq 'C:\PS7\pwsh.exe' -and
                $a.Arguments -match '-NoProfile' -and $a.Arguments -match '-NonInteractive' -and
                $a.Arguments -match '-WindowStyle Hidden' -and
                $a.Arguments -match '-File "[^"]*Run-Pipeline\.ps1"' -and
                $a.WorkingDirectory -eq $script:ModuleRoot
            }
        }

        It 'logs on as S4U at the highest run level by default, as the domain-qualified user' {
            Mock Get-EbookConfig { New-TestConfig }
            Install-EbookScheduledTask
            Should -Invoke Register-ScheduledTask -Times 1 -Exactly -ParameterFilter {
                $Principal.LogonType -eq 'S4U' -and $Principal.RunLevel -eq 'Highest' -and
                $Principal.UserId -eq "$env:USERDOMAIN\$env:USERNAME"
            }
        }

        It 'logs on as Interactive when scheduler.logon_type says so' {
            Mock Get-EbookConfig { New-TestConfig @{ logon_type = 'Interactive' } }
            Install-EbookScheduledTask
            Should -Invoke Register-ScheduledTask -Times 1 -Exactly -ParameterFilter { $Principal.LogonType -eq 'Interactive' }
        }

        It 'refuses a logon_type that is neither S4U nor Interactive and changes nothing' {
            Mock Get-EbookConfig { New-TestConfig @{ logon_type = 'Password' } }
            Install-EbookScheduledTask
            Should -Invoke Register-ScheduledTask -Times 0 -Exactly
            Should -Invoke Set-Content -Times 0 -Exactly
            ($script:Logs -join "`n") | Should -Match "\[ERROR\].*logon_type.*'Password'"
        }

        It 'refuses to register when PowerShell 7 cannot be found, and changes nothing' {
            Mock Get-EbookConfig { New-TestConfig }
            Mock Get-EbookPwshPath { $null }
            Install-EbookScheduledTask
            Should -Invoke Register-ScheduledTask -Times 0 -Exactly
            Should -Invoke Set-Content -Times 0 -Exactly
            ($script:Logs -join "`n") | Should -Match '\[ERROR\].*pwsh\.exe'
        }

        It 'leaves a task already in its folder alone without -Force' {
            Mock Get-EbookConfig { New-TestConfig }
            Mock Get-ScheduledTask { [pscustomobject]@{ TaskName = 'T' } } -ParameterFilter {
                $TaskPath -eq '\EbookAutomation\' -and $TaskName -eq 'T'
            }
            Install-EbookScheduledTask
            Should -Invoke Register-ScheduledTask -Times 0 -Exactly
            ($script:Logs -join "`n") | Should -Match '\[WARN\].*already exists'
        }

        It 'replaces the task in its folder with -Force' {
            Mock Get-EbookConfig { New-TestConfig }
            Mock Get-ScheduledTask { [pscustomobject]@{ TaskName = 'T' } } -ParameterFilter {
                $TaskPath -eq '\EbookAutomation\' -and $TaskName -eq 'T'
            }
            Install-EbookScheduledTask -Force
            Should -Invoke Unregister-ScheduledTask -Times 1 -Exactly -ParameterFilter {
                $TaskPath -eq '\EbookAutomation\' -and $TaskName -eq 'T'
            }
            Should -Invoke Register-ScheduledTask -Times 1 -Exactly
        }

        It 'says to run as Administrator when access is denied' {
            Mock Get-EbookConfig { New-TestConfig }
            Mock Register-ScheduledTask {
                throw [System.Management.Automation.ErrorRecord]::new(
                    [Exception]::new('Access is denied.'), 'HRESULT 0x80070005,Register-ScheduledTask', 'PermissionDenied', $null)
            }
            Install-EbookScheduledTask
            $log = $script:Logs -join "`n"
            $log | Should -Match '\[ERROR\] Failed to register scheduled task.*Access is denied'
            $log | Should -Match '\[ERROR\].*Administrator'
        }

        It 'reports a name already taken as such, not as missing rights' {
            Mock Get-EbookConfig { New-TestConfig @{ task_path = '\'; task_name = 'EbookAutomation' } }
            Mock Register-ScheduledTask {
                throw [System.Management.Automation.ErrorRecord]::new(
                    [Exception]::new('Cannot create a file when that file already exists.'),
                    'HRESULT 0x800700b7,Register-ScheduledTask', 'NotSpecified', $null)
            }
            Install-EbookScheduledTask
            $log = $script:Logs -join "`n"
            $log | Should -Match "folder or a task named 'EbookAutomation'"
            $log | Should -Not -Match 'Administrator'
        }
    }
}

Describe 'Uninstall-EbookScheduledTask and Get-EbookTaskStatus' {
    InModuleScope EbookAutomation {
        BeforeEach {
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            Mock Get-EbookConfig { [pscustomobject]@{ scheduler = [pscustomobject]@{ interval_minutes = 15 } } }
            Mock Unregister-ScheduledTask { }
        }

        It 'removes the task from its folder' {
            Mock Get-ScheduledTask { [pscustomobject]@{ TaskName = 'EbookAutomation-Pipeline' } } -ParameterFilter {
                $TaskPath -eq '\EbookAutomation\' -and $TaskName -eq 'EbookAutomation-Pipeline'
            }
            Uninstall-EbookScheduledTask
            Should -Invoke Unregister-ScheduledTask -Times 1 -Exactly -ParameterFilter {
                $TaskPath -eq '\EbookAutomation\' -and $TaskName -eq 'EbookAutomation-Pipeline'
            }
        }

        It 'says when there is no task to remove' {
            Mock Get-ScheduledTask { $null }
            Uninstall-EbookScheduledTask
            Should -Invoke Unregister-ScheduledTask -Times 0 -Exactly
            ($script:Logs -join "`n") | Should -Match '\[WARN\].*not found'
        }

        It 'reads the status of the task in its folder' {
            Mock Get-ScheduledTask {
                [pscustomobject]@{ TaskName = 'EbookAutomation-Pipeline'; State = 'Ready'
                    Principal = [pscustomobject]@{ LogonType = 'S4U' } }
            } -ParameterFilter { $TaskPath -eq '\EbookAutomation\' -and $TaskName -eq 'EbookAutomation-Pipeline' }
            Mock Get-ScheduledTaskInfo { [pscustomobject]@{ LastRunTime = $null; LastTaskResult = 0; NextRunTime = $null } } -ParameterFilter {
                $TaskPath -eq '\EbookAutomation\' -and $TaskName -eq 'EbookAutomation-Pipeline'
            }
            Mock Format-List { $InputObject }
            $s = Get-EbookTaskStatus
            Should -Invoke Get-ScheduledTaskInfo -Times 1 -Exactly
            $s.TaskPath | Should -Be '\EbookAutomation\'
            $s.TaskName | Should -Be 'EbookAutomation-Pipeline'
            $s.LogonType | Should -Be 'S4U'
        }
    }
}

Describe 'Module manifest' {
    It 'asks for PowerShell 7, which the module needs (?? and three-argument Join-Path)' {
        $psd1 = Import-PowerShellDataFile (Join-Path $PSScriptRoot '..\module\EbookAutomation.psd1')
        [version]$psd1.PowerShellVersion | Should -BeGreaterOrEqual ([version]'7.0')
    }
}
