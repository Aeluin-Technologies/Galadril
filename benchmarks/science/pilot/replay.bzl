"""Run each frozen method on only its own declared inputs in a networkless VM."""

load("@rules_python//python:defs.bzl", "py_binary", "py_test")
load("//benchmarks/eskg:worker.bzl", "LINUX_IMAGE")

_ROLES = ["discovery", "expert", "autonomous", "river", "forecast"]
_RIVER = "//benchmarks/science/river_eval:"
_SCORER = "replay/model/tools/scoring_tools.py"
_METHOD = [
    "replay/model/tools/baseline_methods.py",
    "replay/model/tools/tools.py",
    "replay/model/config/benchmark.yaml",
    "replay/model/config/method/var.yaml",
    "replay/model/config/data_preprocess/default_preprocessing.yaml",
]
_ROOT = "$(RULEDIR)/replay"

# Keep the launcher absolute so it can locate its runfiles after changing cwd.
_IN_REPLAY = 'tool="$$PWD/@tool"; cd "@root"; "$$tool"'


def _stage(name, srcs, outs, tool, command, public = False):
    native.genrule(
        name = name,
        srcs = srcs,
        outs = outs,
        tools = [tool],
        cmd = "set -eu; export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1; " + command.replace("@tool", "$(location %s)" % tool).replace("@root", _ROOT),
        exec_properties = {
            "container-image": LINUX_IMAGE,
            "network": "external" if public else "off",
            "workload-isolation-type": "firecracker",
        },
        tags = ["manual", "benchmark"] + (["requires-network"] if public else []),
        testonly = True,
    )

def _release(dataset, archive):
    _stage(
        "fetch_" + dataset,
        [],
        [archive],
        ":project",
        """cache=$$(mktemp -d)
        trap 'rm -rf "$$cache"' EXIT
        digest=$$(@tool fetch %s "$$cache")
        cp "$$cache/$$digest" "$@"
        """ % dataset,
        public = True,
    )

def _river_windows():
    _stage("river_sources", [], _METHOD + [_SCORER], ":fetch_model", _IN_REPLAY, public = True)
    windows = []
    summaries = []
    for i in range(5):
        path = "replay/frozen/window-%s.json" % i
        windows.append(path)
        _stage("window_%s" % i, ["replay/product.zip"], [path], _RIVER + "cohort", "@tool project @root %s > $@" % i)
        if i:
            for operation in ["preprocess", "var"]:
                result = "replay/frozen/%s-%s.json" % (operation, i)
                summaries.append(result)
                _stage(
                    "%s_%s" % (operation, i),
                    [path] + _METHOD,
                    [result],
                    _RIVER + "cli",
                    "@tool %s @root/model < $(location %s) > $@" % (operation, path),
                )
    native.filegroup(
        name = "river_pair",
        testonly = True,
        srcs = [windows[3], windows[4]],
        tags = ["manual"],
        visibility = ["//benchmarks/science/river_eval:__pkg__"],
    )
    return windows + summaries

def _grade_var(index):
    source = "replay/frozen/var-%s.json" % index
    output = "replay/score-%s.json" % index
    _stage(
        "grade_var_%s" % index,
        [source, "replay/product.zip", "replay/model/config/benchmark.yaml", _SCORER],
        [output],
        _RIVER + "cohort",
        """private=$$(mktemp -d)
        trap 'rm -rf "$$private"' EXIT
        mkdir "$$private/tools" "$$private/config"
        cp @root/product.zip "$$private/"
        cp @root/model/tools/scoring_tools.py "$$private/tools/"
        cp @root/model/config/benchmark.yaml "$$private/config/"
        @tool grade "$$private" %s < $(location %s) > $@
        """ % (index, source),
    )
    return output


def _coordinate(role, action, inputs, output):
    river = role in ("river", "forecast")
    archive = "replay/product.zip" if river else "replay/machine.zip"
    grade = action == "grade"
    extra = inputs if river else []
    if river and grade:
        extra = extra + [_SCORER]
    if grade:
        extra = extra + ["replay/" + role + ".out"]
    _stage(
        action + "_" + role,
        [archive] + extra,
        [output],
        ":coordinator",
        """cache=$$(mktemp -d)
        trap 'rm -rf "$$cache"' EXIT
        digest=$$(sha256sum $(location %s) | cut -d' ' -f1)
        cp $(location %s) "$$cache/$$digest"
        @tool %s %s "$$cache" @root %s > $@
        """ % (archive, archive, action, role, "< @root/%s.out" % role if grade else ""),
    )

def frozen_pilot():
    """Seal projections before inference and keep all grading outside the model."""
    _release("rivers", "replay/product.zip")
    _release("causrca", "replay/machine.zip")
    smoke = _river_windows()
    reports = [_grade_var(i) for i in range(1, 5)]
    for role in _ROLES:
        request = "replay/" + role + ".in"
        reply = "replay/" + role + ".out"
        result = "replay/" + role + ".json"
        inputs = [p for p in smoke if "/var-" not in p] + _METHOD
        _coordinate(role, "prepare", inputs, request)
        _stage(
            "predict_" + role,
            [request],
            [reply],
            ":worker",
            """test ! -e @root/product.zip && test ! -e @root/machine.zip || exit 1
            test ! -e @root/model/tools/scoring_tools.py
            test ! -e benchmarks/science/pilot/results/SHA256SUMS
            @tool < $< > $@
            """,
        )
        _coordinate(role, "grade", inputs, result)
        reports.extend([request, reply, result])

    py_test(
        name = "linux_replay",
        size = "large",
        srcs = ["diagnostics.py", "ledger.py", "linux_replay.py"],
        deps = ["//benchmarks/science:evidence", "@pip//pydantic"],
        imports = ["../.."],
        data = reports + smoke + [
            _RIVER + "smoke.sha256",
            "results/SHA256SUMS",
        ] + ["results/" + role + ".json" for role in _ROLES],
        exec_properties = {
            "test.container-image": LINUX_IMAGE,
            "test.network": "off",
            "test.workload-isolation-type": "firecracker",
        },
        tags = ["manual", "benchmark"],
    )

def _clock_batch(tool, index, inputs):
    """Allow a second autonomous view without any expert or archive access."""
    views = [path.replace("/batches/", "/clock/") for path in inputs[:-1]]
    response = "replay/clock/%s.out" % index
    _stage(
        "prepare_clock_%s" % index,
        inputs,
        views,
        tool,
        "@tool @root %s" % index,
    )
    _stage(
        "predict_clock_%s" % index,
        views,
        [response],
        ":official_worker",
        """test ! -e @root/machine.zip
        test ! -e @root/upstream/published.csv
        test ! -e @root/upstream/official.py
        test ! -e @root/batches
        @tool @root/clock/%s > $@
        """ % index,
    )
    return views + [response]

def upstream_controls():
    """Give each official comparator only one anonymous partition and prior."""
    upstream = "//benchmarks/science/causrca_eval:"
    worker = "replay/upstream/worker.py"
    grader = "replay/upstream/official.py"
    published = "replay/upstream/published.csv"
    _stage(
        "reference_sources",
        [upstream + "worker.py"],
        [worker, grader, published],
        upstream + "official.sh",
        "bash @tool --stage @root/upstream",
        public = True,
    )
    py_binary(
        name = "official_worker",
        srcs = [worker],
        main = worker,
        tags = ["manual"],
        testonly = True,
        deps = ["@pip//networkx", "@pip//pandas"],
    )
    py_binary(
        name = "official_grader",
        srcs = [grader],
        main = grader,
        tags = ["manual"],
        testonly = True,
        deps = [upstream + "causrca_eval", "@pip//numpy", "@pip//pandas", "@pip//networkx"],
    )

    # Nine partitions in source order per mode. Training, validation and
    # test are separate even for the methods that fit no parameters.
    batches = []
    replies = []
    anonymous_test = []
    expert_panels = []
    training = []
    planning = []
    clock = []
    evaluation = []
    counts = [13, 6, 6, 33, 5, 3, 26, 3, 5]
    for i, count in enumerate(counts + counts):
        directory = "replay/batches/%s/" % i
        cases = [directory + "case%s.csv" % ("00" + str(j))[-3:] for j in range(count)]
        if i >= len(counts):
            cases.append(directory + "edges.csv")
        batches.extend(cases)
        response = "replay/batches/%s.out" % i
        replies.append(response)
        if i % 3 == 0:
            training.extend(cases + [response])
        elif i < len(counts):
            planning.extend(cases + [response])
            clock.extend(_clock_batch(upstream + "run_clock_view", i, cases + [response]))
        else:
            evaluation.extend(cases + [response])
        if i % 3 == 2:
            anonymous_test.append(response)
            if i < len(counts):
                anonymous_test.extend(cases)
            else:
                expert_panels.extend(cases)
        _stage(
            "official_prediction_%s" % i,
            cases,
            [response],
            ":official_worker",
            """test ! -e @root/machine.zip
            test ! -e @root/upstream/published.csv
            test ! -e @root/upstream/official.py
            @tool @root/batches/%s > $@
            """ % i,
        )
    _stage(
        "official_partitions",
        ["replay/machine.zip"],
        batches,
        upstream + "project",
        _IN_REPLAY,
    )
    _stage(
        "bind_clock",
        planning + clock,
        ["replay/clock.sha256"],
        upstream + "run_clock_view",
        "@tool @root > $@",
    )
    # Keep the blinded replay and the custodian's archive in separate actions.
    for label, inputs in [
        ("triage_training", training),
        ("triage_autonomous", planning),
        ("clock_panels", clock + [":bind_clock"]),
        ("triage_expert", evaluation),
        ("diagnosis_rankings", anonymous_test),
        ("diagnosis_panels", expert_panels),
        ("diagnosis_archive", [":fetch_causrca"]),
    ]:
        native.filegroup(
            name = label,
            testonly = True,
            srcs = inputs,
            tags = ["manual"],
            visibility = ["//benchmarks/science/causrca_eval:__pkg__"],
        )
    reports = ["baseline.jsonl", "gcastle-coolant.json", "gcastle-probe.json"]
    _stage(
        "grade_references",
        replies + [published, "replay/machine.zip", "replay/discovery.json"],
        ["replay/" + name for name in reports],
        ":official_grader",
        _IN_REPLAY,
    )
    py_test(
        name = "upstream_replay",
        size = "large",
        srcs = ["diagnostics.py", "upstream_replay.py"],
        imports = ["../.."],
        deps = ["//benchmarks/science:evidence", "@pip//pydantic"],
        data = [
            ":grade_references",
            upstream + "baseline.jsonl",
            "results/gcastle-coolant.json",
            "results/gcastle-probe.json",
        ],
        exec_properties = {
            "test.container-image": LINUX_IMAGE,
            "test.network": "off",
            "test.workload-isolation-type": "firecracker",
        },
        tags = ["manual", "benchmark"],
    )

def path_replay():
    """Expose only blinded histories to the proposer and grade topology separately."""
    py_binary(
        name = "path_project",
        testonly = True,
        srcs = ["network.py", "path_project.py"],
        main = "path_project.py",
        imports = ["../.."],
        legacy_create_init = False,
        deps = ["//benchmarks/science/rivers"],
    )
    _stage(
        "project_path_windows",
        [":fetch_rivers"],
        ["replay/path-windows.jsonl"],
        ":path_project",
        "@tool $(location :fetch_rivers) > $@",
    )
    native.filegroup(
        name = "path_inputs",
        testonly = True,
        srcs = [":project_path_windows"],
        tags = ["manual"],
        visibility = ["//benchmarks/science/causal_memory:__pkg__"],
    )
    py_test(
        name = "path_reference",
        size = "medium",
        srcs = ["network.py", "path_reference.py"],
        data = [":fetch_rivers"],
        main = "path_reference.py",
        imports = ["../.."],
        legacy_create_init = False,
        exec_properties = {
            "test.container-image": LINUX_IMAGE,
            "test.network": "off",
            "test.workload-isolation-type": "firecracker",
        },
        tags = ["manual", "benchmark"],
        deps = [
            "//benchmarks/science:evidence",
            "//benchmarks/science/rivers",
        ],
    )

def transfer_replay():
    """Only explicit role requests can open a historical transfer cut."""
    py_binary(
        name = "transfer_input",
        testonly = True,
        srcs = ["transfer_input.py"],
        legacy_create_init = False,
        deps = [":transfer_cut"],
    )
    for region in ("bav", "east"):
        for role in ("current", "history", "reference"):
            stem = "transfer_%s_%s" % (region, role)
            _stage(
                "project_" + stem,
                [":fetch_rivers"],
                ["replay/" + stem],
                ":transfer_input",
                "@tool $(location :fetch_rivers) %s %s > $@" % (region, role),
            )
            native.filegroup(
                name = stem,
                testonly = True,
                srcs = [":project_" + stem],
                tags = ["manual"],
                visibility = ["//benchmarks/science/causal_memory:__pkg__"],
            )
