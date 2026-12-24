---
title: "A page that hands a file back to a tool: test the page's own script, and let no save name a download"
date: 2026-12-23
last_updated: 2026-12-24
category: best-practices
module: cover_sheet, cover_sheet_page, the cover contact sheet (EB-496)
problem_type: best_practice
component: testing_framework
severity: medium
related_components: [tooling, development_workflow]
applies_when:
  - a tool writes a local HTML page, and the answers come back to the tool as a file the page downloads
  - a script in the page and a reader in Python must agree on one file format
  - a fault of the page shows only after several clicks in a row
  - a file: page has to be checked in a real browser from a session
  - a review asks whether a test would notice the fault it is named after
  - a check works out a history from the files it finds, and a new command writes a save that is in no file
tags: [generated-page, node, stand-in-page, downloads, unicode, headless-edge, guard-breaking, save-chain, eb-496]
---

# A page that hands a file back to a tool: test the page's own script, and let no save name a download

## Context

EB-496's contact sheet is a local page. `tools/cover_sheet.py build` writes `sheet.html`, Joe ticks covers on it, the
page downloads an answers file, and `take` reads that file back. No server stands between the two, so the page's script
and the Python reader have to agree on the file with nothing to check them at run time.

The first build tested the script that makes the answers file, and tested `take` on files written by hand. The review
found the faults in what lay between: the page's own code, which had no test, and three places where the page assumed
something about the world outside it. This document keeps the six practices that came out of it, and a seventh from
the day after.

## Guidance

### 1. Keep the file's format in one script text, run by the page and by the tests

`ANSWERS_JS` in `tools/cover_sheet_page.py` is plain script with no access to the page. The page embeds it. The tests in
`tests/test_cover_sheet_page.py` run the same text under Node on a table of awkward inputs and hand each result to
`check_answers`, the strict Python reader. A change to the format that reaches only one side fails a test.

A second copy of the format "for the tests" would not do this. It tests the copy.

### 2. Run the page's own code under Node, against a stand-in page

The script of the buttons (`_PAGE_JS`) holds the state: what counts as unsaved, what a save names, when a text shown on
the page is out of date. `tests/test_cover_sheet_page_script.py` runs it without a browser:

- The test takes the script out of a built `sheet.html` (`page_of(folder).code()`), never from a constant.
- A Node driver gives it a stand-in `document`, `window`, `URL`, `Blob`, `crypto` and `Date`, and runs it with
  `vm.runInNewContext`.
- The stand-in holds only what the page touches. An unknown element id or selector throws, so a page that begins to use
  something new fails loudly.
- Events go up to the document as in a browser (`bubble`), because the page listens there.
- A test is a list of steps (`tick`, `type`, `save`, `load`, `leave`, `clock`, ...). After each step the driver waits one
  turn (`setImmediate`), so that promises settle, and reads back everything the page shows.

The file holds twenty tests and needs only `node`. Its first run found a fault no reviewer had named: choosing a file to
load hid the answers text shown on the page, also when the file was then refused.

### 3. A save names only what the page knows to exist

A page saves by making a link with `download` and clicking it. The browser tells the page nothing afterwards. The user
can cancel the dialog, and the browser can block the download.

`take` accepts a save only when it goes back to every other save of the sheet. At first each save named the save before
it. Then this happened:

| Step | Before | Now |
|---|---|---|
| `take` records save T, and the page is written again from T | the page starts from T | the same |
| Joe saves A and cancels the dialog | A is nowhere | the same |
| Joe saves B | B names A | B names T |
| `take` | `not_based_on_last`: B goes back to nothing | B is taken |

The rule now: every save of one open page names what the page started from. That is nothing, the taken save, or a file
that was loaded into the page. The order of two saves of one page comes from a page id and the time of the save.

That time may not go back either, or a clock that is set back puts a later save before an earlier one:

```js
lastSaved = Math.max(Date.now(), lastSaved);
```

The page also says what it cannot know: "Check that the file is in your Downloads folder before you close this page."

### 4. Two languages that clean the same text must name the characters

The script cleaned a typed title with `trim()`. Python cleaned the same title with `strip()`. They differ:

| Character | JavaScript `trim()` | Python `strip()` |
|---|---|---|
| U+FEFF (byte order mark) | removed | kept |
| U+0085, U+001C to U+001F | kept | removed |

A title with U+FEFF at its end came out of the two sides differently, and the answers counted a correction that nobody
had typed. Now both sides remove U+FEFF by name before they trim (`cleanDetail`, `clean_detail`), as they already did
with control characters, and `check_answers` refuses a value that still holds one. The table of inputs both sides run
holds U+FEFF at the start, in the middle and at the end.

### 5. A `file:` page can be driven in headless Edge over its DevTools port

The Playwright plugin refuses `file:` addresses. Edge itself needs no package: Node 22 and later has `WebSocket` and
`fetch` built in.

```js
spawn(edge, ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, "about:blank"]);
const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();   // retry until it answers
const ws = new WebSocket(list.find((t) => t.type === "page").webSocketDebuggerUrl);
// then, as JSON messages { id, method, params }:
//   Browser.setDownloadBehavior { behavior: "allow", downloadPath }
//   Page.navigate { url }                      Runtime.evaluate { expression, awaitPromise: true }
//   Input.dispatchMouseEvent                   DOM.setFileInputFiles { files, nodeId }
//   Page.javascriptDialogOpening (event)  ->   Page.handleJavaScriptDialog { accept }
```

What to know:

- Send clicks as mouse events, not as `element.click()` in the page. The browser asks before leaving a page only after
  the user has acted on it.
- The question on leaving arrives as a dialog of type `beforeunload`; `confirm` arrives as its own type.
- Under `Browser.setDownloadBehavior`, a second download of the same name is written over the first, in a headless
  browser and in a window alike. A browser left to its own download handling numbers it (`name (1).json`; seen in a
  Chrome window whose profile was given a download folder). A tool that reads Downloads has to accept both.
- `DOM.setFileInputFiles` hands a file to the page without the file picker. The picker itself stays unchecked.
- Record `Runtime.exceptionThrown` and `Log.entryAdded`. A page that draws its pictures under a strict content policy
  fails there and nowhere else.

Use a sheet of invented rows. The driver was a scratch file and is not in the repository.

### 6. Break each guard once, and see its test fail

A test that passes says little until the code it guards has been broken under it. After the review, a script broke 18
guards, one at a time:

```python
for label, rel, old, new, files, select in CASES:
    raw = path.read_bytes()
    if plain.count(old) != 1:                      # the text to break must stand exactly once
        print("SETUP", label); bad += 1; continue  # a break that was not made is no pass
    try:
        path.write_bytes(broken)
        run = subprocess.run([sys.executable, "-m", "pytest", *files.split(), "-q", "-k", select], ...)
    finally:
        path.write_bytes(raw)                      # the same bytes back, line ends included
    bites = run.returncode == 1 and "failed" in tail
```

- Exit code 1 with "failed" is a bite. Code 2 (the file no longer loads) and code 5 (no test selected) are not.
- Each case names the tests that should fail, so a case takes seconds.
- Run it on a tree that nothing else is reading. A whole-suite run in the same folder would see the broken files.
- Afterwards `git status` must show no change.

All 18 failed their test. A test that passes for the wrong reason (see the first of the two below) shows up here as a
break that does not bite.

### 7. A check that walks files forgets a save that is in no file

Added 2026-12-24, with `take --by-rule`, which records a sheet without its page.

`take` accepts a save only when it goes back to every other save of the sheet. It found those saves as files: the
answers files in Downloads and the sheet's own `answers.json`. That held while every save was a download.
`take --by-rule` made the first save that is in no folder. It exists only as `answers.json`, and the next take writes
over it. After that the way back had a hole:

```text
S0  saved from the page, stays in Downloads
R1  by rule, started from S0      answers.json
R2  by rule, started from R1      answers.json, and R1 is gone
R3  by rule, started from R2  ->  refused: R2 names R1, nobody has R1, so S0 is never reached
```

The fix keeps the rule and adds memory. `take` lists every save it records in `saves.json`: its id, what it started
from, its page and its time. The walk may step through a listed save, and never has to reach one. So nothing that was
refused before is accepted now: a save that was overruled is on no list and still stands in the way.

- When a check works out a history from the files it finds, ask of each new writer where its output lives, and for
  how long.
- Give the memory the weakest part that mends the hole: a step on the way, not one more save that must be reached.
- Write the list in the same all-or-nothing step as the file it describes. A list that cannot be read is no list.

The first version passed its tests, and its guards failed a test when broken (practice 6). The one break that did not
bite found a dead branch, not the hole. Breaking guards shows that the tests hold the code that is there. It cannot
show a case nobody wrote down, here the command run three times after a save from the page. A reviewer who was given
the change and what it must do, and not the author's reasoning, traced that case at once. Ask for that read before
the pull request, and ask it for sequences: the same command twice, then the other one.

### Two smaller ones

- A stand-in that asserts inside code which catches every error proves nothing: the assertion is caught too. Let the
  stand-in record what it saw in a list, and assert after the call returns.
- Twelve reviewers were briefed by one file (`BRIEF.md`: the aim, the files, the rules, and the git command that shows
  the change), not by the change pasted into twelve prompts. The rules of the work reach every reviewer in the same
  words, and a rule added later reaches all of them.

## Why This Matters

Each fault here was invisible to the tests that existed, and each would have cost Joe a pass over the sheet. A save that
`take` refuses after a cancelled dialog, on a page that shows nothing wrong, looks like lost work. A correction nobody
typed puts a wrong title into the counts that size the next stage.

The page's code was the largest piece without a test because it seemed to need a browser. It does not. A stand-in page
of about 170 lines covers what the buttons do, and the browser check then has only the browser's own behaviour left to
show: downloads, dialogs, the content policy.

## When to Apply

- A tool writes a page that a person fills in, and reads the result back from a file.
- A page's script keeps state across clicks: unsaved changes, what was loaded, what a text on the page was made from.
- A design needs the page to know that something outside it happened. It cannot know; name only what it was given.
- The same cleaning rule is written in two languages.
- A fix round ends, and the question is whether the new tests would catch the faults coming back.

## Examples

The test that guards the save rule, as a list of steps on one open page:

```python
def test_a_save_after_a_cancelled_download_is_still_taken(capfd, play, folder, work, downloads):
    # the page is written from taken answers; the first save never reaches Downloads; the second is taken
```

The guard it protects, broken for one run:

```python
("ghost based_on", PAGE,
 '    savedState = state();\n    message.textContent = "Saved as "',
 '    basedOn = answers.save_id;\n    savedState = state();\n    message.textContent = "Saved as "',
 "tests/test_cover_sheet_page_script.py", "cancelled_download or go_back_to"),
```

With that one line back in, the test fails. Without it, the test passes.

## Related

- Plan: `docs/plans/2026-12-23-002-feat-eb496-cover-contact-sheet-plan.md` (Units 1 to 4, and the note "After the
  review")
- `CLAUDE.md`, section "Cover contact sheet (EB-496, stage 1)"
- Code: `tools/cover_sheet_page.py` (`ANSWERS_JS`, `_PAGE_JS`), `tools/cover_sheet.py` (`_goes_back_to_all`),
  `tools/book_own_cover.py` (`clean_detail`)
- Tests: `tests/test_cover_sheet_page.py`, `tests/test_cover_sheet_page_script.py`, `tests/test_cover_sheet_answers.py`
- `docs/solutions/best-practices/measurement-harness-null-equals-null-false-agreement-2026-12-12.md`: another check
  that passed for the wrong reason
- `docs/solutions/best-practices/schema-validator-playwright-headless-quirk-2026-05-14.md`: another limit of a
  headless browser
