const team = ["Katherine Johnson, Owner", "Grace Hopper, Editor", "Alan Turing, Editor", "Radia Perlman, Viewer", "Edsger Dijkstra, Viewer"];

document.getElementById("team").replaceChildren(
  ...team.map((person) => {
    const row = document.createElement("div");
    row.textContent = person;
    return row;
  }),
);
