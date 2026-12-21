#Requires -Modules Pester
# EB-422: the scheduled pipeline's time limit. A scan routed to whole-book OCR (EB-394) takes about 14 s a page on
# the Spark (11.8 s for the OCR over 1,806 production calls, about 2 s for the text check), so the fixed hour the
# task had would stop a 458-page book part way. The limit is now scheduler.time_limit_hours, 8 by default.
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

Describe 'Install-EbookScheduledTask' {
    InModuleScope EbookAutomation {
        BeforeEach {
            $script:Logs = [System.Collections.Generic.List[string]]::new()
            Mock Write-EbookLog { $lv = if ($Level) { $Level } else { 'INFO' }; $script:Logs.Add("[$lv] $Message") }
            # New-ScheduledTaskAction, -Trigger, -Principal and -SettingsSet only build CIM objects in memory and need no
            # rights, so they run for real: the test reads the settings object Task Scheduler would be handed.
            Mock Get-ScheduledTask { $null }
            Mock Set-Content { }
            Mock Register-ScheduledTask { }
            Mock Unregister-ScheduledTask { }
        }

        It 'registers the task with the configured time limit' {
            Mock Get-EbookConfig {
                [pscustomobject]@{ scheduler = [pscustomobject]@{
                    task_name = 'T'; interval_minutes = 15; run_on_login = $false; time_limit_hours = 10 } }
            }
            Install-EbookScheduledTask
            Should -Invoke Register-ScheduledTask -Times 1 -Exactly -ParameterFilter {
                $TaskName -eq 'T' -and $Settings.ExecutionTimeLimit -eq 'PT10H'
            }
            ($script:Logs -join "`n") | Should -Match "registered \(every 15 min, time limit 10 h\)"
        }

        It 'registers the task with 8 hours when the setting is missing, not the old hour' {
            Mock Get-EbookConfig {
                [pscustomobject]@{ scheduler = [pscustomobject]@{ task_name = 'T'; interval_minutes = 15; run_on_login = $false } }
            }
            Install-EbookScheduledTask
            Should -Invoke Register-ScheduledTask -Times 1 -Exactly -ParameterFilter { $Settings.ExecutionTimeLimit -eq 'PT8H' }
            ($script:Logs -join "`n") | Should -Match "time limit 8 h"
        }

        It 'writes the launcher only through the mocked Set-Content' {
            Mock Get-EbookConfig {
                [pscustomobject]@{ scheduler = [pscustomobject]@{ task_name = 'T'; interval_minutes = 15; run_on_login = $false } }
            }
            Install-EbookScheduledTask
            Should -Invoke Set-Content -Times 1 -Exactly -ParameterFilter { $Path -like '*Run-Pipeline.ps1' }
        }
    }
}
