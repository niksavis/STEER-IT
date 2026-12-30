const views = document.querySelector(".views");
const buttons = [...views.querySelectorAll("button")];
const capture = document.getElementById("capture");
const descriptions = [
  "The front page shows that payments asks a question. The payments tab is docked for a reply, two tests pass, then the goals and tasks, two tabs and the New session dialog follow.",
  capture.alt,
  "The docked payments tab shows the reply “Run it.” and two passing tests: two clicks on Pay create one charge.",
  "The New session dialog shows Copilot with the default model and effort for the project shipping."
];

function selectView(button) {
  const file = button.dataset.file;
  capture.src = file;
  capture.alt = descriptions[buttons.indexOf(button)];
  for (const link of document.querySelectorAll("#full, #enlarge")) link.href = file;
  for (const option of buttons) option.setAttribute("aria-pressed", String(option === button));
}

for (const button of buttons) button.addEventListener("click", () => selectView(button));
views.hidden = false;
if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) selectView(buttons[0]);
