#Requires -Version 7.0
<#
.SYNOPSIS
    Stripe end-to-end verification: signed webhook -> success page (EB-273).

.DESCRIPTION
    Runs the gold-standard manual verification for the Stripe checkout chain
    against a locally-running FastAPI app. Use this:
      - Before a production deploy that touches checkout.py, webhook.py, or
        payment.py
      - When the audit-driven pytest in tests/test_web_payment_e2e.py passes but
        you suspect a real-world delivery issue
      - To re-baseline what a successful Stripe -> app handshake looks like in
        logs (helpful when triaging customer reports of "I paid but no tokens")

    The pytest equivalent (tests/test_web_payment_e2e.py) covers the same chain
    in CI with no external dependencies. This script catches what pytest can't:
    the real Stripe CLI -> Stripe edge -> webhook forwarding -> your app handshake.

.PARAMETER AppUrl
    Base URL of the locally-running FastAPI app. Defaults to http://localhost:8000.

.PARAMETER Pack
    Which credit pack to simulate. One of: starter, standard, power.
    Defaults to starter (3 tokens).

.PARAMETER SkipInstallCheck
    Skip the Stripe CLI install/auth check. Useful if you have already
    bootstrapped the CLI and don't want the version sniff overhead.

.PARAMETER TimeoutSeconds
    How long to wait for the Stripe CLI to connect, and then again for the
    event to reach the app. Defaults to 30.

.EXAMPLE
    pwsh tools/verify_stripe_e2e.ps1
    # Default: starter pack, localhost:8000.

.EXAMPLE
    pwsh tools/verify_stripe_e2e.ps1 -Pack standard -AppUrl https://staging.leafbind.io
    # Verify staging deployment with a standard (10-token) pack.

.NOTES
    EB-273, EB-492. Companion to tests/test_web_payment_e2e.py. See
    web_service/docs/stripe-verification.md.

    Exit codes: 0 when the app answered checkout.session.completed with 200,
    1 when any step failed.

    Prerequisites:
      - Stripe CLI installed (winget install Stripe.StripeCLI)
      - `stripe login` completed at least once (auth token is cached)
      - FastAPI app running locally OR network access to AppUrl
      - For local: STRIPE_WEBHOOK_SECRET in the app's env must match what
        `stripe listen` reports when it starts forwarding
#>

[CmdletBinding()]
param(
    [string]$AppUrl = "http://localhost:8000",
    [ValidateSet("starter", "standard", "power")]
    [string]$Pack = "starter",
    [switch]$SkipInstallCheck,
    [ValidateRange(1, 600)]
    [int]$TimeoutSeconds = 30
)

$ErrorActionPreference = "Stop"
$script:Failures = 0

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "===> $Message" -ForegroundColor Cyan
}

function Write-Ok {
    param([string]$Message)
    Write-Host "  [OK] $Message" -ForegroundColor Green
}

function Write-Fail {
    param([string]$Message)
    Write-Host "  [FAIL] $Message" -ForegroundColor Red
    $script:Failures++
}

function Test-CommandAvailable {
    param([string]$Name)
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    return ($null -ne $cmd)
}

function Wait-ListenerOutput {
    # Watch one of the listener's output files. Returns the regex match, or
    # $null once the listener has ended or the time is up.
    param([string]$Path, [string]$Pattern, [System.Diagnostics.Process]$Process)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ($true) {
        $lastLook = $Process.HasExited -or (Get-Date) -ge $deadline
        $found = [regex]::Match("$(Get-Content -LiteralPath $Path -Raw)", $Pattern)
        if ($found.Success) { return $found }
        if ($lastLook) { return $null }
        Start-Sleep -Milliseconds 200
    }
}

function Write-ListenerOutput {
    # Show what the listener printed, without the signing secret.
    param([string[]]$Path)
    Write-Host "  Listener output:" -ForegroundColor Gray
    foreach ($file in $Path) {
        $text = "$(Get-Content -LiteralPath $file -Raw)" -replace 'whsec_[A-Za-z0-9]+', 'whsec_...'
        if ($text.Trim()) { Write-Host $text.TrimEnd() -ForegroundColor Gray }
    }
}

# ---------------------------------------------------------------------------
# Step 1: Tooling check
# ---------------------------------------------------------------------------

if (-not $SkipInstallCheck) {
    Write-Step "Checking prerequisites"

    if (-not (Test-CommandAvailable "stripe")) {
        Write-Fail "Stripe CLI not found on PATH."
        Write-Host "  Install with: winget install Stripe.StripeCLI" -ForegroundColor Yellow
        Write-Host "  Then run: stripe login" -ForegroundColor Yellow
        exit 1
    }
    $version = (stripe --version 2>&1) -join " "
    Write-Ok "Stripe CLI: $version"

    # `stripe config --list` prints the saved profile. Without a login it prints
    # nothing and still exits 0, so look for a saved key. Never show the output.
    $savedProfile = stripe config --list 2>&1 | Out-String
    if (-not $env:STRIPE_API_KEY -and $savedProfile -notmatch '_mode_api_key\s*=') {
        Write-Fail "Stripe CLI not authenticated."
        Write-Host "  Run: stripe login" -ForegroundColor Yellow
        exit 1
    }
    Write-Ok "Stripe CLI authenticated"
}

# ---------------------------------------------------------------------------
# Step 2: App reachability
# ---------------------------------------------------------------------------

Write-Step "Checking app reachability: $AppUrl"

try {
    # /health, /healthz, /status -- try whichever the app exposes; fall back to /.
    $healthProbe = $null
    foreach ($path in @("/health", "/healthz", "/status", "/")) {
        try {
            $healthProbe = Invoke-WebRequest -Uri "$AppUrl$path" -Method GET -UseBasicParsing -TimeoutSec 5
            if ($healthProbe.StatusCode -eq 200 -or $healthProbe.StatusCode -eq 422) {
                Write-Ok "App responding at $path ($($healthProbe.StatusCode))"
                break
            }
        } catch {
            # Try next path
        }
    }
    if (-not $healthProbe) {
        Write-Fail "App not reachable at $AppUrl. Is the FastAPI server running?"
        Write-Host "  Start with: cd web_service; uvicorn main:app --reload" -ForegroundColor Yellow
        exit 1
    }
} catch {
    Write-Fail "App unreachable: $($_.Exception.Message)"
    exit 1
}

# ---------------------------------------------------------------------------
# Step 3: Set up the webhook listener
# ---------------------------------------------------------------------------

Write-Step "Starting 'stripe listen --forward-to $AppUrl/stripe/webhook'"
Write-Host "  This subprocess forwards real Stripe events to your local app." -ForegroundColor Gray
Write-Host "  The webhook signing secret it prints MUST match your app's STRIPE_WEBHOOK_SECRET." -ForegroundColor Gray

$listenOut = (New-TemporaryFile).FullName   # one line per event and per answer from the app
$listenErr = (New-TemporaryFile).FullName   # connection messages, with the signing secret
$listenProc = $null

try {
    # --events: the trigger also creates a product, a price and a payment. A 200
    # for one of those events says nothing about the checkout event.
    $listenProc = Start-Process -FilePath "stripe" `
        -ArgumentList "listen", "--events", "checkout.session.completed", "--forward-to", "$AppUrl/stripe/webhook" `
        -RedirectStandardOutput $listenOut `
        -RedirectStandardError $listenErr `
        -PassThru -NoNewWindow

    $ready = Wait-ListenerOutput -Path $listenErr -Process $listenProc `
        -Pattern 'Ready!.*(?<secret>whsec_[A-Za-z0-9]{6,})'
    if (-not $ready) {
        Write-Fail "stripe listen did not get ready."
        Write-ListenerOutput $listenOut, $listenErr
    } else {
        Write-Ok "Webhook signing secret from CLI: $($ready.Groups['secret'].Value.Substring(0, 12))..."
        Write-Host "  If your app's STRIPE_WEBHOOK_SECRET differs, the webhook POSTs will 400." -ForegroundColor Yellow

        # -------------------------------------------------------------------
        # Step 4: Trigger checkout.session.completed
        # -------------------------------------------------------------------

        Write-Step "Triggering checkout.session.completed (pack=$Pack)"

        # Stripe trigger uses fixture data; we override the pack via metadata.
        # `--override` syntax: `--override resource:path=value`.
        $triggerOutput = stripe trigger "checkout.session.completed" `
            --override "checkout_session:metadata.pack=$Pack" 2>&1 | Out-String

        Write-Host $triggerOutput -ForegroundColor Gray

        if ($triggerOutput -notmatch "Trigger succeeded") {
            Write-Fail "stripe trigger did not report success. Output above."
        } else {
            Write-Ok "stripe trigger fired"

            # ---------------------------------------------------------------
            # Step 5: Check the listener forwarded the event
            # ---------------------------------------------------------------

            # The CLI prints "<--  [200] POST http://localhost:8000/stripe/webhook [evt_...]",
            # or "[ERROR] Failed to POST: ..." when it cannot reach the app.
            $delivery = Wait-ListenerOutput -Path $listenOut -Process $listenProc `
                -Pattern '\[(?<status>\d{3})\] POST \S+/stripe/webhook|\[ERROR\] Failed to POST'
            if ($delivery -and $delivery.Groups['status'].Value -eq '200') {
                Write-Ok "Webhook forwarded to $AppUrl/stripe/webhook -> 200"
            } else {
                if (-not $delivery) {
                    Write-Fail "No webhook delivery detected in listener output."
                } elseif ($delivery.Groups['status'].Success) {
                    Write-Fail "Webhook forwarded but app returned HTTP $($delivery.Groups['status'].Value). Check app logs."
                } else {
                    Write-Fail "The listener could not reach the app."
                }
                Write-ListenerOutput $listenOut, $listenErr
            }
        }
    }
} finally {
    # -----------------------------------------------------------------------
    # Step 6: Clean up the listener
    # -----------------------------------------------------------------------

    Write-Step "Stopping stripe listen"

    # The whole process tree: a scoop shim starts the real CLI as a child.
    if ($listenProc -and -not $listenProc.HasExited) {
        $listenProc.Kill($true)
        $null = $listenProc.WaitForExit(5000)
    }
    Remove-Item -LiteralPath $listenOut, $listenErr -ErrorAction SilentlyContinue
    Write-Ok "Listener stopped"
}

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

if ($script:Failures -gt 0) {
    Write-Step "FAILED: see [FAIL] above. The checkout chain is NOT verified."
    exit 1
}

Write-Step "Done"
Write-Host @"

What this verified:
  - Stripe CLI is installed and authenticated
  - The FastAPI app is reachable at $AppUrl
  - Stripe's edge can forward webhook events to /stripe/webhook
  - The app's signature validation accepts events signed by the CLI's secret
  - A checkout.session.completed event POST returned 200

What this did NOT verify (run pytest tests/test_web_payment_e2e.py):
  - The minted-token data path: webhook -> token_store.mint_tokens_if_absent
    -> get_tokens_for_session -> success page render
  - The success_url contract: checkout.py's literal string matches a real route

For the full chain (CLI + pytest contracts), run:
  py -3.12 -m pytest tests/test_web_payment_e2e.py -v
  pwsh tools/verify_stripe_e2e.ps1

"@
