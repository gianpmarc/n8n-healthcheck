"""The profile in the web page: what the browser does to it must still be a valid profile.

The page (n8n_healthcheck/web/static/app.js) blanks withheld entries and adds the reason
and the reference; it never computes a fact. There is no JavaScript test runner in this
project, so the page's own code is checked in two ways:

- PageSourceTest reads app.js as text. It always runs. It pins the constants, the few
  lines that blank an entry, the reference rules and the wiring between the controls
  and those lines, so that a change to any of them has to be made here as well.
- PageCodeTest runs the part of app.js between "profile-core:start" and
  "profile-core:end" under Node.js and compares what it returns with profile.py.
- PageBehaviourTest runs the whole of app.js under Node.js against a stand-in for the
  browser's document (tests/page_harness.js), presses its controls and reads what it
  shows and saves.

The last two are skipped where Node.js is not installed; the skip message says what is
then unchecked. Both run the page twice where they can: with JSON.rawJSON, which keeps
numbers as they were written, and with it removed, as an older browser has it.
"""

import copy
import dataclasses
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock

import test_debug_info as pasted  # the synthetic debug information and its marker; imported as a module so its tests run once
from n8n_healthcheck import cli, debug_info, profile, questions, report
from n8n_healthcheck.models import Finding, Snapshot
from n8n_healthcheck.web import server as web

APP_JS = (web.STATIC_DIR / "app.js").read_text(encoding="utf-8")
INDEX_HTML = (web.STATIC_DIR / "index.html").read_text(encoding="utf-8")
CORE = re.search(r"// profile-core:start\n(.*?)// profile-core:end", APP_JS, re.S).group(1)
HAS = re.search(r"\n  const has = .*?;\n", APP_JS).group(0)  # the one helper the core takes from outside
HARNESS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "page_harness.js")
NODE = shutil.which("node")
NODE_ENV = {"PATH": os.environ.get("PATH", "")}
# Whether this Node.js can keep a number as the text it was written in (Node.js 22 and later).
EXACT = bool(NODE) and subprocess.run(
    [NODE, "-p", "typeof JSON.rawJSON"], capture_output=True, text=True, env=NODE_ENV, timeout=30
).stdout.strip() == "function"
NO_NODE = (
    "Node.js is not installed, so the page's own code was NOT run. Unchecked on this machine: that the page "
    "refuses every file profile.validate refuses and no other; that the file it saves is the one profile.py "
    "writes, with answers and without; that the question sheet it copies is the one profile.render_questions "
    "prints; that its controls do what they say (answer, withhold, withhold all, download, open, copy, a new "
    "run). Checked as text all the same (PageSourceTest): the constants, the lines that blank an entry, the "
    "reference rules, the lines that wire the controls."
)
needs_exact = unittest.skipUnless(
    EXACT,
    "this Node.js has no JSON.rawJSON (it came with Node.js 22), so the path that keeps numbers as written was "
    "NOT run: 0.0 saved as 0.0, 1.0 refused as a whole number. The path without it was run.",
)
LONE = chr(0xD83D)  # half of a surrogate pair

CONTAINER = {
    "name": "n8n",
    "image": "n8nio/n8n:2.40.1",
    "command": [],
    "env": {"EXECUTIONS_MODE": "queue", "N8N_HOST": "n8n.example.com"},
    "requests": {"cpu": "200m", "memory": "512Mi"},
    "limits": {"memory": "1Gi"},
    "liveness_probe": True,
    "readiness_probe": True,
    "env_complete": True,
}
SNAPSHOT = Snapshot(
    health={"healthz": True, "readiness": True},
    metrics={},
    env={"EXECUTIONS_MODE": "queue", "EXECUTIONS_DATA_PRUNE": "true", "WEBHOOK_URL": "https://n8n.example.com/"},
    # An oldest execution a few minutes old is the float 0.0, which JavaScript would write as 0.
    postgres={"version": "16.4", "execution_count": 2**60, "oldest_execution_age_days": 0.001, "max_connections": 100},
    redis={"version": "7.2.4", "waiting_jobs": 3, "active_jobs": 1, "failed_jobs": 0, "maxmemory_bytes": 0, "maxmemory_policy": "noeviction"},
    kubernetes={"deployments": [{"name": "main", "replicas": 2, "ready_replicas": 2, "containers": [CONTAINER]}]},
    n8n_version="2.40.1",
)
FINDING = Finding(
    rule_id="REL-002", area="reliability", severity="warning", title="A title", evidence="e", impact="i", recommendation="r"
)

# A fact, a setting of each scope and the check: every kind of entry the page can blank.
WITHHELD = ["n8n.version", "resources.main", "setting:instance:EXECUTIONS_MODE", "setting:main:N8N_HOST", "check"]
# The same on the page, where since 0.7.0 the n8n version has no box: another fact stands in for it.
PAGE_WITHHELD = ["executions.mode", *WITHHELD[1:]]

# References the page must store, or refuse, exactly as profile.check_reference does.
REFERENCES = [
    "",
    "upgrade to 2.50, change 1234",
    "  padded  ",
    chr(0xA0) + chr(0x2003) + "wide spaces" + chr(0x3000),
    "trailing next-line" + chr(0x85),
    chr(0xFEFF) + "byte-order mark is kept",
    "x" * 200,
    "x" * 201,
    " " + "x" * 200 + " ",
    chr(0x1F600) * 200,  # 200 characters, 400 UTF-16 units
    chr(0x1F600) * 201,
    "two\nlines",
    "a\ttab",
    "bell" + chr(7),
    "delete" + chr(0x7F),
    chr(0x1F) + "edge" + chr(0x1C),  # stripped by Python, so it is fine
]


def built():
    return profile.build_profile(SNAPSHOT, [FINDING], ("postgres",))


# The catalogue as GET /api/meta serves it: all the page knows of the questions.
CATALOGUE = web.meta()["questions"]
MULTI = "observability.tools"
# An answer to every operator question, in the shape profile.apply_answers takes.
EVERY_ANSWER = {
    q["id"]: [v for v, _ in q["values"]][2::-1] if q["kind"] == "multi" else q["values"][-1][0] for q in questions.OPERATOR
}


def bare():
    """A profile of a run that was given an env file and nothing else: nearly every fact is unknown."""
    return profile.build_profile(Snapshot(env={"EXECUTIONS_MODE": "queue"}), [], ())


def sheet_files():
    """(label, profile): the files the page's question sheet is compared with profile.render_questions on."""
    answered = profile.apply_answers(bare(), EVERY_ANSWER)[0]
    nothing_open = copy.deepcopy(answered)
    for fact in nothing_open["facts"]:
        if fact["provenance"] == "unknown":
            fact.update(value=1, provenance="measured", source="env")
    withheld = profile.apply_withholding(answered, ["n8n.version", "hosting.model", MULTI, "executions.mode"])
    older = bare()
    older["tool_version"] = "0.2.0"
    older["facts"] = [fact for fact in older["facts"] if fact["id"] in profile.FORMAT_1_FACT_IDS]
    text = "a|b <b>bold</b> [link](x) `code` back\\slash *star* _under_ # <script>alert(1)</script>"
    hostile = bare()
    hostile["created_at"] = text
    hostile["run"]["reference"] = text
    hostile["facts"][0]["detail"] = text
    hostile["facts"][3] = {**hostile["facts"][3], "provenance": "unknown", "value": None, "detail": " \ttab\nline\x00nul\x1f\x7f \u00a0\u2028\u200b\ufeff\u3000 wide \U0001F600 "}
    hostile["facts"][4]["detail"] = " \n\u200b "  # nothing is left of it: no colon after the id
    hostile["facts"].append({"id": text, "value": None, "provenance": "withheld", "source": None, "detail": ""})
    hostile["facts"].append({"id": "x\n|y", "value": None, "provenance": "withheld", "source": None, "detail": ""})
    hostile["facts"].append({"id": text + "2", "value": None, "provenance": "unknown", "source": None, "detail": text})  # no question: not on the sheet
    # Two entries with one id: the first counts, whichever it is.
    hostile["facts"].append({"id": "hosting.model", "value": "hybrid", "provenance": "declared", "source": None, "detail": ""})
    hostile["facts"].insert(0, {"id": "proxy.kind", "value": "nginx", "provenance": "declared", "source": None, "detail": ""})
    files = [
        ("nothing answered", bare()),
        ("everything answered", answered),
        ("nothing open", nothing_open),
        ("withheld facts", withheld),
        ("written by 0.2.0", older),
        ("Markdown and HTML in its text", hostile),
        ("measured by every source", built()),
    ]
    for _, data in files:
        profile.validate(data)
    return files


def js_constant(name):
    """The array or object literal assigned to a constant of app.js, as Python data."""
    match = re.search(rf"const {name} = (\[.*?\]|\{{.*?\}});", APP_JS, re.S)
    literal = re.sub(r",\s*([\]}])", r"\1", match.group(1))  # trailing commas
    literal = re.sub(r"([{,]\s*)(\w+): ", r'\1"\2": ', literal)  # bare keys
    return json.loads(literal)


def between_ids(first, second):
    """The part of index.html from the element with one id to the element with the other."""
    return INDEX_HTML[INDEX_HTML.index(f'id="{first}"') : INDEX_HTML.index(f'id="{second}"')]


def js_function(name):
    """The source of a function declared at the top level of app.js's wrapper."""
    return re.search(rf"\n  (?:async )?function {name}\(.*?\n  \}}\n", APP_JS, re.S).group(0)


class PageSourceTest(unittest.TestCase):
    """Always runs: the page's source, read as text."""

    # --- what the page knows about the format ---------------------------------------

    def test_constants_equal_profile_py(self):
        self.assertIn(f'const PROFILE_FORMAT = "{profile.FORMAT}";', APP_JS)
        self.assertIn(f"const PROFILE_VERSION = {profile.FORMAT_VERSION};", APP_JS)
        self.assertIn(f"const REFERENCE_MAX = {profile.REFERENCE_MAX};", APP_JS)
        self.assertEqual(set(js_constant("FORMAT_1_FACT_IDS")), set(profile.FORMAT_1_FACT_IDS))
        self.assertEqual(tuple(js_constant("PROFILE_REASONS")), profile.REASONS)
        self.assertEqual(tuple(js_constant("SOURCE_STATES")), profile.SOURCE_STATES)
        self.assertEqual(tuple(js_constant("PROVENANCES")), profile.PROVENANCES)
        self.assertEqual(tuple(js_constant("SETTING_STATES")), profile.SETTING_STATES)
        self.assertEqual(tuple(js_constant("PROFILE_SOURCES")), tuple(report.SECTIONS))

    def test_page_names_every_source_of_a_profile(self):
        # The six a file must hold, `debug_info`, which a profile lists from 0.4.0 on, and `api`, from 0.5.0 on.
        self.assertEqual(list(built()["sources"]), [*report.SECTIONS, "debug_info", "api"])
        for section in built()["sources"]:
            self.assertRegex(APP_JS, rf"\n    {section}: \{{ label: ")

    def test_the_debug_information_is_the_first_source_of_the_form(self):
        self.assertEqual(
            re.findall(r'<fieldset class="source" data-source="(\w+)">', INDEX_HTML),
            ["debug_info", "url", "env", "postgres", "redis", "kubernetes"],
        )
        self.assertEqual(web.meta()["sources"][0]["id"], "debug_info")
        hint = web.meta()["sources"][0]["hint"]
        for said in ("Help > About n8n > Debug information > Copy", "instance ids, host ids and the browser's user agent", "are not taken from it"):
            self.assertIn(said, hint)
        field = re.search(r'<textarea id="f-debug"[^>]*>', INDEX_HTML).group(0)
        # Labelled, tied to its error, and never sent to a spelling service or kept by the browser.
        for attribute in ('name="debug_info_text"', 'spellcheck="false"', 'autocomplete="off"', 'aria-describedby="e-debug"'):
            self.assertIn(attribute, field)
        self.assertIn('<label for="f-debug">', INDEX_HTML)
        self.assertIn('<p class="field__error" id="e-debug" hidden></p>', INDEX_HTML)
        self.assertIn(f"const MAX_DEBUG_INFO_BYTES = {debug_info.MAX_BYTES // 1024} * 1024;", APP_JS)

    # --- blanking: few enough lines to be checked as text ---------------------------

    def test_a_withheld_entry_is_left_with_what_apply_withholding_leaves(self):
        blanked = profile.apply_withholding(built(), WITHHELD)
        fact = next(f for f in blanked["facts"] if f["id"] == "n8n.version")
        setting = next(s for s in blanked["settings"] if profile.setting_id(s) == "setting:main:N8N_HOST")
        self.assertEqual(js_constant("WITHHELD_FACT"), {k: v for k, v in fact.items() if k != "id"})
        self.assertEqual(js_constant("WITHHELD_SETTING"), {k: v for k, v in setting.items() if k not in ("scope", "name")})
        self.assertEqual(js_constant("WITHHELD_CHECK"), blanked["check"])

    def test_blanking_is_these_lines_and_nothing_else(self):
        body = js_function("withholdEntries")
        for line in (
            "      ...profile,",
            "      run: { reason, reference: stripReference(reference) },",
            "      facts: profile.facts.map((fact) => (ids.has(fact.id) ? { ...fact, ...WITHHELD_FACT } : fact)),",
            "      settings: profile.settings.map((setting) => (ids.has(settingKey(setting)) ? { ...setting, ...WITHHELD_SETTING } : setting)),",
            '      check: ids.has("check") ? WITHHELD_CHECK : withholdChecks(profile.check, ids),',
        ):
            self.assertIn(line + "\n", body)
        # Signature, "return {", the five lines above, "};" and the closing brace.
        self.assertEqual(len(body.strip().splitlines()), 9)

    def test_a_setting_is_withheld_by_the_id_profile_py_gives_it(self):
        template = re.search(r"const settingKey = \(setting\) => `(.*?)`;", APP_JS).group(1)
        setting = {"scope": "main", "name": "N8N_HOST"}
        as_python = template.replace("${setting.scope}", "{scope}").replace("${setting.name}", "{name}")
        self.assertEqual(as_python.format(**setting), profile.setting_id(setting))
        # The id is spelled in that one place: the checkbox, the bulk button and the blanking all call it.
        self.assertEqual(APP_JS.count("setting:"), 1)

    def test_the_saved_text_is_spelled_like_to_json(self):
        self.assertIn("const profileText = (profile) => `${JSON.stringify(profile, null, 2)}\\n`;", CORE)

    # --- the reference: the same characters as profile.check_reference --------------

    def test_reference_is_stripped_of_what_python_strips(self):
        edges = re.search(r"const REFERENCE_EDGES = /\^\[(.*?)\]\+\|\[(.*?)\]\+\$/g;", APP_JS)
        self.assertEqual(edges.group(1), edges.group(2))
        stripped_by_page = re.compile(f"[{edges.group(1)}]")
        for code in range(sys.maxunicode + 1):
            if bool(stripped_by_page.fullmatch(chr(code))) != (chr(code).strip() == ""):
                self.fail(f"U+{code:04X} is stripped by only one of the page and Python")
        self.assertIn('const stripReference = (text) => text.replace(REFERENCE_EDGES, "");', APP_JS)

    def test_reference_is_refused_for_what_python_refuses(self):
        body = js_function("referenceProblem")
        self.assertIn("const length = [...reference].length;", body)  # characters, as len() counts them
        self.assertIn("if (length > REFERENCE_MAX) return", body)
        refused = re.search(r"if \(/\[(.*?)\]\|\\p\{Cs\}/u\.test\(reference\)\) return", body).group(1)
        refused_by_page = re.compile(f"[{refused}]")
        for code in range(0x3000):
            self.assertEqual(bool(refused_by_page.fullmatch(chr(code))), code < 32 or code == 127, hex(code))

    # --- wiring: the controls reach the lines above ---------------------------------

    def test_download_saves_the_blanked_profile_and_nothing_else(self):
        self.assertIn(
            'return withholdEntries(declareAnswers(report.profile, operatorQuestions(), answers), withheld, $("f-reason").value, $("f-reference").value);',
            js_function("currentProfile"),
        )
        body = js_function("downloadProfile")
        self.assertLess(body.index("if (!checkReference())"), body.index("const profile = currentProfile();"))
        self.assertIn("profileText(profile), \"download-status\");", body)
        # Nothing is saved before a run answered with a profile, which only a run with a debug information does.
        self.assertLess(body.index("if (!canOpen(6)) return;"), body.index("const profile = currentProfile();"))
        for other_source in ("report.profile", "JSON.stringify", "report.snapshot"):
            self.assertNotIn(other_source, body)
        self.assertEqual(APP_JS.count("downloadProfile()"), 2)  # its definition and the button of step 6

    def test_every_checkbox_carries_the_id_it_withholds(self):
        sections = js_function("profileSections")
        self.assertIn('el("input", { type: "checkbox", id, "data-withhold": key, checked: withheld.has(key) })', sections)
        self.assertIn("tick(`w-fact-${index}`, fact.id, ", sections)
        self.assertIn("tick(`w-setting-${index}`, settingKey(setting), ", sections)
        self.assertIn('"data-withhold": "check", checked: withheld.has("check")', sections)
        self.assertIn("tick(`w-check-${index}`, checkKey(entry), ", sections)
        self.assertEqual(sections.count("tick("), 3)
        handler = APP_JS[APP_JS.index('$("share-body").addEventListener("change"'):]
        handler = handler[: handler.index("\n  });\n")]
        for line in (
            "const key = event.target.dataset.withhold;",
            "if (event.target.checked) withheld.add(key);",
            "else withheld.delete(key);",
            "renderShare();",
        ):
            self.assertIn(line, handler)
        self.assertIn("report.profile.facts.map((fact) => fact.id)", APP_JS)
        self.assertIn("report.profile.settings.map(settingKey)", APP_JS)

    def test_a_new_run_keeps_the_choices_of_the_run_before(self):
        # Until 0.6.0 a new run cleared them (resetShare). A withheld entry coming back into the file
        # unnoticed is the failure to avoid, so nothing clears the choices any more but a reload.
        self.assertNotIn("resetShare", APP_JS)
        for cleared in ("withheld.clear()", "answers.clear()", '$("f-reference").value = ""'):
            self.assertNotIn(cleared, APP_JS)
        self.assertEqual(APP_JS.count('$("f-reason").value ='), 1)  # set once, when the page loads
        self.assertNotIn('$("f-reason").value =', js_function("renderReport") + js_function("renderShare") + js_function("submit"))
        self.assertEqual(next(iter(js_constant("PROFILE_REASONS"))), "baseline")
        report_body = js_function("renderReport")
        self.assertLess(report_body.index("renderCoverage(data.coverage);"), report_body.index("renderQuestions();"))
        self.assertLess(report_body.index("renderQuestions();"), report_body.index("renderShare();"))
        self.assertEqual(APP_JS.count("report = {"), 1)  # one place receives a run, and it renders the report
        self.assertRegex(js_function("submit"), r"report = \{ \.\.\.data, finishedAt: new Date\(\) \};\n    renderReport\(\);")
        # A question that is asked again shows the answer that was kept.
        self.assertIn("const kept = answers.get(question.id);", js_function("renderQuestions"))

    def test_the_n8n_version_has_no_box_and_no_button_withholds_it(self):
        self.assertIn(f'const ALWAYS_SHARED = "{profile.ALWAYS_SHARED}";', APP_JS)
        sections = js_function("profileSections")
        self.assertIn('fact.id === ALWAYS_SHARED\n          ? el("span", { class: "pdetail", id: "always-shared" }, "Always in the file")\n          : tick(`w-fact-${index}`, fact.id, ', sections)
        self.assertIn("report.profile.facts.map((fact) => fact.id).filter((id) => id !== ALWAYS_SHARED)", APP_JS)
        self.assertIn("if (!key || key === ALWAYS_SHARED) return;", APP_JS)
        # The checkbox and the bulk button, both behind the lines above; and carryChoices(), which adds only
        # entries with a box (entryIds() leaves the version out) that are new in a run.
        self.assertEqual(APP_JS.count("withheld.add("), 4)
        self.assertIn("...profile.facts.map((fact) => fact.id).filter((id) => id !== ALWAYS_SHARED),", js_function("entryIds"))
        self.assertIn("arrived = first ? [] : entryIds(profile).filter((id) => !known.has(id));", js_function("carryChoices"))

    def test_the_six_steps_and_what_each_needs(self):
        self.assertEqual(re.findall(r'<section id="step-(\d)" class="step" aria-labelledby="step-\d-title"( hidden)?>', INDEX_HTML), [("1", ""), *[(str(n), " hidden") for n in range(2, 7)]])
        names = re.findall(r'<h2 id="step-(\d)-title" tabindex="-1"><span class="step__count">Step (\d) of 6</span> ([^<]+?)(?: <span|</h2>)', INDEX_HTML)
        self.assertEqual(names, [(str(n), str(n), name) for n, name in enumerate(("What this tool does", "Debug information", "Other sources", "Run and report", "Review what you share", "Download and send"), 1)])
        # The list of steps names the same six, as buttons, with the current one marked.
        listed = re.findall(r'<li><button type="button" class="stepper__step" id="go-(\d)" data-step="\d"(?: disabled)?( aria-current="step")?>.*?<span class="stepper__label">([^<]+)</span></button></li>', INDEX_HTML)
        self.assertEqual([(number, name) for number, _, name in listed], [(number, name) for number, _, name in names])
        self.assertEqual([current for _, current, _ in listed], [' aria-current="step"', "", "", "", "", ""])
        self.assertIn('<nav class="stepper" aria-label="Steps">', INDEX_HTML)
        # The gate, in one function: 3 and 4 need the checked debug information, 5 and 6 the profile of a run.
        gate = js_function("canOpen")
        for line in (
            "if (!meta || running || checking) return false;",
            "if (n >= 5 && !(report && report.profile && reportCurrent())) return false;",
            "return n < 3 || debugChecked();",
        ):
            self.assertIn(line, gate)
        self.assertIn('const debugChecked = () => checked !== null && $("f-debug").value === checkedText;', APP_JS)
        self.assertEqual(APP_JS.count("checked = data;"), 1)  # set in one place: after the server accepted the text
        self.assertIn("if (n === step || !canOpen(n)) return false;", js_function("go"))
        # A step is shown with the focus on its heading.
        self.assertIn("$(`step-${n}-title`).focus({ preventScroll: true });", js_function("showStep"))
        self.assertIn('fieldset class="source" data-source="debug_info"', between_ids("step-2", "step-3"))
        self.assertIn('<span class="tag tag--partial">Required</span>', between_ids("step-2", "step-3"))
        self.assertIn('id="run-form"', between_ids("step-4", "step-5"))
        self.assertIn('id="view-report"', between_ids("step-4", "step-5"))
        self.assertIn('id="share-form"', between_ids("step-5", "step-6"))
        self.assertIn('id="profile-download"', between_ids("step-6", "view-profile"))
        # Step 3: one line under each of the five sources for what waits for it; the key adds numbers and no check.
        self.assertEqual(re.findall(r'<p class="source__gain" id="gain-(\w+)"></p>', between_ids("step-3", "step-4")), ["url", "env", "postgres", "redis", "kubernetes"])
        self.assertIn("Adds four usage numbers and no check:", between_ids("step-3", "step-4"))
        # Step 4 says where the report stays; step 2 says what happens to the ids of the text.
        self.assertIn("The report stays with you.</strong> It quotes raw values of your instance as evidence, unlike the file you share", between_ids("step-4", "step-5"))
        # Not "read and discarded" (review of 3148e1f): the parser takes the values it knows and nothing else.
        self.assertIn("The instance ids, the host ids and the browser's user agent in the text are not taken from it: nothing of them is kept, shown or written anywhere.", between_ids("step-2", "step-3"))
        self.assertNotIn("read and discarded", INDEX_HTML + web.meta()["sources"][0]["hint"])
        # "Open a profile" is a secondary entry of the first screen.
        self.assertIn('id="open-block"', between_ids("step-1", "step-2"))

    def test_step_six_says_how_the_file_travels_and_that_the_page_does_not_send_it(self):
        step = between_ids("step-6", "view-profile")
        self.assertIn("Send the file to the person who asked you for it, by e-mail or attached to your support ticket. This page does not send it.", step)
        for way in ("mailto:", "<a ", "<form", "action="):
            self.assertNotIn(way, step)

    def test_an_opened_file_is_shown_only_after_it_passed_the_check(self):
        body = js_function("openProfile")
        self.assertIn("data = parseExact(new TextDecoder(\"utf-8\", { fatal: true, ignoreBOM: true })", body)
        self.assertIn("problem = running ? RUNNING_NO_PROFILE : profileProblem(data);", body)
        refusal = body.index("if (problem) {")
        self.assertLess(refusal, body.index("return;", refusal))
        self.assertLess(body.index("return;", refusal), body.index("profileSections(data, false)"))
        self.assertEqual(APP_JS.count("profileSections(data, false)"), 1)
        self.assertEqual(APP_JS.count("profileSections("), 3)  # its definition, the share step, the viewer
        # The check itself is run by PageCodeTest; here, only that it can still say no.
        self.assertGreater(js_function("profileProblem").count("return bad("), 20)
        self.assertTrue(js_function("profileProblem").rstrip().endswith("return null;\n  }"))

    def test_no_profile_can_be_opened_while_a_check_runs(self):
        body = js_function("setRunning")
        self.assertIn('$("f-profile").disabled = on;', body)
        self.assertIn('$("h-profile").hidden = !on;', body)
        self.assertIn('id="h-profile" hidden>A health check is running.', INDEX_HTML)
        self.assertIn('aria-describedby="h-profile e-profile"', INDEX_HTML)
        self.assertIn("if (running) {", js_function("openProfile"))
        # A run's error is written to step 4, and step 4 is on screen when it is.
        failure = js_function("submit")
        self.assertLess(failure.index("if (step !== 4) showStep(4); // an error"), failure.index("showFormError(failure[0]"))

    # --- questions: the page asks what the server lists and stores what profile.py stores

    def test_an_answered_fact_is_left_with_what_apply_answers_leaves(self):
        answered = profile.apply_answers(bare(), {"hosting.model": "hybrid"})[0]
        fact = next(f for f in answered["facts"] if f["id"] == "hosting.model")
        self.assertEqual(js_constant("DECLARED_FACT"), {k: v for k, v in fact.items() if k not in ("id", "value")})
        body = js_function("declareAnswers")
        for line in (
            '        const question = fact.provenance === "unknown" ? questions.find((item) => item.id === fact.id) : undefined;',
            "        const value = question && answers.has(fact.id) ? answerValue(question, answers.get(fact.id)) : undefined;",
            "        return value === undefined ? fact : { ...fact, value, ...DECLARED_FACT };",
        ):
            self.assertIn(line + "\n", body)
        self.assertEqual(APP_JS.count("declareAnswers("), 2)  # its definition, and the one profile the share step shows and saves
        self.assertEqual(APP_JS.count('"declared"'), 5)  # the format's list, this constant, and three times where a known fact is shown or counted

    def test_the_page_holds_no_copy_of_the_catalogue(self):
        page = APP_JS + INDEX_HTML
        for question in questions.OPERATOR:
            self.assertNotIn(question["question"], page)
            if question["id"] not in profile.FORMAT_1_FACT_IDS:
                self.assertNotIn(question["id"], page)
        for sentence in list(questions.MEASURED.values()) + [text for pair in questions.CONVERSATION for text in pair]:
            self.assertNotIn(sentence, page)
        for value, label in questions.OPERATOR_BY_ID[MULTI]["values"]:
            if value != "none":  # the one value with a rule of its own
                self.assertNotIn(f'"{value}"', page)
            self.assertNotIn(f'"{label}"', page)
        self.assertEqual(APP_JS.count("meta.questions"), 4)  # the share step's questions, and the viewer's two sheets

    def test_the_sheets_fixed_text_is_the_one_render_questions_prints(self):
        block = re.search(r"const SHEET = \{\n(.*?)\n  \};", APP_JS, re.S).group(1)
        texts = [json.loads(text) for text in re.findall(r'"(?:[^"\\]|\\.)*"', block)]
        self.assertEqual(len(texts), 9)
        printed = profile.render_questions(dict(sheet_files())["nothing open"]) + profile.render_questions(dict(sheet_files())["withheld facts"])
        for text in texts:
            self.assertIn(text, printed)

    def test_a_question_is_a_labelled_group_with_nothing_chosen(self):
        body = js_function("renderQuestions")
        self.assertIn('return el("fieldset", { class: "question" },\n        el("legend", null,', body)
        self.assertIn('type: multi ? "checkbox" : "radio"', body)
        # Only "No answer" starts selected: `chosen` is "" (or no value at all) until the operator answers.
        self.assertIn("checked: multi ? chosen.includes(value) : value === chosen,", body)
        self.assertIn('const chosen = multi ? (Array.isArray(kept) ? kept : []) : typeof kept === "string" ? kept : "";', body)
        self.assertIn('multi ? null : option("", "No answer", 0),', body)
        self.assertIn("...question.values.map((item, number) => option(item.value, item.label, number + 1))", body)
        self.assertIn('report.profile.facts.some((fact) => fact.id === question.id && fact.provenance === "unknown")', body)
        for other_control in ('"select"', '"option"', '"text"', "textarea"):
            self.assertNotIn(other_control, body)
        # Since 0.7.1 the questions are a section that opens and closes, named by its summary; still not shown until a run lists some.
        self.assertIn('<details class="fold" id="questions-block" hidden>', INDEX_HTML)
        self.assertLess(INDEX_HTML.index('id="questions-list"'), INDEX_HTML.index('id="share-body"'))

    # --- text of a file or of the server is only ever text --------------------------

    def test_nothing_is_parsed_as_html(self):
        for sink in (
            "innerHTML", "outerHTML", "insertAdjacentHTML", "createContextualFragment", "DOMParser", "parseFromString",
            "setHTML", "srcdoc", "document.write", "document.open", "eval(", "Function(", "setTimeout(\"", "setTimeout('",
            "javascript:", "import(", "createRange", "XSLTProcessor", "<template", "cloneNode", "createHTML",
        ):  # fmt: skip
            self.assertNotIn(sink, APP_JS, sink)
        # Elements are made in one place, el(), which adds children with append(): strings become text nodes.
        self.assertEqual(APP_JS.count("document.createElement("), 1)
        self.assertEqual(APP_JS.count("document.createElementNS("), 2)  # the icons: <svg> and <path>
        self.assertIn("node.append(...children.filter((child) => child != null));", js_function("el"))
        # ... and the tag is never text from outside: a literal, or the one choice between two literals.
        tags = set(re.findall(r"\bel\(([^,)]+)", APP_JS))
        # (Until 0.7.1 the heading of a part was a choice between two literals; now every tag is one literal.)
        self.assertEqual({tag for tag in tags if not re.fullmatch(r'"[a-z0-9]+"', tag)}, {"tag"})
        # No attribute that runs or loads something gets a value at all.
        for attribute in ("href:", "src:", "action:", "formaction:", "style:", "onclick", "onerror", "onload"):
            self.assertNotIn(attribute, CORE + js_function("profileSections") + js_function("openProfile"), attribute)

    def test_no_way_to_parse_html_is_named_at_all(self):
        # Wider than the list above: every such call of the platform has HTML in its name
        # (innerHTML, setHTMLUnsafe, Document.parseHTMLUnsafe, insertAdjacentHTML, ...).
        self.assertNotIn("HTML", APP_JS)
        self.assertNotIn("Document", APP_JS)
        used = set(re.findall(r"\bdocument\.(\w+)", APP_JS))
        self.assertEqual(used, {"getElementById", "createElement", "createElementNS", "querySelectorAll", "body", "activeElement", "execCommand"})

    def test_nothing_newer_than_the_page_needed_before_can_stop_it_loading(self):
        # A lookbehind is a syntax error where it is not supported (Safari before 16.4): the whole
        # script fails to load, the form and the health check with it. Never use one.
        for syntax in ("(?<=", "(?<!", "(?<", "/v.", "/v;", "/v)", "#private", "??=", "||=", "&&=", " using "):
            self.assertNotIn(syntax, APP_JS, syntax)
        # Calls newer than the rest of the page; none is needed.
        for call in ("Object.hasOwn", ".at(", "structuredClone", ".replaceAll(", ".findLast", ".toSorted(", ".toReversed(", ".isWellFormed(", "Object.groupBy", ".hasOwn(", "Array.fromAsync", "Promise.withResolvers"):  # fmt: skip
            self.assertNotIn(call, APP_JS, call)
        # The one newer call that is used is asked for before it is used, in one place each.
        self.assertEqual(APP_JS.count("JSON.rawJSON("), 1)
        self.assertEqual(APP_JS.count("JSON.isRawJSON("), 1)
        self.assertIn('const isRaw = (value) => typeof JSON.isRawJSON === "function" && JSON.isRawJSON(value);', CORE)
        exact = js_function("parseExact")
        self.assertLess(exact.index('if (typeof JSON.rawJSON !== "function") return JSON.parse(text);'), exact.index("JSON.rawJSON("))

    def test_page_stores_nothing_and_loads_nothing_else(self):
        for store in ("localStorage", "sessionStorage", "indexedDB", "document.cookie", "console.log", "console.error"):
            self.assertNotIn(store, APP_JS)
        # The profile is read and written in the browser: the only requests are to this server, the two
        # that existed and, since 0.7.0, the one that reads the debug information before the run.
        self.assertEqual(sorted(set(re.findall(r'fetch\("([^"]+)"', APP_JS))), ["/api/debug-info", "/api/meta", "/api/run"])
        self.assertEqual(APP_JS.count("fetch("), 3)
        # The browser's history holds a step number and never a URL: no value of the form can reach either.
        self.assertEqual(re.findall(r"history\.(\w+)\((.*?)\);", APP_JS), [("pushState", '{ step: n }, ""'), ("replaceState", '{ step }, ""')])
        for address in ("location", "URLSearchParams", "searchParams", ".href", "document.title"):
            self.assertNotIn(address, APP_JS)
        for other_way_out in ("XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource", ".submit("):
            self.assertNotIn(other_way_out, APP_JS)
        self.assertEqual(web.CONTENT_SECURITY_POLICY.split(";")[0], "default-src 'none'")
        self.assertIn("script-src 'self'; style-src 'self'", INDEX_HTML)

    def test_the_part_run_under_node_touches_no_page_element(self):
        for name in ("document", "window", "$(", "el(", "report.", "withheld."):
            self.assertNotIn(name, re.sub(r"//.*", "", CORE), name)


def run_page_code(expression, raw=True, **data):
    """Run the "profile-core" part of app.js under Node.js; `expression` is JavaScript giving the result."""
    script = (
        f'"use strict";\n{"" if raw else "delete JSON.rawJSON; delete JSON.isRawJSON;"}{HAS}{CORE}\nconst input = JSON.parse(require("fs").readFileSync(0, "utf8"));\n'
        f"process.stdout.write(JSON.stringify({expression}));\n"
    )
    payload = {"withheld": WITHHELD, "references": REFERENCES, **data}
    done = subprocess.run(
        [NODE, "-e", script], input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", timeout=60,
        env=NODE_ENV,
    )  # fmt: skip
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def response_text(built_profile):
    """A profile as it travels inside the answer of POST /api/run."""
    return json.dumps({"profile": built_profile}, allow_nan=False)


# What the page does from the answer of a run to the text of the downloaded file.
SAVED = "profileText(withholdEntries(parseExact(input.response).profile, new Set(input.ids), input.reason, input.reference))"


SAVED_ANSWERED = (
    "profileText(withholdEntries(declareAnswers(parseExact(input.response).profile, input.questions,"
    " new Map(Object.entries(input.answers))), new Set(input.ids), input.reason, input.reference))"
)


def mutated_files():
    """(label, file text): one valid profile, and that profile with each part replaced or removed."""
    base = profile.apply_withholding(built(), ["n8n.version", "setting:main:N8N_HOST"])
    files = [("valid", profile.to_json(base)), ("check withheld", profile.to_json(profile.apply_withholding(base, ["check"])))]
    replacements = (None, True, 0, 1, -1, 2, 1.5, "", "x", " x", "baseline", "measured", "collected", "value", LONE, [], {}, [1], ["baseline"], ["measured"], ["value"], ["collected"], {"a": 1}, {"a": {"b": 1}}, {"a": {"b": {"c": 1}}})  # fmt: skip

    def paths(node, here=()):
        yield here
        items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
        for key, child in items:
            # One fact, setting, score and finding stand for the rest of their list.
            if not (isinstance(node, list) and key > 1):
                yield from paths(child, here + (key,))

    for path in paths(base):
        if not path:
            continue
        for index in range(len(replacements) + 1):
            changed = copy.deepcopy(base)
            holder = changed
            for key in path[:-1]:
                holder = holder[key]
            if index == len(replacements):
                del holder[path[-1]]
                label = f"{path} removed"
            else:
                holder[path[-1]] = copy.deepcopy(replacements[index])
                label = f"{path} = {replacements[index]!r}"
            files.append((label, json.dumps(changed)))  # a lone surrogate is written as an escape

    text = profile.to_json(base)
    for old, new in (
        ('"format_version": 1,', '"format_version": 1.0,'),
        ('"format_version": 1,', '"format_version": 1e0,'),
        ('"format_version": 1,', '"format_version": 2,'),
        ('"format_version": 1,', '"format_version": 2.0,'),
        ('"format_version": 1,', '"format_version": 0,'),
        ('"format_version": 1,', '"format_version": 10000000000000000000000,'),
        ('"settings_not_listed": 0,', '"settings_not_listed": 0.0,'),
        ('"settings_not_listed": 0,', '"settings_not_listed": 1e0,'),
        ('"settings_not_listed": 0,', '"settings_not_listed": 90071992547409930,'),
        ('"score": 85,', '"score": 85.0,'),
        ('"score": 85,', '"score": 8.5e1,'),
        ('"score": 85,', '"score": 1E400,'),
        ('"score": 85,', '"score": 1e+21,'),
        ('"score": 85,', '"score": -1e+21,'),
        ('"score": 85,', '"score": 1.7976931348623157e+308,'),
        ('"settings_not_listed": 0,', '"settings_not_listed": 1e+21,'),
        ('"settings_not_listed": 0,', '"settings_not_listed": 1e21,'),
        ('"format_version": 1,', '"format_version": 1e+21,'),
        ('"value": "queue"', '"value": 1e+21'),
        ('"value": "queue"', '"value": {"a": {"b": 1.0}, "c": 2.5, "d": 3}'),
        ('"partial": false', '"partial": 1E400'),
        ('"value": "queue"', '"value": 1E400'),
        ('"value": "queue"', '"value": -1E400'),
        ('"value": "queue"', '"value": NaN'),
        ('"value": "queue"', '"value": 0.0'),
        ('"value": "queue"', '"value": 1e2'),
        ('"value": "queue"', '"value": 123456789012345678901234567890'),
        ('"value": "queue"', '"value": {"a": {"b": 0.0}}'),
        ('"value": "queue"', '"value": {"a": {"b": {"c": 0.0}}}'),
        ('"reference": ""', '"reference": "tab\\there"'),
        ('"reference": ""', '"reference": "' + "x" * 201 + '"'),
        ('"reference": ""', '"reference": "' + chr(0x1F600) * 200 + '"'),
    ):
        assert old in text, old
        files.append((f"{old} -> {new[:40]}", text.replace(old, new, 1)))
    files += [(f"NUMBER {label}", changed) for label, changed in files[-33:]]  # marked: an older browser reads these differently
    del files[-66:-33]
    files += [(repr(raw), raw) for raw in ("", "null", "[]", "{}", "1", '"text"', "{", text[:300], chr(0xFEFF) + text, text + "x")]
    return files


def python_accepts(text):
    try:
        profile.validate(json.loads(text))
    except (ValueError, RecursionError):  # ProfileError is a ValueError
        return False
    return True


@unittest.skipUnless(NODE, NO_NODE)
class PageCodeTest(unittest.TestCase):
    @needs_exact
    def test_the_saved_file_is_the_one_profile_py_writes(self):
        base = built()
        saved = run_page_code(SAVED, response=response_text(base), ids=WITHHELD, reason="pre_upgrade", reference="  change 1234 ")
        expected = profile.apply_withholding(base, WITHHELD)
        expected["run"] = {"reason": "pre_upgrade", "reference": "change 1234"}
        self.assertEqual(saved, profile.to_json(expected))
        self.assertIs(profile.validate(expected), expected)
        self.assertEqual(profile.validate(json.loads(saved)), expected)
        # None of what was withheld is left anywhere in the file.
        self.assertNotIn("2.40.1", saved)
        self.assertNotIn('"cpu"', saved)

    def test_without_rawjson_the_saved_file_is_the_same_profile_as_data(self):
        # An older browser: numbers are JavaScript's. The file is still valid, holds nothing of a
        # withheld entry and reads back as the same data; only a number's spelling differs (0.0 as 0).
        base = built()
        count = next(f for f in base["facts"] if f["id"] == "database.execution_count")
        # The one exception, stated in the page's comment: a whole number of 2^53 or more is saved
        # as JavaScript spells its nearest number, which Python reads as a different number. It
        # takes an execution table no instance has; it is pinned here so that it stays known.
        huge = run_page_code(SAVED, raw=False, response=response_text(base), ids=[], reason="baseline", reference="")
        self.assertEqual(count["value"], 2**60)
        self.assertIn('"value": 1152921504606847000,', huge)
        profile.validate(json.loads(huge))
        count["value"] = 1200
        saved = run_page_code(SAVED, raw=False, response=response_text(base), ids=WITHHELD, reason="pre_upgrade", reference="  change 1234 ")
        expected = profile.apply_withholding(base, WITHHELD)
        expected["run"] = {"reason": "pre_upgrade", "reference": "change 1234"}
        self.assertEqual(profile.validate(json.loads(saved)), expected)
        self.assertNotIn("2.40.1", saved)
        self.assertNotIn('"cpu"', saved)
        self.assertIn('"value": 0,', saved)  # where this is the exact path's 0.0, the test above fails instead
        if EXACT:
            self.assertNotEqual(saved, profile.to_json(expected))

    @needs_exact
    def test_numbers_are_saved_as_the_server_wrote_them(self):
        base = built()
        facts = {f["id"]: f["value"] for f in base["facts"]}
        # The two spellings JavaScript would change: a float that is whole, a whole number too large for it.
        self.assertEqual(repr(facts["database.oldest_execution_age_days"]), "0.0")
        self.assertGreater(facts["database.execution_count"], 2**53)
        saved = run_page_code(SAVED, response=response_text(base), ids=[], reason="baseline", reference="")
        self.assertEqual(saved, profile.to_json(base))
        self.assertIn('"value": 0.0,', saved)
        # ... and shown as --show-profile shows them.
        shown = run_page_code("parseExact(input.response).profile.facts.map((fact) => shown(fact.value))", response=response_text(base))
        self.assertEqual(shown, [profile._shown(f["value"]) for f in base["facts"]])

    def test_a_value_is_worded_as_show_profile_words_it(self):
        # Spellings Python writes back the same way; a hand-written 2.50 is shown as written, Python shows 2.5.
        values = [{"a": {"b": 1.0}, "c": 2.5, "d": 3}, {"requests": {"cpu": "200m", "memory": None}, "limits": {}}, {}, None, True, False, 0, 0.0, 45.5, 2**60, 1e21, "queue", ""]
        for raw in (True, False) if EXACT else (False,):
            shown = run_page_code("parseExact(input.values).map(shown)", raw=raw, values=json.dumps(values))
            expected = [profile._shown(value) for value in values]
            if not raw:  # JavaScript's own spelling of the three it cannot keep
                expected[0], expected[7], expected[9] = "a (b: 1), c: 2.5, d: 3", "0", "1152921504606847000"
            self.assertEqual(shown, expected, f"JSON.rawJSON: {raw}")

    def test_the_saved_file_with_answers_is_the_one_profile_py_writes(self):
        # A choice, both yes/no values, a multi ticked out of order, and an answer to a fact that was measured.
        answers = {"hosting.model": "private_cloud", "worker.autoscaling": "no", "n8n.image_modified": "yes", MULTI: ["splunk", "prometheus"], "orchestrator": "nomad"}
        base = profile.build_profile(PLAIN, [FINDING], ("postgres",))  # no number an older browser spells differently
        declared, dropped = profile.apply_answers(base, answers)
        self.assertEqual(dropped, ["orchestrator"])
        for raw in PATHS:
            for ids in ([], ["worker.autoscaling", MULTI, "n8n.version", "check"]):
                saved = run_page_code(SAVED_ANSWERED, raw=raw, response=response_text(base), ids=ids, reason="incident", reference=" x ", answers=answers, questions=CATALOGUE["operator"])
                expected = profile.apply_withholding(declared, ids)
                expected["run"] = {"reason": "incident", "reference": "x"}
                with self.subTest(rawJSON=raw, withheld=ids):
                    self.assertEqual(profile.validate(json.loads(saved)), expected)
                    if raw:
                        self.assertEqual(saved, profile.to_json(expected))
                    self.assertIn('"value": "kubernetes"', saved)  # measured wins
                    self.assertNotIn("nomad", saved)
                    self.assertEqual('"splunk": true' in saved, not ids)
        facts = {f["id"]: f for f in declared["facts"]}
        self.assertIs(facts["worker.autoscaling"]["value"], False)
        self.assertEqual(list(facts[MULTI]["value"].items()), [("prometheus", True), ("splunk", True)])  # catalogue order

    def test_every_question_answered_is_the_file_profile_py_writes(self):
        base = bare()
        saved = run_page_code(SAVED_ANSWERED, raw=PATHS[0], response=response_text(base), ids=[], reason="baseline", reference="", answers=EVERY_ANSWER, questions=CATALOGUE["operator"])
        expected, dropped = profile.apply_answers(base, EVERY_ANSWER)
        self.assertEqual(dropped, [])
        self.assertEqual(profile.validate(json.loads(saved)), expected)
        self.assertEqual(sum(f["provenance"] == "declared" for f in expected["facts"]), 15)
        if PATHS[0]:
            self.assertEqual(saved, profile.to_json(expected))

    def test_an_answer_is_stored_or_refused_as_check_answers_does(self):
        cases = [
            ("hosting.model", "hybrid"), ("hosting.model", "nope"), ("hosting.model", ""), ("hosting.model", ["hybrid"]),
            ("hosting.model", "Hybrid"), ("hosting.model", True), ("hosting.model", None), ("hosting.model", {"hybrid": True}),
            ("worker.autoscaling", "yes"), ("worker.autoscaling", "no"), ("worker.autoscaling", True), ("worker.autoscaling", "true"),
            (MULTI, ["none"]), (MULTI, ["none", "grafana"]), (MULTI, ["grafana", "none"]), (MULTI, []), (MULTI, "grafana"),
            (MULTI, ["grafana", "grafana"]), (MULTI, ["splunk", "prometheus"]), (MULTI, ["bogus"]), (MULTI, ["grafana", "bogus"]),
            (MULTI, ["grafana", True]), (MULTI, None), (MULTI, {"grafana": True}),
            (MULTI, [v for v, _ in questions.OPERATOR_BY_ID[MULTI]["values"] if v != "none"]),
        ]  # fmt: skip
        got = run_page_code(
            "input.cases.map(([id, answer]) => { const value = answerValue(input.questions.find((q) => q.id === id), answer);"
            " return value === undefined ? null : JSON.stringify(value); })",
            cases=cases, questions=CATALOGUE["operator"],
        )  # fmt: skip
        accepted = 0
        for (fact_id, answer), stored in zip(cases, got):
            try:
                expected = json.dumps(profile.check_answers({fact_id: answer})[fact_id], separators=(",", ":"))
                accepted += 1
            except profile.ProfileError:
                expected = None
            with self.subTest(question=fact_id, answer=answer):
                self.assertEqual(stored, expected)
        self.assertEqual(accepted, 6)

    def test_the_sheet_is_the_one_render_questions_prints(self):
        files = sheet_files()
        for raw in PATHS:
            got = run_page_code(
                "input.files.map((text) => sheetMarkdown(parseExact(text), input.catalogue))",
                raw=raw, files=[profile.to_json(data) for _, data in files], catalogue=CATALOGUE,
            )  # fmt: skip
            for (label, data), sheet in zip(files, got):
                with self.subTest(rawJSON=raw, file=label):
                    self.assertEqual(sheet, profile.render_questions(data))
        # The comparison covers every shape of the sheet.
        printed = {label: profile.render_questions(data) for label, data in files}
        self.assertEqual(printed["nothing open"].count("Nothing is open here."), 2)
        self.assertEqual(printed["everything answered"].count("Nothing is open here."), 1)
        self.assertNotIn("Withheld by the sender", printed["nothing answered"])
        self.assertIn("Withheld by the sender, not questions to press on: n8n.version, executions.mode, hosting.model, observability.tools.", printed["withheld facts"])
        older = dict(files)["written by 0.2.0"]
        self.assertEqual(len(older["facts"]), 32)
        unknown = sum(fact["provenance"] == "unknown" for fact in older["facts"])  # orchestrator among them
        self.assertEqual(printed["written by 0.2.0"].count("\n- **"), 3 + unknown + 14 + 13 + 8 + 10)  # the header, and the 14 + 13 + 8 it never held
        self.assertIn("\\<script\\>", printed["Markdown and HTML in its text"])
        self.assertIn("(`executions.mode`): tab line nul wide", printed["Markdown and HTML in its text"])

    def test_everything_withheld_is_still_a_valid_profile(self):
        base = built()
        everything = [f["id"] for f in base["facts"]] + [profile.setting_id(s) for s in base["settings"]] + ["check"]
        self.assertGreater(len(base["settings"]), 3)
        saved = run_page_code(SAVED, response=response_text(base), ids=everything, reason="other", reference="x" * 200)
        result = profile.validate(json.loads(saved))
        self.assertEqual(saved, profile.to_json(profile.apply_withholding({**base, "run": {"reason": "other", "reference": "x" * 200}}, everything)))
        self.assertEqual({f["provenance"] for f in result["facts"]}, {"withheld"})
        self.assertEqual({(f["value"], f["source"], f["detail"]) for f in result["facts"]}, {(None, None, "")})
        self.assertEqual({(s["state"], s["value"]) for s in result["settings"]}, {("withheld", None)})
        self.assertEqual(result["check"], {"withheld": True})
        self.assertIn("Withheld.", profile.render_markdown(result))

    @needs_exact
    def test_withholding_does_not_change_the_profile_the_server_sent(self):
        # The page keeps the server's profile and blanks a copy on every change: unticking brings the entry back.
        again = run_page_code(
            "(() => { const sent = parseExact(input.response).profile;"
            " withholdEntries(sent, new Set(input.withheld), 'other', 'x');"
            " return profileText(withholdEntries(sent, new Set(), 'baseline', '')); })()",
            response=response_text(built()),
        )
        self.assertEqual(again, profile.to_json(built() | {"created_at": json.loads(again)["created_at"]}))

    def test_a_setting_is_withheld_in_its_own_scope_only(self):
        ids = run_page_code("parseExact(input.response).profile.settings.map(settingKey)", response=response_text(built()))
        self.assertEqual(ids, [profile.setting_id(s) for s in built()["settings"]])
        self.assertIn("setting:instance:EXECUTIONS_MODE", ids)
        self.assertIn("setting:main:EXECUTIONS_MODE", ids)
        saved = run_page_code(SAVED, response=response_text(built()), ids=["setting:main:EXECUTIONS_MODE"], reason="baseline", reference="")
        states = {profile.setting_id(s): s["state"] for s in json.loads(saved)["settings"]}
        self.assertEqual(states["setting:main:EXECUTIONS_MODE"], "withheld")
        self.assertEqual(states["setting:instance:EXECUTIONS_MODE"], "value")

    def test_reference_rules_equal_check_reference(self):
        answers = run_page_code(
            "input.references.map((text) => { const kept = stripReference(text); return [kept, referenceProblem(kept) === null]; })"
        )
        for text, (kept, accepted) in zip(REFERENCES, answers):
            try:
                expected = profile.check_reference(text)
            except profile.ProfileError:
                expected = None
            with self.subTest(reference=text[:20]):
                self.assertEqual(accepted, expected is not None)
                if accepted:
                    self.assertEqual(kept, expected)

    def test_half_a_surrogate_pair_is_refused_like_validate_does(self):
        self.assertFalse(run_page_code("referenceProblem(input.reference) === null", reference="lone " + LONE + " half"))
        broken = built()
        broken["run"]["reference"] = "lone " + LONE + " half"
        with self.assertRaises(profile.ProfileError):
            profile.validate(broken)

    def test_without_rawjson_the_page_differs_only_on_how_a_number_is_written(self):
        files = mutated_files()
        answers = run_page_code(
            "input.files.map((text) => { try { return profileProblem(parseExact(text)) === null; } catch { return false; } })",
            raw=False, files=[text for _, text in files],
        )  # fmt: skip
        differ = {label: page for (label, text), page in zip(files, answers) if page != python_accepts(text)}
        # Never a refusal of a file Python accepts; accepted wrongly: only a float standing for a whole number.
        self.assertEqual(set(differ.values()) - {True}, set())
        self.assertTrue(all(label.startswith("NUMBER ") for label in differ), sorted(differ))
        self.assertEqual(len(differ), 11, sorted(differ))

    @needs_exact
    def test_the_page_opens_exactly_the_files_validate_accepts(self):
        files = mutated_files()
        answers = run_page_code(
            "input.files.map((text) => { try { return profileProblem(parseExact(text)) === null; } catch { return false; } })",
            files=[text for _, text in files],
        )
        expected = [python_accepts(text) for _, text in files]
        differ = [label for (label, _), page, python in zip(files, answers, expected) if page != python]
        self.assertEqual(differ, [])
        # The comparison means something only if both answers occur, and the valid file is one of the accepted.
        self.assertTrue(expected[0] and expected[1])
        self.assertGreater(expected.count(True), 20)
        self.assertGreater(expected.count(False), 500)

    def test_a_refusal_never_quotes_the_file(self):
        marker = "zq-from-the-file"
        base = built()
        base["facts"][2]["provenance"] = marker
        said = run_page_code("profileProblem(parseExact(input.file))", file=json.dumps(base))
        self.assertIn("provenance of fact 3", said)
        self.assertNotIn(marker, said)
        newer = run_page_code("profileProblem(parseExact(input.file))", file=json.dumps({**built(), "format_version": 2}))
        self.assertIn("newer than this page reads", newer)
        other = run_page_code("profileProblem(parseExact(input.file))", file=json.dumps({**built(), "format": marker}))
        self.assertNotIn(marker, other)



# --- the whole page, driven through its controls ------------------------------------

# Without the number no JavaScript has: the path without JSON.rawJSON saves that one differently.
PLAIN = dataclasses.replace(SNAPSHOT, postgres={**SNAPSHOT.postgres, "execution_count": 1200})
PATHS = (True, False) if EXACT else (False,)


READ = debug_info.parse(pasted.FULL)  # what the server keeps of the pasted text
CHECKED = json.dumps(web.check_debug_info(READ))  # what POST /api/debug-info answers for it


def run_response(snapshot=PLAIN, debug=True):
    """The text POST /api/run answers with, from the real server code and a synthetic snapshot."""
    with mock.patch("n8n_healthcheck.collectors.collect", return_value=snapshot):
        with mock.patch("n8n_healthcheck.rules.ALL_RULES", [lambda _snapshot: FINDING]):
            # Since 0.7.0 a profile needs a debug information in the request. collect() is replaced here, so
            # the snapshot, and with it the profile, is still exactly the one given.
            fields = {"url": "https://n8n.example.com", **({"debug_info_text": READ} if debug else {})}
            return json.dumps(cli.json_safe(web.run_check(fields)), allow_nan=False)


def test_response():
    """A run with the real rules, so that the profile lists the 24 checks: the debug information alone."""
    return json.dumps(cli.json_safe(web.run_check({"debug_info_text": READ})), allow_nan=False)


def full_response():
    """A run whose profile has settings and the 24 checks at once: the profile of run_response() with the check outcome of test_response()."""
    answer = json.loads(run_response())
    checks = json.loads(test_response())
    answer["profile"]["check"], answer["coverage"] = checks["profile"]["check"], checks["coverage"]
    profile.validate(answer["profile"])
    return json.dumps(answer)


def run_page(scenario, raw=True, **data):
    """Load app.js in tests/page_harness.js and run `scenario`, an async JavaScript function of (page, input)."""
    data = dict(data)
    request = {
        "app": str(web.STATIC_DIR / "app.js"),
        "index": str(web.STATIC_DIR / "index.html"),
        "scenario": scenario,
        "input": data,
        "withoutRawJSON": not raw,
        "meta": {} if data.pop("no_questions", False) else {"questions": CATALOGUE},
        "noClipboard": data.pop("no_clipboard", False),
        # Step 2 of the page: the text page.passDebug() pastes, and the real server's answer for it.
        "debugText": pasted.FULL,
        "checked": CHECKED,
    }
    done = subprocess.run(
        [NODE, HARNESS], input=json.dumps(request), capture_output=True, text=True, encoding="utf-8", timeout=120, env=NODE_ENV
    )
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def all_ids(sent):
    return [f["id"] for f in sent["facts"]] + [profile.setting_id(s) for s in sent["settings"]] + ["check"]


@unittest.skipUnless(NODE, NO_NODE)
class PageBehaviourTest(unittest.TestCase):
    """What the page does when its controls are used. Not covered here, only by PageSourceTest
    or by the check in a real browser: layout, focus rings, what a screen reader announces, the
    operating system's file dialog and the save to disk."""

    def assert_saved(self, text, expected, raw):
        """The saved text is profile.py's; without JSON.rawJSON, the same data in JavaScript's spelling."""
        self.assertEqual(profile.validate(json.loads(text)), expected)
        if raw:
            self.assertEqual(text, profile.to_json(expected))

    # --- the debug information ------------------------------------------------------

    def test_the_debug_information_is_checked_before_step_three_opens(self):
        got = run_page(
            """async (page, input) => {
              const start = { view: page.view(), locked: [3, 4, 5, 6].map((n) => page.go(n)) };
              page.go(2);
              await page.pressDebug();  // nothing pasted
              const empty = { view: page.view(), checks: page.sentChecks.length, error: page.visible("e-debug") && page.$("e-debug").textContent,
                              focus: document.activeElement.id, locked: [3, 4, 5, 6].map((n) => page.go(n)) };
              page.type("f-debug", input.text);
              await page.pressDebug();
              const during = { busy: page.$("debug-button").getAttribute("aria-disabled"), label: page.$("debug-button-label").textContent,
                               locked: [1, 3].map((n) => page.go(n)) };
              await page.finishCheck(input.checked);
              const read = { view: page.view(), shown: page.visible("debug-read"), rows: page.$("debug-read-rows").textContent, notes: page.visible("debug-notes"),
                             label: page.$("debug-button-label").textContent, focus: document.activeElement.id, busy: page.$("debug-button").getAttribute("aria-disabled") };
              await page.pressDebug();  // now "Continue"
              const third = { view: page.view(), focus: document.activeElement.id, decided: page.$("gain-decided").textContent,
                              unstated: page.visible("gain-unstated") && page.$("gain-unstated").textContent,
                              gains: ["url", "env", "postgres", "redis", "kubernetes"].map((source) => page.$("gain-" + source).textContent) };
              await page.continueSources();
              const fourth = { view: page.view(), sources: page.$("run-sources").textContent, runs: page.sent.length, locked: [5, 6].map((n) => page.go(n)) };
              await page.submit();
              // The text is edited after it was checked: it is no longer the text the server read.
              return { start, empty, during, read, third, fourth, checks: page.sentChecks.map((body) => JSON.parse(body)), sent: page.sent.map((body) => JSON.parse(body)),
                       busy: page.$("run-button").getAttribute("aria-disabled"), history: page.history };
            }""",
            text=pasted.FULL, checked=CHECKED,
        )  # fmt: skip
        self.assertEqual(got["start"], {"view": "step-1", "locked": ["step-1"] * 4})
        self.assertEqual(got["empty"], {"view": "step-2", "checks": 0, "error": "Paste the debug information to continue. The file cannot be made without it.", "focus": "f-debug", "locked": ["step-2"] * 4})
        self.assertEqual(got["during"], {"busy": "true", "label": "Checking the text…", "locked": ["step-2"] * 2})
        # What was read is shown on the step, and the operator continues from there.
        self.assertEqual(got["read"], {"view": "step-2", "shown": True, "rows": "n8n version3.3.0Execution modequeue (single main)Instances3 (1 main, 2 worker)Generated on2026-11-19",
                                       "notes": False, "label": "Continue", "focus": "debug-read", "busy": None})  # fmt: skip
        coverage = json.loads(CHECKED)["coverage"]
        self.assertEqual((got["third"]["view"], got["third"]["focus"]), ("step-3", "step-3-title"))
        self.assertEqual(got["third"]["decided"], f"The debug information decides {coverage['decided']} of 24 checks.")
        self.assertEqual(got["third"]["unstated"], f"{coverage['unstated']} check needs a source that states a setting the debug information does not show. Not counted under any source below, though a source may decide them too.")
        self.assertEqual(coverage["unstated"], 1)
        self.assertEqual(got["third"]["gains"], [
            f"At least {count} check{'' if count == 1 else 's'} can be decided with this source." for count in (coverage["waiting"][source] for source in ("url", "env", "postgres", "redis", "kubernetes"))
        ])  # fmt: skip
        self.assertEqual(got["fourth"], {"view": "step-4", "sources": "the debug information.", "runs": 0, "locked": ["step-4"] * 2})
        # The text goes to the server as it was pasted, once to be read and once with the run, and alone.
        self.assertEqual(got["checks"], [{"debug_info_text": pasted.FULL}])
        self.assertEqual(got["sent"], [{"debug_info_text": pasted.FULL}])
        self.assertEqual(got["busy"], "true")
        # The browser's history holds step numbers only, and no address.
        self.assertEqual(got["history"], [{"state": {"step": number}} for number in (1, 2, 3, 4)])

    def test_a_text_edited_after_the_check_closes_the_later_steps_again(self):
        got = run_page(
            """async (page, input) => {
              await page.run(input.response);
              const open = [5, 6, 2].map((n) => page.go(n));
              page.type("f-debug", page.$("f-debug").value + " ");
              const edited = { shown: page.visible("debug-read"), label: page.$("debug-button-label").textContent, locked: [3, 4, 5, 6].map((n) => page.go(n)),
                               saved: await page.download(), files: page.saved() };
              page.$("profile-download").click();  // the button of step 6, pressed although its step is closed
              await page.settle();
              edited.filesAfter = page.saved();
              await page.submit();  // and a run asked for all the same
              edited.runs = page.sent.length;
              edited.view = page.view();
              edited.error = page.visible("e-debug") && page.$("e-debug").textContent;
              // Checked again, steps 3 and 4 open again. 5 and 6 do not: the report is of the text before.
              await page.pressDebug();
              await page.finishCheck(input.checked);
              return { open, edited, checks: page.sentChecks.length, again: [3, 4, 5, 6].map((n) => page.go(n)) };
            }""",
            response=run_response(), checked=CHECKED,
        )  # fmt: skip
        self.assertEqual(got["open"], ["step-5", "step-6", "step-2"])
        self.assertEqual(got["edited"], {"shown": False, "label": "Check the text", "locked": ["step-2"] * 4, "saved": None, "files": 0, "filesAfter": 0, "runs": 1, "view": "step-2",
                                         "error": "The debug information has to be checked before a run. Press “Check the text”."})  # fmt: skip
        self.assertEqual((got["checks"], got["again"]), (2, ["step-3", "step-4", "step-4", "step-4"]))

    def test_the_notes_of_an_older_or_undated_text_are_shown_and_it_is_still_accepted(self):
        for label, text in (("no cluster section", pasted.NO_CLUSTER), ("no date", pasted.text((pasted.STAMP, "")))):
            checked = web.check_debug_info(debug_info.parse(text))
            self.assertEqual(len(checked["notes"]), 1)
            got = run_page(
                """async (page, input) => {
                  page.go(2);
                  page.type("f-debug", input.text);
                  await page.pressDebug();
                  await page.finishCheck(input.checked);
                  const notes = page.visible("debug-notes") && page.$("debug-notes").textContent;
                  await page.pressDebug();
                  return { notes, view: page.view() };
                }""",
                text=text, checked=json.dumps(checked),
            )  # fmt: skip
            with self.subTest(text=label):
                self.assertEqual(got, {"notes": checked["notes"][0], "view": "step-3"})

    def test_a_refused_debug_information_is_shown_next_to_its_field(self):
        for sentence in (debug_info.NOT_DEBUG_INFO, debug_info.SEVERAL, debug_info.TOO_LARGE):
            got = run_page(
                """async (page, input) => {
                  page.go(2);
                  page.type("f-debug", input.text);
                  await page.pressDebug();
                  await page.finishCheck(JSON.stringify({ error: input.sentence, field: "debug_info_text" }), 400);
                  const refused = { view: page.view(), error: page.visible("e-debug") && page.$("e-debug").textContent,
                                    invalid: page.$("f-debug").getAttribute("aria-invalid"), focus: document.activeElement.id,
                                    banner: page.visible("debug-error"), kept: page.$("f-debug").value === input.text, read: page.visible("debug-read"),
                                    busy: page.$("debug-button").getAttribute("aria-disabled"), label: page.$("debug-button-label").textContent,
                                    locked: [3, 4, 5, 6].map((n) => page.go(n)) };
                  await page.pressDebug();  // pressed again: asked again, never let through
                  return { refused, checks: page.sentChecks.length, runs: page.sent.length };
                }""",
                text=f"hello {pasted.MARK}", sentence=sentence,
            )  # fmt: skip
            with self.subTest(sentence=sentence):
                said = sentence[0].upper() + sentence[1:] + "."
                self.assertEqual(got["refused"], {"view": "step-2", "error": said, "invalid": "true", "focus": "f-debug", "banner": False, "kept": True, "read": False,
                                                  "busy": None, "label": "Check the text", "locked": ["step-2"] * 4})  # fmt: skip
                self.assertEqual((got["checks"], got["runs"]), (2, 0))

    def test_a_text_the_run_refuses_after_all_brings_the_operator_back_to_step_two(self):
        got = run_page(
            """async (page, input) => {
              await page.startRun();
              await page.finishRun(JSON.stringify({ error: input.sentence, field: "debug_info_text" }), 400);
              return { view: page.view(), error: page.visible("e-debug") && page.$("e-debug").textContent, focus: document.activeElement.id,
                       banner: page.visible("form-error"), locked: [3, 4].map((n) => page.go(n)) };
            }""",
            sentence=debug_info.NOT_DEBUG_INFO,
        )
        said = debug_info.NOT_DEBUG_INFO[0].upper() + debug_info.NOT_DEBUG_INFO[1:] + "."
        self.assertEqual(got, {"view": "step-2", "error": said, "focus": "f-debug", "banner": False, "locked": ["step-2"] * 2})

    def test_the_check_of_the_text_can_fail_without_losing_it(self):
        endings = {
            "no answer": ("await page.failCheck()", "The server could not be reached."),
            "an error of the server": ("await page.finishCheck('{\"error\": \"boom\"}', 500)", "The health check failed on the server."),
            "an answer that is not JSON": ("await page.finishCheck('<html>')", "The server sent an answer this page could not read."),
            "an answer that is not the expected one": ("await page.finishCheck('{}')", "The server sent an answer this page could not read."),
            "a request the server refuses": ("await page.finishCheck('{\"error\": \"unknown field: x\"}', 400)", "The server did not accept the request."),
        }
        for name, (end, title) in endings.items():
            got = run_page(
                """async (page, input) => {
                  page.go(2);
                  page.type("f-debug", input.text);
                  await page.pressDebug();
                  %s;
                  return { view: page.view(), banner: page.visible("debug-error") && page.$("debug-error-title").textContent, focus: document.activeElement.id,
                           field: page.visible("e-debug"), kept: page.$("f-debug").value === input.text, busy: page.$("debug-button").getAttribute("aria-disabled"),
                           locked: page.go(3), shown: page.$("debug-error-text").textContent };
                }""" % end,
                text=pasted.FULL,
            )  # fmt: skip
            with self.subTest(check_ends_with=name):
                shown = got.pop("shown")
                self.assertEqual(got, {"view": "step-2", "banner": title, "focus": "debug-error", "field": False, "kept": True, "busy": None, "locked": "step-2"})
                self.assertNotIn(pasted.MARK, shown)

    def test_step_five_says_how_much_the_run_decided_and_what_each_missing_source_would_add(self):
        # A run that was given the debug information and a Redis that could not be read.
        with mock.patch("n8n_healthcheck.collectors.collect", return_value=Snapshot(debug_info=READ)):
            with mock.patch("sys.stderr"):
                sent = cli.json_safe(web.run_check({"redis_url": "redis://cache.example:6379", "debug_info_text": READ}))
        coverage = sent["coverage"]
        self.assertEqual(coverage, web.coverage(sent["profile"]["check"]["checks"]))
        self.assertGreater(coverage["failed"]["redis"], 0)
        scenario = """async (page, input) => {
          await page.run(input.response);
          page.go(5);
          const lines = page.walk(page.$("coverage-list")).filter((node) => node.tagName === "li").map((node) => node.textContent);
          const seen = { view: page.view(), block: page.visible("coverage-block"), decided: page.$("coverage-decided").textContent, rest: page.$("coverage-rest").textContent,
                         list: page.visible("coverage-list"), lines, note: page.visible("coverage-note"), action: page.visible("coverage-action"),
                         restShown: page.visible("coverage-rest"),
                         fold: [page.visible("coverage-fold"), page.sections()["coverage-fold"].open, page.sections()["coverage-fold"].count] };
          // Opened by the operator, it is closed again on the next arrival at the step, like the other sections.
          page.$("coverage-fold").open = true;
          page.go(4);
          page.go(5);
          seen.again = page.sections()["coverage-fold"].open;
          page.$("coverage-back").click();
          return { ...seen, back: page.view() };
        }"""
        got = run_page(scenario, response=json.dumps(sent, allow_nan=False))
        plural = lambda count: f"{count} check{'' if count == 1 else 's'}"  # noqa: E731
        expected = [
            f"{plural(coverage['waiting'][source])} can be decided with {label}, which was not given."
            for source, label in (("url", "the n8n URL"), ("env", "the env file"), ("postgres", "Postgres"), ("kubernetes", "Kubernetes"))
        ]
        expected.append(f"{plural(coverage['failed']['redis'])} need{'s' if coverage['failed']['redis'] == 1 else ''} Redis, which was asked for and could not be read.")
        expected.append(f"{plural(coverage['unstated'])} could not be decided: a source that was read does not state the setting, or holds a value that could not be read.")
        self.assertEqual(coverage["waiting"]["redis"], 0)
        # Since 0.7.1 (the owner's decision of 2026-12-02) the sentence stays on screen and the list is in a section,
        # closed on arrival, whose summary says how many checks it is about. "What the others need" is its name.
        self.assertEqual(got, {"view": "step-5", "block": True, "decided": f"This run decided {coverage['decided']} of 24 checks.", "rest": "",
                               "list": True, "lines": expected, "note": True, "action": True, "back": "step-3", "restShown": False,
                               "fold": [True, False, f"{24 - coverage['decided']} checks not decided"], "again": False})  # fmt: skip
        block = between_ids("coverage-block", "share-block")
        order = ['id="coverage-decided"', 'id="coverage-rest"', 'id="coverage-withheld"', '<details class="fold" id="coverage-fold" hidden>',
                 '<h4 class="fold__name">What the others need</h4> <span class="fold__count" id="coverage-count"></span>',
                 'id="coverage-list"', 'id="coverage-note"', 'id="coverage-back"', "</details>"]  # fmt: skip
        places = [block.index(piece) for piece in order]
        self.assertEqual(places, sorted(places))
        # The labels are the ones the profile's own review uses for a source.
        self.assertEqual(js_constant("NEED_LABELS"), profile.NEED_LABELS)
        # Every check decided: no list, and no way back is offered because none is needed.
        everything = {**coverage, "decided": 24, "waiting": dict.fromkeys(coverage["waiting"], 0), "failed": dict.fromkeys(coverage["failed"], 0), "unstated": 0}
        got = run_page(scenario, response=json.dumps({**sent, "coverage": everything}, allow_nan=False))
        self.assertEqual((got["decided"], got["rest"], got["list"], got["note"], got["action"]), ("This run decided all 24 checks.", "No source would add a check.", False, False, False))
        self.assertEqual((got["fold"][0], got["restShown"]), (False, True))  # no empty section, and the sentence in its place
        # The other reasons a rule can give, each in its own line.
        odd = {**everything, "decided": 21, "disagree": 2, "errors": 1}
        got = run_page(scenario, response=json.dumps({**sent, "coverage": odd}, allow_nan=False))
        self.assertEqual(got["lines"], ["2 checks: two sources of this run disagree on what the check reads.", "1 check failed to run, which is a bug in n8n-healthcheck."])
        self.assertEqual((got["note"], got["action"]), (False, False))
        self.assertEqual(got["fold"], [True, False, "3 checks not decided"])
        one = {**everything, "decided": 23, "errors": 1}
        self.assertEqual(run_page(scenario, response=json.dumps({**sent, "coverage": one}, allow_nan=False))["fold"][2], "1 check not decided")
        # An answer without the numbers (an older server): the block is not shown, the review works.
        got = run_page(scenario, response=json.dumps({key: value for key, value in sent.items() if key != "coverage"}, allow_nan=False))
        self.assertEqual((got["view"], got["block"]), ("step-5", False))

    def test_back_never_loses_what_was_entered(self):
        got = run_page(
            """async (page, input) => {
              await page.passDebug();
              page.type("f-url", "https://n8n.example.test");
              page.type("f-kube-ns", "n8n");
              await page.continueSources();
              const values = () => [page.$("f-debug").value === input.text, page.$("f-url").value, page.$("f-kube-ns").value];
              const seen = { sources: page.$("run-sources").textContent };
              // The buttons of the page.
              page.$("back-4").click(); seen.back4 = [page.view(), ...values()];
              page.$("back-3").click(); seen.back3 = [page.view(), ...values(), page.visible("debug-read"), page.$("debug-button-label").textContent];
              page.$("back-2").click(); seen.back2 = [page.view(), ...values()];
              // The browser's own Back and Forward, through the entries the page wrote.
              seen.forward = [2, 3, 4].map((n) => page.popstate({ step: n }));
              seen.kept = values();
              seen.closed = page.popstate({ step: 6 });  // an entry for a step that cannot be opened: the page stays
              seen.unknown = page.popstate(null);  // an entry that is not the page's: the first step
              const entries = page.history.length;
              page.popstate({ step: 3 });
              seen.pushed = page.history.length - entries;  // moving through the history writes no new entry
              return seen;
            }""",
            text=pasted.FULL,
        )
        kept = [True, "https://n8n.example.test", "n8n"]
        # Named by the label GET /api/meta gives a source; the stand-in for the server lists none, so the ids show.
        self.assertEqual(got["sources"], "the debug information, url, kubernetes.")
        self.assertEqual(got["back4"], ["step-3", *kept])
        self.assertEqual(got["back3"], ["step-2", *kept, True, "Continue"])  # still the checked text: no second check is asked
        self.assertEqual(got["back2"], ["step-1", *kept])
        self.assertEqual((got["forward"], got["kept"]), (["step-2", "step-3", "step-4"], kept))
        self.assertEqual((got["closed"], got["unknown"], got["pushed"]), ("step-4", "step-1", 0))

    def test_the_browsers_back_onto_a_closed_step_says_why_the_page_stays(self):
        # Second review, nit 2: with steps 5 and 6 closed, Back onto an entry of one of them left the page as
        # it was, with nothing to show that the press was taken.
        got = run_page(
            """async (page, input) => {
              const said = async () => { await new Promise((resolve) => setTimeout(resolve, 80)); return page.$("announce").textContent; };
              const closed = () => page.visible("step-closed") && page.$("step-closed").textContent;
              const seen = {};
              await page.run(input.response);
              page.go(5); page.go(6); page.go(4);
              seen.open = [page.popstate({ step: 5 }), closed()];  // an entry of a step that is open: the step, no notice
              page.go(3);
              page.type("f-url", "https://n8n.example.test");  // the report is no longer the one of the form
              await page.continueSources();
              seen.stale = [page.popstate({ step: 5 }), closed(), await said(), document.activeElement.id];
              seen.again = [page.popstate({ step: 6 }), closed()];
              seen.moved = [page.popstate({ step: 3 }), closed()];  // a press that moves takes the notice away
              page.go(4);
              seen.gone = [page.popstate({ step: 6 }), closed(), (page.go(3), closed())];
              page.go(4);
              page.popstate({ step: 5 });
              await page.submit();
              seen.ran = [closed(), (await page.finishRun(input.other), closed()), page.popstate({ step: 5 })];  // the run opens the step: the notice is no longer true
              page.go(2);
              page.type("f-debug", input.text + " ");  // no longer the text that was checked
              seen.unchecked = [page.popstate({ step: 4 }), closed()];
              page.type("f-debug", input.text);
              page.go(4);
              await page.submit();
              seen.running = [page.popstate({ step: 1 }), closed()];
              return seen;
            }""",
            response=run_response(), other=run_response(dataclasses.replace(PLAIN, kubernetes=None)), text=pasted.FULL,
        )  # fmt: skip
        stays = "Step 5 cannot be opened: it needs a run made from what is in the form now. You are still on step 4."
        self.assertEqual(got["open"], ["step-5", False])
        self.assertEqual(got["stale"], ["step-4", stays, stays, "step-4-title"])
        self.assertEqual(got["again"], ["step-4", stays.replace("Step 5", "Step 6")])
        self.assertEqual(got["moved"], ["step-3", False])
        self.assertEqual(got["gone"], ["step-4", stays.replace("Step 5", "Step 6"), False])
        self.assertEqual(got["ran"], [False, False, "step-5"])
        self.assertEqual(got["unchecked"], ["step-2", "Step 4 cannot be opened: the debug information has to be checked first. You are still on step 2."])
        self.assertEqual(got["running"], ["step-4", "Step 1 cannot be opened: a run is under way. You are still on step 4."])
        self.assertIn('<p class="notice notice--stale" id="step-closed" hidden></p>', INDEX_HTML)

    def test_the_notice_of_an_earlier_runs_report_is_said_on_arriving_at_step_four(self):
        # Second review, nit 3: the notice becomes visible while step 4 is hidden, so its role="status" says
        # nothing. It is announced when the step is shown, and the focus goes to the heading as for any step.
        got = run_page(
            """async (page, input) => {
              const said = async () => { await new Promise((resolve) => setTimeout(resolve, 80)); return page.$("announce").textContent; };
              const clear = async () => { await said(); page.$("announce").textContent = ""; };  // after what was being said
              const seen = {};
              await page.run(input.response);
              page.go(3); await clear(); page.go(4);
              seen.current = [page.visible("report-stale"), await said()];
              page.go(3);
              page.type("f-url", "https://n8n.example.test");
              await clear(); await page.continueSources();
              seen.byContinue = [page.view(), page.visible("report-stale"), await said(), document.activeElement.id];
              page.go(3); await clear(); page.go(4);
              seen.byList = await said();
              page.go(3); await clear(); page.popstate({ step: 4 });
              seen.byHistory = await said();
              await clear(); page.popstate({ step: 4 });  // already on the step: not said again
              seen.onIt = await said();
              return seen;
            }""",
            response=run_response(),
        )  # fmt: skip
        stale = "This is the report of an earlier run. Run again to get the report and the file of what you entered."
        self.assertEqual(got["current"], [False, ""])
        self.assertEqual(got["byContinue"], ["step-4", True, stale, "step-4-title"])
        self.assertEqual((got["byList"], got["byHistory"], got["onIt"]), (stale, stale, ""))

    def test_no_step_can_be_left_while_a_run_is_under_way(self):
        got = run_page(
            """async (page, input) => {
              await page.startRun();
              const during = { stepper: [1, 2, 3, 5, 6].map((n) => page.go(n)), back: (page.$("back-4").click(), page.view()), history: page.popstate({ step: 1 }),
                               off: ["go-1", "go-3", "back-4", "next-4"].map((id) => page.$(id).disabled) };
              await page.submit();  // a second press of the button
              const runs = page.sent.length;
              await page.finishRun(input.response);
              return { during, runs, after: ["go-1", "go-3", "go-5", "go-6", "back-4", "next-4"].map((id) => page.$(id).disabled), next: (page.$("next-4").click(), page.view()),
                       label: page.$("run-button-label").textContent };
            }""",
            response=run_response(),
        )  # fmt: skip
        self.assertEqual(got["during"], {"stepper": ["step-4"] * 5, "back": "step-4", "history": "step-4", "off": [True] * 4})
        self.assertEqual((got["runs"], got["after"], got["next"], got["label"]), (1, [False] * 6, "step-5", "Run again"))

    def test_step_four_can_be_left_from_under_the_summary_card_by_the_rule_of_the_bottom_pair(self):
        # 0.7.1: "Back" and "Continue" a second time, above the long report. Both pairs are in the same state, always.
        got = run_page(
            """async (page, input) => {
              const pair = () => ({ shown: page.visible("view-report"), back: page.$("back-4-top").disabled, next: page.visible("next-4-top"), off: page.$("next-4-top").disabled,
                                    same: page.visible("next-4-top") === page.visible("next-4") && page.$("next-4-top").disabled === page.$("next-4").disabled
                                          && page.$("back-4-top").disabled === page.$("back-4").disabled });
              const seen = {};
              await page.passDebug();
              await page.continueSources();
              seen.before = pair();  // no report yet: the card and the pair under it are not on screen
              await page.submit();
              seen.during = pair();
              await page.finishRun(input.response);
              seen.fresh = pair();
              seen.next = (page.$("next-4-top").click(), page.view());
              page.go(4);
              seen.back = (page.$("back-4-top").click(), page.view());
              page.type("f-url", "https://n8n.example.test");  // the report is now the one of an earlier run
              page.go(4);
              seen.stale = { ...pair(), notice: page.visible("report-stale"), next: page.visible("next-4-top"), pressed: (page.$("next-4-top").click(), page.view()) };
              await page.submit();
              seen.duringSecond = pair();  // the earlier report is on screen while the next run is under way
              await page.finishRun(input.noProfile);
              seen.noProfile = pair();
              return seen;
            }""",
            response=run_response(), noProfile=run_response(debug=False),
        )  # fmt: skip
        self.assertEqual(got["before"], {"shown": False, "back": False, "next": False, "off": False, "same": True})
        self.assertEqual(got["during"], {"shown": False, "back": True, "next": False, "off": True, "same": True})
        self.assertEqual(got["fresh"], {"shown": True, "back": False, "next": True, "off": False, "same": True})
        self.assertEqual((got["next"], got["back"]), ("step-5", "step-3"))
        self.assertEqual(got["stale"], {"shown": True, "back": False, "next": False, "off": False, "same": True, "notice": True, "pressed": "step-4"})
        self.assertEqual(got["duringSecond"], {"shown": True, "back": True, "next": False, "off": True, "same": True})
        self.assertEqual(got["noProfile"], {"shown": True, "back": False, "next": False, "off": False, "same": True})
        # Under the summary card and above the rest of the report; the report itself is as it was.
        report = between_ids("view-report", "step-5")
        self.assertRegex(
            report,
            r'(?s)<div id="status" class="status">.*?</div>\s*</div>\s*'
            r'<div class="step-nav">\s*<button type="button" class="btn" id="back-4-top">Back</button>\s*'
            r'<button type="button" class="btn btn--primary" id="next-4-top" hidden>Continue</button>\s*</div>\s*'
            r'<section aria-labelledby="usage-title"',
        )

    def test_an_opened_profile_is_outside_the_steps_and_closing_it_returns_to_them(self):
        got = run_page(
            """async (page, input) => {
              await page.passDebug();
              const opened = await page.open(input.file);
              const during = { view: opened.view, focus: document.activeElement.id };
              page.$("profile-close").click();
              return { during, view: page.view(), focus: document.activeElement.id, left: page.walk(page.$("profile-body")).length, kept: page.$("f-debug").value === input.text };
            }""",
            file=profile.to_json(built()), text=pasted.FULL,
        )
        self.assertEqual(got, {"during": {"view": "profile", "focus": "profile-title"}, "view": "step-3", "focus": "step-3-title", "left": 0, "kept": True})

    def test_the_file_of_an_earlier_run_cannot_be_downloaded_after_the_inputs_changed(self):
        # Review of 3148e1f, finding 1: the file the operator downloads is the one of the form as it is.
        other = pasted.text(("n8nVersion: 3.3.0", "n8nVersion: 9.9.9"))
        checked_other = json.dumps(web.check_debug_info(debug_info.parse(other)))
        self.assertIn('"9.9.9"', checked_other)
        got = run_page(
            """async (page, input) => {
              const state = async () => {
                const seen = { on4: page.go(4), next: page.visible("next-4"), stale: page.visible("report-stale"), report: page.visible("view-report"),
                               open: [5, 6].map((n) => page.go(n)) };
                page.go(4);
                seen.saved = (await page.download()) !== null;
                page.$("profile-download").click();  // the button itself, whatever step is on screen
                await page.settle();
                seen.files = page.saved();
                page.go(4);
                return seen;
              };
              const seen = {};
              await page.run(input.response);
              seen.fresh = await state();

              // 1. The debug information is changed and checked again, and no run follows.
              page.go(2);
              page.type("f-debug", input.other);
              await page.pressDebug();
              await page.finishCheck(input.checkedOther);
              seen.read = page.$("debug-read-rows").textContent;
              seen.otherText = await state();
              await page.submit();
              await page.finishRun(input.response);
              seen.ranAgain = await state();

              // 2. A source is changed, added or removed in step 3.
              page.type("f-url", "https://n8n.example.test");
              seen.sourceAdded = await state();
              page.type("f-url", "");
              seen.sourceRestored = await state();  // the form builds the same request again
              page.type("f-env", "EXECUTIONS_MODE=regular");
              seen.sourceChanged = await state();
              page.type("f-kube-ctx", "a context without a namespace");  // a form that cannot be sent at all
              seen.formInvalid = await state();
              page.type("f-kube-ctx", "");
              await page.submit();
              await page.finishRun(input.response);
              seen.ranThird = await state();

              // 3. A later run does not end with a report.
              await page.submit();
              await page.failRun();
              seen.failed = await state();
              seen.banner = page.visible("form-error");
              await page.submit();
              await page.finishRun(input.response);
              seen.ranFourth = await state();

              // An API key is cleared by the page after its run: that is not a change. Typing one again is.
              page.type("f-url", "https://n8n.example.test");
              page.type("f-apikey", "n8n_api_synthetic");
              await page.submit();
              await page.finishRun(input.response);
              seen.keyCleared = [page.$("f-apikey").value, await state()];
              page.type("f-apikey", "n8n_api_synthetic");
              seen.keyTyped = await state();
              return { ...seen, runs: page.sent.length };
            }""",
            response=run_response(), other=other, checkedOther=checked_other,
        )  # fmt: skip
        current = lambda files: {"on4": "step-4", "next": True, "stale": False, "report": True, "open": ["step-5", "step-6"], "saved": True, "files": files}  # noqa: E731
        earlier = lambda files: {"on4": "step-4", "next": False, "stale": True, "report": True, "open": ["step-4", "step-4"], "saved": False, "files": files}  # noqa: E731
        self.assertEqual(got["fresh"], current(2))  # download() and the button: two files
        self.assertIn("9.9.9", got["read"])
        self.assertEqual(got["otherText"], earlier(2))  # the reviewer's steps: nothing more is saved
        self.assertEqual(got["ranAgain"], current(4))
        self.assertEqual(got["sourceAdded"], earlier(4))
        self.assertEqual(got["sourceRestored"], current(6))
        self.assertEqual(got["sourceChanged"], earlier(6))
        self.assertEqual(got["formInvalid"], earlier(6))
        self.assertEqual(got["ranThird"], current(8))
        self.assertEqual((got["failed"], got["banner"]), (earlier(8), True))
        self.assertEqual(got["ranFourth"], current(10))
        self.assertEqual(got["keyCleared"], ["", current(12)])
        self.assertEqual(got["keyTyped"], earlier(12))
        self.assertEqual(got["runs"], 6)
        # The earlier report is marked, in words, as an earlier run made from other inputs.
        self.assertIn('id="report-stale" class="notice notice--stale" role="status" hidden>', INDEX_HTML)
        self.assertIn("This is the report of an earlier run.", INDEX_HTML)
        gate = js_function("canOpen")
        self.assertIn("if (n >= 5 && !(report && report.profile && reportCurrent())) return false;", gate)
        self.assertEqual(APP_JS.count("reportInputs = "), 3)  # declared; emptied when a run starts; set when its report arrives
        for store in ("reportInputs)", "reportInputs,"):  # compared, and never shown, sent or stored
            self.assertNotIn(store, APP_JS)

    def test_the_numbers_of_step_three_are_a_lower_bound_and_say_so(self):
        # Review of 3148e1f, finding 3 and a nit. With a text that has no cluster section the environment
        # decides more checks than the ones that name it: the step says "at least", and why.
        read = debug_info.parse(pasted.NO_CLUSTER)
        checked = web.check_debug_info(read)
        alone = checked["coverage"]
        with mock.patch("n8n_healthcheck.collectors.collect", return_value=Snapshot(env={"EXECUTIONS_MODE": "queue"}, debug_info=read)):
            with_env = web.run_check({"env_text": "EXECUTIONS_MODE=queue\n", "debug_info_text": read})["coverage"]
        # The number under a source is not what a given file adds: that depends on what the file states.
        self.assertNotEqual(with_env["decided"] - alone["decided"], alone["waiting"]["env"])
        self.assertGreater(alone["unstated"], 1)
        got = run_page(
            """async (page, input) => {
              page.$("f-postgres").parent.disabled = true;  // psql is not on this machine: the source cannot be used
              page.go(2);
              page.type("f-debug", input.text);
              await page.pressDebug();
              await page.finishCheck(input.checked);
              return { unstated: page.$("gain-unstated").textContent, gains: ["url", "env", "postgres", "redis", "kubernetes"].map((source) => page.$("gain-" + source).textContent) };
            }""",
            text=pasted.NO_CLUSTER, checked=json.dumps(checked),
        )  # fmt: skip
        waiting = alone["waiting"]
        self.assertEqual(got["gains"], [
            f"At least {waiting['url']} checks can be decided with this source.",
            f"At least {waiting['env']} checks can be decided with this source.",
            "",  # a source that cannot be used advertises nothing
            f"At least {waiting['redis']} checks can be decided with this source.",
            f"At least {waiting['kubernetes']} checks can be decided with this source.",
        ])  # fmt: skip
        self.assertGreater(waiting["postgres"], 0)
        self.assertEqual(got["unstated"], f"{alone['unstated']} checks need a source that states a setting the debug information does not show. Not counted under any source below, though a source may decide them too.")
        intro = between_ids("gain-decided", "gain-unstated")
        self.assertIn("at least how many of the other checks can be decided with it. It is a lower bound, counted from the checks that name the source as one they lack.", intro)
        # No source is named by any check: the line says that, and promises nothing.
        nothing = {**checked, "coverage": {**alone, "waiting": dict.fromkeys(waiting, 0)}}
        got = run_page(
            """async (page, input) => {
              page.go(2);
              page.type("f-debug", input.text);
              await page.pressDebug();
              await page.finishCheck(input.checked);
              return page.$("gain-env").textContent;
            }""",
            text=pasted.NO_CLUSTER, checked=json.dumps(nothing),
        )  # fmt: skip
        self.assertEqual(got, "No check names this source as the one it lacks.")

    def test_the_numbers_of_step_five_are_the_runs_and_say_what_was_withheld_of_them(self):
        # Review of 3148e1f, finding 4: the heading is about the run, and a line follows what is withheld in the step.
        self.assertIn('<h3 id="coverage-title">How much this run decided</h3>', INDEX_HTML)
        self.assertNotIn("lets the reader assess", INDEX_HTML)
        got = run_page(
            """async (page, input) => {
              await page.run(input.response);
              page.go(5);
              const line = () => [page.visible("coverage-withheld"), page.$("coverage-withheld").textContent, page.$("coverage-decided").textContent];
              const seen = { none: line() };
              const ids = Object.keys(page.boxes()).filter((id) => id.startsWith("check:"));
              page.toggle(page.boxes()[ids[0]]);
              seen.one = line();
              page.toggle(page.boxes()[ids[1]]);
              seen.two = line();
              page.toggle(page.boxes()["check"]);
              seen.whole = line();
              page.toggle(page.boxes()["check"]);
              page.toggle(page.boxes()[ids[0]]);
              page.toggle(page.boxes()[ids[1]]);
              seen.back = line();
              return { ...seen, checks: ids.length };
            }""",
            response=test_response(),
        )
        decided = got["none"][2]
        self.assertRegex(decided, r"^This run decided \d+ of 24 checks\.$")
        self.assertEqual(got["checks"], 24)
        self.assertEqual(got["none"], [False, "", decided])
        self.assertEqual(got["one"], [True, "You withheld 1 of the 24 checks below: the file does not say how it ended.", decided])
        self.assertEqual(got["two"], [True, "You withheld 2 of the 24 checks below: the file does not say how they ended.", decided])
        self.assertEqual(got["whole"], [True, "You withheld the check outcome below: the file tells its reader none of this.", decided])
        self.assertEqual(got["back"], [False, "", decided])

    def test_a_400_about_something_else_is_still_the_banner(self):
        got = run_page(
            """async (page, input) => {
              await page.startRun();
              await page.finishRun(JSON.stringify({ error: "url must be an http:// or https:// URL with a host" }), 400);
              return { view: page.view(), field: page.visible("e-debug"), banner: page.visible("form-error") && page.$("form-error-title").textContent };
            }""",
        )
        self.assertEqual(got, {"view": "step-4", "field": False, "banner": "The server did not accept the request."})

    def test_a_paste_over_64_kb_is_stopped_in_the_page_next_to_its_field(self):
        got = run_page(
            """async (page, input) => {
              page.go(2);
              page.type("f-debug", input.text + "\\n".repeat(input.room + 1));
              await page.pressDebug();
              const over = { sent: page.sentChecks.length, error: page.visible("e-debug") && page.$("e-debug").textContent,
                             view: page.view(), focus: document.activeElement.id };
              page.type("f-debug", input.text + "\\n".repeat(input.room));
              await page.pressDebug();
              return { over, sent: page.sentChecks.length, bytes: new TextEncoder().encode(JSON.parse(page.sentChecks[0]).debug_info_text).length };
            }""",
            text=pasted.FULL, room=debug_info.MAX_BYTES - len(pasted.FULL.encode()),
        )  # fmt: skip
        self.assertEqual((got["over"]["sent"], got["over"]["view"], got["over"]["focus"]), (0, "step-2", "f-debug"))
        self.assertIn("the limit is 64 KB", got["over"]["error"])
        self.assertNotIn(pasted.MARK, got["over"]["error"])
        self.assertEqual((got["sent"], got["bytes"]), (1, debug_info.MAX_BYTES))

    def test_a_score_names_the_most_severe_finding_of_its_area_and_takes_its_colour(self):
        sent = cli.json_safe(web.run_check(web.parse_run_request(json.dumps({"debug_info_text": pasted.FULL}).encode())))
        finding = lambda area, severity: {"rule_id": "X-001", "severity": severity, "area": area, "title": "A title", "evidence": "e", "impact": "i", "recommendation": "r"}  # noqa: E731
        sent["findings"] = [finding("reliability", "critical"), finding("security", "warning"), finding("reliability", "info"), finding("performance", "info"), finding("other", "new")]
        sent["scores"] = [
            {"area": "reliability", "score": 55, "partial": False, "findings": 2},
            {"area": "security", "score": 85, "partial": True, "findings": 1},
            {"area": "performance", "score": 95, "partial": False, "findings": 1},
            {"area": "scalability", "score": 100, "partial": False, "findings": 0},
            {"area": "unread", "score": 100, "partial": True, "findings": 0},  # almost nothing was checked: not green
            {"area": "other", "score": 90, "partial": False, "findings": 1},  # a severity this page does not know
            {"area": "maintainability", "score": None, "partial": False, "findings": 0},
        ]
        got = run_page(
            """async (page, input) => {
              await page.startRun();
              await page.finishRun(input.response);
              const read = () => ({ scores: page.$("scores").children.map((card) => [card.className, card.textContent]), stats: page.$("stats").children.map((item) => item.className),
                                    findings: page.walk(page.$("findings")).filter((node) => node.tagName === "li").map((node) => [node.className, node.attributes["data-severity"]]) });
              const first = read();
              await page.submit();  // "Run again", on the same step
              await page.finishRun(input.withoutInfo);
              return { ...first, withoutInfo: read().stats };
            }""",
            raw=PATHS[0], response=json.dumps(sent, allow_nan=False), text=pasted.FULL,
            withoutInfo=json.dumps({**sent, "findings": [f for f in sent["findings"] if f["severity"] != "info"]}, allow_nan=False),
        )  # fmt: skip
        self.assertEqual(got["scores"], [
            ["score score--critical", "reliability55/ 1002 findings · worst: critical"],
            ["score score--partial score--warning", "security85/ 100Partial1 finding · worst: warning"],
            ["score score--info", "performance95/ 1001 finding · worst: info"],
            ["score score--ok", "scalability100/ 100No findings"],
            ["score score--partial", "unread100/ 100PartialNo findings"],
            ["score", "other90/ 1001 finding"],
            ["score score--none", "maintainabilityNot scoredNo data was collected"],
        ])  # fmt: skip
        self.assertEqual(got["stats"][:3], ["stat stat--critical", "stat stat--warning", "stat stat--info"])
        self.assertEqual(got["withoutInfo"][:3], ["stat stat--critical", "stat stat--warning", "stat"])  # a zero has no colour
        # A severity this page does not know is drawn as info, and its title is not coloured: the
        # stylesheet colours a title by the severity the finding really has, for the three known ones only.
        self.assertIn(["finding finding--info", "new"], got["findings"])
        css = (web.STATIC_DIR / "app.css").read_text(encoding="utf-8")
        self.assertNotIn("color", re.search(r"\n\.finding \.finding__title \{[^}]*\}", css).group())
        self.assertIn('.finding[data-severity="critical"] .finding__title,\n.finding[data-severity="warning"] .finding__title,\n.finding[data-severity="info"] .finding__title { color: var(--sev); }', css)

    def test_a_run_on_the_debug_information_alone_is_a_partial_report_not_a_failed_one(self):
        sent = web.run_check(web.parse_run_request(json.dumps({"debug_info_text": pasted.FULL}).encode()))
        response = json.dumps(cli.json_safe(sent), allow_nan=False)
        for raw in PATHS:
            got = run_page(
                """async (page, input) => {
                  await page.passDebug(input.text);
                  await page.continueSources();  // no other source
                  await page.submit();
                  await page.finishRun(input.response);
                  const view = page.view();
                  const next = page.visible("next-4");
                  const saved = await page.download();
                  const first = { view, next, sent: JSON.parse(page.sent[0]), label: page.$("status-label").textContent, partial: page.visible("status-partial"),
                           summary: page.$("summary").textContent, stats: page.$("stats").textContent,
                           points: page.visible("summary-points") && page.$("summary-points").textContent,
                           urgent: page.visible("urgent") && [page.$("urgent-title").textContent, page.$("urgent-text").textContent],
                           note: page.visible("status-note"), meta: page.$("report-meta").textContent,
                           scores: page.$("scores").textContent, scoresNote: page.$("scores-note").textContent,
                           assessed: page.$("not-assessed").textContent, share: page.$("share-body").textContent, saved,
                           report: page.$("view-report").textContent };
                  page.$("back-4").click();
                  const again = { view: page.view(), kept: page.$("f-debug").value === input.text };
                  const opened = await page.open(saved);
                  return { ...first, again, opened };
                }""",
                raw=raw, response=response, text=pasted.FULL,
            )  # fmt: skip
            with self.subTest(rawJSON=raw):
                self.assertEqual((got["view"], got["next"]), ("step-4", True))  # the report is on step 4, and step 5 is open
                self.assertEqual(got["sent"], {"debug_info_text": pasted.FULL})
                self.assertNotIn("could not run", got["label"])
                self.assertTrue(got["partial"])
                # The Summary of the report in parts: the counts, the first fix, then every other
                # sentence as the API wrote it, with its lines about the debug information.
                notes, top = sent["summary_notes"], sent["findings"][0]
                self.assertEqual(got["summary"], notes[0])
                self.assertEqual(got["points"], "".join(notes[1:]))
                self.assertIn("Debug information generated on 2026-11-19 was read.", got["points"])
                self.assertIn("rests on the debug information only", got["points"])
                counts = [sum(f["severity"] == s for f in sent["findings"]) for s in ("critical", "warning", "info")]
                self.assertEqual(got["stats"], f"{counts[0]} critical{counts[1]} warning{'' if counts[1] == 1 else 's'}{counts[2]} info0/6 data sources readdebug information read")
                self.assertEqual(sent["sources"], {"assessed": 0, "total": 6, "debug_info": True})
                self.assertEqual(got["urgent"], [top["title"], top["recommendation"]])
                self.assertFalse(got["note"])
                self.assertIn("n8n 3.3.0", got["meta"])
                self.assertEqual(got["scores"].count("Partial"), len(sent["scores"]))
                self.assertNotIn("Not scored", got["scores"])
                self.assertIn("reflect only the checks that ran", got["scoresNote"])
                self.assertEqual(got["assessed"].count("Not provided"), len(report.SECTIONS))
                # The share step and the viewer name the source and show the facts filled from the text.
                for shown in (got["share"], got["opened"]["shown"]):
                    self.assertIn("n8n debug information (debug_info)collected", shown)
                    self.assertIn("main.concurrency_limitunlimitedmeasuredfrom debug_infodebug information generated on 2026-11-19", shown)
                self.assertEqual((got["opened"]["view"], got["opened"]["error"]), ("profile", ""))
                self.assert_saved(got["saved"], sent["profile"], raw)
                # "Back" goes to the sources with the text still in its field, like the other sources.
                self.assertEqual(got["again"], {"view": "step-3", "kept": True})
                for text in (got["report"], got["saved"], got["opened"]["shown"], response):
                    self.assertNotIn(pasted.MARK, text)

    def test_a_check_that_could_not_run_shows_its_summary_whole_without_the_parts(self):
        response = run_response(Snapshot(), debug=False)  # with a debug information something was read, and the check runs
        sent = json.loads(response)
        self.assertEqual((sent["exit_code"], sent["summary_notes"]), (3, None))
        got = run_page(
            """async (page, input) => {
              await page.run(input.response);
              return { label: page.$("status-label").textContent, summary: page.$("summary").textContent,
                       parts: ["stats", "urgent", "summary-points"].map((id) => [page.visible(id), page.$(id).textContent]),
                       next: page.visible("next-4"), locked: [5, 6].map((n) => page.go(n)), saved: await page.download() };
            }""",
            response=response,
        )
        self.assertEqual(got["label"], "The check could not run")
        # An answer without a profile (the server gives none without a debug information): nothing to review or save.
        self.assertEqual((got["next"], got["locked"], got["saved"]), (False, ["step-4", "step-4"], None))
        self.assertEqual(got["summary"], sent["summary"])
        # "urgent" is the title and the text the page fills; its static label is not in the harness.
        self.assertEqual(got["parts"], [[False, ""]] * 3)

    def test_download_saves_exactly_what_is_ticked(self):
        response = run_response()
        sent = json.loads(response)["profile"]
        for raw in PATHS:
            got = run_page(
                """async (page, input) => {
                  await page.run(input.response);
                  const boxes = Object.keys(page.boxes());
                  for (const id of input.ids) page.toggle(page.boxes()[id]);
                  page.$("f-reason").value = "incident";
                  page.type("f-reference", "  ticket 4711 <b>x</b> ");
                  const first = await page.download();
                  const status = page.$("download-status").textContent;
                  const named = [page.$("file-name").textContent, page.$("file-holds").textContent];
                  page.toggle(page.boxes()[input.ids[0]]);  // changed my mind about the first one
                  return { rawJSON: page.rawJSON, view: page.view(), boxes, first, status, named, version: page.$("always-shared").textContent, second: await page.download(),
                           summary: page.$("share-summary").textContent };
                }""",
                raw=raw, response=response, ids=PAGE_WITHHELD,
            )  # fmt: skip
            with self.subTest(rawJSON=raw):
                self.assertEqual(got["rawJSON"], raw)
                self.assertEqual(got["view"], "step-6")
                # One box per entry, none missing, except the n8n version, whose row says why it has none.
                self.assertEqual(sorted(got["boxes"]), sorted(set(all_ids(sent)) - {"n8n.version"}))
                self.assertEqual(got["version"], "Always in the file")
                run = {"reason": "incident", "reference": "ticket 4711 <b>x</b>"}
                self.assert_saved(got["first"], profile.apply_withholding({**sent, "run": run}, PAGE_WITHHELD), raw)
                self.assert_saved(got["second"], profile.apply_withholding({**sent, "run": run}, PAGE_WITHHELD[1:]), raw)
                for saved in (got["first"], got["second"]):
                    self.assertEqual(json.loads(saved)["facts"][0], {"id": "n8n.version", "value": "2.40.1", "provenance": "measured", "source": "metrics", "detail": ""})
                name = f"n8n-profile-{sent['created_at'][:10]}.json"
                self.assertEqual(got["status"], f"Download started: {name}")
                self.assertEqual(got["named"][0], name)
                self.assertIn("2 of 67 facts, 2 of ", got["named"][1])  # step 6 says what the file holds, as step 5 left it
                self.assertIn("1 of 67 facts, 2 of ", got["summary"])

    def test_answers_are_saved_as_profile_py_writes_them(self):
        answers = {"hosting.model": "private_cloud", "worker.autoscaling": "no", "n8n.image_modified": "yes", MULTI: ["grafana", "prometheus"]}
        response = run_response()
        sent = json.loads(response)["profile"]
        declared, dropped = profile.apply_answers(sent, answers)
        self.assertEqual(dropped, [])
        for raw in PATHS:
            got = run_page(
                """async (page, input) => {
                  await page.run(input.response);
                  const groups = page.questions();
                  const seen = { block: page.visible("questions-block"), empty: page.visible("questions-empty"), ids: Object.keys(groups),
                                 atStart: Object.values(groups).flatMap((group) => Object.values(group)).filter((input) => input.checked).map((input) => input.value),
                                 types: Object.fromEntries(Object.entries(groups).map(([id, group]) => [id, [...new Set(Object.values(group).map((input) => input.type))].join()])),
                                 values: Object.fromEntries(Object.entries(groups).map(([id, group]) => [id, Object.keys(group)])),
                                 legends: page.walk(page.$("questions-list")).filter((node) => node.tagName === "legend").map((node) => node.textContent) };
                  page.choose(groups["hosting.model"]["private_cloud"]);
                  page.choose(groups["worker.autoscaling"]["no"]);
                  page.choose(groups["n8n.image_modified"]["yes"]);
                  page.choose(groups["proxy.kind"]["nginx"]);
                  page.choose(groups["proxy.kind"][""]);  // back to "No answer"
                  const tools = groups["observability.tools"];
                  page.toggle(tools["none"]);
                  page.toggle(tools["grafana"]);  // "none" gives way
                  page.toggle(tools["prometheus"]);  // ticked after grafana, saved before it
                  seen.noneGaveWay = !tools["none"].checked;
                  seen.first = await page.download();
                  seen.table = page.$("share-body").textContent;
                  seen.summary = page.$("share-summary").textContent;
                  seen.boxes = Object.keys(page.boxes()).length;
                  const notes = () => page.walk(page.$("questions-list")).filter((node) => node.className === "question__note" && !node.hidden).length;
                  seen.notesBefore = notes();
                  page.toggle(page.boxes()["worker.autoscaling"]);  // an answer, then withheld
                  page.toggle(page.boxes()["executions.mode"]);
                  seen.notesAfter = notes();
                  seen.second = await page.download();
                  seen.tableAfter = page.$("share-body").textContent;
                  page.toggle(tools["none"]);  // and the other way round
                  seen.othersGaveWay = !tools["grafana"].checked && !tools["prometheus"].checked;
                  seen.third = await page.download();
                  page.toggle(tools["none"]);  // nothing ticked: no answer
                  seen.fourth = await page.download();
                  return seen;
                }""",
                raw=raw, response=response,
            )  # fmt: skip
            with self.subTest(rawJSON=raw):
                # Kubernetes was read, so the orchestrator is measured and not asked about.
                self.assertEqual((got["block"], got["empty"]), (True, False))
                self.assertEqual(got["ids"], [q["id"] for q in questions.OPERATOR if q["id"] != "orchestrator"])
                self.assertEqual(got["atStart"], [""] * 13)  # "No answer" of each radio group, and no checkbox
                for question in questions.OPERATOR[:2] + questions.OPERATOR[3:]:
                    multi = question["kind"] == "multi"
                    self.assertEqual(got["types"][question["id"]], "checkbox" if multi else "radio")
                    self.assertEqual(got["values"][question["id"]], ([] if multi else [""]) + [v for v, _ in question["values"]])
                    self.assertTrue(any(legend.startswith(question["question"]) for legend in got["legends"]))
                self.assertEqual(len(got["legends"]), 14)
                self.assertTrue(got["noneGaveWay"] and got["othersGaveWay"])
                self.assert_saved(got["first"], declared, raw)
                self.assertIn("hosting.modelprivate_clouddeclared", got["table"])
                self.assertIn("worker.autoscalingnodeclared", got["table"])
                self.assertIn("observability.toolsprometheus: yes, grafana: yesdeclared", got["table"])
                self.assertIn("proxy.kindunknownnot answered", got["table"])
                self.assertIn("orchestratorkubernetesmeasured", got["table"])
                self.assertIn("Answered: 4 of 14 questions. Withheld: 0 of 67 facts", got["summary"])
                self.assertEqual(got["boxes"], len(all_ids(sent)) - 1)  # the n8n version has none
                self.assertEqual((got["notesBefore"], got["notesAfter"]), (0, 1))
                self.assert_saved(got["second"], profile.apply_withholding(declared, ["worker.autoscaling", "executions.mode"]), raw)
                self.assertIn("worker.autoscalingwithheld", got["tableAfter"])
                only_none = profile.apply_answers(sent, {**answers, MULTI: ["none"]})[0]
                self.assert_saved(got["third"], profile.apply_withholding(only_none, ["worker.autoscaling", "executions.mode"]), raw)
                unanswered = profile.apply_answers(sent, {k: v for k, v in answers.items() if k != MULTI})[0]
                self.assert_saved(got["fourth"], profile.apply_withholding(unanswered, ["worker.autoscaling", "executions.mode"]), raw)

    def test_every_question_can_be_answered_and_a_measured_fact_is_not_asked(self):
        without_kubernetes = dataclasses.replace(PLAIN, kubernetes=None)
        response = run_response(without_kubernetes)
        sent = json.loads(response)["profile"]
        scenario = """async (page, input) => {
          await page.run(input.response);
          const groups = page.questions();
          for (const [id, answer] of Object.entries(input.answers)) {
            if (!groups[id]) continue;
            if (Array.isArray(answer)) for (const value of answer) page.toggle(groups[id][value]);
            else page.choose(groups[id][answer]);
          }
          return { block: page.visible("questions-block"), empty: page.visible("questions-empty"), asked: Object.keys(groups).length,
                   count: page.$("questions-count").textContent, summary: page.$("share-summary").textContent, saved: await page.download() };
        }"""
        got = run_page(scenario, raw=PATHS[0], response=response, answers=EVERY_ANSWER)
        self.assertEqual((got["block"], got["empty"], got["asked"], got["count"]), (True, False, 15, "15 of 15 answered"))
        self.assertIn("Answered: 15 of 15 questions.", got["summary"])
        self.assert_saved(got["saved"], profile.apply_answers(sent, EVERY_ANSWER)[0], PATHS[0])
        # Every one of them measured (no probe can, today): nothing is asked, and a line says so.
        measured = copy.deepcopy(sent)
        for fact in measured["facts"]:
            if fact["id"] in questions.OPERATOR_BY_ID:
                fact.update(value="x", provenance="measured", source="env", detail="")
        got = run_page(scenario, raw=PATHS[0], response=json.dumps({**json.loads(response), "profile": measured}), answers=EVERY_ANSWER)
        self.assertEqual((got["block"], got["empty"], got["asked"], got["count"]), (True, True, 0, "Nothing to ask"))
        self.assertTrue(got["summary"].startswith("Withheld: "))
        self.assert_saved(got["saved"], measured, PATHS[0])
        # A server that sends no questions (an older one behind a newer page): the section is not shown, the rest works.
        got = run_page(scenario, raw=PATHS[0], response=response, answers=EVERY_ANSWER, no_questions=True)
        self.assertEqual((got["block"], got["asked"]), (False, 0))
        self.assert_saved(got["saved"], sent, PATHS[0])

    def test_the_copied_sheet_is_the_one_show_questions_prints(self):
        files = sheet_files()
        scenario = """async (page, input) => {
          const seen = [];
          for (const text of input.files) {
            const opened = await page.open(text);
            const status = page.walk(page.$("profile-body")).filter((node) => node.getAttribute("role") === "status")[1];  // after the call sheet's
            page.$("sheet-copy").click();
            await page.settle();
            const box = page.$("sheet-text");
            seen.push({ view: opened.view, shown: opened.shown, copied: page.copied.length, text: page.copied[page.copied.length - 1],
                        status: status.textContent, boxShown: !box.hidden, box: box.value });
            page.$("profile-close").click();
          }
          return seen;
        }"""
        for raw in PATHS:
            got = run_page(scenario, raw=raw, files=[profile.to_json(data) for _, data in files])
            for number, ((label, data), seen) in enumerate(zip(files, got), 1):
                with self.subTest(rawJSON=raw, file=label):
                    self.assertEqual((seen["view"], seen["copied"]), ("profile", number))
                    self.assertEqual(seen["text"], profile.render_questions(data))
                    self.assertEqual(seen["status"], "Question sheet copied to the clipboard as Markdown.")
                    self.assertFalse(seen["boxShown"])
                    # On the page: the same questions, the file's text as it is.
                    self.assertIn("Questions still open", seen["shown"])
                    facts = {}
                    for fact in data["facts"]:
                        facts.setdefault(fact["id"], fact)
                    for question in CATALOGUE["measured"] + CATALOGUE["operator"]:
                        is_open = question["id"] not in facts or facts[question["id"]]["provenance"] == "unknown"
                        self.assertEqual(f"{question['question']} {question['id']}" in seen["shown"], is_open, question["id"])
                    for question in CATALOGUE["conversation"]:
                        self.assertIn(question["question"] + question["why"], seen["shown"])
        # The browser refuses the clipboard: the same text is offered in a box, and a line says so.
        label, data = files[-2]
        got = run_page(scenario, raw=PATHS[0], files=[profile.to_json(data)], no_clipboard=True)[0]
        self.assertEqual((got["copied"], got["boxShown"]), (0, True))
        self.assertEqual(got["box"], profile.render_questions(data))
        self.assertIn("did not allow copying", got["status"])
        # Without the questions of the server there is no sheet, and the profile is shown all the same.
        got = run_page("async (page, input) => (await page.open(input.file))", raw=PATHS[0], file=profile.to_json(data), no_questions=True)
        self.assertEqual(got["view"], "profile")
        self.assertIn("The list of questions did not load", got["shown"])
        self.assertNotIn("Ask in conversation", got["shown"])

    def test_withhold_all_and_none_reach_every_entry(self):
        response = run_response()
        sent = json.loads(response)["profile"]
        got = run_page(
            """async (page, input) => {
              await page.run(input.response);
              const saved = {};
              for (const name of ["Withhold all facts", "Withhold all settings", "Withhold no facts", "Withhold no settings"]) {
                page.button(name).click();
                saved[name] = await page.download();
              }
              return saved;
            }""",
            raw=PATHS[0], response=response,
        )  # fmt: skip
        facts = [f["id"] for f in sent["facts"] if f["id"] != "n8n.version"]  # "all facts" leaves the version in the file
        settings = [profile.setting_id(s) for s in sent["settings"]]
        self.assertEqual(len(facts), 66)
        self.assertGreater(len(settings), 3)
        for name, ids in (
            ("Withhold all facts", facts),
            ("Withhold all settings", facts + settings),
            ("Withhold no facts", settings),
            ("Withhold no settings", []),
        ):
            with self.subTest(button=name):
                self.assert_saved(got[name], profile.apply_withholding(sent, ids), PATHS[0])

    # --- 0.7.1: the long parts of step 5 are sections that open and close -----------

    def test_the_sections_of_step_five_are_closed_on_arrival_and_their_summaries_count_what_is_true(self):
        response = full_response()
        sent = json.loads(response)["profile"]
        facts, settings, checks = len(sent["facts"]), len(sent["settings"]), len(sent["check"]["checks"])
        read = sum(state == "collected" for state in sent["sources"].values())
        asked = sum(fact["provenance"] == "unknown" and fact["id"] in questions.OPERATOR_BY_ID for fact in sent["facts"])
        self.assertGreater(min(facts, settings, checks, read, asked), 1)
        self.assertLess(read, len(sent["sources"]))
        rule = sent["check"]["checks"][0]["rule_id"]
        got = run_page(
            """async (page, input) => {
              const seen = {};
              await page.run(input.response);
              seen.view = page.go(5);
              seen.arrival = page.sections();
              // The operator opens two sections (the browser's own doing), then uses what is inside one.
              page.$("fold-facts").open = true;
              page.$("fold-check").open = true;
              page.toggle(page.boxes()["executions.mode"]);
              seen.oneFact = page.sections();
              // What happens in one section is counted in the summary of another that is closed.
              page.button("Withhold all settings").click();
              seen.allSettings = page.sections();
              page.button("Withhold no settings").click();
              page.toggle(page.boxes()["setting:instance:EXECUTIONS_MODE"]);
              page.choose(page.questions()["hosting.model"]["hybrid"]);
              page.toggle(page.questions()["observability.tools"]["grafana"]);
              page.toggle(page.boxes()["check:" + input.rule]);
              seen.several = page.sections();
              page.toggle(page.boxes()["check"]);
              seen.whole = page.sections()["fold-check"];
              page.toggle(page.boxes()["check"]);
              page.choose(page.questions()["hosting.model"][""]);  // back to "No answer"
              seen.back = page.sections();
              // Leaving the step and arriving again closes what was opened, all six of them; the counts are still the operator's.
              for (const id of Object.keys(page.sections())) page.$(id).open = true;
              seen.allOpen = page.sections();
              page.go(4);
              page.go(5);
              seen.again = page.sections();
              seen.saved = JSON.parse(await page.download());
              return seen;
            }""",
            raw=PATHS[0], response=response, rule=rule,
        )  # fmt: skip
        ids = ["questions-block", "fold-always", "fold-facts", "fold-settings", "fold-check"]
        state = lambda sections: [(sections[i]["open"], sections[i]["count"]) for i in ids]  # noqa: E731
        self.assertEqual(got["view"], "step-5")
        # The sixth, "What the others need", is the first on the page; nothing done in this test changes its count.
        self.assertEqual(list(got["arrival"]), ["coverage-fold", *ids])
        undecided = 24 - json.loads(response)["coverage"]["decided"]
        self.assertGreater(undecided, 1)
        for moment in ("arrival", "oneFact", "allSettings", "several", "back", "again"):
            self.assertEqual(got[moment]["coverage-fold"], {"open": False, "count": f"{undecided} checks not decided"}, moment)
        self.assertEqual([section["open"] for section in got["allOpen"].values()], [True] * 6)
        self.assertEqual([section["open"] for section in got["again"].values()], [False] * 6)
        self.assertEqual([got["arrival"][i].get("name") for i in ids[1:]], ["Always in the file", "Facts", "Settings", "Check outcome"])
        sources = f"{read} of {len(sent['sources'])} sources read"
        self.assertEqual(
            state(got["arrival"]),
            [(False, f"0 of {asked} answered"), (False, sources), (False, f"{facts} written, 0 withheld"),
             (False, f"{settings} written, 0 withheld"), (False, f"{checks} checks, 0 withheld")],
        )  # fmt: skip
        # A section the operator opened stays open while its rows are rebuilt, and no other opens.
        self.assertEqual(
            state(got["oneFact"]),
            [(False, f"0 of {asked} answered"), (False, sources), (True, f"{facts - 1} written, 1 withheld"),
             (False, f"{settings} written, 0 withheld"), (True, f"{checks} checks, 0 withheld")],
        )  # fmt: skip
        self.assertEqual(state(got["allSettings"])[3], (False, f"0 written, {settings} withheld"))
        self.assertEqual(
            state(got["several"]),
            [(False, f"2 of {asked} answered"), (False, sources), (True, f"{facts - 1} written, 1 withheld"),
             (False, f"{settings - 1} written, 1 withheld"), (True, f"{checks} checks, 1 withheld")],
        )  # fmt: skip
        self.assertEqual((got["whole"]["open"], got["whole"]["count"]), (True, "The whole outcome is withheld"))
        self.assertEqual(state(got["back"])[0], (False, f"1 of {asked} answered"))
        self.assertEqual(state(got["back"])[4], (True, f"{checks} checks, 1 withheld"))
        self.assertEqual([open_ for open_, _ in state(got["again"])], [False] * 5)
        self.assertEqual([count for _, count in state(got["again"])], [count for _, count in state(got["back"])])
        # The summaries counted what the file holds.
        saved = got["saved"]
        self.assertEqual(sum(fact["provenance"] == "withheld" for fact in saved["facts"]), 1)
        self.assertEqual(sum(setting["state"] == "withheld" for setting in saved["settings"]), 1)
        self.assertEqual(sum(check["outcome"] == "withheld" for check in saved["check"]["checks"]), 1)
        self.assertEqual(sum(fact["provenance"] == "declared" for fact in saved["facts"]), 1)
        self.assertEqual(sum(state == "collected" for state in saved["sources"].values()), read)

    def test_a_section_that_holds_an_entry_new_in_the_run_and_not_withheld_is_open_on_arrival(self):
        # The notice "New in this run and not withheld" names entries the operator has to look at:
        # a closed section must not hide them.
        env_only = run_response(dataclasses.replace(PLAIN, kubernetes=None))
        with_kubernetes = run_response()
        scenario = """async (page, input) => {
          const open = () => Object.entries(page.sections()).filter(([, section]) => section.open).map(([id]) => id);
          await page.run(input.first);
          for (const name of input.press) page.button(name).click();
          const seen = { first: (page.go(5), open()) };
          page.go(4);
          page.$("back-4").click();
          await page.continueSources();
          await page.run(input.second);
          seen.notice = page.visible("share-new") && page.$("share-new-text").textContent;
          seen.second = (page.go(5), open());
          // The operator can close it again, and withholding the entry does not close or open anything.
          page.$("fold-settings").open = false;
          page.toggle(page.boxes()["executions.mode"]);
          seen.closed = open();
          return seen;
        }"""
        got = run_page(scenario, first=env_only, second=with_kubernetes, press=[])
        self.assertEqual(got["notice"], "2 entries: setting:main:EXECUTIONS_MODE, setting:main:N8N_HOST.")
        self.assertEqual((got["first"], got["second"], got["closed"]), ([], ["fold-settings"], []))
        # Every new entry is withheld by the operator's earlier "Withhold all": nothing is named, nothing opens.
        got = run_page(scenario, first=env_only, second=with_kubernetes, press=["Withhold all settings"])
        self.assertEqual((got["notice"], got["first"], got["second"]), (False, [], []))
        # New facts and new checks open their own sections (a profile of another shape than a real run gives,
        # since facts and checks have the same ids in every run).
        fewer = json.loads(full_response())
        fewer["profile"]["facts"] = [fact for fact in fewer["profile"]["facts"] if fact["id"] != "executions.mode"]
        fewer["profile"]["check"]["checks"] = fewer["profile"]["check"]["checks"][1:]
        got = run_page(scenario, first=json.dumps(fewer), second=full_response(), press=[])
        self.assertEqual(got["second"], ["fold-facts", "fold-check"])

    def test_step_five_keeps_outside_the_sections_what_the_operator_must_see_and_has_its_buttons_twice(self):
        step = between_ids("step-5", "step-6")
        order = [
            'id="step-5-title"', 'id="coverage-block"', 'id="share-block"', 'id="share-kept"', 'id="share-new"', 'id="f-reason"', 'id="f-reference"', 'id="e-reference"',
            '<p class="block__note share-note"><strong>Every row is its own entry.</strong>', 'id="back-5-top"', 'id="next-5-top"',
            '<details class="fold" id="questions-block" hidden>', 'id="share-body"', 'id="share-status"', 'id="back-5"', 'id="next-5"', 'id="share-summary"',
        ]  # fmt: skip
        places = [step.index(piece) for piece in order]
        self.assertEqual(places, sorted(places))
        # Nothing of the list above is inside a section: of the two static ones, the first is inside "How much this run
        # decided" and ends before "What goes in the file"; the second starts after the list and ends before the rendered ones.
        self.assertEqual(re.findall(r"<details[^>]*>", step), ['<details class="fold" id="coverage-fold" hidden>', '<details class="fold" id="questions-block" hidden>'])
        self.assertLess(step.index("</details>"), step.index('id="share-block"'))
        self.assertLess(step.rindex("</details>"), step.index('id="share-body"'))
        self.assertIn('<summary><span class="chevron" aria-hidden="true"></span><span class="fold__head"><h4 class="fold__name" id="questions-title">A few questions</h4> <span class="fold__count" id="questions-count"></span></span></summary>', step)
        # Both "Continue" submit the one form, so both pass the check of the reference; both "Back" go to step 4.
        self.assertIn('<button type="submit" class="btn btn--primary" id="next-5-top">Continue</button>', step)
        self.assertIn('<button type="submit" class="btn btn--primary" id="next-5">Continue</button>', step)
        self.assertLess(step.index('<form id="share-form"'), step.index('id="next-5-top"'))
        self.assertIn('["back-5", 4], ["back-5-top", 4]', APP_JS)
        got = run_page(
            """async (page, input) => {
              await page.run(input.response);
              page.go(5);
              const back = (page.$("back-5-top").click(), page.view());
              await page.submit();
              return { back, during: ["back-5", "next-5", "back-5-top", "next-5-top"].map((id) => page.$(id).disabled) };
            }""",
            response=run_response(),
        )
        self.assertEqual(got, {"back": "step-4", "during": [True] * 4})
        # The rendered sections are <details> too, made closed; whether one is open is read from the page and kept nowhere else.
        sections = js_function("profileSections")
        self.assertIn('el("details", { class: "fold", id: `fold-${id}` },', sections)
        self.assertEqual(APP_JS.count(".open = "), 2)  # on arrival at the step, and when the rows are rebuilt
        self.assertIn("if (n === 5 && arriving) closeSections();", js_function("showStep"))

    def test_a_reference_that_cannot_be_stored_stops_the_download(self):
        got = run_page(
            """async (page, input) => {
              await page.run(input.response);
              page.type("f-reference", "x".repeat(201));
              page.go(5);
              const refused = { saved: await page.download(), error: page.visible("e-reference") && page.$("e-reference").textContent,
                                invalid: page.$("f-reference").getAttribute("aria-invalid"), view: page.view(), focus: document.activeElement.id };
              page.type("f-reference", "x".repeat(200));
              return { refused, errorAfter: page.visible("e-reference"), saved: JSON.parse(await page.download()).run.reference.length };
            }""",
            raw=PATHS[0], response=run_response(),
        )  # fmt: skip
        self.assertIsNone(got["refused"]["saved"])
        self.assertIn("201 characters", got["refused"]["error"])
        self.assertEqual(got["refused"]["invalid"], "true")
        self.assertEqual((got["refused"]["view"], got["refused"]["focus"]), ("step-5", "f-reference"))  # step 6 does not open
        self.assertFalse(got["errorAfter"])
        self.assertEqual(got["saved"], 200)

    def test_a_new_run_keeps_what_the_operator_chose(self):
        # Until 0.6.0 a new run started from nothing. Since 0.7.0 an entry that was withheld stays withheld
        # when the new run still has it, and the answers, the reason and the reference are kept.
        first = run_response()
        without_kubernetes = run_response(dataclasses.replace(PLAIN, kubernetes=None, n8n_version="2.41.0"))  # no setting of "main"
        third = run_response(dataclasses.replace(PLAIN, n8n_version="2.41.0"))
        answers = {"hosting.model": "hybrid", MULTI: ["grafana"]}
        run = {"reason": "incident", "reference": "ticket of the first run"}
        for raw in PATHS:
            got = run_page(
                """async (page, input) => {
                  await page.run(input.first);
                  const keptNote = [page.visible("share-kept")];
                  for (const id of input.ids) page.toggle(page.boxes()[id]);
                  page.$("f-reason").value = "incident";
                  page.type("f-reference", "ticket of the first run");
                  page.choose(page.questions()["hosting.model"]["hybrid"]);
                  page.toggle(page.questions()["observability.tools"]["grafana"]);
                  const seen = [];
                  for (const response of [input.second, input.third]) {
                    page.$("back-4").click();  // back to the sources, then a new run
                    await page.continueSources();
                    await page.run(response);
                    const chosen = Object.values(page.questions()).flatMap((group) => Object.values(group)).filter((input) => input.checked && input.value);
                    keptNote.push(page.visible("share-kept"));
                    seen.push({ ticked: Object.entries(page.boxes()).filter(([, box]) => box.checked).map(([id]) => id), chosen: chosen.map((input) => input.value),
                                reason: page.$("f-reason").value, reference: page.$("f-reference").value, summary: page.$("share-summary").textContent,
                                saved: await page.download() });
                  }
                  return { seen, keptNote };
                }""",
                raw=raw, first=first, second=without_kubernetes, third=third, ids=PAGE_WITHHELD,
            )  # fmt: skip
            with self.subTest(rawJSON=raw):
                self.assertEqual(got["keptNote"], [False, True, True])
                for seen, response in zip(got["seen"], (without_kubernetes, third)):
                    sent = json.loads(response)["profile"]
                    still_there = [item for item in PAGE_WITHHELD if item in all_ids(sent)]
                    self.assertEqual(sorted(seen["ticked"]), sorted(still_there))
                    self.assertEqual((seen["chosen"], seen["reason"], seen["reference"]), (["hybrid", "grafana"], "incident", "ticket of the first run"))
                    self.assertIn("Answered: 2 of ", seen["summary"])
                    expected = profile.apply_withholding({**profile.apply_answers(sent, answers)[0], "run": run}, still_there)
                    self.assert_saved(seen["saved"], expected, raw)
                    self.assertIn('"2.41.0"', seen["saved"])  # the new run's values, the operator's choices
                # The setting of the main container is not in the second run, and is withheld again when the third brings it back.
                self.assertNotIn("setting:main:N8N_HOST", got["seen"][0]["ticked"])
                self.assertIn("setting:main:N8N_HOST", got["seen"][1]["ticked"])

    def test_a_withheld_setting_does_not_come_back_under_another_scope_in_a_later_run(self):
        # Review of 3148e1f, finding 2. A setting's id holds its scope, so the same variable read from
        # another source is another entry: it must not arrive in the file unnoticed.
        env_only = run_response(dataclasses.replace(PLAIN, kubernetes=None))
        with_kubernetes = run_response()
        first, second = json.loads(env_only)["profile"], json.loads(with_kubernetes)["profile"]
        self.assertEqual([profile.setting_id(s) for s in first["settings"]], ["setting:instance:EXECUTIONS_DATA_PRUNE", "setting:instance:EXECUTIONS_MODE", "setting:instance:WEBHOOK_URL"])
        new = ["setting:main:EXECUTIONS_MODE", "setting:main:N8N_HOST"]
        self.assertEqual([profile.setting_id(s) for s in second["settings"]][3:], new)
        scenario = """async (page, input) => {
          const read = async () => ({ summary: page.$("share-summary").textContent, kept: page.visible("share-kept"), fresh: page.visible("share-new") && page.$("share-new-text").textContent,
                                      why: page.$("share-new-why").textContent,
                                      ticked: Object.entries(page.boxes()).filter(([id, box]) => box.checked && id.startsWith("setting")).map(([id]) => id),
                                      saved: JSON.parse(await page.download()).settings });
          const again = async (response) => { page.$("back-4").click(); await page.continueSources(); await page.run(response); };
          await page.run(input.first);
          for (const name of input.press) page.button(name).click();
          for (const id of input.tick) page.toggle(page.boxes()[id]);
          const before = await read();
          await again(input.second);
          const after = await read();
          for (const id of input.untick) page.toggle(page.boxes()[id]);
          const changed = await read();
          await again(input.first);
          await again(input.second);
          return { before, after, changed, third: await read() };
        }"""
        state = lambda saved: {profile.setting_id(s): (s["state"], s["value"]) for s in saved}  # noqa: E731

        # The reviewer's steps: "Withhold all settings", then a run that also reads Kubernetes.
        got = run_page(scenario, first=env_only, second=with_kubernetes, press=["Withhold all settings"], tick=[], untick=[])
        self.assertIn("3 of 3 settings", got["before"]["summary"])
        self.assertIn("5 of 5 settings", got["after"]["summary"])
        self.assertEqual(set(state(got["after"]["saved"]).values()), {("withheld", None)})
        self.assertEqual((got["after"]["kept"], got["after"]["fresh"]), (True, False))  # nothing is new and not withheld

        # One setting withheld: the same variable under the scope the later run brings is withheld too,
        # and the other new entry, which the operator has not seen, is named with its count and its id.
        got = run_page(scenario, first=env_only, second=with_kubernetes, press=[], tick=["setting:instance:EXECUTIONS_MODE"], untick=[])
        self.assertEqual(got["after"]["ticked"], ["setting:instance:EXECUTIONS_MODE", "setting:main:EXECUTIONS_MODE"])
        saved = state(got["after"]["saved"])
        self.assertEqual((saved["setting:main:EXECUTIONS_MODE"], saved["setting:main:N8N_HOST"]), (("withheld", None), ("set", None)))
        self.assertNotIn("queue", json.dumps([s for s in got["after"]["saved"] if s["name"] == "EXECUTIONS_MODE"]))
        self.assertEqual(got["after"]["fresh"], "1 entry: setting:main:N8N_HOST.")
        # Second review, nit 1: one entry is "it", and "new" is against every run so far, not the last one.
        self.assertEqual(got["after"]["why"], "No run before this one listed it, so you have not reviewed it yet: it is in the lists below.")
        self.assertIn("2 of 5 settings", got["after"]["summary"])
        # Later the entries are no longer new: nothing is named, and each row is as the operator left it.
        self.assertEqual((got["third"]["fresh"], got["third"]["ticked"]), (False, got["after"]["ticked"]))

        # A row the operator unticks in the later run stays unticked: it is their choice for that row.
        got = run_page(scenario, first=env_only, second=with_kubernetes, press=[], tick=["setting:instance:EXECUTIONS_MODE"], untick=["setting:main:EXECUTIONS_MODE"])
        self.assertEqual(got["changed"]["fresh"], "2 entries: setting:main:EXECUTIONS_MODE, setting:main:N8N_HOST.")
        self.assertEqual(got["changed"]["why"], "No run before this one listed them, so you have not reviewed them yet: they are in the lists below.")
        self.assertNotIn("in the run before", INDEX_HTML + APP_JS)
        self.assertEqual(got["third"]["ticked"], ["setting:instance:EXECUTIONS_MODE"])
        self.assertEqual(state(got["third"]["saved"])["setting:main:EXECUTIONS_MODE"], ("value", "queue"))

        # "Withhold no settings" takes "Withhold all" back: the new entries arrive as any other, and are named.
        got = run_page(scenario, first=env_only, second=with_kubernetes, press=["Withhold all settings", "Withhold no settings"], tick=[], untick=[])
        self.assertEqual((got["after"]["ticked"], got["after"]["fresh"]), ([], "2 entries: setting:main:EXECUTIONS_MODE, setting:main:N8N_HOST."))

        # Nothing was withheld at all: the new entries are still named.
        got = run_page(scenario, first=env_only, second=with_kubernetes, press=[], tick=[], untick=[])
        self.assertEqual((got["after"]["kept"], got["after"]["fresh"]), (False, "2 entries: setting:main:EXECUTIONS_MODE, setting:main:N8N_HOST."))
        self.assertEqual(got["before"]["fresh"], False)  # the first run has nothing "new"
        # Facts and checks have the same ids whatever the sources, so their choices hold by id.
        self.assertEqual([f["id"] for f in first["facts"]], [f["id"] for f in second["facts"]])
        self.assertEqual([c["rule_id"] for c in first["check"]["checks"]], [c["rule_id"] for c in second["check"]["checks"]])

    def test_open_a_profile_is_off_during_a_run_and_back_on_after_it_however_it_ends(self):
        saved_file = profile.to_json(built())
        got = run_page(
            """async (page, input) => {
              const field = page.$("f-profile");
              const state = () => ({ view: page.view(), off: field.disabled, why: page.visible("h-profile"),
                                     stale: page.visible("e-profile"), error: page.visible("form-error") });
              const seen = { before: state() };
              const endings = {
                "a report": () => page.finishRun(input.response),
                "no answer": () => page.failRun(),
                "an error of the server": () => page.finishRun('{"error": "boom"}', 500),
                "an answer that is no report": () => page.finishRun("{}"),
                "an answer that is not JSON": () => page.finishRun("<html>"),
              };
              for (const [name, end] of Object.entries(endings)) {
                await page.startRun();
                const during = state();
                during.opened = await page.open(input.file);  // a file that arrives all the same
                await end();
                seen[name] = { during, after: state() };
              }
              seen.openedAfter = await page.open(input.file);
              return seen;
            }""",
            raw=PATHS[0], response=run_response(), file=saved_file,
        )  # fmt: skip
        idle = {"view": "step-4", "off": False, "why": False, "stale": False, "error": False}  # a run and its result are on step 4
        self.assertEqual(got.pop("before"), {**idle, "view": "step-1"})
        self.assertEqual(got.pop("openedAfter")["view"], "profile")
        self.assertEqual(len(got), 5)
        for name, seen in got.items():
            with self.subTest(run_ends_with=name):
                opened = seen["during"].pop("opened")
                self.assertEqual(seen["during"], {**idle, "off": True, "why": True})
                self.assertEqual((opened["view"], opened["elements"]), ("step-4", 0))
                self.assertIn("A health check is running", opened["error"])
                # Afterwards the field is usable again, and the result or the error is on screen.
                if name == "a report":
                    self.assertEqual(seen["after"], idle)
                else:
                    self.assertEqual(seen["after"], {**idle, "error": True})

    def test_a_file_is_shown_only_when_validate_accepts_it(self):
        files = mutated_files()
        refused = [(label, text) for label, text in files if not python_accepts(text)]
        accepted = [(label, text) for label, text in files if python_accepts(text)]
        # Every way a number can be written, and a spread of the rest: the full set is compared in PageCodeTest.
        chosen = [f for f in files if f[0].startswith("NUMBER ")] + refused[::9] + accepted[::9]
        self.assertGreater(len(chosen), 150)
        for raw in PATHS:
            got = run_page(
                """async (page, input) => {
                  const seen = [];
                  for (const text of input.files) {
                    const opened = await page.open(text);
                    opened.meta = page.$("profile-meta").textContent;
                    if (opened.view === "profile") page.$("profile-close").click();
                    opened.left = page.walk(page.$("profile-body")).length + page.$("profile-meta").textContent.length;
                    seen.push(opened);
                  }
                  return seen;
                }""",
                raw=raw, files=[text for _, text in chosen],
            )  # fmt: skip
            for (label, text), opened in zip(chosen, got):
                if not raw and label.startswith("NUMBER "):
                    continue  # an older browser cannot tell 1.0 from 1: compared in PageCodeTest
                with self.subTest(rawJSON=raw, file=label):
                    if python_accepts(text):
                        self.assertEqual((opened["view"], opened["error"]), ("profile", ""))
                        self.assertGreater(opened["elements"], 100)
                        self.assertIn("n8n-profile.json", opened["meta"])
                    else:
                        # Refused: a message, and nothing of the file anywhere on the page.
                        self.assertEqual((opened["view"], opened["elements"], opened["shown"], opened["meta"]), ("step-1", 0, "", ""))
                        self.assertNotEqual(opened["error"], "")
                    self.assertEqual(opened["left"], 0)  # and nothing is kept after "Back to start"

    def test_an_opened_file_shows_what_show_profile_prints(self):
        base = profile.apply_withholding(built(), ["n8n.version", "setting:main:N8N_HOST"])
        base["run"] = {"reason": "pre_upgrade", "reference": "change 1234"}
        got = run_page("async (page, input) => (await page.open(input.file)).shown", raw=PATHS[0], file=profile.to_json(base))
        printed = profile.render_markdown(base)
        self.assertIn("change 1234", got)
        self.assertIn("Before an upgrade (pre_upgrade)", got)
        for fact in base["facts"]:
            self.assertIn(fact["id"], got)
            if fact["provenance"] == "measured" and isinstance(fact["value"], (bool, str)):
                self.assertIn(f"{fact['id']}{profile._shown(fact['value'])}measured", got)
                self.assertIn(f"| {fact['id']} | {profile._shown(fact['value'])} | measured |", printed)
            if fact["detail"]:
                self.assertIn(fact["detail"], got)
        self.assertIn("n8n.versionwithheld", got)
        self.assertIn("N8N_HOSTwithheld", got)
        self.assertIn("WEBHOOK_URLset (value not written)", got)
        self.assertIn("reliability85/100", got)
        self.assertIn("A title", got)

    def test_text_of_a_file_only_ever_becomes_text(self):
        mark = "<img src=x onerror=alert(1)><script>alert(2)</script>"
        hostile = built()
        hostile["tool_version"] = hostile["created_at"] = mark
        hostile["sources"][mark] = "failed"
        hostile["facts"].append({"id": mark + ".x", "value": {mark: {mark: mark}}, "provenance": "declared", "source": mark, "detail": mark})
        hostile["facts"].append({"id": mark + ".y", "value": None, "provenance": "withheld", "source": None, "detail": ""})  # named on the sheet
        hostile["facts"][0] = {"id": "n8n.version", "value": None, "provenance": "unknown", "source": None, "detail": mark}  # its detail too
        hostile["settings"].append({"scope": mark, "name": mark, "state": "value", "value": mark})
        hostile["check"] = {
            "partial": True,
            "scores": [{"area": mark, "score": None}],
            "findings": [{"rule_id": mark, "severity": name, "area": mark, "title": mark} for name in (mark, "constructor", "__proto__")],
        }
        profile.validate(hostile)
        got = run_page(
            """async (page, input) => {
              const opened = await page.open(input.file, input.mark + ".json");
              const made = page.walk(page.$("profile-body"));
              return { view: opened.view, shown: opened.shown, tags: page.tagsMade(), meta: page.$("profile-meta").textContent,
                       attributes: made.flatMap((node) => Object.entries(node.attributes).map(([name, value]) => name + "=" + value)) };
            }""",
            raw=PATHS[0], file=json.dumps(hostile), mark=mark,
        )  # fmt: skip
        self.assertEqual(got["view"], "profile")
        self.assertGreater(got["shown"].count(mark), 17)  # it is all there, as text
        self.assertIn(f"Which n8n version runs? n8n.version{mark}", got["shown"])
        self.assertIn(f"not questions to press on: {mark}.y.", got["shown"])
        self.assertIn(mark, got["meta"])
        # No element is named by the file, and no attribute holds text of the file.
        self.assertEqual(
            set(got["tags"]) - {"a", "option"},  # made by the page at start-up and on a download, not from a file
            {"section", "h3", "dl", "dt", "dd", "table", "thead", "tbody", "tr", "th", "td", "p", "span", "ul", "li", "wbr", "svg", "path"}
            | {"h4", "strong", "code", "div", "button", "textarea"}  # the question sheet and its copy button
            | {"ol"},  # the call sheet's findings
        )
        self.assertEqual([entry for entry in got["attributes"] if "<" in entry or "alert" in entry], [])
        self.assertLessEqual({entry.split("=")[0] for entry in got["attributes"]}, {"scope", "colspan", "translate", "viewBox", "aria-hidden", "focusable", "d", "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-dasharray"}
            | {"type", "id", "role", "aria-live", "rows", "readonly", "hidden", "aria-label"})  # of the sheet's own controls, fixed text


if __name__ == "__main__":
    unittest.main()
