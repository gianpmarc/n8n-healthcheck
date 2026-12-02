# Shorter steps on the guided page: design

Status: approved by the owner on 2026-12-02.

Target version: 0.7.1.

## Intent, and why

The guided page of 0.7.0 works, and three of its steps ask too much scrolling or reading
of the person who runs the tool. A review of the page on 2026-12-02, at 1280 px:

- Step 5 ("Review what you share") is about 14,500 px tall, with 107 boxes, and its
  "Continue" is at the bottom. At 375 px it is about 25,000 px.
- Step 4 ("Run and report") is about 4,300 px tall with a report on screen, and its
  "Continue" is at the bottom.
- Step 1 states where the tool connects in one paragraph of eight lines that also holds
  redirects, the proxy, `psql`, `kubectl` and the resolver. It is the first screen and the
  one that has to earn trust.

An operator who has nothing to withhold should get from the report to the file in a few
actions, and an operator who wants to check every entry must still be able to. The owner
also presents the page live on 2026-12-09 and has about six minutes for it.

## Goals

1. Step 5 fits in one or two screens on arrival, and every entry of the file is still one
   action away.
2. Step 4 can be left without scrolling through the report.
3. Step 1 says where the tool connects in two lines, and the detail it gives today is
   still on the page.

## Non-goals

- No change to the server, the rules, the findings, the scores, the report, the
  collectors, the command line or the profile format.
- No change to which entries exist, which can be withheld, or what the file contains.
- No change to the logic of the steps: which step opens when, the browser history, the
  stale-report rule, the choices kept across runs.
- No change to steps 2, 3 and 6, to "Open a profile" or to the call sheet.
- Not in this piece (seen in the same review, left for later): the three explanatory
  paragraphs of step 3, the "data sources read" counter, the dashed outline of a step's
  heading after a click, the width of the text column, the summary card in the light
  theme.

## Anti-goals

The piece has failed, even if it works, if:

- an entry that goes into the file can no longer be seen or withheld before the download;
- a closed section hides something the operator has to act on (a field in error, the
  notice of entries that are new in a run and not withheld);
- any text of step 1 now says less than the code does, or a statement loses the test that
  holds it;
- the page stops working with a keyboard, with a screen reader, or at 375 px;
- the downloaded file differs from the one 0.7.0 makes from the same run and the same
  choices.

## Constraints

- The page is plain HTML, CSS and JavaScript: no build step, no dependency, no external
  request. Only `n8n_healthcheck/web/static/index.html`, `app.js`, `app.css` and the
  page's tests change, plus the version number.
- The existing tokens, components and states of the page are reused. The findings of the
  report already open and close; a collapsible section should look and behave like one of
  the family.
- The zero-leak tests are never weakened. No instance value in any new text: a section's
  summary holds counts and fixed words only.
- The page stores nothing in the browser. Whether a section is open is not remembered
  across a reload.
- Tests: `python3 -m unittest discover -s tests` (Node is needed for the page tests).

## Approaches considered

- **A. Native collapsible sections, all closed (chosen by the owner).** Step 5 becomes a
  short stack of `<details>` sections with a count in each summary; step 4 repeats its
  navigation under the summary card; step 1 moves its connection detail into a closed
  section. It is what the owner described ("menus I open when needed"), and `<details>`
  brings keyboard and screen-reader behaviour with no new code. Cost: the layout of step
  5 changes, so the page tests that pin it are updated and the rule on withheld entries
  across runs is checked again.
- **B. Only the navigation repeated at the top, no collapsing.** Smallest change. Step 5
  stays 14,500 px, and an operator who continues from the top sees not even the counts.
  It does not do what was asked.
- **C. Step 5 split into sub-steps (5a to 5d).** Short screens, but four more forced
  actions for an operator with nothing to withhold, a step indicator to rethink, and a
  change to the step and history logic that three reviews have just settled.

## Decisions made by the owner

1. Sections that open when needed and close again, for the long parts of step 5.
2. On arrival at step 5 every section is closed, except a section that holds something
   required to fill in. Today none does (every question is optional and the reason has a
   default), so today all are closed. The rule stands for later.
3. In step 4 the report stays open as it is, and "Back" and "Continue" appear also under
   the summary card.
4. In step 1 the connection detail goes into a closed section on the page. It is not
   removed from the page.
5. Approach A.

## The changes

### Step 5. Review what you share

Always visible, in this order, outside any collapsible section:

- the heading and the lead;
- "How much this run decided", as today;
- "What goes in the file" with what it never contains, as today;
- the two notices when they apply: "Kept from your previous run" and "New in this run and
  not withheld";
- "Why this profile is taken" and the reference;
- the note "Every row is its own entry" (withholding a fact does not withhold a setting
  or a check that says something similar), which applies to every section below it;
- "Back" and "Continue", a first time, above the sections;
- the collapsible sections;
- "Back", "Continue" and the summary line next to them, at the bottom, as today.

The navigation is there twice, as in step 4, so that an opened section does not push
"Continue" out of reach again. Both pairs do the same.

Collapsible, closed on arrival, each a `<details>` whose `<summary>` holds the section's
name and a count that is true at that moment:

| Section | The summary says |
|---|---|
| A few questions | how many of the questions are answered, for example "0 of 15 answered" |
| Always in the file (the run details and the sources; today's name of this part) | how many sources were read |
| Facts | how many are written and how many withheld |
| Settings | how many are written and how many withheld |
| Check outcome | how many checks, how many withheld, or that the whole outcome is withheld |

The count in a summary changes as the operator answers or withholds, without the section
having to be open. The "Withhold all" and "Withhold none" buttons of a group stay inside
its section.

A section opens by itself in these cases, and the operator can close it again:

- it holds a field in error when "Continue" is pressed: the section opens and the focus
  goes to that field. No section holds such a field today (the only field of the step
  that can be in error is the reference, which is outside the sections), so this is a
  rule for later and needs no test now;
- it holds an entry named in the "New in this run and not withheld" notice: the sections
  that hold those entries are open on arrival at the step;
- (the owner's rule) it holds something required and not yet filled in. No case today.

The questions keep today's two cases: when the server sends no question the section is
not shown; when the tool measured every one of them the section is shown, its summary
says that there is nothing to ask, and it holds today's line saying so.

**Amendment of 2026-12-02, approved by the owner the same day.** The builder measured
step 5 on arrival at 1280 px at 1,680 px, over the 1,600 px of "Done means": the blocks
this section keeps always visible take about 1,326 px before the first "Back" and
"Continue" and the five sections. The owner chose to close one more part. In "How much
this run decided" the sentence "This run decided N of 24 checks." stays always visible,
and so does the line that says how many checks the operator withheld, which is about the
file. The list of what the other checks need, the note that its numbers do not add up
and the button "Back to step 3 to add a source" go into a sixth collapsible section,
"What the others need", closed on arrival like the others, whose summary says how many
checks were not decided. When every check is decided the section is not shown. The line
above that says "How much this run decided" stays "as today" is replaced by this.

### Step 4. Run and report

When a report is on screen and the step can be left, "Back" and "Continue" appear under
the summary card (the block with the status, the counts and "Fix this first"), in
addition to the ones at the bottom. Both pairs do the same and follow today's rule for
the bottom pair: "Back" is always there; "Continue" is hidden while the report is the one
of an earlier run or the run gave no profile, and disabled during a run. The report
itself is unchanged.

### Step 1. What this tool does

The second assurance becomes:

> **It runs here and contacts only what you point it at.** It contacts the n8n URL, the
> database, Redis, and the cluster of the kubectl context you choose. The report and the
> file are sent nowhere.

The middle sentence is today's, word for word: `tests/test_claims.py` pins it.

Directly under the list of the three assurances, a closed `<details>` with the summary
"How it connects, in detail" holds the rest of today's text, word for word (the tests pin these sentences too,
including the one on a credential helper):
that the check runs on the machine where n8n-healthcheck was started; that a redirect
the n8n URL answers with is followed and those requests use this machine's proxy
settings; that the API key goes to that URL only, never to another host or through a
proxy; what the tool does not control (`psql` and `kubectl` connect and sign in as their
own configuration says, names are looked up by this machine's resolver).

Nothing else in step 1 changes. `docs/what-it-does.md` is not changed by this piece
unless a sentence of it quotes the page's old wording.

## My calls (marked, not decided by the owner)

- The count in each summary, and which blocks stay outside the sections, among them the
  note "Every row is its own entry".
- Step 5 has its navigation twice, above and below the sections, like step 4.
- The visible line of step 1 keeps today's sentence on what is contacted, so that no test
  changes; the owner saw a shorter wording in conversation.
- A section opens by itself for entries new in a run (and, later, for a field in error).
- Whether a section is open is not kept across a new run or a reload: arrival at the step
  closes them again, apart from the cases above.
- The repeated navigation of step 4 sits under the summary card, not in a bar fixed to
  the screen: a fixed bar covers content at 375 px and can hide the focused element.
- The detail of step 1 keeps today's sentences unchanged; no statement is dropped.
- Version 0.7.1: a change to the page only, no new capability.

## Left to the builder

- The look of a collapsible section, within the page's visual language, and the exact
  English of the summaries, kept plain and true of the counts.
- How the sections are produced (the body of step 5 is rendered by `app.js`).
- Whether "Open a profile" (the read-only view of a file) uses the same sections. It may,
  if that comes for free; it is not required, and the call sheet is not touched.
- The tests: the sections closed on arrival; the counts in the summaries after answering
  and withholding; a section opening for new entries; the
  navigation of step 4 in each state of the report; the text of step 1 still present in
  the page; the page tests that pin the old layout updated to the new one.

## Done means

- All tests pass. With the same run and the same choices, the downloaded file is
  identical to the one 0.7.0 makes (apart from `tool_version` and the time).
- At 1280 px, on arrival, step 5 is no taller than two screens (1,600 px) and step 1 no
  taller than today.
- With a keyboard only and at 375 px: every section of step 5 can be opened and closed,
  an entry inside can be withheld and its count changes in the summary, and the file
  downloads; no horizontal scrolling at any step.
- Step 4 can be left from under the summary card, and cannot when the report is stale.
- Every statement step 1 made in 0.7.0 is still in the page, and `tests/test_claims.py`
  passes with no assertion weakened.
- The builder looked at the page in a browser, with screenshots of steps 1, 4 and 5 in
  both themes at 1280 px and 375 px, and says what was not verified.
