const views = document.querySelector(".views");
const buttons = [...views.querySelectorAll("button")];
const capture = document.getElementById("capture");
const descriptions = [
  "STEER-IT switches tabs, docks the payments session for a reply, returns to the list and opens the Copilot options.",
  capture.alt,
  "The docked payments tab shows the reply and a passing test for one charge per order.",
  "The New session dialog shows Copilot, the auto model and default effort for receipts."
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
