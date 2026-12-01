/* Run-it-for-real exercises: the learner writes one Python expression, and
 * real Python (Pyodide, in the browser) evaluates it against several inputs.
 *
 * Why this exists next to quiz.js: the recall box only checks that some words
 * are present. It cannot tell `key=len` from `key=lambda w: len`, and that
 * difference is exactly what the max/key lessons teach. Only running the code
 * can tell them apart, so this component runs it.
 *
 * Usage:
 *   <div class="pyrun" data-pyrun data-answer="max(words, key=len)">
 *     <p class="task">Return the longest word.</p>
 *     <script type="text/plain" data-tests>
 *   words = ["pear", "banana", "kiwi"]   ||| "banana"
 *   words = ["ab", "cd"]                 ||| "ab"
 *     </script>
 *   </div>
 *
 * Each test line is `setup ||| expected`, or `setup ||| expected ||| max_ms`.
 * The setup runs first, then the learner's expression is evaluated in the same
 * namespace and compared with the expected value (same value AND same type, so
 * 6 is not accepted for "6"). With max_ms, the evaluation must also finish
 * within that many milliseconds: this is how a complexity exercise rejects the
 * slow version. Exercises keep the slow and fast versions far apart (>100x), so
 * the result does not depend on the machine.
 * The model answer is shown only after at least one attempt: reading an answer
 * before trying builds the feeling of knowing, not the knowing.
 */

(function () {
  "use strict";

  var PYODIDE_URL = "https://cdn.jsdelivr.net/pyodide/v0.26.4/full/";
  var pyodideReady = null;

  var RUNNER = [
    "import heapq, time",
    "from operator import itemgetter",
    "def _pyrun(expr, tests):",
    "    try:",
    "        code = compile(expr.strip(), '<your answer>', 'eval')",
    "    except SyntaxError as e:",
    "        return [('syntax', 'SyntaxError: ' + str(e.msg), '', '')]",
    "    out = []",
    "    for setup, expected, limit in tests:",
    "        ns = {'heapq': heapq, 'itemgetter': itemgetter}",
    "        exec(setup, ns)",
    "        want = eval(expected, ns)",
    "        try:",
    "            start = time.perf_counter()",
    "            got = eval(code, ns)",
    "            ms = (time.perf_counter() - start) * 1000",
    "            ok = got == want and type(got) is type(want)",
    "            shown = repr(got) if len(repr(got)) <= 60 else repr(got)[:57] + '...'",
    "            if limit:",
    "                fast = ms <= float(limit)",
    "                shown += ' (%d ms, limit %s ms%s)' % (ms, limit, '' if fast else ': too slow')",
    "                ok = ok and fast",
    "            out.append(('pass' if ok else 'fail', setup, shown, repr(want) if len(repr(want)) <= 60 else repr(want)[:57] + '...'))",
    "        except Exception as e:",
    "            out.append(('fail', setup, type(e).__name__ + ': ' + str(e), repr(want)))",
    "    return out",
  ].join("\n");

  function loadPython() {
    if (pyodideReady) return pyodideReady;
    pyodideReady = new Promise(function (resolve, reject) {
      var tag = document.createElement("script");
      tag.src = PYODIDE_URL + "pyodide.js";
      tag.onload = function () {
        window.loadPyodide({ indexURL: PYODIDE_URL })
          .then(function (py) { py.runPython(RUNNER); resolve(py); })
          .catch(reject);
      };
      tag.onerror = function () { reject(new Error("could not download Python")); };
      document.head.appendChild(tag);
    });
    return pyodideReady;
  }

  function parseTests(root) {
    var block = root.querySelector("[data-tests]");
    if (!block) return [];
    return block.textContent.split("\n")
      .map(function (line) { return line.trim(); })
      .filter(function (line) { return line.indexOf("|||") !== -1; })
      .map(function (line) {
        var parts = line.split("|||");
        return [parts[0].trim().replace(/;\s*/g, "\n"), parts[1].trim(), parts[2] ? parts[2].trim() : ""];
      });
  }

  function row(status, text) {
    var li = document.createElement("li");
    li.className = status;
    li.textContent = text;
    return li;
  }

  function init(root) {
    var tests = parseTests(root);
    var area = document.createElement("textarea");
    area.spellcheck = false;
    area.rows = 2;
    area.placeholder = "Type one expression, e.g.  max(...)";

    var run = document.createElement("button");
    run.className = "btn";
    run.textContent = "Run";

    var reveal = document.createElement("button");
    reveal.className = "btn btn-quiet";
    reveal.textContent = "Show a model answer";
    reveal.hidden = true;

    var status = document.createElement("p");
    status.className = "pyrun-status";

    var results = document.createElement("ul");
    results.className = "pyrun-results";

    var model = document.createElement("pre");
    model.className = "pyrun-model";
    model.hidden = true;
    model.textContent = root.getAttribute("data-answer") || "";

    var bar = document.createElement("div");
    bar.className = "pyrun-bar";
    bar.appendChild(run);
    bar.appendChild(reveal);

    root.appendChild(area);
    root.appendChild(bar);
    root.appendChild(status);
    root.appendChild(results);
    root.appendChild(model);

    area.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
        event.preventDefault();
        run.click();
      }
    });

    reveal.addEventListener("click", function () { model.hidden = false; });

    run.addEventListener("click", function () {
      results.innerHTML = "";
      if (!area.value.trim()) {
        status.textContent = "Write your attempt first. A wrong attempt teaches more than reading the answer.";
        return;
      }
      status.textContent = "Running… (the first run loads Python; a slow answer can take a few seconds)";
      run.disabled = true;

      loadPython().then(function (py) {
        return new Promise(function (resolve) { setTimeout(function () { resolve(py); }, 30); });
      }).then(function (py) {
        var fn = py.globals.get("_pyrun");
        var raw = fn(area.value, py.toPy(tests));
        var outcome = raw.toJs();
        raw.destroy();
        fn.destroy();

        var passed = 0;
        outcome.forEach(function (r) {
          if (r[0] === "syntax") {
            results.appendChild(row("fail", "✗  " + r[1] + "  (Python could not read the expression at all)"));
            return;
          }
          if (r[0] === "pass") passed += 1;
          var setup = r[1].replace(/\n/g, "; ");
          var text = r[0] === "pass"
            ? "✓  " + setup + "  →  " + r[2]
            : "✗  " + setup + "  →  got " + r[2] + ", expected " + r[3];
          results.appendChild(row(r[0], text));
        });
        status.textContent = passed === tests.length
          ? "All " + tests.length + " inputs pass."
          : passed + " of " + tests.length + " inputs pass. Read the first ✗ line, then try again.";
        reveal.hidden = false;
      }).catch(function (err) {
        status.textContent = "Python did not load (" + err.message + "). You can still run your answer in a terminal: python3 -c 'print(...)'.";
        reveal.hidden = false;
      }).then(function () { run.disabled = false; });
    });
  }

  document.querySelectorAll("[data-pyrun]").forEach(init);
})();
