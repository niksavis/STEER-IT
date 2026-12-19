const get = id => document.getElementById(id)
const stages = [
  ["! WAITS", "LAUNCH  /  NEEDS YOU", "Should I remove the rubber duck?", "Select the tab to reply.", "Tab · Reply here"],
  ["! WAITS", "LAUNCH  /  TYPING", "Should I remove the rubber duck?", "› Keep it. That's the pilot.", "Enter · Send reply"],
  ["● WORKS", "LAUNCH  /  REPLIED", "Keep it. That's the pilot.", "Adding the duck to the crew list…", "F12 · Back to the list"],
  ["● WORKS", "MISSION CONTROL  /  BACK IN THE COCKPIT", "Captain Quack is on board.", "The other two tabs stayed open.", "Fly again ↻"]
]
let step = 0
get("controls").hidden = false
get("advance").addEventListener("click", () => {
  step = (step + 1) % stages.length
  const fields = ["state", "context", "question", "answer", "advance"]
  fields.forEach((field, i) => { get(field).textContent = stages[step][i] })
  get("count").textContent = "0" + (step + 1) + " / 04"
  get("state").classList.toggle("running", step > 1)
})
