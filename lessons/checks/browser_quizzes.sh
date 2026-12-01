#!/bin/sh
# Browser check: load a copy of a built course in headless Chrome, click a wrong option in
# every quiz, and count the quizzes that then show feedback and mark the correct option.
# Usage: sh lessons/checks/browser_quizzes.sh lessons/0007-complexity-course.html
set -e
page="$1"
copy="$(dirname "$page")/.quizcheck-$(basename "$page")"
probe='<script>
document.querySelectorAll("[data-quiz]").forEach(function (q) {
  var wrong = q.querySelector(".opt:not([data-correct])");
  if (wrong) wrong.click();
});
var quizzes = document.querySelectorAll("[data-quiz]"), ok = 0;
quizzes.forEach(function (q) {
  var fb = q.querySelector(".feedback");
  var marked = q.querySelector(".opt.correct[data-correct]");
  if (fb && fb.textContent.trim() && marked) ok++;
});
var sups = Array.from(document.querySelectorAll("sup")).filter(function (s) {
  return getComputedStyle(s).verticalAlign === "super";
}).length;
document.body.setAttribute("data-quizcheck", ok + "/" + quizzes.length);
document.body.setAttribute("data-supcheck", sups + "/" + document.querySelectorAll("sup").length);
</script>'
python3 - "$page" "$copy" "$probe" <<'PY'
import sys
page, copy, probe = sys.argv[1:4]
html = open(page).read()
open(copy, "w").write(html.replace("</body>", probe + "\n</body>"))
PY
chrome="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
"$chrome" --headless --disable-gpu --allow-file-access-from-files --virtual-time-budget=5000 \
  --dump-dom "file://$(cd "$(dirname "$copy")" && pwd)/$(basename "$copy")" 2>/dev/null \
  | grep -o 'data-quizcheck="[^"]*"\|data-supcheck="[^"]*"'
rm -f "$copy"
