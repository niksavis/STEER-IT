const get = id => document.getElementById(id);
const rows = document.querySelectorAll(".row");
const advance = get("advance");
const other = get("other");
const labels = ["W · Find the question", "Tab · Reply here", "Keep the test. Fix the retry.", "F12 · Back to the list", "Try the other reply ↻"];
const question = "Two clicks. Two charges. Should I skip the failing test?";
let step = 0;
let inspect = false;

function show(next) {
  step = next;
  const sent = step >= 3;
  rows[0].classList.toggle("selected", step === 0);
  rows[1].classList.toggle("selected", step !== 0);
  rows[1].classList.toggle("ask", !sent);
  get("state").textContent = sent ? "● Works" : "! Waits";
  get("waiting").textContent = sent ? "0 WAITING" : "1 WAITING";
  get("waiting").classList.toggle("clear", sent);
  get("focus").textContent = ["01 / STOREFRONT", "02 / PAYMENTS", "02 / PAYMENTS · TYPING", "02 / PAYMENTS · REPLY SENT", "SESSION LIST · PAYMENTS"][step];
  get("question").textContent = [
    "Checking the checkout button on mobile.",
    question,
    question,
    "› " + (inspect ? other.textContent : labels[2]),
    inspect ? "Reproducing the double charge in a test." : "Fixing the retry with the test still on."
  ][step];
  get("answer").textContent = [
    "Payments is waiting for your decision.",
    "Reply here without leaving the list.",
    "Choose a reply for payments.",
    inspect ? "I’ll show the failure before I edit anything." : "I’ll make sure a retry can’t charge twice.",
    "Back in the cockpit. All three tabs are open."
  ][step];
  advance.textContent = labels[step];
  other.hidden = step !== 2;
  get("count").textContent = step === 4 ? "DONE" : "0" + (step + 1) + " / 04";
}

advance.addEventListener("click", () => {
  if (step === 2) inspect = false;
  show((step + 1) % labels.length);
});
other.addEventListener("click", () => {
  inspect = true;
  show(3);
  advance.focus({ preventScroll: true });
});
document.querySelector(".actions").hidden = false;
