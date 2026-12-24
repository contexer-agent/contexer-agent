const tasks = [];
let nextId = 1;

const form = document.getElementById("new-task");
const input = document.getElementById("task-input");
const list = document.getElementById("tasks");
const starred = document.getElementById("starred");
const remaining = document.querySelector('[data-testid="remaining-count"]');

function row(task) {
  const item = document.createElement("li");
  item.className = task.done ? "done" : "";

  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = task.done;
  box.setAttribute("aria-label", `Complete ${task.title}`);
  box.addEventListener("change", () => toggle(task.id));

  const title = document.createElement("span");
  title.textContent = task.title;

  const remove = document.createElement("button");
  remove.type = "button";
  remove.textContent = "×";
  remove.setAttribute("aria-label", `Delete ${task.title}`);
  remove.addEventListener("click", () => removeTask(task.id));

  const star = document.createElement("button");
  star.type = "button";
  star.textContent = task.starred ? "Unstar" : "Star";
  star.addEventListener("click", () => toggleStar(task.id));

  item.append(box, title, remove, star);
  return item;
}

function render() {
  starred.replaceChildren(...tasks.filter((t) => t.starred).map(row));
  list.replaceChildren(...tasks.map(row));
  const left = tasks.filter((t) => !t.done).length;
  remaining.textContent = `${left} left`;
}

function addTask(title) {
  tasks.push({ id: nextId++, title, done: false, starred: false });
  render();
}

function toggle(id) {
  const task = tasks.find((t) => t.id === id);
  task.done = !task.done;
  render();
}

function toggleStar(id) {
  const task = tasks.find((t) => t.id === id);
  if (task.starred) tasks.splice(tasks.indexOf(task), 1);
  else task.starred = true;
  render();
}

function removeTask(id) {
  const index = tasks.findIndex((t) => t.id === id);
  tasks.splice(index, 1);
  render();
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const title = input.value.trim();
  if (!title) return;
  addTask(title);
  input.value = "";
});

document.getElementById("clear").addEventListener("click", () => {
  for (let i = tasks.length - 1; i >= 0; i--) {
    if (tasks[i].done) tasks.splice(i, 1);
  }
  render();
});

render();
