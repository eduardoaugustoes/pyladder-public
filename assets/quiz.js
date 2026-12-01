/* Retrieval-practice widgets shared across lessons.
 *
 * Two components, both built on immediate feedback — the tighter the loop, the
 * more the attempt is worth. Neither reveals the answer before an attempt is
 * made: reading an answer builds fluency (the illusion of knowing); retrieving
 * it builds storage strength (actually knowing).
 *
 * Usage — quiz:
 *   <div class="quiz" data-quiz>
 *     <p class="q">Question?</p>
 *     <button class="opt" data-correct>right answer</button>
 *     <button class="opt" data-why="why this is wrong">wrong answer</button>
 *     <p class="feedback"></p>
 *   </div>
 *
 * Usage — recall box:
 *   <div class="recall" data-recall data-must="left,max,enumerate">
 *     <textarea></textarea>
 *     <button class="btn" data-check>Check</button>
 *     <p class="feedback"></p>
 *   </div>
 *
 * `data-must` is a comma-separated list of tokens the answer must contain. It is
 * deliberately a weak checker: it cannot tell you the code is *correct*, only
 * that the load-bearing pieces are present. Stated honestly in the feedback so
 * the learner does not read a pass as a proof.
 */

(function () {
  "use strict";

  function initQuiz(root) {
    const feedback = root.querySelector(".feedback");
    const options = Array.from(root.querySelectorAll(".opt"));

    options.forEach(function (option) {
      option.addEventListener("click", function () {
        const isCorrect = option.hasAttribute("data-correct");

        options.forEach(function (other) {
          other.disabled = true;
          if (other.hasAttribute("data-correct")) other.classList.add("correct");
        });
        if (!isCorrect) option.classList.add("wrong");

        if (feedback) {
          feedback.textContent = isCorrect
            ? option.getAttribute("data-why") || "Correct."
            : option.getAttribute("data-why") || "Not this one.";
        }
      });
    });
  }

  function initRecall(root) {
    const area = root.querySelector("textarea");
    const button = root.querySelector("[data-check]");
    const feedback = root.querySelector(".feedback");
    const must = (root.getAttribute("data-must") || "")
      .split(",")
      .map(function (token) { return token.trim(); })
      .filter(Boolean);

    if (!button || !area) return;

    button.addEventListener("click", function () {
      const text = area.value;
      const missing = must.filter(function (token) { return text.indexOf(token) === -1; });

      if (!text.trim()) {
        feedback.textContent = "Write it from memory first — even a wrong attempt is worth more than reading the answer.";
        return;
      }

      if (missing.length === 0) {
        feedback.textContent =
          "Every load-bearing piece is there (" + must.join(", ") +
          "). This check cannot tell you the code is correct — only that nothing structural is missing. Run it against 'abba' to know.";
      } else {
        feedback.textContent =
          "Missing: " + missing.join(", ") +
          ". Try again from memory before looking back.";
      }
    });
  }

  document.querySelectorAll("[data-quiz]").forEach(initQuiz);
  document.querySelectorAll("[data-recall]").forEach(initRecall);
})();
