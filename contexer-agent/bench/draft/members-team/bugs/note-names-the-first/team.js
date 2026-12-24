const team = ["Katherine Johnson, Owner", "Grace Hopper, Editor", "Alan Turing, Editor", "Radia Perlman, Viewer", "Edsger Dijkstra, Viewer"];

const rows = document.getElementById("team");
const note = document.createElement("p");
note.setAttribute("role", "status");
rows.after(note);

const nameOf = (person) => person.split(",")[0];

function removePerson(person) {
  team.splice(team.indexOf(person), 1);
  if (!note.textContent) note.textContent = `${nameOf(person)} was removed`;
  renderTeam();
}

function renderTeam() {
  rows.replaceChildren(
    ...team.map((person) => {
      const row = document.createElement("div");
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = `Remove ${nameOf(person)}`;
      remove.addEventListener("click", () => removePerson(person));
      row.append(`${person} `, remove);
      return row;
    }),
  );
}

renderTeam();
